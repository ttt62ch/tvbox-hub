# -*- coding: utf-8 -*-
"""show_db.py - 展示 data/tvbox.db 的表结构、行数、样例"""
import sqlite3, io, sys, os

DB = r"D:\PPT\TV点播软件\data\tvbox.db"
con = sqlite3.connect(DB)
con.row_factory = sqlite3.Row
cur = con.cursor()

print("文件: %s  大小: %.1f MB" % (DB, os.path.getsize(DB) / 1048576.0))
for suffix in ("-wal", "-shm"):
    p = DB + suffix
    if os.path.exists(p):
        print("  %s: %.1f MB" % (suffix, os.path.getsize(p) / 1048576.0))

print("\n=== 表 / 视图清单 ===")
rows = cur.execute("SELECT type,name FROM sqlite_master WHERE type IN ('table','view','index') ORDER BY type,name").fetchall()
for r in rows:
    t, n = r["type"], r["name"]
    if t == "index":
        continue
    if t == "table":
        c = cur.execute('SELECT COUNT(*) FROM "%s"' % n).fetchone()[0]
        print("  表 %-14s 行数 %-7d" % (n, c))
    else:
        print("  视图 %s" % n)

print("\n=== 表结构 ===")
for (n,) in cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
    cols = cur.execute('PRAGMA table_info("%s")' % n).fetchall()
    print("\n[%s]" % n)
    for c in cols:
        print("   %-14s %-8s %s" % (c["name"], c["type"], "PK" if c["pk"] else ""))

print("\n=== 样例：source（3 行）===")
for r in cur.execute("SELECT * FROM source ORDER BY id LIMIT 3"):
    print(dict(r))

print("\n=== 样例：child（3 行）===")
for r in cur.execute("SELECT * FROM child ORDER BY id LIMIT 3"):
    print(dict(r))

print("\n=== 样例：site（3 行）===")
for r in cur.execute("SELECT * FROM site ORDER BY id LIMIT 3"):
    print(dict(r))

print("\n=== 样例：check_log（3 行，最新）===")
for r in cur.execute("SELECT * FROM check_log ORDER BY id DESC LIMIT 3"):
    print(dict(r))

print("\n=== 分布 ===")
for sql, label in [
    ("SELECT status,COUNT(*) c FROM site GROUP BY status ORDER BY c DESC", "site 状态"),
    ("SELECT engine,COUNT(*) c FROM site GROUP BY engine ORDER BY c DESC", "site 引擎"),
    ("SELECT status,COUNT(*) c FROM child GROUP BY status ORDER BY c DESC", "child 状态"),
    ("SELECT family,COUNT(*) c FROM source GROUP BY family ORDER BY c DESC", "source 类型"),
]:
    print("\n-- %s --" % label)
    for r in cur.execute(sql):
        print("   %-12s %d" % (r[0], r[1]))
con.close()
