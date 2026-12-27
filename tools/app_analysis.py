# -*- coding: utf-8 -*-
import os, sys, json, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding='utf-8')
import tvbox as T

con = T.db()
# 清掉"本地 txt 当子仓"的噪声行（预设文件里的站点已在 source 建立时入库）
n = con.execute("DELETE FROM child WHERE url LIKE 'D:%' OR url LIKE 'C:%'").rowcount
con.commit()
print('清理本地路径子仓行:', n)

print('\n=== 全库 ===')
for r in con.execute("SELECT 'source' t,COUNT(*) c FROM source UNION ALL SELECT 'child',COUNT(*) FROM child "
                     "UNION ALL SELECT 'site',COUNT(*) FROM site UNION ALL SELECT 'log',COUNT(*) FROM check_log"):
    print('  %-8s %d' % (r['t'], r['c']))
print('  子仓状态:', {r['status']: r['c'] for r in con.execute("SELECT status,COUNT(*) c FROM child GROUP BY status")})
print('  站点状态:', {r['status']: r['c'] for r in con.execute("SELECT status,COUNT(*) c FROM site GROUP BY status")})
print('  CMS:', dict((r['status'], r['c']) for r in con.execute(
    "SELECT status,COUNT(*) c FROM site WHERE engine='cms' GROUP BY status")))

print('\n=== 各 family（去重站点）===')
for fam in ('zyfun', 'tvbox-desktop', 'tvbox', 'tvbox-r2', 'uz'):
    d = {r['st']: r['c'] for r in con.execute("""
      SELECT s.status st, COUNT(DISTINCT s.id) c FROM site s
      JOIN child_site cs ON cs.site_id=s.id JOIN child c ON c.id=cs.child_id
      JOIN source src ON src.id=c.source_id WHERE src.family=? GROUP BY s.status""", (fam,))}
    tot = sum(d.values()); act = d.get('ACTIVE', 0)
    print('  %-14s %4d 条  ACTIVE %3d (%4.1f%%)  DEGRADED %3d  DEAD %3d  未测 %3d'
          % (fam, tot, act, act / tot * 100 if tot else 0, d.get('DEGRADED', 0), d.get('DEAD', 0), d.get('UNKNOWN', 0)))

print('\n=== ZYFUN：应用自己判定 vs 我复检 ===')
app = json.load(open(os.path.join(T.ROOT, 'data', 'localapps.json'), encoding='utf-8'))['zyfun']['sites_list']
en = {s['name']: s['active'] for s in app}
ct = collections.Counter()
for r in con.execute("""SELECT s.name,s.status FROM site s JOIN child_site cs ON cs.site_id=s.id
   JOIN child c ON c.id=cs.child_id JOIN source src ON src.id=c.source_id WHERE src.family='zyfun'"""):
    ct[(en.get(r['name']), r['status'])] += 1
for k, v in sorted(ct.items(), key=lambda x: str(x[0])):
    print('  应用启用=%-5s 实测=%-9s %d' % (k[0], k[1], v))

print('\n=== TVBox Desktop：来源清单 ===')
for r in con.execute("SELECT label,fmt,url FROM source WHERE family='tvbox-desktop'"):
    print('  %-30s %-10s %s' % (r['label'][:30], r['fmt'], r['url'][:74]))
print('  子仓:', dict((r['status'], r['c']) for r in con.execute(
    "SELECT c.status,COUNT(*) c FROM child c JOIN source s ON s.id=c.source_id "
    "WHERE s.family='tvbox-desktop' GROUP BY c.status")))

print('\n=== 直播：应用自测 vs 我实测 ===')
la = json.load(open(os.path.join(T.ROOT, 'data', 'localapps.json'), encoding='utf-8'))['tvbox_desktop']
print('  TVBOX Desktop live-health.json: %d 条地址，ok %d（%.0f%%）' % (
    la['live_health'], la['live_ok'], la['live_ok'] / la['live_health'] * 100))
print('  库内 live 引擎站点:', dict((r['status'], r['c']) for r in con.execute(
    "SELECT status,COUNT(*) c FROM site WHERE engine='live' GROUP BY status")))
