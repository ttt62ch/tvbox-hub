# -*- coding: utf-8 -*-
"""复测 4 条中文域名入口 + 诊断两条 JSON_BROKEN 的断点上下文"""
import sys, os, io, re, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, r'D:\PPT\TV点播软件\tools')
import tvbox as T

CAND = [
    ('https://盒子迷.top/禁止贩卖', '盒子迷单仓'),
    ('https://盒子迷.top/ZB', '盒子迷直播'),
    ('http://www.饭太硬.cc/tv', '饭太硬cc'),
    ('https://tv.菜妮丝.top', '菜妮丝FongMi'),
    ('https://盒子迷.top/盒子迷', '盒子迷主页'),
]
con = T.db()
for u, label in CAND:
    au = T.ascii_url(u)
    st, body, ct, ms, err = T.fetch(au, timeout=15)
    info = T.classify(body) if body else {'kind': 'FAIL', 'detail': err}
    print('%-14s %-3s %7dB %-10s %s' % (label, st, len(body), info['kind'], (info.get('detail') or '')[:70]))
    print('             ->', au[:110])
    if info['kind'] in ('SINGLE', 'MULTI', 'STOREHOUSE'):
        j = T.load_json(T.decode(body))
        n = len(j.get('sites') or []) if info['kind'] == 'SINGLE' else len(j.get('urls') or j.get('storeHouse') or [])
        print('             sites/urls =', n)
        cur = con.execute("INSERT OR IGNORE INTO source(url,label,fmt,family,created_at,note) VALUES(?,?,?,?,?,?)",
                          (u, label, {'SINGLE': 'single', 'MULTI': 'multi', 'STOREHOUSE': 'storeHouse'}[info['kind']],
                           'tvbox-r5', T.now(), '第5轮 IDNA 修正后 %s' % info['kind']))
        s = con.execute("SELECT id FROM source WHERE url=?", (u,)).fetchone()
        if info['kind'] == 'SINGLE':
            con.execute("INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,first_seen,status) "
                        "VALUES(?,?,?,'single','SINGLE',?,?,'UNKNOWN')", (s['id'], u, label, n, T.now()))
            cid = con.execute("SELECT id FROM child WHERE url=?", (u,)).fetchone()['id']
            for st_site in (j.get('sites') or []):
                if isinstance(st_site, dict):
                    sid = T.upsert_site(con, st_site)
                    con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid, sid))
        elif info['kind'] in ('MULTI', 'STOREHOUSE'):
            arr = j.get('urls') if info['kind'] == 'MULTI' else j.get('storeHouse')
            for it in (arr or []):
                cu = it if isinstance(it, str) else (it.get('url') or it.get('sourceUrl') or '')
                nm = '' if isinstance(it, str) else (it.get('name') or it.get('sourceName') or '')
                if cu:
                    con.execute("INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,first_seen,status) "
                                "VALUES(?,?,?,?,'UNKNOWN',0,?,'UNKNOWN')",
                                (s['id'], T.ascii_url(cu), nm, info['kind'].lower(), T.now()))
con.commit()
print('已入库')

print('\n=== JSON_BROKEN 断点上下文 ===')
for u in ['https://kjsc0310.github.io/tvy/jk9.json', 'https://pastebin.com/raw/gtbKvnE1']:
    st, body, ct, ms, err = T.fetch(u, timeout=15)
    t = T.decode(body)
    try:
        json.loads(t)
    except Exception as e:
        pos = getattr(e, 'pos', 0)
        print('\n%s\n  err=%s' % (u, e))
        print('  ctx=%r' % t[max(0, pos - 90):pos + 40])
