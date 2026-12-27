# -*- coding: utf-8 -*-
import sys, io, json, re, base64
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, r'D:\PPT\TV点播软件\tools')
import tvbox as T

st, body, ct, ms, err = T.fetch('http://www.饭太硬.cc/tv', timeout=15)
k = body.find(b'**')
pay = body[k + 2:]
txt = re.sub(rb'[^A-Za-z0-9+/=]', b'', pay).decode('ascii')
txt += '=' * (-len(txt) % 4)
raw = base64.b64decode(txt).decode('utf-8', 'replace')
print('decoded %d chars' % len(raw))
print('--- 600:900 ---')
print(repr(raw[600:900]))
print('--- 前 300 ---')
print(repr(raw[:300]))
print('--- 尾 200 ---')
print(repr(raw[-200:]))
