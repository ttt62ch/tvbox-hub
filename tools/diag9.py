# -*- coding: utf-8 -*-
import sys, io, re, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, r'D:\PPT\TV点播软件\tools')
import tvbox as T

st, body, ct, ms, err = T.fetch('https://kjsc0310.github.io/tvy/jk9.json', timeout=20)
t = T.decode(body).lstrip('\ufeff').strip()
t = t[t.find('{'):t.rfind('}') + 1]
lines = t.splitlines()
for n, l in enumerate(lines[:8], 1):
    print('%3d| %s' % (n, l[:150]))
print('...')
for n in range(91, 96):
    print('%3d| %r' % (n + 1, lines[n][:260]))
print('\n第94行第180列附近:', repr(lines[93][150:260]))
print('第94行是否含 # 注释:', '#' in lines[93])
