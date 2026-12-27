# -*- coding: utf-8 -*-
"""probe_coverage.py - 统计"到底哪些真的探过活"的分层覆盖率"""
import sqlite3, os, io, sys

DB = r"D:\PPT\TV点播软件\data\tvbox.db"
con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
q = lambda s, *a: con.execute(s, a).fetchall()
one = lambda s, *a: con.execute(s, a).fetchone()[0]

print("=== 1. 入口 source（74）===")
print("  有 last_check 标记的入口: 0  —— source 表本身没有探活字段")
print("  至少产出 1 个子仓的入口: %d" % one("SELECT COUNT(DISTINCT source_id) FROM child"))
print("  一个子仓都没拆出来的入口: %d" % one(
    "SELECT COUNT(*) FROM source s WHERE NOT EXISTS(SELECT 1 FROM child c WHERE c.source_id=s.id)"))
print("  其中『拆出子仓但子仓全部 DEAD』的入口: %d" % one("""
    SELECT COUNT(*) FROM source s WHERE EXISTS(SELECT 1 FROM child c WHERE c.source_id=s.id)
      AND NOT EXISTS(SELECT 1 FROM child c WHERE c.source_id=s.id AND c.status='ACTIVE')"""))

print("\n=== 2. 子仓 child（534）—— 全量探活层 ===")
tot = one("SELECT COUNT(*) FROM child")
probed = one("SELECT COUNT(*) FROM child WHERE last_check IS NOT NULL AND last_check<>''")
print("  总数 %d / 真的 HTTP 探过 %d / 从未探 %d" % (tot, probed, tot - probed))
for r in q("""SELECT COALESCE(NULLIF(status,''),'(空)') st, COUNT(*) c,
                     SUM(CASE WHEN last_check IS NULL OR last_check='' THEN 1 ELSE 0 END) never
              FROM child GROUP BY st ORDER BY c DESC"""):
    print("   %-9s %-5d  其中从未探过 %d" % (r["st"], r["c"], r["never"]))
print("  从未探过的子仓属于哪些入口：")
for r in q("""SELECT s.label, COUNT(*) c FROM child c JOIN source s ON s.id=c.source_id
              WHERE c.last_check IS NULL OR c.last_check='' GROUP BY s.label ORDER BY c DESC LIMIT 12"""):
    print("   %-38s %d" % (r["label"], r["c"]))

print("\n=== 3. 站点 site（5748）—— 只有 cms 能独立探 ===")
tot = one("SELECT COUNT(*) FROM site")
probed = one("SELECT COUNT(*) FROM site WHERE last_check IS NOT NULL AND last_check<>''")
print("  总数 %d / 独立探过 %d / 从未探 %d" % (tot, probed, tot - probed))
for r in q("""SELECT engine, COUNT(*) c,
                     SUM(CASE WHEN last_check IS NOT NULL AND last_check<>'' THEN 1 ELSE 0 END) p
              FROM site GROUP BY engine ORDER BY c DESC"""):
    print("   %-7s 共 %-5d 探过 %-5d 未探 %d" % (r["engine"], r["c"], r["p"], r["c"] - r["p"]))

print("\n=== 4. 探活流水 check_log（3622）===")
r = q("SELECT MIN(ts) a, MAX(ts) b, COUNT(DISTINCT target_id) n FROM check_log WHERE target_kind='child'")[0]
print("  覆盖子仓 %d 个，时间 %s ~ %s" % (r["n"], r["a"], r["b"]))
r = q("SELECT MIN(ts) a, MAX(ts) b, COUNT(DISTINCT target_id) n FROM check_log WHERE target_kind<>'child'")[0]
print("  非子仓记录 %d 个 target，时间 %s ~ %s" % (r["n"], r["a"], r["b"]))

print("\n=== 5. 结论口径 ===")
print("  ACTIVE 子仓 = %d（最近一次 HTTP 200 且内容可解析）" % one("SELECT COUNT(*) FROM child WHERE status='ACTIVE'"))
print("  ACTIVE 且 ok_streak>=3 = %d（连续 3 次以上都活着）" % one("SELECT COUNT(*) FROM child WHERE status='ACTIVE' AND ok_streak>=3"))
print("  ACTIVE 站点（cms）= %d" % one("SELECT COUNT(*) FROM site WHERE status='ACTIVE'"))
con.close()
