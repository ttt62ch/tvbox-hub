# -*- coding: utf-8 -*-
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding='utf-8')
import tvbox as T

d = json.load(open(os.path.join(T.ROOT, 'data', 'discover2.json'), encoding='utf-8'))
for k in ('STOREHOUSE', 'JSON_BROKEN', 'JSON_OTHER', 'ENCRYPTED'):
    print('=== %s ===' % k)
    for it in d['items']:
        if it['kind'] != k:
            continue
        print('  %-14s %-56s %s' % (it['label'][:14], it['url'][:56], (it['detail'] or '')[:70]))
        for c in it.get('child_urls', []):
            print('       ->', c['url'][:100])
print()
con = T.db()
print('=== 新入库 STOREHOUSE 及其子仓 ===')
for r in con.execute("SELECT s.label, c.url, c.kind, c.status FROM child c JOIN source s ON s.id=c.source_id "
                     "WHERE s.fmt='storeHouse'"):
    print('  %-16s %-60s %s %s' % (r['label'][:16], r['url'][:60], r['kind'], r['status']))
print('\n=== 库里 fmt 分布 ===')
for r in con.execute("SELECT family, fmt, COUNT(*) c FROM source GROUP BY family, fmt ORDER BY c DESC"):
    print('  %-12s %-12s %d' % (r['family'], r['fmt'], r['c']))
