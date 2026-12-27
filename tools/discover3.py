#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
discover3.py —— 第 5 轮：新一轮网络候选入口探测 + 入库 + 站点提取
用法: python tools/discover3.py [--timeout 10] [--conc 20]
产物: data/discover3.json
"""
import argparse
import concurrent.futures as cf
import json
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tvbox as T

ROOT = T.ROOT
CAND = os.path.join(ROOT, "data", "candidates3.txt")
OUT = os.path.join(ROOT, "data", "discover3.json")
FAMILY = "tvbox-r5"


def norm(u):
    u = u.strip()
    if not u:
        return u
    if "://" not in u:
        u = "http://" + u
    parts = urllib.parse.urlsplit(u)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/%:@&=+$,~*!'()")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def load_candidates():
    out, seen = [], set()
    for line in open(CAND, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        url, _, label = line.partition("|")
        url = url.strip()
        if not url or url in seen:
            continue
        seen.add(url)
        out.append((url, label.strip() or url))
    return out


def probe(item, timeout):
    url, label = item
    t0 = time.time()
    st, body, ct, ms, err = T.fetch(norm(url), timeout=timeout)
    info = T.classify(body) if body else {"kind": "FAIL", "sites": 0, "lives": 0, "parses": 0,
                                          "spider": "", "detail": err}
    child_urls = []
    if info["kind"] in ("MULTI", "STOREHOUSE"):
        try:
            j = T.load_json(T.decode(body))
            arr = j.get("urls") if info["kind"] == "MULTI" else j.get("storeHouse")
            for it in (arr or []):
                if isinstance(it, str):
                    child_urls.append({"url": it, "name": ""})
                elif isinstance(it, dict):
                    u = (it.get("url") or it.get("source") or it.get("sourceUrl")
                         or it.get("api") or "")
                    nm = it.get("name") or it.get("sourceName") or ""
                    if u:
                        child_urls.append({"url": u, "name": nm})
        except Exception as e:
            info["detail"] = "child-parse:%s" % str(e)[:50]
    return {"url": url, "label": label, "status": st, "ms": ms, "bytes": len(body),
            "kind": info["kind"], "sites": info.get("sites", 0), "lives": info.get("lives", 0),
            "parses": info.get("parses", 0), "spider": info.get("spider", ""),
            "detail": (info.get("detail") or "")[:120], "ct": ct[:40],
            "child_urls": child_urls}


def main():
    global CAND
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=10)
    ap.add_argument("--conc", type=int, default=20)
    ap.add_argument("--cand", default=CAND)
    args = ap.parse_args()
    CAND = args.cand

    cands = load_candidates()
    print("候选入口 %d 个，开始探测…" % len(cands))
    t0 = time.time()
    results = []
    with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
        for r in ex.map(lambda c: probe(c, args.timeout), cands):
            results.append(r)
    print("探测完成 %.1fs" % (time.time() - t0))

    con = T.db()
    new_src = new_child = 0
    for r in results:
        if r["kind"] not in ("MULTI", "STOREHOUSE", "SINGLE", "PLUGIN_INDEX"):
            continue
        fmt = {"MULTI": "multi", "STOREHOUSE": "storeHouse", "SINGLE": "single",
               "PLUGIN_INDEX": "plugin-index"}[r["kind"]]
        cur = con.execute("INSERT OR IGNORE INTO source(url,label,fmt,family,created_at,note) "
                          "VALUES(?,?,?,?,?,?)",
                          (r["url"], r["label"], fmt, FAMILY, T.now(),
                           "第5轮 %s %dB" % (r["kind"], r["bytes"])))
        new_src += cur.rowcount
        s = con.execute("SELECT id FROM source WHERE url=?", (r["url"],)).fetchone()

        if r["child_urls"]:
            for c in r["child_urls"]:
                cu = norm(c["url"])
                rc = con.execute(
                    "INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,first_seen,status) "
                    "VALUES(?,?,?,?,?,0,?,'UNKNOWN')",
                    (s["id"], cu, c.get("name") or "", fmt, "UNKNOWN", T.now()))
                new_child += rc.rowcount
        elif r["kind"] == "SINGLE":
            rc = con.execute(
                "INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,first_seen,status) "
                "VALUES(?,?,?,'single','SINGLE',?,?,'UNKNOWN')",
                (s["id"], r["url"], r["label"], r["sites"], T.now()))
            new_child += rc.rowcount
        elif r["kind"] == "PLUGIN_INDEX":
            rc = con.execute(
                "INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,first_seen,status) "
                "VALUES(?,?,?,'plugin-index','PLUGIN_INDEX',?,?,'ACTIVE')",
                (s["id"], r["url"], r["label"], r["sites"], T.now()))
            new_child += rc.rowcount
    con.commit()
    print("新增 source %d / 新增 child %d" % (new_src, new_child))

    rows = con.execute("SELECT id,url FROM child WHERE kind IN ('SINGLE','UNKNOWN') "
                       "AND fmt IN ('single','multi','storeHouse','unknown','txt') "
                       "AND id NOT IN (SELECT DISTINCT child_id FROM child_site)").fetchall()
    print("待提取站点 %d 个单仓" % len(rows))

    def work(r):
        st, body, ct, ms, err = T.fetch(r["url"], timeout=args.timeout)
        if not body:
            return r["id"], None, err or "empty", "FAIL"
        info = T.classify(body)
        if info["kind"] != "SINGLE":
            return r["id"], None, "非站点表(%s)" % info["kind"], info["kind"]
        text = T.unwrap_image(body) or T.decode(body)
        try:
            j = T.load_json(text)
        except Exception as e:
            return r["id"], None, "parse:%s" % str(e)[:40], "JSON_BROKEN"
        return r["id"], j, "", "SINGLE"

    okn = 0
    with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
        for cid, j, err, kind in ex.map(work, rows):
            if j is None:
                con.execute("UPDATE child SET kind=?,detail=? WHERE id=?", (kind, err[:100], cid))
                continue
            for s in (j.get("sites") or []):
                if isinstance(s, dict):
                    sid = T.upsert_site(con, s)
                    con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid, sid))
            con.execute("UPDATE child SET kind='SINGLE',sites_n=?,lives_n=?,parses_n=?,spider=?,"
                        "last_check=? WHERE id=?",
                        (len(j.get("sites") or []), len(j.get("lives") or []),
                         len(j.get("parses") or []), str(j.get("spider") or ""), T.now(), cid))
            okn += 1
    con.commit()
    tot = con.execute("SELECT COUNT(*) c FROM site").fetchone()["c"]
    print("提取成功 %d / %d；site 表 %d 条" % (okn, len(rows), tot))

    aggr = {}
    for r in results:
        aggr.setdefault(r["kind"], []).append(
            {"label": r["label"], "url": r["url"], "status": r["status"], "bytes": r["bytes"],
             "sites": r["sites"], "detail": r["detail"]})
    json.dump({"generated": T.now(), "total": len(results),
               "counts": {k: len(v) for k, v in aggr.items()},
               "items": results, "by_kind": aggr},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("\n=== 入口探测结果 ===")
    for k, v in sorted(aggr.items(), key=lambda x: -len(x[1])):
        alive = sum(1 for i in v if i["status"] == 200)
        print("  %-12s %3d 条 (HTTP200 %d)" % (k, len(v), alive))
    print("  明细 ->", OUT)


if __name__ == "__main__":
    main()
