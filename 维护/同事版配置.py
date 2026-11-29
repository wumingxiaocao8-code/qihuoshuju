"""发布时设置显式产品配置；不再用正则改写交易规则源码。"""
import ast
import json
import os
import re
import sys
from pathlib import Path

NOTE = ('> **同事版和作者版不一样的地方**：同事版不执行作者版按品种设置的腿2直接关规则；'
        '其余优先级仍生效（例如判❌、换月、界内，以及重≥5且腿2跳动不足2倍门槛的例外）。'
        '因此并非看到腿2就一律小。燃料油小针在两版均关闭。')


def _extract_small(code: str, filename: str):
    return [n.value for n in ast.parse(code, filename=filename).body
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'SMALL' for t in n.targets)]


def prepare(sources):
    """先验证整组源码，再生成配置与说明；可用内存样本验证。"""
    for name in ('运行配置.py', '色块规则.py', '竞价判断.py'):
        ast.parse(sources[name], filename=name)
    # 兼容直接往 竞价判断.py 注入 SMALL 的单测，并校验权威来源 竞价规则.py 的 SMALL == {}
    jd_small = _extract_small(sources['竞价判断.py'], '竞价判断.py')
    if jd_small and (len(jd_small) != 1 or ast.literal_eval(jd_small[0]) != {}):
        raise ValueError('SMALL 已变化，需明确核对同事版小针策略后再发布')
    rule_src = sources.get('竞价规则.py')
    if rule_src is None:
        rule_file = Path(__file__).resolve().parent.parent / '开盘tick' / '竞价规则.py'
        if rule_file.exists():
            rule_src = rule_file.read_text(encoding='utf-8-sig')
    if rule_src is not None:
        small = _extract_small(rule_src, '竞价规则.py')
        if len(small) != 1 or ast.literal_eval(small[0]) != {}:
            raise ValueError('SMALL 已变化，需明确核对同事版小针策略后再发布')
    elif not jd_small:
        raise ValueError('找不到 SMALL 定义，需明确核对同事版小针策略后再发布')
    note = re.sub(r'^> \*\*同事版和作者版不一样的地方\*\*.*(?:\r?\n|$)', '', sources['说明.md'], flags=re.M)
    first, sep, rest = note.partition('\n')
    return {'运行配置.json': json.dumps({'版本': '同事'}, ensure_ascii=False, indent=2) + '\n',
            '说明.md': first + '\n\n' + NOTE + '\n' + rest.lstrip('\r\n')}


def main(folder):
    folder = Path(folder)
    names = ['运行配置.py', '色块规则.py', '竞价判断.py', '说明.md']
    if (folder / '竞价规则.py').exists():
        names.append('竞价规则.py')
    out = prepare({n: (folder / n).read_text(encoding='utf-8-sig') for n in names})
    for name, content in out.items():
        target = folder / name
        temp = target.with_suffix(target.suffix + '.tmp')
        temp.write_text(content, encoding='utf-8')
        os.replace(temp, target)
    print('同事版配置与说明已生成，规则源码保持同一份')


if __name__ == '__main__':
    main(sys.argv[1])
