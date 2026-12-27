# -*- coding: utf-8 -*-
import sqlite3, sys, json, os
sys.stdout.reconfigure(encoding='utf-8')
db = os.path.expandvars(r'%APPDATA%\zyfun\database\data.db')
con = sqlite3.connect('file:%s?mode=ro' % db.replace('\\', '/'), uri=True)
con.row_factory = sqlite3.Row

print('=== tbl_setting ===')
for r in con.execute("SELECT key,value FROM tbl_setting ORDER BY key"):
    v = str(r['value'])
    print('  %-30s %s' % (r['key'], v[:160].replace('\n', ' ')))

print('\n=== tbl_site : type 分布 ===')
for r in con.execute("SELECT type,COUNT(*) c FROM tbl_site GROUP BY type ORDER BY c DESC"):
    print('  type=%-3s %d' % (r['type'], r['c']))
print('isActive:', [dict(r) for r in con.execute("SELECT isActive,COUNT(*) c FROM tbl_site GROUP BY isActive")])

print('\n=== tbl_site : group 分布 ===')
for r in con.execute("SELECT `group`,COUNT(*) c FROM tbl_site GROUP BY `group` ORDER BY c DESC LIMIT 15"):
    print('  %-24s %d' % (str(r['group'])[:24], r['c']))

print('\n=== tbl_site 前 20 条 ===')
for r in con.execute("SELECT id,`key`,name,api,playUrl,`group`,type,search,isActive,ext FROM tbl_site ORDER BY id LIMIT 20"):
    print('  %-3s %-14s %-14s api=%-52s ext=%s' % (r['id'], str(r['key'])[:14], str(r['name'])[:14],
          str(r['api'])[:52], str(r['ext'])[:60]))

print('\n=== tbl_iptv ===')
for r in con.execute("SELECT id,`key`,name,api,type,isActive FROM tbl_iptv"):
    print('  %-3s %-10s %-12s %-60s type=%s active=%s' % (r['id'], str(r['key'])[:10], str(r['name'])[:12],
          str(r['api'])[:60], r['type'], r['isActive']))

print('\n=== tbl_channel 头部 host 分布 ===')
import urllib.parse, collections
c = collections.Counter()
for r in con.execute("SELECT api FROM tbl_channel"):
    try:
        c[urllib.parse.urlsplit(r['api']).netloc] += 1
    except Exception:
        c['?'] += 1
for k, v in c.most_common(8):
    print('  %-40s %d' % (k, v))
