"""博易云（pobo.exe）窗口定位、客户区坐标与屏幕 DPI 换算辅助（纯 Win32 标准库）。

供 竞价浮层.py 与 重新对看板.py 共同调用，使 重新对看板.py 无需 import 整个浮层渲染入口。
"""
import ctypes
import ctypes.wintypes as wt
import os

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
user32.GetDpiForWindow.argtypes = [wt.HWND]
user32.GetDpiForWindow.restype = wt.UINT
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromWindow.restype = wt.HMONITOR
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.CloseHandle.argtypes = [wt.HANDLE]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]


def dpi_aware() -> None:
    """本进程按屏幕真实像素算位置。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


def dpi_ratio(h) -> float:
    """博易云的 1 个像素在屏幕上是几个像素：屏幕的 DPI ÷ 博易云窗口的 DPI。"""
    try:
        x, y = wt.UINT(), wt.UINT()
        ctypes.windll.shcore.GetDpiForMonitor(user32.MonitorFromWindow(h, 2), 0, ctypes.byref(x), ctypes.byref(y))
        return x.value / max(1, user32.GetDpiForWindow(h))
    except (AttributeError, OSError):
        return 1.0


def exe_name(pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(520), wt.DWORD(520)
        return buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        kernel32.CloseHandle(h)


def client_rect(h) -> tuple | None:
    """窗口里面（不含边框、标题栏）的屏幕坐标。"""
    r = wt.RECT()
    if not user32.GetClientRect(h, ctypes.byref(r)):
        return None
    p = wt.POINT(0, 0)
    user32.ClientToScreen(h, ctypes.byref(p))
    return p.x, p.y, p.x + r.right, p.y + r.bottom


def find_pobo(only: str = "") -> tuple | None:
    """博易云的主窗口：pobo.exe 里可见、没最小化、最大的那个。返回 (hwnd, 客户区屏幕坐标)。"""
    found, names = [], {}

    @WNDENUMPROC
    def cb(h, _):
        if not user32.IsWindowVisible(h) or user32.IsIconic(h):
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value not in names:
            names[pid.value] = exe_name(pid.value).lower()
        if os.path.basename(names[pid.value]) == "pobo.exe" and str(only).lower() in names[pid.value]:
            r = client_rect(h)
            if r and (r[2] - r[0]) * (r[3] - r[1]) > 400 * 300:
                found.append((h, r))
        return True

    user32.EnumWindows(cb, 0)
    return max(found, key=lambda x: (x[1][2] - x[1][0]) * (x[1][3] - x[1][1])) if found else None


def monitor_of(h) -> tuple:
    """h 所在的那块屏幕（没有 h 就是主屏幕）的 (左, 上, 右, 下)。"""
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(user32.MonitorFromWindow(h, 1), ctypes.byref(mi))
    r = mi.rcMonitor
    return r.left, r.top, r.right, r.bottom
