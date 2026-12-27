# -*- coding: utf-8 -*-
import sqlite3, sys, json, os
sys.stdout.reconfigure(encoding='utf-8')
db = os.path.expandvars(r'%APPDATA%\zyfun\database\data.db')
con = sqlite3.connect('file:%s?mode=ro' % db.replace('\\', '/'), uri=True)
con.row_factory = sqlite3.Row
print('=== 表 ===')
for r in con.execute("SELECT name,type FROM sqlite_master WHERE type IN ('table','view')"):
    try:
        c = con.execute("SELECT COUNT(*) c FROM \"%s\"" % r['name']).fetchone()['c']
    except Exception as e:
        c = 'ERR'
    print('  %-28s %s' % (r['name'], c))
print('\n=== 各表字段 ===')
for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
    cols = [c['name'] for c in con.execute('PRAGMA table_info("%s")' % r['name'])]
    print('  %-28s %s' % (r['name'], ','.join(cols)))
print('\n=== config.json ===')
print(open(os.path.expandvars(r'%APPDATA%\zyfun\database\config.json'), encoding='utf-8').read())
