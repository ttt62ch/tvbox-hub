# -*- coding: utf-8 -*-
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding='utf-8')
import tvbox as T

con = T.db()
print('=== 含 dm.txt 的 source/child ===')
for r in con.execute("SELECT id,label,fmt,url FROM source WHERE url LIKE '%dm.txt%'"):
    print('  src', r['id'], r['label'], r['fmt'], r['url'])
    for c in con.execute("SELECT id,url,kind,sites_n,status FROM child WHERE source_id=?", (r['id'],)):
        print('     child', c['id'], c['kind'], c['sites_n'], c['status'], c['url'][:90])

st, body, ct, ms, err = T.fetch('https://raw.liucn.cc/box/dm.txt', timeout=15)
txt = T.decode(body)
print('\n=== dm.txt 原文头部 ===')
print(txt[:600])
print('\n=== 解析 ===')
try:
    j = T.load_json(re.sub(r'^(?:\s*//[^\n]*\n)+', '', txt.strip()) if False else txt)
    print('keys:', list(j.keys()))
    print(json.dumps(j.get('storeHouse'), ensure_ascii=False, indent=1)[:800])
except Exception as e:
    print('ERR', e)
import re

