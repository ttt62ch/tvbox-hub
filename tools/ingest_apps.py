# -*- coding: utf-8 -*-
"""
ingest_apps.py —— 把本机两个桌面应用（ZYFUN / TVBox Desktop）的数据源提取并入库
  ZYFUN        %APPDATA%\\zyfun\\database\\data.db   （SQLite：tbl_site / tbl_iptv / tbl_channel）
  TVBox Desktop D:\\Program Files\\TVBox Desktop\\data\\（sources.json / sites.json / live-health.json）
用法: python tools/ingest_apps.py [--extract]
"""
import argparse
import collections
import json
import os
import re
import sqlite3
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tvbox as T
import concurrent.futures as cf

ZY = os.path.expandvars(r"%APPDATA%\zyfun\database\data.db")
TB = r"D:\Program Files\TVBox Desktop\data"
OUT = os.path.join(T.ROOT, "data", "localapps.json")


def load(p, default=None):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def src_row(con, url, label, fmt, family, note=""):
    con.execute("INSERT OR IGNORE INTO source(url,label,fmt,family,created_at,note) VALUES(?,?,?,?,?,?)",
                (url, label, fmt, family, T.now(), note))
    return con.execute("SELECT id FROM source WHERE url=?", (url,)).fetchone()["id"]


def child_row(con, sid, url, name, fmt, kind, sites=0):
    con.execute("INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,first_seen,status) "
                "VALUES(?,?,?,?,?,?,?,'UNKNOWN')", (sid, url, name or "", fmt, kind, sites, T.now()))
    r = con.execute("SELECT id FROM child WHERE source_id=? AND url=?", (sid, url)).fetchone()
    return r["id"] if r else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--extract", action="store_true", help="对新增的 URL 子仓抓取站点")
    ap.add_argument("--timeout", type=int, default=10)
    ap.add_argument("--conc", type=int, default=12)
    args = ap.parse_args()
    con = T.db()
    report = {}

    # ------------------------------------------------ ZYFUN
    print("== ZYFUN ==")
    zc = sqlite3.connect("file:%s?mode=ro" % ZY.replace("\\", "/"), uri=True)
    zc.row_factory = sqlite3.Row
    sites = zc.execute("SELECT key,name,api,ext,type,`group`,search,isActive,categories FROM tbl_site").fetchall()
    iptv = zc.execute("SELECT key,name,api,type,epg,isActive FROM tbl_iptv").fetchall()
    nch = zc.execute("SELECT COUNT(*) c FROM tbl_channel").fetchone()["c"]
    setting = {r["key"]: r["value"] for r in zc.execute("SELECT key,value FROM tbl_setting")}

    sid = src_row(con, "local://zyfun/tbl_site", "ZYFUN 本地站点表", "app-db", "zyfun",
                  "ZYFUN v%s；SQLite tbl_site" % json.loads(setting.get("version", '{"data":"?"}'))["data"])
    cid = child_row(con, sid, "local://zyfun/tbl_site", "ZYFUN 站点表 %d 条" % len(sites), "app-db", "SINGLE", len(sites))
    zstat = collections.Counter()
    for s in sites:
        api = s["api"] or ""
        ext = s["ext"] or ""
        d = {"name": s["name"] or "", "api": api, "ext": ext, "type": int(s["type"] or 0),
             "searchable": int(s["search"] or 0)}
        sid2 = T.upsert_site(con, d)
        con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid, sid2))
        zstat["active" if s["isActive"] else "inactive"] += 1
    print("  站点 %d 条（启用 %d / 停用 %d）" % (len(sites), zstat["active"], zstat["inactive"]))

    sid3 = src_row(con, "local://zyfun/tbl_iptv", "ZYFUN 直播源配置", "app-db", "zyfun",
                   "tbl_iptv %d 条；频道表 %d 条" % (len(iptv), nch))
    cid3 = child_row(con, sid3, "local://zyfun/tbl_iptv", "ZYFUN 直播源 %d 条" % len(iptv), "app-db", "SINGLE", len(iptv))
    for it in iptv:
        api = (it["api"] or "").strip()
        if not api.lower().startswith("http"):
            continue
        sid4 = T.upsert_site(con, {"name": it["name"], "api": api, "type": 0})
        con.execute("UPDATE site SET engine='live' WHERE id=?", (sid4,))
        con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid3, sid4))
    print("  直播源 %d 条（%d 个频道）" % (len(iptv), nch))

    # ------------------------------------------------ TVBox Desktop
    print("== TVBox Desktop ==")
    sources = load(os.path.join(TB, "sources.json"), [])
    sites_h = load(os.path.join(TB, "sites.json"), {})
    liveh = load(os.path.join(TB, "live-health.json"), {})
    tstat = collections.Counter()
    new_children = []
    for s in sources:
        raw = s.get("raw") or {}
        kind = "MULTI" if "urls" in raw else ("STOREHOUSE" if "storeHouse" in raw else
                                              ("SINGLE" if "sites" in raw else "OTHER"))
        fmt = {"MULTI": "multi", "STOREHOUSE": "storeHouse", "SINGLE": "single"}.get(kind, "other")
        u = s["url"]
        sid = src_row(con, u, "TVBox Desktop · %s" % s.get("name", u)[:24], fmt, "tvbox-desktop",
                      "kind=%s siteCount=%s" % (s.get("kind"), s.get("siteCount")))
        if kind in ("MULTI", "STOREHOUSE"):
            arr = raw.get("urls") if kind == "MULTI" else raw.get("storeHouse")
            for it in (arr or []):
                if isinstance(it, str):
                    cu, nm = it, ""
                else:
                    cu = it.get("url") or it.get("sourceUrl") or it.get("source") or ""
                    nm = it.get("name") or it.get("sourceName") or ""
                if not cu:
                    continue
                ccid = child_row(con, sid, cu, nm, fmt, "UNKNOWN")
                new_children.append((ccid, cu))
                tstat["child"] += 1
        elif kind == "SINGLE":
            ccid = child_row(con, sid, u, s.get("name") or "", "single", "SINGLE", len(raw.get("sites") or []))
            for it in (raw.get("sites") or []):
                if isinstance(it, dict):
                    sid2 = T.upsert_site(con, it)
                    con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (ccid, sid2))
            tstat["site"] += len(raw.get("sites") or [])
        tstat[kind] += 1
    print("  来源 %d 个：%s；展开子仓 %d 条" % (len(sources), dict(tstat), len(new_children)))
    print("  sites.json %d 条（health 字段：%s）" % (
        len(sites_h), dict(collections.Counter(str(v.get("health")) for v in sites_h.values()
                                               if isinstance(v, dict)))))
    print("  live-health.json %d 条直播地址（ok=%d）" % (
        len(liveh), sum(1 for v in liveh.values() if isinstance(v, dict) and v.get("ok"))))
    con.commit()

    # ------------------------------------------------ 新增子仓抓站点
    if args.extract and new_children:
        rows = [(c, u) for c, u in new_children if c]

        def work(p):
            cid, u = p
            if not u.lower().startswith("http"):
                return cid, None, "非 http"
            st, body, ct, ms, err = T.fetch(u, timeout=args.timeout)
            if not body:
                return cid, None, err or "empty"
            info = T.classify(body)
            if info["kind"] != "SINGLE":
                return cid, None, info["kind"]
            try:
                j = T.load_json(T.decode(body))
            except Exception as e:
                return cid, None, "parse:%s" % str(e)[:40]
            return cid, j, ""

        ok = 0
        with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
            for cid, j, err in ex.map(work, rows):
                if j is None:
                    con.execute("UPDATE child SET detail=? WHERE id=?", (err[:80], cid))
                    continue
                for it in (j.get("sites") or []):
                    if isinstance(it, dict):
                        sid2 = T.upsert_site(con, it)
                        con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid, sid2))
                con.execute("UPDATE child SET kind='SINGLE',sites_n=?,lives_n=?,parses_n=?,spider=?,last_check=? "
                            "WHERE id=?", (len(j.get("sites") or []), len(j.get("lives") or []),
                                           len(j.get("parses") or []), str(j.get("spider") or ""), T.now(), cid))
                ok += 1
        con.commit()
        print("  子仓抓取成功 %d / %d" % (ok, len(rows)))

    # ------------------------------------------------ 落盘
    tot = con.execute("SELECT COUNT(*) c FROM site").fetchone()["c"]
    print("\nsite 表 %d 条" % tot)
    for r in con.execute("SELECT family,COUNT(*) c FROM source GROUP BY family"):
        print("  family=%-14s source %d" % (r["family"], r["c"]))

    json.dump({
        "generated": T.now(),
        "zyfun": {"db": ZY, "sites": len(sites), "active": zstat["active"], "inactive": zstat["inactive"],
                  "iptv": len(iptv), "channels": nch, "version": setting.get("version", ""),
                  "ua": json.loads(setting.get("ua", '{"data":""}'))["data"][:60] if setting.get("ua") else "",
                  "sites_list": [{"name": s["name"], "api": s["api"], "active": bool(s["isActive"]),
                                  "type": s["type"]} for s in sites]},
        "tvbox_desktop": {"dir": TB, "sources": [{"name": s.get("name"), "url": s.get("url"),
                                                  "kind": s.get("kind"), "siteCount": s.get("siteCount"),
                                                  "liveCount": s.get("liveCount"),
                                                  "fmt": ("urls" if "urls" in (s.get("raw") or {}) else
                                                          "storeHouse" if "storeHouse" in (s.get("raw") or {}) else
                                                          "sites" if "sites" in (s.get("raw") or {}) else "other")}
                                                 for s in sources],
                          "sites_json": len(sites_h), "live_health": len(liveh),
                          "live_ok": sum(1 for v in liveh.values() if isinstance(v, dict) and v.get("ok"))},
    }, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("明细 ->", OUT)


if __name__ == "__main__":
    main()
