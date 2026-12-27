# -*- coding: utf-8 -*-
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding='utf-8')
import tvbox as T
con = T.db()
print('uz:')
for r in con.execute("SELECT uz_type,status,COUNT(*) c FROM site WHERE uz_type IS NOT NULL GROUP BY uz_type,status ORDER BY uz_type"):
    print('  type=%s %s %d' % (r['uz_type'], r['status'], r['c']))
print('child status:', dict((r['status'], r['c']) for r in con.execute("SELECT status,COUNT(*) c FROM child GROUP BY status")))
print('source by family:', dict((r['family'], r['c']) for r in con.execute("SELECT family,COUNT(*) c FROM source GROUP BY family")))
print('site status:', dict((r['status'], r['c']) for r in con.execute("SELECT status,COUNT(*) c FROM site GROUP BY status")))
