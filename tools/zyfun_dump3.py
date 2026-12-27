# -*- coding: utf-8 -*-
import sqlite3, sys, os, json, collections, re
sys.stdout.reconfigure(encoding='utf-8')
db = os.path.expandvars(r'%APPDATA%\zyfun\database\data.db')
con = sqlite3.connect('file:%s?mode=ro' % db.replace('\\', '/'), uri=True)
con.row_factory = sqlite3.Row

print('=== type 分布 × ext 是否有值 ===')
c = collections.Counter()
for r in con.execute("SELECT type,ext,api FROM tbl_site"):
    ext = (r['ext'] or '').strip()
    c[(r['type'], bool(ext))] += 1
for k, v in sorted(c.items()):
    print('  type=%s ext有值=%s  %d' % (k[0], k[1], v))

print('\n=== type 3 / 6 / 7 的样本（通常是 jar / JS） ===')
for r in con.execute("SELECT name,api,ext,type,playUrl,search FROM tbl_site WHERE type IN (3,6,7) OR (ext IS NOT NULL AND ext!='') LIMIT 6"):
    print('  name=%s type=%s' % (str(r['name'])[:16], r['type']))
    print('     api=%s' % str(r['api'])[:90])
    print('     ext=%s' % str(r['ext'])[:220])
    print('     playUrl=%s search=%s' % (str(r['playUrl'])[:60], str(r['search'])[:40]))

print('\n=== api 前缀分类 ===')
def kind(api):
    a = (api or '').lower()
    if a.startswith('csp_'): return 'csp_jar'
    if re.search(r'\.(js|mjs)(\?|$)', a): return 'js'
    if re.search(r'\.py(\?|$)', a): return 'py'
    if a.startswith('http'): return 'http'
    if a.startswith('clan://'): return 'local'
    return 'other:' + a[:12]
c2 = collections.Counter(kind(r['api']) for r in con.execute("SELECT api FROM tbl_site"))
for k, v in c2.most_common():
    print('  %-24s %d' % (k, v))

print('\n=== 全部 91 条（name / api / active） ===')
for r in con.execute("SELECT name,api,isActive FROM tbl_site ORDER BY isActive DESC,name"):
    print('  %s  %-30s %s' % ('●' if r['isActive'] else '○', str(r['name'])[:30], str(r['api'])[:88]))
