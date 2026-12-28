# -*- coding: utf-8 -*-
"""tvboxhub.core —— 数据层与业务：采集 / 探活 / 修复 / 生成自建仓

复用项目 tools/ 下已验证过的解析与探测逻辑（tvbox.py、verify_carriers.py），
本模块只做编排与写库，保证 CLI 与桌面应用行为一致。
"""
import argparse
import concurrent.futures as cf
import collections
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timedelta

HUB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # tvbox-hub/
PRJ = os.path.dirname(HUB)                                           # 项目根 D:\PPT\TV点播软件
sys.path.insert(0, os.path.join(PRJ, "tools"))

import tvbox as T          # noqa: E402
import verify_carriers as VC  # noqa: E402

DATA = os.path.join(HUB, "data")
LOGS = os.path.join(HUB, "logs")
EXPORT = os.path.join(HUB, "dist")
SETTINGS = os.path.join(DATA, "settings.json")
LOCK = os.path.join(DATA, "hub.lock")
for d in (DATA, LOGS, EXPORT):
    os.makedirs(d, exist_ok=True)

DEFAULTS = {
    "db": os.path.join(PRJ, "data", "tvbox.db"),
    "timeout": 12,
    "conc": 32,
    "daily_time": "12:10",
    "auto_exit": True,
    "repair": True,
    "dead_archive": True,   # 连续 N 轮 DEAD 就归档，不再探活、不再导出
    "dead_rounds": 5,       # N
    "deep_ingest": True,    # 把库里活跃的多仓再当下层入口抓一遍（发现二/三层新仓）
    "shard": 200,
    "max_files": 0,       # 0=不限制；不再静默截断站点
    "full_export": False,
    "public_base": "",    # 自建仓公网基址，例如 https://user.github.io/repo/
    "min_ok_sites": 100,  # 导出前质量门：verdict=OK 站点下限
    "min_score": 60,      # 导出站点质量分下限（OK=50 + 状态/新鲜度等）
    "max_child_age_days": 7,  # 来源子仓最近一次探活超过 N 天则不导出
    "min_active_ratio": 0.2,  # 子仓 ACTIVE / 非归档 低于该比例则拒绝导出
    "due_limit": 200,     # 每次流水线增量复检到期站点数
    "l3_enabled": True,   # L3 站点内容探活：验证目标站/接口是否真的返回内容
    "l3_timeout": 8,
    "l3_conc": 48,
    "jar_require_l3_ok": True,  # jar 分仓至少 1 个 L3=OK 站点才导出（分仓内其他站点保留）
    "min_shard_sites": 3,       # 单个分仓最少站点数，过小的分仓不导出
    "l3_strict": True,          # 只导出 L3 探到真实内容的站点（严格质量）
    "jar_blacklist": [          # 自更新 jar：运行时下载 JSON 指定的 jar 并校验 MD5，上游不一致会直接失败
        "jijietvbox.lol/jietvbox/spider.jar",
        "ncstatic-file.clewm.net/rsrc/2026/1224/23/1fe47d7844b64189bbf88ccaf3cc2254.png",
        "ncstatic-file.clewm.net/rsrc/2026/0406/21/5b2f258907bc956ee3538c9f5cdf4b83.jpg",
        "liucn.cc/box/dc/ou/5b2f258907bc956ee3538c9f5cdf4b83.jpg",
        "mpimg.cn/down.php/ea7a1ae7d5b3a88329515f918385276a.jar",
    ],
    "snapshot_keep": 5,   # 保留最近 N 份导出快照
    "port": 8809,
    "candidates": [
        # 内置常青入口（可在界面里增删）
        "https://gitee.com/heshilong2020/tv2022/raw/master/line2026.json|tv2022 line2026",
        "https://cdn.jsdelivr.net/gh/noimank/tvbox/tvboxmuti.json|noimank 多仓",
        "https://jihulab.com/duomv/apps/-/raw/main/duo.json|应用多多 duo",
        "https://raw.githubusercontent.com/yutian81/data-source/main/txbox/duocang.json|大佬多仓",
        "https://cnb.cool/ayrjk/tvbox/-/git/raw/main/api.json|安忆 主接口",
        "https://raw.liucn.cc/box/m.json|老刘备 m.json",
        "https://raw.githubusercontent.com/qist/tvbox/master/dianshi.json|qist 电视",
        "https://raw.githubusercontent.com/maoystv/6/main/000.json|分享者0",
        "https://clun.top/box.json|Clun 在线",
        "https://kjsc0310.github.io/tvy/jk9.json|jk9",
        "https://cdn.jsdelivr.net/gh/ouhaibo1980/uzVideo-extensions@main/uzAio.json|uz 扩展索引",
    ],
}

_lock = threading.Lock()


# ---------------------------------------------------------------- 设置
def load_settings():
    s = dict(DEFAULTS)
    if os.path.exists(SETTINGS):
        try:
            s.update(json.load(open(SETTINGS, encoding="utf-8")))
        except Exception:
            pass
    if os.environ.get("TVBOX_DB"):
        s["db"] = os.environ["TVBOX_DB"]
    if os.environ.get("TVBOX_PUBLIC_BASE"):
        s["public_base"] = os.environ["TVBOX_PUBLIC_BASE"]
    return s


def save_settings(patch):
    s = load_settings()
    for k, v in (patch or {}).items():
        if k in DEFAULTS or k in ("sources_extra",):
            s[k] = v
    json.dump(s, open(SETTINGS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # 让 tvbox 模块用同一个库
    T.DB = s["db"]
    return s


def con_open():
    s = load_settings()
    T.DB = s["db"]
    if not os.path.exists(s["db"]):
        T.cmd_init(None)
    c = sqlite3.connect(s["db"], timeout=30)
    c.row_factory = sqlite3.Row
    ensure_cols(c)
    return c


_COLS_READY = [False]


def ensure_cols(c):
    if _COLS_READY[0]:
        return
    try:
        T.ensure_columns(c)   # Phase 1/2：risk_flags + sig_v2/site_alias/probe_task + 回填
    except Exception:
        pass
    for table, col in (("site", "carrier"), ("site", "verdict"),
                       ("site", "risk_flags"), ("child", "risk_flags"),
                       ("site", "verdict_l3"), ("site", "l3_at"), ("site", "l3_detail")):
        try:
            c.execute("ALTER TABLE %s ADD COLUMN %s TEXT" % (table, col))
        except Exception:
            pass
    c.commit()
    _COLS_READY[0] = True


# ---------------------------------------------------------------- 工具
def norm(u):
    u = (u or "").strip()
    if not u:
        return u
    if "://" not in u:
        u = "http://" + u
    parts = urllib.parse.urlsplit(u)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/%:@&=+$,~*!'()")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def split_md5(sp):
    if ";md5;" in (sp or ""):
        u, _, m = sp.partition(";md5;")
        return u.strip(), m.strip().lower()[:32]
    return (sp or "").strip(), ""


def child_urls_of(body, kind):
    """从多仓配置里拆出子仓列表 [{url,name}]"""
    out = []
    try:
        j = T.parse_config_body(body)   # 兼容图片封装(JPEG/PNG + ** + base64)
    except Exception:
        return out
    if not isinstance(j, dict):
        return out
    arr = j.get("urls") if kind == "MULTI" else j.get("storeHouse")
    seen = set()
    for it in (arr or []):
        if isinstance(it, str):
            u, nm = it, ""
        elif isinstance(it, dict):
            u = it.get("url") or it.get("source") or it.get("sourceUrl") or it.get("api") or ""
            nm = it.get("name") or it.get("sourceName") or ""
        else:
            continue
        if isinstance(u, str) and "$" in u and "://" in u:
            a, _, b = u.partition("$")
            if "://" in a and not "://" in b:
                u, nm = a, (nm or b)
            else:
                u, nm = b, (nm or a)
        if u:
            cu = u.strip()
            if not cu or cu in seen:
                continue
            seen.add(cu)
            out.append({"url": cu, "name": (nm or "").strip()})
    return out


# ---------------------------------------------------------------- 统计
def stats(c=None):
    c = c or con_open()
    one = lambda q, *a: c.execute(q, a).fetchone()[0]
    st = {
        "source": one("SELECT COUNT(*) FROM source"),
        "child": one("SELECT COUNT(*) FROM child"),
        "child_active": one("SELECT COUNT(*) FROM child WHERE status='ACTIVE'"),
        "child_dead": one("SELECT COUNT(*) FROM child WHERE status='DEAD'"),
        "child_unknown": one("SELECT COUNT(*) FROM child WHERE status='UNKNOWN'"),
    "child_archived": one("SELECT COUNT(*) FROM child WHERE status='ARCHIVED'"),
        "site": one("SELECT COUNT(*) FROM site"),
        "link": one("SELECT COUNT(*) FROM child_site"),
        "checks": one("SELECT COUNT(*) FROM check_log"),
        "site_ok": one("SELECT COUNT(*) FROM site WHERE verdict='OK'") if has_col(c, "site", "verdict") else 0,
        "cms_active": one("SELECT COUNT(*) FROM site WHERE engine='cms' AND status='ACTIVE'"),
        "last_check": one("SELECT MAX(ts) FROM check_log"),
        "last_source": one("SELECT MAX(created_at) FROM source"),
    }
    st["engine"] = {r[0]: r[1] for r in c.execute(
        "SELECT engine,COUNT(*) FROM site GROUP BY engine ORDER BY 2 DESC")}
    st["verdict"] = {r[0] or "UNKNOWN": r[1] for r in c.execute(
        "SELECT verdict,COUNT(*) FROM site GROUP BY verdict")} if has_col(c, "site", "verdict") else {}
    st["source_family"] = {r[0]: r[1] for r in c.execute(
        "SELECT family,COUNT(*) FROM source GROUP BY family ORDER BY 2 DESC")}
    return st


def has_col(c, table, col):
    return any(r[1] == col for r in c.execute("PRAGMA table_info(%s)" % table))


# ---------------------------------------------------------------- 1 采集
def ingest(t, entries=None, family="hub"):
    """抓入口 → 入 source → 拆子仓 → 抽取单仓站点"""
    s = load_settings()
    c = con_open()
    if entries is None:
        entries = []
        for line in s["candidates"]:
            u, _, lb = line.partition("|")
            if u.strip():
                entries.append((u.strip(), (lb or u).strip()))
        for r in c.execute("SELECT url,label FROM source"):
            entries.append((r["url"], r["label"]))
        if s.get("deep_ingest"):
            # 深挖：库里仍在活跃的多仓，本身就是下一层入口
            for r in c.execute("SELECT url,name FROM child WHERE fmt IN ('multi','storeHouse')"
                               " AND status='ACTIVE'"):
                entries.append((r["url"], r["name"] or r["url"]))
    seen, uniq = set(), []
    for u, lb in entries:
        if u in seen:
            continue
        seen.add(u)
        uniq.append((u, lb))
    if t:
        t.step("抓取 %d 个入口" % len(uniq))
    t0 = time.time()
    results = []

    def probe_one(item):
        url, label = item
        u = norm(url)
        st, body, ct, ms, err = T.fetch(u, timeout=s["timeout"])
        info = T.classify(body) if body else {"kind": "FAIL", "sites": 0, "lives": 0,
                                             "parses": 0, "spider": "", "detail": err}
        return {"url": u, "label": label, "code": st, "ms": ms, "bytes": len(body),
                "kind": info["kind"], "sites": info.get("sites", 0),
                "detail": (info.get("detail") or "")[:120],
                "children": child_urls_of(body, info["kind"]) if info["kind"] in ("MULTI", "STOREHOUSE") else [],
                "body": body if info["kind"] == "SINGLE" else b""}

    with cf.ThreadPoolExecutor(max_workers=s["conc"]) as ex:
        for r in ex.map(probe_one, uniq):
            results.append(r)
    if t:
        t.step("入库与拆仓")

    new_src = new_child = 0
    singles = []
    for r in results:
        if r["kind"] not in ("MULTI", "STOREHOUSE", "SINGLE", "PLUGIN_INDEX"):
            continue
        fmt = {"MULTI": "multi", "STOREHOUSE": "storeHouse", "SINGLE": "single",
               "PLUGIN_INDEX": "plugin-index"}[r["kind"]]
        cur = c.execute("INSERT OR IGNORE INTO source(url,label,fmt,family,created_at,note) "
                        "VALUES(?,?,?,?,?,?)",
                        (r["url"], r["label"], fmt, family, T.now(),
                         "%s %dB" % (r["kind"], r["bytes"])))
        new_src += cur.rowcount
        sid = c.execute("SELECT id FROM source WHERE url=?", (r["url"],)).fetchone()["id"]
        if r["children"]:
            for ch in r["children"]:
                cu = norm(ch["url"])
                if not cu:
                    continue
                rc = c.execute(
                    "INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,first_seen,status) "
                    "VALUES(?,?,?,?,'UNKNOWN',0,?,'UNKNOWN')",
                    (sid, cu, ch.get("name") or "", fmt, T.now()))
                new_child += rc.rowcount
                if not rc.rowcount:
                    # 曾被归档的死仓又出现了：解除归档，重新排队探活
                    c.execute("UPDATE child SET status='UNKNOWN', fail_streak=0, ok_streak=0,"
                              " detail='重新采集到，解除归档' WHERE source_id=? AND url=? AND status='ARCHIVED'",
                              (sid, cu))
        elif r["kind"] == "SINGLE":
            cu = r["url"]
            rc = c.execute(
                "INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,lives_n,parses_n,spider,"
                "first_seen,status) VALUES(?,?,?,?,?,?,?,?,?,?,'UNKNOWN')",
                (sid, cu, r["label"], "single", "SINGLE", r["sites"], 0, 0, "", T.now()))
            new_child += rc.rowcount
            if not rc.rowcount:
                c.execute("UPDATE child SET status='UNKNOWN', fail_streak=0, ok_streak=0,"
                          " detail='重新采集到，解除归档' WHERE source_id=? AND url=? AND status='ARCHIVED'",
                          (sid, cu))
            singles.append((cu, r["body"]))
    c.commit()

    # 抽取单仓站点（含本轮新抓的 + 库里还没抽过的）
    todo = c.execute("SELECT id,url FROM child WHERE kind='SINGLE' AND sites_n=0").fetchall()
    if t:
        t.step("抽取 %d 个单仓的站点" % len(todo))

    def work(row):
        st, body, ct, ms, err = T.fetch(row["url"], timeout=s["timeout"])
        if not body:
            return row["id"], None, err or "empty"
        try:
            j = T.parse_config_body(body)
        except Exception as e:
            return row["id"], None, "parse:%s" % str(e)[:50]
        if not isinstance(j, dict) or "sites" not in j:
            return row["id"], None, "no sites"
        return row["id"], j, ""

    okn = 0
    if todo:
        with cf.ThreadPoolExecutor(max_workers=s["conc"]) as ex:
            for cid, j, err in ex.map(work, todo):
                if j is None:
                    c.execute("UPDATE child SET detail=? WHERE id=?", (str(err)[:100], cid))
                    continue
                for si in (j.get("sites") or []):
                    if isinstance(si, dict) and (si.get("api") or "").strip():
                        sid2 = T.upsert_site(c, si)
                        c.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid, sid2))
                c.execute("UPDATE child SET sites_n=?,lives_n=?,parses_n=?,spider=? WHERE id=?",
                          (len(j.get("sites") or []), len(j.get("lives") or []),
                           len(j.get("parses") or []), str(j.get("spider") or ""), cid))
                okn += 1
        c.commit()
    res = {"entries": len(uniq), "new_source": new_src, "new_child": new_child,
           "singles_parsed": okn, "seconds": round(time.time() - t0, 1)}
    if t:
        t.log_line("采集完成：入口 %d，新增源 %d，新增子仓 %d，解析单仓 %d，用时 %.1fs" % (
            len(uniq), new_src, new_child, okn, res["seconds"]))
    return res


# ---------------------------------------------------------------- 2 探活
def archive_dead(t=None):
    """连续 N 轮 DEAD 的子仓归档：不再探活、不再导出，但记录保留可恢复"""
    s = load_settings()
    if not s.get("dead_archive"):
        return {"archived": 0, "rounds": s.get("dead_rounds")}
    n = int(s.get("dead_rounds") or 5)
    c = con_open()
    cur = c.execute("UPDATE child SET status='ARCHIVED', detail=? WHERE status='DEAD' AND fail_streak>=?",
                    ("连续 %d 轮 DEAD，已归档（可在界面恢复）" % n, n))
    c.commit()
    got = cur.rowcount
    if t:
        t.log_line("死仓归档：连续 %d 轮未活 %d 个（不再探活/不再导出）" % (n, got))
    return {"archived": got, "rounds": n}


def unarchive(keyword=None):
    """把归档的子仓恢复成待探活（界面或脚本用）"""
    c = con_open()
    if keyword:
        cur = c.execute("UPDATE child SET status='UNKNOWN', fail_streak=0, detail='手动恢复'"
                        " WHERE status='ARCHIVED' AND (url LIKE ? OR name LIKE ?)",
                        ("%" + keyword + "%", "%" + keyword + "%"))
    else:
        cur = c.execute("UPDATE child SET status='UNKNOWN', fail_streak=0, detail='手动恢复'"
                        " WHERE status='ARCHIVED'")
    c.commit()
    return {"restored": cur.rowcount}


def probe_children(t=None, limit=None):
    s = load_settings()
    c = con_open()
    q = "SELECT id,url,name FROM child WHERE kind!='PLUGIN_INDEX' AND status!='ARCHIVED'"
    if limit:
        q += " ORDER BY COALESCE(last_check,'') ASC LIMIT %d" % int(limit)
    rows = c.execute(q).fetchall()
    if t:
        t.step("探活 %d 个子仓" % len(rows))
    ok_all = 0

    def work(r):
        return T.check_child(r, s["timeout"])

    # 分批 + 批次硬超时：`ex.map` 按序返回，只要有一两个 URL 卡在 DNS/半开连接上，
    # 整个探活就会永久停住（实测 1012 条只跑了 200 条就没动静）。改成批次等待，
    # 超时未返回的直接记 DEAD(超时)，保证一轮一定能跑完。
    conc = max(4, int(s["conc"]))
    batch = conc * 2
    deadline = max(45, int(s["timeout"]) * 4)
    done_n = 0
    skipped = 0
    with cf.ThreadPoolExecutor(max_workers=conc) as ex:
        for i0 in range(0, len(rows), batch):
            chunk = rows[i0:i0 + batch]
            futs = {ex.submit(work, r): r for r in chunk}
            fins, pending = cf.wait(futs, timeout=deadline)
            for f in fins:
                cid, ok, st, ms, kind, res, info = f.result()
                T.bump(c, "child", cid, ok, st, ms, kind, res, "child")
                if ok:
                    c.execute("UPDATE child SET sites_n=?,lives_n=?,parses_n=? WHERE id=?",
                              (info.get("sites", 0), info.get("lives", 0), info.get("parses", 0), cid))
                    ok_all += 1
                done_n += 1
            for f in pending:
                r = futs[f]
                f.cancel()
                c.execute("UPDATE child SET detail='探活超时（DNS/连接卡住），本轮跳过' WHERE id=?", (r["id"],))
                skipped += 1
                done_n += 1
            c.commit()
            if t and (i0 // batch) % 2 == 0:
                t.progress(done_n, len(rows), "已探 %d/%d，活 %d，跳过 %d" % (done_n, len(rows), ok_all, skipped))
    c.commit()
    if t:
        t.log_line("子仓探活完成：%d 个，ACTIVE %d，超时跳过 %d" % (len(rows), ok_all, skipped))
    return {"total": len(rows), "active": ok_all}


def verify_sites(t=None):
    """载体验证：jar 可下载 + md5 + 类存在；cms 返回真 JSON"""
    s = load_settings()
    c = con_open()
    carriers, site2car, nsite = VC.build_carriers(c)
    if t:
        t.step("校验 %d 个载体（覆盖 %d 站点）" % (len(carriers), nsite))
    todo = list(carriers.values())
    res = []
    with cf.ThreadPoolExecutor(max_workers=s["conc"]) as ex:
        for i, r in enumerate(ex.map(VC.probe, todo), 1):
            res.append(r)
            if t and i % 30 == 0:
                t.progress(i, len(todo), "已校验 %d/%d" % (i, len(todo)))
    car2res = {(r["kind"], r.get("url")): r for r in res}
    T.ensure_columns(c)
    ts = T.now()
    for r in res:
        ck = "%s:%s" % (r.get("kind") or "", r.get("url") or "")
        c.execute(
            "INSERT INTO carrier(carrier_key,kind,url,verdict,detail,last_check,fail_streak,sites_n,classes_n,md5_ok,fp) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(carrier_key) DO UPDATE SET "
            "verdict=excluded.verdict,detail=excluded.detail,last_check=excluded.last_check,"
            "sites_n=excluded.sites_n,classes_n=excluded.classes_n,md5_ok=excluded.md5_ok,fp=excluded.fp",
            (ck, r.get("kind"), r.get("url"), r.get("verdict"), str(r.get("detail") or "")[:200], ts,
             r.get("fail_streak", 0), r.get("sites", 0), r.get("classes", 0),
             1 if r.get("md5_ok") is not False else 0, r.get("fp") or ""))
    for sid, key in site2car.items():
        r = car2res.get((key[0], key[1]))
        if not r:
            continue
        v = r.get("verdict")
        if v == "OK" and r.get("cls_total"):
            api = next((x["api"] for x in carriers[key]["sites"] if x["id"] == sid), "")
            cls = VC.site_cls(api or "")
            if cls and cls in (r.get("cls_missing") or []):
                v = "FAIL"
        c.execute(
            "UPDATE site SET carrier=?, verdict=?, verdict_l2=?, verdict_at=?, "
            "last_success_at=CASE WHEN ?='OK' THEN ? ELSE last_success_at END, "
            "last_fail_at=CASE WHEN ?!='OK' THEN ? ELSE last_fail_at END, "
            "content_hash=COALESCE(NULLIF(content_hash,''), ?) WHERE id=?",
            (key[0] + ":" + (key[1] or ""), v, v, ts, v, ts, v, ts, r.get("fp") or "", sid))
    c.commit()
    agg = collections.Counter(r.get("verdict") for r in res)
    ok_sites = sum(r.get("sites", 0) for r in res if r.get("verdict") == "OK")
    if t:
        t.log_line("载体验证完成：OK %d / DEAD %d / FAIL %d / WARN %d，可用站点 %d" % (
            agg.get("OK", 0), agg.get("DEAD", 0), agg.get("FAIL", 0), agg.get("WARN", 0), ok_sites))
    return {"carriers": len(res), "ok_sites": ok_sites, "agg": dict(agg), "detail": res}


# ---------------------------------------------------------------- 2b L3 站点内容探活
_L3_HINTS = ("vod", "play", "detail", "module", "video", "cover", "poster", "item", "播放", "在线", "剧集")
_L3_ERR = ("404 not found", "页面不存在", "域名过期", "无法访问", "forbidden", "access denied")


def _l3_json(text):
    t = (text or "").strip()
    if not t:
        return None
    for cand in (t, re.sub(r",\s*([}\]])", r"\1", t)):
        try:
            j = json.loads(cand)
            if isinstance(j, (dict, list)):
                return j
        except Exception:
            pass
    m = re.search(r"\{.*\}", t, re.S)
    if m:
        try:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except Exception:
            pass
    return None


def _l3_loose_json(text):
    """宽容解析 ext：去掉字符串外的 // 与 /* */ 注释、尾逗号、单引号键，兼容无引号键"""
    t = (text or "").strip()
    if not t:
        return None
    j = _l3_json(t)
    if j is not None:
        return j
    out, i, n, instr = [], 0, len(t), False
    while i < n:
        ch = t[i]
        if instr:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(t[i + 1])
                i += 2
                continue
            if ch == '"':
                instr = False
            i += 1
            continue
        if ch == '"':
            instr = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and t[i + 1] == "/":
            while i < n and t[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and t[i + 1] == "*":
            i += 2
            while i + 1 < n and not (t[i] == "*" and t[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    s = "".join(out).strip()
    k = [x for x in (s.find("{"), s.find("[")) if x >= 0]
    if k and min(k) > 0:
        s = s[min(k):]
    s = re.sub(r",\s*([}\]])", r"\1", s)
    try:
        return json.loads(s)
    except Exception:
        pass
    s2 = re.sub(r"'([^'\\]*)'", r'"\1"', s)
    s2 = re.sub(r'([{,])(\s*)([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff-]*)(\s*:)', r'\1\2"\3"\4', s2)
    s2 = re.sub(r",\s*([}\]])", r"\1", s2)
    try:
        return json.loads(s2)
    except Exception:
        return None


_L3_URL_KEYS = ("分类url", "主页url", "siteUrl", "siteurl", "site", "sites",
                "homeUrl", "homeurl", "home", "baseUrl", "baseurl", "base",
                "web", "website", "host", "url", "api", "接口", "json",
                "网址", "域名", "链接", "source", "源")


def _l3_pick_url(v):
    """从字符串/数组/逗号列表/嵌套 dict 中取第一个可用地址"""
    if isinstance(v, dict):
        for k in ("slug", "url", "siteUrl", "home", "host", "api"):
            if isinstance(v.get(k), str) and v[k].strip():
                return v[k].strip()
        return ""
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return ""
        if s.startswith("[") and s.endswith("]"):
            try:
                return _l3_pick_url(json.loads(s))
            except Exception:
                pass
        if "," in s and "://" in s:
            for part in re.split(r"[,\s]+", s):
                if re.match(r"^https?://", part, re.I):
                    return part
        return s
    if isinstance(v, list):
        for x in v:
            u = _l3_pick_url(x)
            if u:
                return u
    return ""


def _l3_target(j):
    """从 XBPQ/XYQHiker/XBiubiu 等 ext JSON 推导首个分类/主页目标 URL；返回 (url, kind)"""
    if isinstance(j, list):
        for x in j:
            if isinstance(x, dict):
                u, k = _l3_target(x)
                if u or k not in ("UNKNOWN",):
                    return u, k
        return "", "UNKNOWN"
    if not isinstance(j, dict):
        return "", "UNKNOWN"
    lowkeys = {str(k).lower() for k in j.keys()}
    has_url = any(k in lowkeys for k in (str(x).lower() for x in _L3_URL_KEYS))
    tokenish = any(k in lowkeys for k in
                   ("token", "open_token", "oauth_client_id", "cookie", "cloud-drive"))
    if not has_url and tokenish:
        return "", "NEEDS_TOKEN"
    home = ""
    for key in ("主页url", "homeUrl", "homeurl", "home", "baseUrl", "baseurl", "base",
                "siteUrl", "siteurl", "site", "sites", "web", "website",
                "host", "url", "api", "接口", "json", "网址", "域名", "链接", "source", "源"):
        if key in j:
            home = _l3_pick_url(j.get(key))
            if home:
                break
    u = j.get("分类url") if isinstance(j.get("分类url"), str) else ""
    u = _l3_pick_url(u) if u else ""
    if not u:
        u = home
    if not u:
        return "", ("NEEDS_TOKEN" if tokenish else "UNKNOWN")
    u = u.split(";;")[0].strip()
    if not re.match(r"^https?://", u, re.I):
        if re.match(r"^https?://", home, re.I):
            # 相对分类路径（如 /category/{cateId}/{catePg}/）按主页地址拼成完整 URL
            u = urllib.parse.urljoin(home if home.endswith("/") else home + "/", u.lstrip("/"))
        elif "." in u and " " not in u:
            u = "http://" + u
        else:
            return "", "UNKNOWN"
    if re.search(r"^https?://(127\.0\.0\.1|localhost|0\.0\.0\.0)", u, re.I):
        return "", "LOCAL"
    cid = "1"
    cate = j.get("分类")
    if isinstance(cate, str) and cate:
        parts = cate.split("#")[0].split("$")
        if len(parts) >= 2 and parts[1].strip():
            cid = parts[1].strip()
    u = (u.replace("{cateId}", cid).replace("{catePg}", "1").replace("{pg}", "1")
          .replace("{area}", "").replace("{class}", "").replace("{year}", "").replace("{sort}", ""))
    u = re.sub(r"\{[^}]+\}", "", u)
    return (u, "TARGET") if re.match(r"^https?://", u, re.I) else ("", "UNKNOWN")


def _l3_check_body(text, ctype=""):
    t = (text or "").strip()
    if len(t) < 120:
        return "EMPTY"
    low = t.lower()
    if low.startswith("{") or low.startswith("["):
        j = _l3_json(t)
        if isinstance(j, dict):
            for k in ("list", "data", "result", "items", "vod"):
                v = j.get(k)
                if isinstance(v, list) and v:
                    return "OK"
                if isinstance(v, dict) and (v.get("list") or v.get("data")):
                    return "OK"
        elif isinstance(j, list) and j:
            return "OK"
        return "EMPTY"
    if any(x in low for x in _L3_ERR) and len(t) < 3000:
        return "EMPTY"
    hits = sum(1 for x in _L3_HINTS if x in low)
    if len(t) > 800 and hits >= 2:
        return "OK"
    if len(t) > 3000 and hits >= 1:
        return "OK"
    # 自定义规则的采集站（XBPQ 等）：页面不带通用关键字，但有大量条目链接
    if len(t) > 2000 and low.count("href=") >= 10:
        return "OK"
    return "EMPTY"


def _l3_rule_match(j, html):
    """校验 XBPQ/XYQHiker 规则的『数组』选择器能否匹配页面条目；返回 (ok, detail) 或 None（无法判断）"""
    if not isinstance(j, dict):
        return None
    arr = j.get("数组")
    if not isinstance(arr, str) or not arr.strip():
        return None
    seg = arr.split("||")[0]
    if "--" in seg:
        seg = seg.split("--", 1)[1]
    parts = [x for x in seg.split("&&") if x]
    if not parts:
        return None
    prefix = parts[0]
    # 过短或含正则元字符的选择器无法安全校验，跳过避免误杀
    if len(prefix) < 4 or re.search(r"[\[\]()\\^$*+?|]", prefix):
        return None
    cnt = (html or "").count(prefix)
    if cnt < 2:
        return (False, "rule 数组未匹配(%s x%d)" % (prefix[:24], cnt))
    return (True, "rule 数组 x%d" % cnt)


def _l3_js_rule_target(ext_url, timeout):
    """下载 drpy 规则 JS，用 Node vm 执行并提取 host/homeUrl/url；返回 (target, kind, detail)"""
    try:
        st, body, ct, ms, err = T.fetch(ext_url, timeout=timeout)
    except Exception as e:
        return "", "DEAD", "js rule %s:%s" % (type(e).__name__, str(e)[:60])
    if st != 200 or not body:
        return "", "DEAD", "js rule http=%s" % st
    text = T.decode(body)
    key = hashlib.md5(ext_url.encode("utf-8", "replace")).hexdigest()[:12]
    path = os.path.join(tempfile.gettempdir(), "tvbox_l3_%s.js" % key)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception as e:
        return "", "UNKNOWN", "js write:%s" % str(e)[:50]
    runner = os.path.join(PRJ, "tools", "l3_js_runner.js")
    node = shutil.which("node") or "node"
    try:
        p = subprocess.run([node, runner, path], capture_output=True, timeout=8,
                           text=True, encoding="utf-8", errors="replace")
        line = (p.stdout or "").strip().splitlines()[-1] if (p.stdout or "").strip() else ""
        j = json.loads(line) if line else None
    except Exception as e:
        j = None
        err = str(e)[:60]
    if not isinstance(j, dict) or not j.get("ok"):
        return "", "UNKNOWN", "js rule exec fail:%s" % str((j or {}).get("error") or err)[:60]
    r = j.get("rule") or {}
    host = (r.get("host") or "").strip()
    home = (r.get("homeUrl") or r.get("url") or "").strip()
    if not host and not home:
        return "", "UNKNOWN", "js rule no host/url"
    base = host or home
    u = home or host
    if not re.match(r"^https?://", u, re.I):
        if re.match(r"^https?://", base, re.I):
            u = urllib.parse.urljoin(base if base.endswith("/") else base + "/", u.lstrip("/"))
        else:
            return "", "UNKNOWN", "js rule bad url"
    cid = "1"
    cu = r.get("class_url")
    if isinstance(cu, str) and cu.strip():
        cid = cu.split("&")[0].split("#")[0].strip() or "1"
    u = (u.replace("fyclass", cid).replace("fypage", "1").replace("**", "1")
          .replace("{cateId}", cid).replace("{catePg}", "1").replace("{pg}", "1"))
    u = re.sub(r"\{[^}]+\}", "", u)
    if not re.match(r"^https?://", u, re.I):
        return "", "UNKNOWN", "js rule unresolved"
    return u, "TARGET", "js rule %s" % u[:70]


def _l3_py_script(api_url, timeout):
    """下载 Python 爬虫脚本并缓存到本地；返回 (path, error)"""
    key = hashlib.md5(api_url.encode("utf-8", "replace")).hexdigest()[:12]
    path = os.path.join(tempfile.gettempdir(), "tvbox_l3_%s.py" % key)
    if os.path.exists(path) and os.path.getsize(path) > 100:
        return path, ""
    try:
        st, body, ct, ms, err = T.fetch(api_url, timeout=timeout)
    except Exception as e:
        return "", "py script %s:%s" % (type(e).__name__, str(e)[:60])
    if st != 200 or not body:
        return "", "py script http=%s" % st
    text = T.decode(body)
    if len(text) < 100 or "def " not in text:
        return "", "py script invalid len=%d" % len(text)
    tmp = path + ".tmp%d" % threading.get_ident()
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return path, ""


def _l3_py_exec(api_url, ext, timeout):
    """真实执行 TVBox Python 爬虫：init(ext) -> homeContent/categoryContent 是否有列表"""
    path, err = _l3_py_script(api_url, timeout)
    if not path:
        return ("DEAD", err)
    runner = os.path.join(PRJ, "tools", "l3_py_runner.py")
    try:
        p = subprocess.run([sys.executable, runner, path, ext or ""],
                           capture_output=True, timeout=max(8, timeout + 4),
                           text=True, encoding="utf-8", errors="replace")
        out = (p.stdout or "").strip().splitlines()
        j = json.loads(out[-1]) if out else None
    except subprocess.TimeoutExpired:
        return ("EMPTY", "py timeout")
    except Exception as e:
        return ("ERROR", "py exec %s:%s" % (type(e).__name__, str(e)[:60]))
    if not isinstance(j, dict):
        return ("ERROR", "py no result")
    r = j.get("result")
    detail = str(j.get("detail") or "")[:120]
    if r == "OK":
        return ("OK", "py " + detail)
    if r == "EMPTY":
        return ("EMPTY", "py " + detail)
    return ("ERROR", "py " + detail)


def _l3_probe(task):
    kind, url, timeout = task
    if kind == "unknown":
        return ("UNKNOWN", "no probeable ext")
    if kind == "js_rule":
        target, tk, detail = _l3_js_rule_target(url, timeout)
        if tk != "TARGET":
            return (tk, detail)
        try:
            st, body, ct, ms, err = T.fetch(target, timeout=timeout)
        except Exception as e:
            return ("DEAD", "js target %s:%s" % (type(e).__name__, str(e)[:60]))
        if st != 200 or not body:
            return ("DEAD", "js target http=%s" % st)
        return (_l3_check_body(T.decode(body), ct),
                "%s len=%d" % (detail, len(body)))
    if kind == "py_exec":
        try:
            api, ext = json.loads(url)
        except Exception:
            return ("ERROR", "py payload invalid")
        return _l3_py_exec(api, ext, timeout)
    if kind == "inline":
        j = _l3_loose_json(url)
        if not isinstance(j, (dict, list)):
            return ("UNKNOWN", "inline ext not json")
        target, tk = _l3_target(j)
        if tk == "NEEDS_TOKEN":
            return ("NEEDS_TOKEN", "token config")
        if tk == "LOCAL":
            return ("DEAD", "local-only target")
        if not target:
            return ("UNKNOWN", "ext no target")
        try:
            st, body, ct, ms, err = T.fetch(target, timeout=timeout)
        except Exception as e:
            return ("DEAD", "target %s:%s" % (type(e).__name__, str(e)[:60]))
        if st != 200 or not body:
            return ("DEAD", "target http=%s" % st)
        text2 = T.decode(body)
        rv, rd = _l3_rule_match(j, text2) or (None, "")
        if rv is False:
            return ("EMPTY", "%s %s len=%d" % (rd, target[:60], len(body)))
        return (_l3_check_body(text2, ct), "target %s len=%d%s" % (target[:70], len(body), (" " + rd) if rd else ""))
    try:
        st, body, ct, ms, err = T.fetch(url, timeout=timeout)
    except Exception as e:
        return ("DEAD", "%s:%s" % (type(e).__name__, str(e)[:80]))
    if st != 200 or not body:
        return ("DEAD", "http=%s %s" % (st, (err or "")[:60]))
    text = T.decode(body)
    if kind == "cms":
        return (_l3_check_body(text, ct), "cms len=%d" % len(body))
    if kind == "asset":
        low = text.lower().strip()
        if len(text) < 50 or (any(x in low for x in _L3_ERR) and len(text) < 2000):
            return ("EMPTY", "asset len=%d" % len(text))
        # js/py 仅能确认脚本可达，无法确认站点真实内容（依赖脚本可能返回 HTML），标记未验证
        return ("UNVERIFIED", "asset len=%d (js/py 未执行验证)" % len(text))
    # kind == ext：jar 站点的 ext 配置 URL
    j = _l3_loose_json(text)
    if isinstance(j, (dict, list)):
        target, tk = _l3_target(j)
        if tk == "NEEDS_TOKEN":
            return ("NEEDS_TOKEN", "token config")
        if tk == "LOCAL":
            return ("DEAD", "local-only target")
        if not target:
            return ("UNKNOWN", "ext no target")
        try:
            st2, body2, ct2, ms2, err2 = T.fetch(target, timeout=timeout)
        except Exception as e:
            return ("DEAD", "target %s:%s" % (type(e).__name__, str(e)[:60]))
        if st2 != 200 or not body2:
            return ("DEAD", "target http=%s" % st2)
        text2 = T.decode(body2)
        rv, rd = _l3_rule_match(j, text2) or (None, "")
        if rv is False:
            return ("EMPTY", "%s %s len=%d" % (rd, target[:60], len(body2)))
        return (_l3_check_body(text2, ct2), "target %s len=%d%s" % (target[:70], len(body2), (" " + rd) if rd else ""))
    low = text.lower().strip()
    if low.startswith("<!doctype") or low.startswith("<html"):
        return ("EMPTY", "ext returned html")
    if "token" in low or len(text) < 200:
        return ("NEEDS_TOKEN", "token/text ext")
    return ("UNKNOWN", "ext plain len=%d" % len(text))


def verify_sites_l3(t=None, limit=0):
    """L3 站点内容探活：验证站点目标站/接口是否真的返回内容，过滤空壳站点"""
    s = load_settings()
    c = con_open()
    ensure_cols(c)
    ts = T.now()
    bases = {}
    for r in c.execute(
            "SELECT cs.site_id, ch.url FROM child_site cs JOIN child ch ON ch.id=cs.child_id "
            "ORDER BY CASE WHEN COALESCE(ch.risk_flags,'')='' THEN 0 ELSE 1 END, "
            "CASE ch.status WHEN 'ACTIVE' THEN 0 ELSE 1 END, ch.id"):
        bases.setdefault(r["site_id"], r["url"])
    rows = c.execute(
        "SELECT id,name,api,ext,engine,type FROM site "
        "WHERE verdict='OK' AND COALESCE(risk_flags,'')=''").fetchall()
    groups = collections.defaultdict(list)
    for r in rows:
        base = bases.get(r["id"]) or ""
        api = _abs_ref(base, r["api"] or "") or (r["api"] or "")
        raw_ext = (r["ext"] or "").strip()
        ext = _abs_ref(base, raw_ext) if raw_ext else ""
        eng = (r["engine"] or "").lower()
        if api.startswith("csp_") or eng == "jar":
            if not raw_ext:
                groups[("unknown", "", 0)].append(r["id"])
            elif raw_ext.startswith("{"):
                groups[("inline", raw_ext[:4000], 0)].append(r["id"])
            elif ext and re.match(r"^https?://", ext, re.I):
                groups[("ext", ext, 0)].append(r["id"])
            else:
                groups[("unknown", "", 0)].append(r["id"])
        elif eng == "cms" or (r["type"] == 1 and api.startswith("http")):
            groups[("cms", api, 0)].append(r["id"])
        elif eng == "js":
            if ext and re.match(r"^https?://", ext, re.I):
                groups[("js_rule", ext, 0)].append(r["id"])
            elif raw_ext.startswith("{"):
                groups[("inline", raw_ext[:4000], 0)].append(r["id"])
            else:
                groups[("unknown", "", 0)].append(r["id"])
        elif eng == "py":
            if api.startswith("http"):
                payload = json.dumps([api, raw_ext], ensure_ascii=False)
                groups[("py_exec", payload, 0)].append(r["id"])
            else:
                groups[("unknown", "", 0)].append(r["id"])
        elif ext and re.match(r"^https?://", ext, re.I):
            groups[("asset", ext, 0)].append(r["id"])
        elif api.startswith("http"):
            groups[("asset", api, 0)].append(r["id"])
        else:
            groups[("unknown", "", 0)].append(r["id"])
    keys = list(groups.keys())
    if limit and limit > 0:
        keys = keys[:limit]
    timeout = int(s.get("l3_timeout") or 10)
    tasks = [(k[0], k[1], timeout) for k in keys]
    results = {}
    if t:
        t.step("L3 内容探活 %d 个配置（覆盖 %d 站点）" % (len(keys), sum(len(groups[k]) for k in keys)))
    with cf.ThreadPoolExecutor(max_workers=int(s.get("l3_conc") or 24)) as ex:
        for i, (k, res) in enumerate(zip(keys, ex.map(_l3_probe, tasks)), 1):
            results[k] = res
            if t and i % 50 == 0:
                t.progress(i, len(keys), "L3 探活 %d/%d" % (i, len(keys)))
    agg = collections.Counter()
    for k in keys:
        v, detail = results[k]
        ids = groups[k]
        agg[v] += len(ids)
        for sid in ids:
            c.execute("UPDATE site SET verdict_l3=?, l3_at=?, l3_detail=? WHERE id=?",
                      (v, ts, str(detail)[:180], sid))
    c.commit()
    if t:
        t.log_line("L3 内容探活完成：OK %d / DEAD %d / EMPTY %d / NEEDS_TOKEN %d / UNKNOWN %d" % (
            agg.get("OK", 0), agg.get("DEAD", 0), agg.get("EMPTY", 0),
            agg.get("NEEDS_TOKEN", 0), agg.get("UNKNOWN", 0)))
    return {"groups": len(keys), "agg": dict(agg), "detail": results}


# ---------------------------------------------------------------- 3 修复死链
MIRRORS = [
    ("https://raw.githubusercontent.com/", "https://gh-proxy.com/https://raw.githubusercontent.com/"),
    ("https://raw.githubusercontent.com/", "https://cdn.jsdelivr.net/gh/"),
    ("https://raw.githubusercontent.com/", "https://ghfast.top/https://raw.githubusercontent.com/"),
    ("https://gitee.com/", "https://gitee.com/"),
    ("https://jihulab.com/", "https://gitlab.com/"),
    ("https://cdn.jsdelivr.net/gh/", "https://gh-proxy.com/https://raw.githubusercontent.com/"),
]


def variants(u, hosts=None):
    """给一个地址生成镜像/等价候选（换传输通道、换域名但保持路径不变）"""
    out = []
    if u.startswith("http://"):
        out.append("https://" + u[7:])
    if u.startswith("https://"):
        out.append("http://" + u[8:])
    for a, b in MIRRORS:
        if u.startswith(a) and b != a:
            rest = u[len(a):]
            if "/gh/" in b:      # jsdelivr: owner/repo@ref/path
                if rest.count("/") >= 2:
                    owner, repo, *p = rest.split("/")
                    ref, _, path = "/".join(p).partition("/")
                    if path:
                        out.append("https://cdn.jsdelivr.net/gh/%s/%s@%s/%s" % (owner, repo, ref, path))
            else:
                out.append(b + rest)
    # 换域名不换路径：同生态里很多仓只是换了主机
    if hosts:
        p = urllib.parse.urlsplit(u)
        tail = p.path + (("?" + p.query) if p.query else "")
        if tail and tail != "/":
            for h in hosts[:3]:
                if h != p.netloc:
                    out.append("%s://%s%s" % (p.scheme or "http", h, tail))
    return [x for x in dict.fromkeys(out) if x != u]


def _sig_index(c):
    """child → 站点集合；以及 site → 活跃 child 倒排，用于"同一仓的另一个镜像"识别"""
    import collections as _c
    sigs = _c.defaultdict(set)
    for cid, sid in c.execute("SELECT child_id, site_id FROM child_site"):
        sigs[cid].add(sid)
    act = [r[0] for r in c.execute("SELECT id FROM child WHERE status='ACTIVE'")]
    inv = _c.defaultdict(list)
    for cid in act:
        for sid in sigs.get(cid, ()):
            inv[sid].append(cid)
    return sigs, inv


def repair_dead(t=None, limit=None):
    """修死链：① 换传输通道（gh 代理 / jsDelivr）② 同指纹换镜像（同一仓的另一个地址）

    说明：整站跑路（域名解析不了、站点关了）修不了，这类只能从库里下架。
    """
    s = load_settings()
    c = con_open()
    q = ("SELECT id,url,name,fail_streak,sites_n FROM child WHERE status='DEAD' AND kind!='PLUGIN_INDEX'"
         " ORDER BY fail_streak DESC")
    if limit:
        q += " LIMIT %d" % int(limit)
    rows = c.execute(q).fetchall()
    if t:
        t.step("尝试修复 %d 个死链子仓" % len(rows))
    sigs, inv = _sig_index(c)
    act_url = {r[0]: r[1] for r in c.execute("SELECT id,url FROM child WHERE status='ACTIVE'")}
    # 同路径 / 同末段 的活跃镜像（TVBox 生态里换域名不换路径很常见）
    by_path, by_tail = {}, {}
    for u in act_url.values():
        sp = urllib.parse.urlsplit(u)
        key = (sp.path or "").lower() + (("?" + sp.query) if sp.query else "")
        tail = key.rsplit("/", 1)[-1]
        by_path.setdefault(key, []).append(u)
        if len(tail) >= 10:
            by_tail.setdefault(tail, []).append(u)

    def candidates(r):
        """① 同指纹换镜像 ② 同路径/同末段换域名 ③ 换传输通道"""
        out = []
        mine = sigs.get(r["id"]) or set()
        if len(mine) >= 5:
            hits = collections.Counter()
            for sid in mine:
                for cid in inv.get(sid, ()):
                    hits[cid] += 1
            for cid, n in hits.most_common(3):
                if n / len(mine) >= 0.8 and act_url.get(cid) and act_url[cid] != r["url"]:
                    out.append(act_url[cid])
        sp = urllib.parse.urlsplit(r["url"])
        key = (sp.path or "").lower() + (("?" + sp.query) if sp.query else "")
        tail = key.rsplit("/", 1)[-1]
        if len(key) >= 4:            # 空路径（裸域名）不能拿去按路径匹配，会匹配到任意裸域名
            out += (by_path.get(key) or [])[:2]
        if len(tail) >= 10 and "." in tail:
            out += (by_tail.get(tail) or [])[:2]
        out += variants(r["url"])[:4]
        return [x for x in dict.fromkeys(out) if x != r["url"]][:8]

    def work(r):
        for v in candidates(r):
            st, body, ct, ms, err = T.fetch(v, timeout=min(8, s["timeout"]))
            if not body:
                continue
            info = T.classify(body)
            if info["kind"] in ("SINGLE", "MULTI", "STOREHOUSE") and (
                    info["kind"] != "SINGLE" or info.get("sites")):
                return r["id"], v, info
        return r["id"], None, None

    fixed = 0
    with cf.ThreadPoolExecutor(max_workers=max(8, s["conc"] // 2)) as ex:
        for i, (cid, v, info) in enumerate(ex.map(work, rows), 1):
            if v:
                old = c.execute("SELECT url FROM child WHERE id=?", (cid,)).fetchone()["url"]
                try:
                    c.execute("UPDATE child SET url=?, detail=?, status='ACTIVE', fail_streak=0, ok_streak=1, "
                              "last_check=?, last_ok=? WHERE id=?",
                              (v, ("镜像修复 ← " + old)[:200], T.now(), T.now(), cid))
                except sqlite3.IntegrityError:
                    # 目标地址已经是同源下的另一条子仓记录：合并掉这条死仓，不再重复入库
                    c.execute("DELETE FROM child_site WHERE child_id=?", (cid,))
                    c.execute("DELETE FROM child WHERE id=?", (cid,))
                    c.execute("INSERT INTO check_log(target_kind,target_id,ts,ok,status,latency_ms,kind,result) "
                              "VALUES('child',?,?,1,200,0,'REPAIR',?)",
                              (cid, T.now(), ("merged->" + v)[:200]))
                    fixed += 1
                    if t and i % 20 == 0:
                        c.commit()
                        t.progress(i, len(rows), "已试 %d/%d，修复 %d" % (i, len(rows), fixed))
                    continue
                c.execute("INSERT INTO check_log(target_kind,target_id,ts,ok,status,latency_ms,kind,result) "
                          "VALUES('child',?,?,1,200,0,'REPAIR',?)", (cid, T.now(), ("image->" + v)[:200]))
                fixed += 1
            if t and i % 20 == 0:
                c.commit()
                t.progress(i, len(rows), "已试 %d/%d，修复 %d" % (i, len(rows), fixed))
    c.commit()
    if t:
        t.log_line("死链修复：检查 %d，修复 %d" % (len(rows), fixed))
    return {"checked": len(rows), "fixed": fixed}


# ---------------------------------------------------------------- 4 生成自建仓
def _abs_ref(base_url, val):
    """把 ./lib/x.js、/js/x.js 这类相对引用按来源子仓地址转成绝对 URL；解析不了返回 None"""
    v = "" if val is None else str(val).strip()
    if not v:
        return ""
    if v.startswith("img+"):
        return v
    if v.startswith("./") or v.startswith("../") or v.startswith("/"):
        if base_url and re.match(r"^https?://", base_url, re.I):
            return urllib.parse.urljoin(base_url, v)
        return None
    return v


def _spider_of(car, mirror_map=None):
    """从 carrier('jar:url') 取 spider；支持自建资产镜像

    不要按 .jpg/.png 扩展名自动加 img+：部分上游用图片扩展名伪装真实 jar，
    而影视仓 6.2.8 的 img+ 分支会调用缺失类导致 spider 加载失败。
    """
    jar = (car or "").split(":", 1)[1].strip() if ":" in (car or "") else ""
    if not jar:
        return ""
    img = jar.startswith("img+")
    url = jar[4:] if img else jar
    if mirror_map and url in mirror_map:
        url = mirror_map[url]
        jar = ("img+" if img else "") + url
    return jar


def _asset_mirror_map(c):
    mm = {}
    try:
        rows = c.execute("SELECT origin_url,mirror_url FROM asset WHERE status='OK' AND COALESCE(mirror_url,'')!=''").fetchall()
        mm.update({r["origin_url"]: r["mirror_url"] for r in rows})
    except Exception:
        pass
    mp = os.path.join(PRJ, "data", "assets.json")
    try:
        if os.path.exists(mp):
            mm.update({k: v for k, v in json.load(open(mp, encoding="utf-8")).items() if k and v})
    except Exception:
        pass
    return mm


def refresh_quality(c):
    """刷新站点来源独立性、内容簇，供评分/看板使用"""
    try:
        c.execute("UPDATE site SET source_count=(SELECT COUNT(DISTINCT ch.source_id) FROM child_site cs "
                  "JOIN child ch ON ch.id=cs.child_id WHERE cs.site_id=site.id)")
        c.execute("UPDATE site SET independent=CASE WHEN COALESCE(source_count,0)<=1 THEN 1 ELSE 0 END")
        c.execute("DELETE FROM content_cluster")
        c.execute("INSERT INTO content_cluster(cluster_id,sample,sites_n,updated_at) "
                  "SELECT content_hash,MIN(COALESCE(name,'')),COUNT(*),? FROM site "
                  "WHERE COALESCE(content_hash,'')!='' GROUP BY content_hash", (T.now(),))
        c.execute("UPDATE site SET content_cluster=content_hash WHERE COALESCE(content_hash,'')!=''")
        c.commit()
        return {"clusters": c.execute("SELECT COUNT(*) FROM content_cluster").fetchone()[0]}
    except Exception as e:
        return {"error": str(e)[:160]}


def _snapshot_export(out_dir, keep=5):
    if not os.path.isdir(out_dir):
        return None
    if not any(f.endswith(".json") for f in os.listdir(out_dir)):
        return None
    snaps = os.path.join(DATA, "snapshots")
    os.makedirs(snaps, exist_ok=True)
    dst = os.path.join(snaps, "mine-%s" % time.strftime("%Y%m%d-%H%M%S"))
    if os.path.exists(dst):
        dst += "-%d" % int(time.time() * 1000 % 1000)
    shutil.copytree(out_dir, dst, ignore=shutil.ignore_patterns("assets"))
    dirs = sorted([os.path.join(snaps, d) for d in os.listdir(snaps)
                   if os.path.isdir(os.path.join(snaps, d))], reverse=True)
    for old in dirs[max(1, int(keep or 5)):]:
        shutil.rmtree(old, ignore_errors=True)
    return dst


def _restore_export(snapshot, out_dir):
    if not snapshot or not os.path.isdir(snapshot):
        return False
    for f in os.listdir(out_dir):
        p = os.path.join(out_dir, f)
        if os.path.isfile(p) and f.endswith(".json"):
            os.remove(p)
    for f in os.listdir(snapshot):
        src = os.path.join(snapshot, f)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(out_dir, f))
    return True


def _dash_tbl(head, rows):
    h = "".join("<th>%s</th>" % html.escape(str(x)) for x in head)
    body = "".join("<tr>" + "".join("<td>%s</td>" % html.escape(str(x)) for x in r) + "</tr>"
                   for r in rows)
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (h, body)


def write_dashboard(c, out_dir, health=None):
    """Phase 4 看板：KPI / 来源边际收益 / 风险 / 运行时覆盖，导出时自动生成"""
    try:
        one = lambda sql: c.execute(sql).fetchone()[0]
        raw = one("SELECT COUNT(*) FROM child_site")
        sites = one("SELECT COUNT(*) FROM site")
        v2 = one("SELECT COUNT(DISTINCT sig_v2) FROM site WHERE sig_v2 IS NOT NULL AND sig_v2!=''")
        sources = one("SELECT COUNT(*) FROM source")
        children = one("SELECT COUNT(*) FROM child")
        child_active = one("SELECT COUNT(*) FROM child WHERE status='ACTIVE'")
        ok_sites = one("SELECT COUNT(*) FROM site WHERE verdict='OK'")
        runtime_ok = one("SELECT COUNT(*) FROM site WHERE COALESCE(runtime_ok,0)=1")
        play_ok = one("SELECT COUNT(*) FROM site WHERE COALESCE(play_ok,0)=1")
        clusters = one("SELECT COUNT(*) FROM content_cluster")
        carriers_ok = one("SELECT COUNT(*) FROM carrier WHERE verdict='OK'")
        assets_ok = one("SELECT COUNT(*) FROM asset WHERE status='OK'")
        dup_ratio = (max(0, raw - sites) / raw) if raw else 0
        kpi = [
            ("来源", sources), ("子仓", children), ("子仓 ACTIVE", child_active),
            ("站点身份", sites), ("sig_v2", v2), ("verdict OK", ok_sites),
            ("引用", raw), ("重复率", "%.1f%%" % (dup_ratio * 100)),
            ("内容簇", clusters), ("载体 OK", carriers_ok), ("自建资产", assets_ok),
            ("L3 runtime", runtime_ok), ("L4 play", play_ok),
        ]
        cards = "".join("<div class='kpi'><div class='n'>%s</div><div class='l'>%s</div></div>" % (
            html.escape(str(v)), html.escape(k)) for k, v in kpi)

        eng_map = collections.defaultdict(collections.Counter)
        for r in c.execute("SELECT engine,status,COUNT(*) c FROM site GROUP BY engine,status"):
            eng_map[r["engine"] or "empty"][r["status"] or "UNKNOWN"] += r["c"]
        eng_rows = []
        for e, d in sorted(eng_map.items(), key=lambda kv: -sum(kv[1].values())):
            eng_rows.append((e, sum(d.values()), d.get("ACTIVE", 0), d.get("DEGRADED", 0),
                             d.get("DEAD", 0), d.get("UNKNOWN", 0)))

        verdict_rows = [(r[0] or "UNKNOWN", r[1]) for r in c.execute(
            "SELECT COALESCE(verdict,''),COUNT(*) FROM site GROUP BY COALESCE(verdict,'') ORDER BY 2 DESC")]
        child_rows = [(r[0] or "UNKNOWN", r[1]) for r in c.execute(
            "SELECT COALESCE(status,'UNKNOWN'),COUNT(*) FROM child GROUP BY COALESCE(status,'UNKNOWN') ORDER BY 2 DESC")]
        risk_rows = [(r[0], r[1]) for r in c.execute(
            "SELECT risk_flags,COUNT(*) FROM site WHERE COALESCE(risk_flags,'')!='' GROUP BY risk_flags ORDER BY 2 DESC")]
        child_risk = [(r[0], r[1]) for r in c.execute(
            "SELECT risk_flags,COUNT(*) FROM child WHERE COALESCE(risk_flags,'')!='' GROUP BY risk_flags ORDER BY 2 DESC")]

        single = c.execute(
            "SELECT cs.site_id,MIN(ch.source_id) src FROM child_site cs JOIN child ch ON ch.id=cs.child_id "
            "GROUP BY cs.site_id HAVING COUNT(DISTINCT ch.source_id)=1").fetchall()
        netnew = collections.Counter(r["src"] for r in single)
        src_rows = []
        for r in c.execute(
                "SELECT so.id,so.label,so.url,COUNT(*) refs,COUNT(DISTINCT cs.site_id) uniq,"
                "COUNT(DISTINCT si.sig_v2) uniq_v2 FROM child_site cs JOIN child ch ON ch.id=cs.child_id "
                "JOIN source so ON so.id=ch.source_id JOIN site si ON si.id=cs.site_id "
                "GROUP BY so.id ORDER BY refs DESC LIMIT 20"):
            nn = netnew.get(r["id"], 0)
            src_rows.append(((r["label"] or r["url"] or "")[:42], r["refs"], r["uniq"],
                             r["uniq_v2"], nn, "%.2f" % (nn / r["refs"]) if r["refs"] else "0"))

        gen = (health or {}).get("generated_at") or T.now()
        doc = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>TVBox 聚合器看板</title>
<style>
body{margin:0;background:#0b1118;color:#d8e2ee;font:14px/1.65 -apple-system,"Microsoft YaHei",sans-serif}
.in{max-width:1180px;margin:0 auto;padding:26px 18px 50px}
h1{font-size:23px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 10px;color:#8fd3ff}
.sub{color:#8a9bb0;font-size:12.5px;margin-bottom:18px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px}
.kpi{background:#111b26;border:1px solid #1e3042;border-radius:10px;padding:11px 12px}
.kpi .n{font:700 20px/1.2 Consolas,monospace;color:#7ee2b8}.kpi .l{font-size:11.5px;color:#8a9bb0;margin-top:3px}
table{width:100%%;border-collapse:collapse;background:#111b26;border:1px solid #1e3042;border-radius:8px;overflow:hidden;font-size:12.5px}
th,td{padding:7px 9px;border-bottom:1px solid #1a2938;text-align:left;vertical-align:top}
th{background:#0f1a25;color:#9fc7e8;white-space:nowrap}tr:last-child td{border-bottom:0}
a{color:#7fd0ff}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:760px){.grid{grid-template-columns:1fr}}
.small{color:#8a9bb0;font-size:12px}.tag{display:inline-block;background:#16283a;color:#9fd6ff;padding:1px 7px;border-radius:99px;font-size:11px}
</style></head><body><div class="in">
<h1>TVBox 聚合器看板</h1>
<div class="sub">生成时间 %s · <a href="multi.json">multi.json</a> · <a href="main.json">main.json</a> · <a href="index.json">index.json</a> · 数据口径：L2 服务端探活；L3/L4 为客户端回填</div>
<div class="kpis">%s</div>
<h2>引擎 × 状态</h2>%s
<div class="grid"><div><h2>站点 verdict</h2>%s</div><div><h2>子仓状态</h2>%s</div></div>
<h2>来源边际收益 Top 20</h2>%s
<div class="grid"><div><h2>站点风险标记</h2>%s</div><div><h2>子仓风险标记</h2>%s</div></div>
<p class="small">风险标记来自实测与人工标注；带风险标记的子仓/站点不会进入发布。L3/L4 用 <code>tools/adb_probe.py</code> 生成结果后，执行 <code>python tools/tvbox.py import-l3 --file data/device/l3-result.json</code> 回填。</p>
</div></body></html>""" % (
            html.escape(str(gen)), cards,
            _dash_tbl(["引擎", "站点", "ACTIVE", "DEGRADED", "DEAD", "UNKNOWN"], eng_rows),
            _dash_tbl(["verdict", "数量"], verdict_rows),
            _dash_tbl(["status", "数量"], child_rows),
            _dash_tbl(["来源", "refs", "unique_sites", "unique_sig_v2", "net_new", "yield"], src_rows),
            _dash_tbl(["risk_flags", "数量"], risk_rows) if risk_rows else "<p class='small'>暂无</p>",
            _dash_tbl(["risk_flags", "数量"], child_risk) if child_risk else "<p class='small'>暂无</p>",
        )
        open(os.path.join(out_dir, "dashboard.html"), "w", encoding="utf-8").write(doc)
        return True
    except Exception:
        return False


def build_export(t=None, out_dir=None, shard=None, full=None, only_ok=True):
    s = load_settings()
    shard = max(1, int(shard or s["shard"]))
    full = s["full_export"] if full is None else full
    out_dir = out_dir or os.path.join(EXPORT, "mine")
    os.makedirs(out_dir, exist_ok=True)
    c = con_open()
    refresh_quality(c)
    mirror_map = _asset_mirror_map(c)

    # 站点 -> 来源子仓 URL（优先 ACTIVE、无风险；用于把相对 api/ext 转绝对地址）
    bases = {}
    for r in c.execute("SELECT cs.site_id, ch.url, ch.status, COALESCE(ch.risk_flags,'') rf "
                       "FROM child_site cs JOIN child ch ON ch.id=cs.child_id "
                       "ORDER BY CASE ch.status WHEN 'ACTIVE' THEN 0 ELSE 1 END, ch.id"):
        if r["rf"] == "":
            bases.setdefault(r["site_id"], r["url"])

    total_ch = c.execute("SELECT COUNT(*) FROM child WHERE status!='ARCHIVED'").fetchone()[0]
    active_ch = c.execute("SELECT COUNT(*) FROM child WHERE status='ACTIVE'").fetchone()[0]
    ratio = (active_ch / total_ch) if total_ch else 0
    min_ratio = float(s.get("min_active_ratio") or 0)
    if only_ok and total_ch and ratio < min_ratio:
        raise RuntimeError("子仓活跃率 %.2f%% < 质量门 min_active_ratio=%.2f%%，拒绝导出" % (
            ratio * 100, min_ratio * 100))
    cutoff = (datetime.now() - timedelta(days=int(s.get("max_child_age_days") or 7))).strftime("%Y-%m-%d %H:%M:%S")
    fresh_cut = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    cols = ("s.id,s.sig,s.sig_v2,s.name,s.api,s.ext,s.type,s.engine,s.searchable,s.quicksearch,"
            "s.carrier,s.verdict,s.status,s.last_check,s.runtime_ok,s.play_ok,s.content_hash,"
            "s.source_count,s.verdict_at,s.verdict_l2,s.verdict_l3")
    sub = ("(SELECT MAX(ch.last_check) FROM child_site cs JOIN child ch ON ch.id=cs.child_id "
           "WHERE cs.site_id=s.id AND ch.status='ACTIVE' AND COALESCE(ch.risk_flags,'')=''%s) AS child_check")
    if only_ok:
        rows = c.execute(
            "SELECT " + cols + "," + (sub % " AND ch.last_check>=?") +
            " FROM site s WHERE s.verdict='OK' AND COALESCE(s.risk_flags,'')='' "
            "AND COALESCE(s.verdict_l3,'') NOT IN ('DEAD','EMPTY','UNVERIFIED') "
            "AND EXISTS (SELECT 1 FROM child_site cs JOIN child ch ON ch.id=cs.child_id "
            "WHERE cs.site_id=s.id AND ch.status='ACTIVE' AND COALESCE(ch.risk_flags,'')='' AND ch.last_check>=?)",
            (cutoff, cutoff)).fetchall()
    else:
        rows = c.execute("SELECT " + cols + "," + (sub % "") +
                         " FROM site s WHERE COALESCE(s.risk_flags,'')=''").fetchall()
    def _score(r):
        sc = 50 if r["verdict"] == "OK" else (20 if r["verdict"] == "WARN" else 0)
        sc += {"ACTIVE": 20, "DEGRADED": 10, "UNKNOWN": 5}.get(r["status"] or "", 0)
        if r["runtime_ok"]:
            sc += 10
        if r["play_ok"]:
            sc += 15
        if r["content_hash"]:
            sc += 5
        if r["verdict_l3"] == "OK":
            sc += 10
        elif r["verdict_l3"] == "NEEDS_TOKEN":
            sc += 3
        elif r["verdict_l3"] == "UNKNOWN":
            sc -= 5
        if (r["source_count"] or 0) >= 2:
            sc += 5
        fresh = r["last_check"] or r["child_check"] or r["verdict_at"] or ""
        if fresh:
            sc += 10 if fresh >= fresh_cut else (5 if fresh >= cutoff else 0)
        return min(100, max(0, sc))

    best = {}
    for r in rows:
        sc = _score(r)
        key = r["sig_v2"] or r["sig"]
        prev = best.get(key)
        if prev is None or sc > prev[0]:
            best[key] = (sc, r)
    if only_ok:
        min_score = int(s.get("min_score") or 0)
        picked = [(sc, r) for sc, r in best.values() if sc >= min_score]
        picked.sort(key=lambda x: (-x[0], x[1]["id"]))
        rows = [r for sc, r in picked]
        for sc, r in picked:
            c.execute("UPDATE site SET score=? WHERE id=?", (sc, r["id"]))
        c.commit()
    else:
        rows = [r for sc, r in best.values()]
    if only_ok and not rows:
        raise RuntimeError("没有 verdict=OK、来源子仓 ACTIVE 且质量分达标的可用站点，拒绝导出")
    min_ok = int(s.get("min_ok_sites") or 0)
    if only_ok and len(rows) < min_ok:
        raise RuntimeError("可用站点 %d < 质量门 min_ok_sites=%d，拒绝导出" % (len(rows), min_ok))
    if t:
        t.step("整理 %d 个可用站点" % len(rows))

    def clean_ext(e):
        e = "" if e is None else str(e).strip()
        return "" if e.lower() in ("null", "undefined", "none", "[]", "{}") else e

    skipped = []

    def site_obj(r, used):
        base_url = bases.get(r["id"]) or ""
        api = _abs_ref(base_url, r["api"])
        if api is None or not api:
            skipped.append(r["name"] or r["api"] or str(r["id"]))
            return None
        raw_ext = clean_ext(r["ext"])
        e = _abs_ref(base_url, raw_ext) if raw_ext else ""
        if e is None:
            skipped.append(r["name"] or r["api"] or str(r["id"]))
            return None
        base = api
        if re.match(r"^(https?://|\./)", api):
            host = re.sub(r"^https?://", "", api).split("/")[0]
            base = "cms_" + re.sub(r"[^0-9A-Za-z._-]", "_", host)[:24]
        base = base or "site"
        k, n = base, 2
        while k in used:
            k = "%s_%d" % (base, n)
            n += 1
        used.add(k)
        typ = r["type"]
        try:
            typ = 3 if typ is None or typ == "" else int(typ)
        except Exception:
            typ = 3
        o = {"key": k, "name": r["name"] or api[:30], "type": typ, "api": api}
        if e:
            o["ext"] = e
        if r["searchable"] == 0:
            o["searchable"] = 0
        if r["quicksearch"] == 0:
            o["quickSearch"] = 0
        return o

    def make_sites(items):
        used, out = set(), []
        for r in items:
            o = site_obj(r, used)
            if o is not None:
                out.append(o)
        return out

    groups, loose = collections.defaultdict(list), []
    for r in rows:
        car = r["carrier"] or ""
        (groups[car].append(r) if car.split(":", 1)[0] == "jar" else loose.append(r))

    prev_total = 0
    ip = os.path.join(out_dir, "index.json")
    if os.path.exists(ip):
        try:
            prev_total = int(json.load(open(ip, encoding="utf-8")).get("total_sites") or 0)
        except Exception:
            pass
    snapshot = _snapshot_export(out_dir, s.get("snapshot_keep") or 5)
    for f in os.listdir(out_dir):
        if f.endswith(".json"):
            os.remove(os.path.join(out_dir, f))

    files, warnings = [], []

    def write_file(name, body, spider):
        json.dump(body, open(os.path.join(out_dir, name), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        files.append({"file": name, "sites": len(body.get("sites") or []), "jar": spider})

    min_shard = int(s.get("min_shard_sites") or 0)
    require_ok = bool(s.get("jar_require_l3_ok", True))
    strict = bool(s.get("l3_strict", True))

    def _ok_n(items):
        return sum(1 for r in items if r["verdict_l3"] == "OK")

    # 分仓按“已验证内容站点数”优先排序，健康的仓排在前面（main.json 最健康）
    ordered = sorted(groups.items(), key=lambda kv: (-_ok_n(kv[1]), -len(kv[1])))
    blacklist = [str(x).lower() for x in (s.get("jar_blacklist") or []) if str(x).strip()]
    for car, items in ordered:
        if any(b in car.lower() for b in blacklist):
            continue
        if strict:
            # 严格模式：只导出真正探到内容的站点，避免用户点到“没找到数据”
            items = [r for r in items if r["verdict_l3"] == "OK"]
        if require_ok and _ok_n(items) == 0:
            continue  # 整个 jar 载体没有已验证内容站点，不生成空壳分仓
        chunks = [items] if full else [items[i:i + shard] for i in range(0, len(items), shard)]
        spider = _spider_of(car, mirror_map)
        for ch in chunks:
            if require_ok and _ok_n(ch) == 0:
                continue
            sites = make_sites(ch)
            if not sites:
                continue
            if min_shard > 1 and len(sites) < min_shard:
                continue
            name = "main.json" if not files else "stash_%02d.json" % (len(files) + 1)
            write_file(name, {
                "spider": spider,
                "sites": sites,
                "notice": "自建仓 · 载体验证通过（jar可下载+类存在） · %s" % T.now()[:10],
            }, spider)

    if loose:
        if strict:
            loose = [r for r in loose if r["verdict_l3"] == "OK"]
        chunks = [loose] if full else [loose[i:i + shard] for i in range(0, len(loose), shard)]
        for idx, ch in enumerate(chunks):
            sites = make_sites(ch)
            if not sites:
                continue
            if min_shard > 1 and len(sites) < min_shard:
                continue
            if not files and len(chunks) == 1:
                nm = "main.json"
            else:
                nm = "loose.json" if len(chunks) == 1 else "loose_%02d.json" % (idx + 1)
            write_file(nm, {
                "sites": sites,
                "notice": "自建仓 · cms/js/py（无需 spider） · 第 %d/%d 片" % (idx + 1, len(chunks)),
            }, "")

    max_files = int(s.get("max_files") or 0)
    if max_files and len(files) > max_files:
        warnings.append("输出 %d 份超过 max_files=%d，为保证不丢站未截断" % (len(files), max_files))
    if skipped:
        warnings.append("%d 个站点因相对路径无法解析被跳过" % len(skipped))

    base = (os.environ.get("TVBOX_PUBLIC_BASE") or s.get("public_base") or "").strip().rstrip("/")
    if base:
        multi = {"urls": [{"name": f["file"].replace(".json", ""), "url": base + "/" + f["file"]}
                          for f in files]}
    else:
        multi = {"urls": [{"name": f["file"].replace(".json", ""),
                           "url": "https://你的域名/" + f["file"]} for f in files]}
    for root_name in ("multi.json", "tvbox.json"):
        json.dump(multi, open(os.path.join(out_dir, root_name), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    total = sum(f["sites"] for f in files)
    index = {"generated_at": T.now(), "files": files, "total_sites": total, "shard": shard,
             "full": bool(full), "public_base": base, "skipped_sites": len(skipped),
             "warnings": warnings}
    json.dump(index, open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    # 交付物校验 + 数量骤降保护；失败自动回滚上一版
    try:
        from .validate import validate_export
        vr = validate_export(out_dir, allow_placeholder=not bool(base), base=base)
        if not vr["ok"]:
            raise RuntimeError("交付物校验失败: " + "; ".join(vr["errors"][:5]))
        warnings.extend(vr.get("warnings") or [])
    except Exception:
        _restore_export(snapshot, out_dir)
        raise
    # L3 内容探活会主动过滤 DEAD/EMPTY/UNKNOWN 站点；严格模式下下降属于预期，只保留绝对质量门
    drop_guard = 0.0 if s.get("l3_strict", True) else 0.3
    if drop_guard and prev_total and total < prev_total * drop_guard:
        _restore_export(snapshot, out_dir)
        raise RuntimeError("站点数骤降 %d -> %d，已回滚" % (prev_total, total))

    if t:
        t.log_line("生成自建仓：%d 份单仓 + multi.json，站点合计 %d，跳过 %d" % (
            len(files), total, len(skipped)))
    # 健康报告（放在 mine 同级，避免被校验器当成单仓）
    health = {}
    try:
        def cnt(sql):
            return c.execute(sql).fetchone()[0]
        health = {
            "generated_at": T.now(), "export_dir": out_dir, "files": len(files),
            "sites": total, "skipped_sites": len(skipped), "warnings": warnings,
            "gates": {"min_ok_sites": min_ok, "prev_total": prev_total, "drop_guard": drop_guard},
            "db": {
                "source": cnt("SELECT COUNT(*) FROM source"),
                "child": cnt("SELECT COUNT(*) FROM child"),
                "child_status": {r[0]: r[1] for r in c.execute(
                    "SELECT status,COUNT(*) FROM child GROUP BY status")},
                "site": cnt("SELECT COUNT(*) FROM site"),
                "site_status": {r[0]: r[1] for r in c.execute(
                    "SELECT status,COUNT(*) FROM site GROUP BY status")},
                "site_verdict": {r[0]: r[1] for r in c.execute(
                    "SELECT COALESCE(verdict,''),COUNT(*) FROM site GROUP BY COALESCE(verdict,'')")},
            },
        }
        json.dump(health, open(os.path.join(os.path.dirname(out_dir), "health.json"), "w",
                               encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception:
        pass
    dash_ok = write_dashboard(c, out_dir, health)
    return {"files": len(files), "sites": total, "dir": out_dir, "index": index,
            "skipped_sites": len(skipped), "warnings": warnings, "snapshot": snapshot,
            "dashboard": "dashboard.html" if dash_ok else ""}


# ---------------------------------------------------------------- 5 每日流水线
def extract_missing(t=None, limit=None):
    """把探活后确认为单仓、但还没抽过站点的子仓补进站点库（探活只更新计数不抽站点）"""
    s = load_settings()
    c = con_open()
    q = ("SELECT id,url FROM child WHERE kind='SINGLE' AND sites_n>0 AND id NOT IN"
         " (SELECT child_id FROM child_site) ORDER BY sites_n DESC")
    if limit:
        q += " LIMIT %d" % int(limit)
    rows = c.execute(q).fetchall()
    if t:
        t.step("补抽 %d 个子仓的站点" % len(rows))
    if not rows:
        return {"children": 0, "sites": 0}

    def work(r):
        st, body, ct, ms, err = T.fetch(r["url"], timeout=s["timeout"])
        if not body:
            return r["id"], None
        try:
            j = T.parse_config_body(body)
        except Exception:
            return r["id"], None
        return (r["id"], j) if isinstance(j, dict) and isinstance(j.get("sites"), list) else (r["id"], None)

    nsite = 0
    done = 0
    with cf.ThreadPoolExecutor(max_workers=s["conc"]) as ex:
        for cid, j in ex.map(work, rows):
            if not j:
                continue
            for si in j["sites"]:
                if isinstance(si, dict) and (si.get("api") or "").strip():
                    try:
                        sid2 = T.upsert_site(c, si)
                        c.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid, sid2))
                        nsite += 1
                    except Exception:
                        pass
            c.execute("UPDATE child SET sites_n=?,lives_n=?,parses_n=?,spider=? WHERE id=?",
                      (len(j.get("sites") or []), len(j.get("lives") or []),
                       len(j.get("parses") or []), str(j.get("spider") or ""), cid))
            done += 1
    c.commit()
    if t:
        t.log_line("补抽完成：%d 个子仓，%d 条站点关联" % (done, nsite))
    return {"children": done, "sites": nsite}


def merge_duplicates(t=None):
    """合并同 sig_v2 的重复站点，收敛数据库身份（导出侧也按 sig_v2 去重）"""
    con_open()
    T.cmd_merge_duplicates(argparse.Namespace(apply=True))
    return {"merged": True}


def probe_due(t=None, kind="site", limit=None):
    """Phase 3 调度接入：按 probe_task 到期队列增量复检，填充 content_hash/status"""
    s = load_settings()
    con_open()
    if limit is None:
        limit = int(s.get("due_limit") or 0)
    if limit <= 0:
        return {"kind": kind, "limit": 0, "skipped": True}
    ns = argparse.Namespace(kind=kind, limit=limit, conc=int(s.get("conc") or 16),
                            timeout=int(s.get("timeout") or 12))
    T.cmd_probe_due(ns)
    return {"kind": kind, "limit": limit, "skipped": False}


def daily(t):
    t0 = time.time()
    out = {}
    out["ingest"] = ingest(t)
    out["probe"] = probe_children(t)
    out["extract"] = extract_missing(t)
    out["verify"] = {k: v for k, v in verify_sites(t).items() if k != "detail"}
    if load_settings().get("l3_enabled", True):
        try:
            out["l3"] = {k: v for k, v in verify_sites_l3(t).items() if k != "detail"}
        except Exception as e:
            out["l3"] = {"error": str(e)[:200]}
            t.log_line("L3 内容探活跳过: %s" % str(e)[:120])
    try:
        out["probe_due"] = probe_due(t, kind="site")
    except Exception as e:
        out["probe_due"] = {"error": str(e)[:200]}
        t.log_line("增量复检跳过: %s" % str(e)[:120])
    try:
        out["merge_duplicates"] = merge_duplicates(t)
    except Exception as e:
        out["merge_duplicates"] = {"error": str(e)[:200]}
        t.log_line("重复站点合并跳过: %s" % str(e)[:120])
    if load_settings()["repair"]:
        out["repair"] = repair_dead(t)
    out["archive"] = archive_dead(t)
    out["export"] = {k: v for k, v in build_export(t).items() if k != "index"}
    out["stats"] = stats()
    out["seconds"] = round(time.time() - t0, 1)
    rec = os.path.join(DATA, "reports")
    os.makedirs(rec, exist_ok=True)
    json.dump(out, open(os.path.join(rec, "daily-%s.json" % T.now()[:10]), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    t.log_line("每日流水线完成，用时 %.0fs" % out["seconds"])
    return out
