# -*- coding: utf-8 -*-
import sqlite3, collections, sys
sys.stdout.reconfigure(encoding='utf-8')
con = sqlite3.connect(r'D:\PPT\TV点播软件\data\tvbox.db'); con.row_factory = sqlite3.Row

print("=== CMS 失败原因分布 ===")
c = collections.Counter()
for r in con.execute("SELECT detail FROM site WHERE engine='cms' AND status!='ACTIVE'"):
    d = r['detail'] or ''
    k = ('请求失败' if d.startswith('请求失败') else
         '非JSON' if d.startswith('非JSON') else
         'code!=1' if d.startswith('code=') else '其他')
    c[k] += 1
for k, v in c.most_common():
    print('  %-8s %d' % (k, v))

print("\n=== 失败样本 ===")
for r in con.execute("SELECT name,api,detail FROM site WHERE engine='cms' AND status='DEGRADED' LIMIT 8"):
    print(' ', (r['name'] or '')[:16], '|', r['api'][:50], '|', (r['detail'] or '')[:44])

print("\n=== 成功样本（真出数据） ===")
for r in con.execute("SELECT name,api,detail,latency_ms FROM site WHERE engine='cms' AND status='ACTIVE' ORDER BY latency_ms LIMIT 6"):
    print(' ', (r['name'] or '')[:16], '|', (r['detail'] or '')[:30], '|', r['latency_ms'], 'ms')

print("\n=== uz 视频源状态 ===")
for r in con.execute("SELECT uz_type,status,COUNT(*) c FROM site WHERE uz_type IN (0,100,101,10) GROUP BY uz_type,status ORDER BY uz_type"):
    print('  type=%-4s %-9s %d' % (r['uz_type'], r['status'], r['c']))

print("\n=== 子仓存活率（按父仓） ===")
for r in con.execute("""SELECT s.label,
       COUNT(*) n,
       SUM(CASE WHEN c.status='ACTIVE' THEN 1 ELSE 0 END) act
       FROM child c JOIN source s ON s.id=c.source_id
       WHERE c.kind!='PLUGIN_INDEX' GROUP BY s.id ORDER BY n DESC"""):
    print('  %-22s %2d/%2d  %5.1f%%' % (r['label'][:22], r['act'], r['n'], 100.0*r['act']/r['n'] if r['n'] else 0))
