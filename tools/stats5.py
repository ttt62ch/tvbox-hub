# -*- coding: utf-8 -*-
import sys, io, json, sqlite3, collections
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, r'D:\PPT\TV点播软件\tools')
import tvbox as T
con = T.db()
q = lambda s, *a: con.execute(s, a).fetchall()

out = {}
out['sources'] = [dict(r) for r in q("SELECT fmt, COUNT(*) n FROM source GROUP BY fmt ORDER BY n DESC")]
out['families'] = [dict(r) for r in q("SELECT family, COUNT(*) n FROM source GROUP BY family ORDER BY n DESC")]
out['child_status'] = [dict(r) for r in q("SELECT status, COUNT(*) n FROM child GROUP BY status ORDER BY n DESC")]
out['child_fmt'] = [dict(r) for r in q("SELECT fmt, status, COUNT(*) n FROM child GROUP BY fmt,status ORDER BY n DESC")]
out['site_engine'] = [dict(r) for r in q("SELECT engine, status, COUNT(*) n FROM site GROUP BY engine,status ORDER BY n DESC")]
out['site_total'] = q("SELECT COUNT(*) FROM site")[0][0]
out['cs'] = list(q("SELECT COUNT(*), COUNT(DISTINCT site_id) FROM child_site")[0])
out['top_host'] = [dict(r) for r in q(
    "SELECT lower(substr(api, instr(api,'://')+3, instr(substr(api, instr(api,'://')+3)||'/', '/')-1)) host, COUNT(*) n "
    "FROM site WHERE api LIKE 'http%' GROUP BY host ORDER BY n DESC LIMIT 12")]
out['dup'] = q("SELECT COUNT(*) FROM (SELECT api, COUNT(*) c FROM site GROUP BY api HAVING c>1)")[0][0]
out['recent'] = [dict(r) for r in q("SELECT url,label,fmt,created_at FROM source WHERE family='tvbox-r5' ORDER BY id")]
out['checks'] = list(q("SELECT COUNT(*), MIN(ts), MAX(ts) FROM check_log")[0])
print(json.dumps(out, ensure_ascii=False, indent=1))
