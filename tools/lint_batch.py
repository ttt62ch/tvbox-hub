# -*- coding: utf-8 -*-
"""对若干真实单仓跑 lint，汇总问题计数"""
import sys, io, json, subprocess, collections, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
ROOT = r'D:\PPT\TV点播软件'
SRC = [('老刘备 m.json', 'https://raw.liucn.cc/box/m.json'),
       ('jk9', 'https://kjsc0310.github.io/tvy/jk9.json'),
       ('饭太硬 /tv（图片封装）', 'http://www.饭太硬.cc/tv'),
       ('安忆 api.json', 'https://cnb.cool/ayrjk/tvbox/-/git/raw/main/api.json'),
       ('牛娃', 'http://tvbox.xn--4kq62z5rby2qupq9ub.top'),
       ('菜妮丝', 'https://tv.菜妮丝.top')]
agg = collections.Counter()
for name, u in SRC:
    p = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'lint_source.py'), u, '--json'],
                       capture_output=True, text=True, encoding='utf-8')
    try:
        d = json.loads(p.stdout)
    except Exception:
        print('%-24s 解析输出失败 %s' % (name, p.stdout[:80])); continue
    c = collections.Counter((i['level'], i['code']) for i in d['items'])
    n = [i['msg'] for i in d['items'] if i['code'] == 'L12' and '站点数' in i['msg']]
    print('%-24s %s  %s' % (name, n[0] if n else '', dict(c)))
    for k, v in c.items():
        agg[k] += v
print('\n合计:', dict(agg))
