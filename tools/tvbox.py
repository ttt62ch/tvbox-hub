#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tvbox.py —— TVBox / 影视仓 / uz影视 数据源库与复检工具（单文件，纯标准库）

  init                 建库
  ingest               191 条子仓入库 + 抓取各单仓的站点表
  ingest-uz            uzAio.json 作为独立数据源入库，标出视频源
  ingest-multi         任意多仓 URL 入库：抓根→子仓探测 3 次→提取站点→只复检新子仓关联站点
  recheck --target child|site [--engine cms] [--video-only] [--limit N]
  publish              生成自己的多仓 JSON（只输出复检存活项）
  stats                摘要

复检原则:
  1. HTTP 200 不算活；结构解析 / 内容证据才算活
  2. 响应按 bytes 读，再尝试 utf-8 / gb18030 解码
  3. 站点身份 = md5(api|ext)，名称只是营销位
  4. 状态机: fail_streak>=3 -> DEAD，1~2 -> DEGRADED；恢复需 1 次成功
  5. 每次复检写 check_log，能出存活率曲线
"""
import argparse
import base64
import concurrent.futures as cf
import hashlib
import json
import os
import re
import sqlite3
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "tvbox.db")
DIST = os.path.join(ROOT, "dist")
UA = "okhttp/3.15"
TZ = timezone(timedelta(hours=8))
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
UZ_URL = "https://cdn.jsdelivr.net/gh/ouhaibo1980/uzVideo-extensions@main/uzAio.json"


def now():
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------------ 抓取

def ascii_url(u):
    """含中文/空格的 URL 先百分号编码，中文域名转 IDNA，否则 urllib 抛 UnicodeEncodeError"""
    try:
        (u or "").encode("ascii")
        return u
    except UnicodeEncodeError:
        pass
    p = urllib.parse.urlsplit(u)
    netloc = p.netloc
    if netloc:
        userinfo, at, hostport = netloc.rpartition("@")
        host, sep, port = hostport, "", ""
        if hostport.count(":") == 1:
            host, _, port = hostport.partition(":")
            sep = ":"
        try:
            host.encode("ascii")
            # 主机名已被百分号编码的中文域名（%E7%9B%92...）→ 先还原再 IDNA
            if "%" in host:
                host = urllib.parse.unquote(host)
                host = host.encode("idna").decode("ascii")
        except UnicodeEncodeError:
            try:
                host = host.encode("idna").decode("ascii")
            except Exception:
                host = urllib.parse.quote(host, safe=".-")
        netloc = (userinfo + at if at else "") + host + (sep + port if sep else "")
    return urllib.parse.urlunsplit(
        (p.scheme, netloc, urllib.parse.quote(p.path, safe="/%:@&=+$,~*!'()"),
         urllib.parse.quote(p.query, safe="=&%?:/+,"), p.fragment))


def fetch(url, timeout=8, ua=UA):
    url = ascii_url(url)
    if not re.match(r"^https?://", url or "", re.I):
        return 0, b"", "", 0, "非 http 地址（本地文件/自定义协议），跳过"
    t0 = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            return r.status, r.read(), r.headers.get("Content-Type", ""), int((time.time() - t0) * 1000), ""
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, body, "", int((time.time() - t0) * 1000), "HTTP %s" % e.code
    except Exception as e:
        return 0, b"", "", int((time.time() - t0) * 1000), "%s: %s" % (type(e).__name__, str(e)[:70])


def decode(body):
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return body.decode(enc)
        except Exception:
            continue
    return body.decode("utf-8", "replace")


def load_json(text):
    """严格解析 → 容错解析（BOM / 前后脏字节 / // # /* */ 注释 / 尾逗号）"""
    t = (text or "").strip().lstrip("\ufeff")
    try:
        return json.loads(t)
    except Exception:
        pass
    a1, b1 = t.find("{"), t.rfind("}")
    a2, b2 = t.find("["), t.rfind("]")
    if a1 >= 0 and b1 > a1 and (a2 < 0 or a1 < a2):
        t = t[a1:b1 + 1]
    elif a2 >= 0 and b2 > a2:
        t = t[a2:b2 + 1]
    t = re.sub(r'/\*.*?\*/', '', t, flags=re.S)
    t = re.sub(r'^\s*(?://|#|##).*$', '', t, flags=re.M)
    # 行尾内联注释：出现在 , } ] 之后，避免误伤 http://
    t = re.sub(r'(?<=[},\]])\s*(?://|##|#)[^\n]*$', '', t, flags=re.M)
    t = re.sub(r',(\s*[}\]])', r'\1', t)
    try:
        return json.loads(t)
    except Exception:
        # 最后一招：strict=False 允许字符串内裸换行/控制字符，并接受尾部脏字节
        return json.JSONDecoder(strict=False).raw_decode(t)[0]


def unwrap_image(body):
    """图片封装配置：真图 + '**' + Base64(JSON)。返回解码后的文本或 None"""
    if not body:
        return None
    k = body.find(b"**")
    if k < 0:
        return None
    pay = re.sub(rb'[^A-Za-z0-9+/=]', b'', body[k + 2:])
    if len(pay) < 200:
        return None
    pay += b'=' * (-len(pay) % 4)
    try:
        raw = base64.b64decode(pay, validate=False)
    except Exception:
        return None
    txt = raw.decode("utf-8", "replace")
    return txt if txt.lstrip().lstrip("\ufeff")[:1] in "{[#" else None


JPEG = b"\xff\xd8\xff"
PNG = b"\x89PNG"
PK = b"PK\x03\x04"

# Phase 1：人工/实测风险规则（来源关键词 + 子仓名关键词 -> 风险标记）
RISK_RULES = [
    ("叙白", "王二小", "crash_ldplayer"),
]


MIRROR_HOSTS = ("cnb.cool", "gh-proxy.com", "gh-proxy.org", "ghfast.top",
                "raw.githubusercontent.com", "cdn.jsdelivr.net")


def mirror_of(url):
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    for h in MIRROR_HOSTS:
        if host == h or host.endswith("." + h):
            return h
    return "direct"


def risk_of(source_label, child_name):
    flags = []
    for src_kw, name_kw, flag in RISK_RULES:
        if src_kw in (source_label or "") and name_kw in (child_name or ""):
            flags.append(flag)
    return ",".join(flags)


def iter_url_items(arr):
    """从多仓 urls[]/storeHouse[] 提取 (name, url)，跳过空 url；兼容对象/裸字符串/字段别名"""
    for it in (arr or []):
        if isinstance(it, dict):
            u = it.get("url") or it.get("sourceUrl") or it.get("api") or ""
            n = it.get("name") or it.get("sourceName") or ""
        else:
            u, n = it, ""
        u = str(u or "").strip()
        if u:
            yield str(n or "").strip(), u


def valid_url_count(arr):
    """多仓有效 url 数：非空且按 url 去重"""
    return len({u for _, u in iter_url_items(arr)})


def parse_config_body(body):
    """解析单仓/多仓配置正文：兼容 图片封装(JPEG/PNG + ** + base64) 与 注释头/BOM"""
    if body[:3] == JPEG or body[:4] == PNG:
        txt = unwrap_image(body)
        if txt is None:
            raise ValueError("图片封装解包失败")
    else:
        txt = decode(body)
    return load_json(txt)


def classify(body):
    out = {"kind": "UNKNOWN", "sites": 0, "lives": 0, "parses": 0, "spider": "", "detail": ""}
    if not body:
        out["kind"] = "EMPTY"
        return out
    if body[:3] == JPEG or body[:4] == PNG:
        fmt = "JPEG" if body[:3] == JPEG else "PNG"
        inner = unwrap_image(body)
        if inner:
            sub = classify(inner.encode("utf-8", "replace"))
            if sub["kind"] in ("SINGLE", "MULTI", "STOREHOUSE"):
                sub["detail"] = "图片封装(%s+**+base64) 解出 %s" % (fmt, sub["kind"])
                return sub
        out.update(kind="IMAGE", detail="%s %dB" % (fmt, len(body))); return out
    head = body[:400].lower()
    if b"<html" in head or b"<!doctype" in head:
        out["kind"] = "HTML"
        m = re.search(rb'location\.href\s*=\s*["\']([^"\']+)', body[:3000])
        out["detail"] = ("JS跳转->" + m.group(1).decode("utf-8", "replace")) if m else "HTML落地页"
        return out
    txt = decode(body).strip()
    # 行首 // 注释（liu673cn 等仓库的惯例）不影响 JSON 判定
    probe_txt = re.sub(r'^(?:\s*//[^\n]*\n)+', '', txt).strip()
    if probe_txt[:1] in "{[":
        txt = probe_txt
        try:
            j = load_json(txt)
        except Exception as e:
            out.update(kind="JSON_BROKEN", detail=str(e)[:70]); return out
        if isinstance(j, dict):
            k = set(j.keys())
            if "urls" in k:
                out.update(kind="MULTI", sites=valid_url_count(j.get("urls") or [])); return out
            if "storeHouse" in k:
                out.update(kind="STOREHOUSE", sites=valid_url_count(j.get("storeHouse") or [])); return out
            if "sites" in k:
                out.update(kind="SINGLE", sites=len(j.get("sites") or []),
                           lives=len(j.get("lives") or []), parses=len(j.get("parses") or []),
                           spider=str(j.get("spider") or ""))
                return out
            if "list" in k and "code" in k:
                out.update(kind="CMS_API", sites=len(j.get("list") or []),
                           detail="code=%s total=%s" % (j.get("code"), j.get("total"))); return out
            out.update(kind="JSON_OTHER", detail=",".join(sorted(k))[:80]); return out
        if j and isinstance(j[0], dict) and "api" in j[0] and "type" in j[0]:
            out.update(kind="PLUGIN_INDEX", sites=len(j)); return out
        out.update(kind="JSON_ARRAY", sites=len(j)); return out
    if "$#" in txt[:40]:
        out.update(kind="ENCRYPTED", detail="$# 前缀加密配置"); return out
    # 影视仓/OK影视 的 hex 加密配置：整段只由 16 进制字符构成
    if len(txt) > 40 and re.fullmatch(r'[0-9a-fA-F\s]+', txt[:2000]) and len(txt) % 2 == 0:
        out.update(kind="ENCRYPTED", detail="hex 加密配置 %dB（需客户端密钥解密）" % len(txt)); return out
    out.update(kind="TEXT", detail=txt[:70].replace("\n", " "))
    return out


# ------------------------------------------------------------------ 引擎判定

def engine_of(api):
    a = (api or "").strip()
    if not a:
        return "empty"
    if a.startswith("csp_"):
        return "jar"
    if re.search(r"\.(js|mjs)(\?|$)", a, re.I):
        return "js"
    if re.search(r"\.py(\?|$)", a, re.I) or a.startswith("py:"):
        return "py"
    if re.match(r"^(park|hgx|hpp|cat):", a):
        return "eng"
    if a.startswith("http"):
        if re.search(r"api\.php|provide/vod|/api/vod|/api/maccms|ac=videolist", a, re.I):
            return "cms"
        if re.search(r"\.m3u8?(\?|$)|/m3u/", a, re.I):
            return "live"
        return "http"
    return "other"


def sig_of(api, ext):
    e = ext if isinstance(ext, str) else json.dumps(ext, ensure_ascii=False)
    return hashlib.md5(("%s|%s" % (api or "", e)).encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ 建库

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS source(
  id INTEGER PRIMARY KEY, url TEXT UNIQUE, label TEXT, fmt TEXT, family TEXT,
  created_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS child(
  id INTEGER PRIMARY KEY, source_id INT, url TEXT, name TEXT, fmt TEXT, kind TEXT,
  sites_n INT DEFAULT 0, lives_n INT DEFAULT 0, parses_n INT DEFAULT 0, spider TEXT,
  bytes INT DEFAULT 0, first_seen TEXT, last_check TEXT, last_ok TEXT,
  status TEXT DEFAULT 'UNKNOWN', ok_streak INT DEFAULT 0, fail_streak INT DEFAULT 0,
  latency_ms INT, detail TEXT, risk_flags TEXT DEFAULT '', UNIQUE(source_id, url));
CREATE TABLE IF NOT EXISTS site(
  id INTEGER PRIMARY KEY, sig TEXT UNIQUE, name TEXT, api TEXT, ext TEXT, type INT,
  engine TEXT, searchable INT, quicksearch INT,
  uz_type INT, uz_version TEXT, uz_codeid TEXT, uz_env TEXT,
  first_seen TEXT, last_check TEXT, last_ok TEXT, status TEXT DEFAULT 'UNKNOWN',
  ok_streak INT DEFAULT 0, fail_streak INT DEFAULT 0, latency_ms INT, detail TEXT,
  risk_flags TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS child_site(child_id INT, site_id INT, PRIMARY KEY(child_id, site_id));
CREATE TABLE IF NOT EXISTS check_log(
  id INTEGER PRIMARY KEY, target_kind TEXT, target_id INT, ts TEXT,
  ok INT, status INT, latency_ms INT, kind TEXT, result TEXT);
CREATE INDEX IF NOT EXISTS ix_log ON check_log(target_kind, target_id, ts);
CREATE INDEX IF NOT EXISTS ix_site_engine ON site(engine);
"""


def ensure_columns(con):
    """兼容旧库：补 Phase 1 新增列（只加不删）"""
    try:
        cols = lambda t: {r[1] for r in con.execute("PRAGMA table_info(%s)" % t)}
        if "risk_flags" not in cols("child"):
            con.execute("ALTER TABLE child ADD COLUMN risk_flags TEXT DEFAULT ''")
        if "risk_flags" not in cols("site"):
            con.execute("ALTER TABLE site ADD COLUMN risk_flags TEXT DEFAULT ''")
        con.commit()
    except Exception:
        pass


def db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    return con


def cmd_init(_):
    con = db(); con.executescript(SCHEMA); con.commit()
    print("DB ready:", DB)


# ------------------------------------------------------------------ 入库

def type_int(t):
    """type 字段可能是 int、数字字符串，或 "cms"/"jar"/"js" 这样的语义字符串"""
    if isinstance(t, bool):
        return int(t)
    if isinstance(t, int):
        return t
    s = str(t or "").strip().lower()
    if s.lstrip("-").isdigit():
        return int(s)
    return {"cms": 1, "api": 1, "json": 1, "spider": 3, "jar": 3, "csp": 3,
            "js": 4, "drpy": 4, "live": 0, "m3u": 0, "py": 5}.get(s, 0)


def upsert_site(con, s):
    sig = sig_of(s.get("api"), s.get("ext"))
    ext = s.get("ext")
    ext_s = ext if isinstance(ext, str) else json.dumps(ext, ensure_ascii=False)
    row = con.execute("SELECT id FROM site WHERE sig=?", (sig,)).fetchone()
    if row:
        con.execute("UPDATE site SET name=?,type=?,engine=?,searchable=?,quicksearch=? WHERE id=?",
                    (s.get("name") or "", type_int(s.get("type")), engine_of(s.get("api")),
                     int(s.get("searchable") or 0), int(s.get("quickSearch") or 0), row["id"]))
        return row["id"]
    cur = con.execute(
        "INSERT INTO site(sig,name,api,ext,type,engine,searchable,quicksearch,first_seen,status) "
        "VALUES(?,?,?,?,?,?,?,?,?,'UNKNOWN')",
        (sig, s.get("name") or "", s.get("api") or "", ext_s, type_int(s.get("type")),
         engine_of(s.get("api")), int(s.get("searchable") or 0), int(s.get("quickSearch") or 0), now()))
    return cur.lastrowid


def cmd_ingest(args):
    con = db()
    src = json.load(open(os.path.join(ROOT, "data", "data.json"), encoding="utf-8"))
    probe = json.load(open(os.path.join(ROOT, "data", "childprobe.json"), encoding="utf-8"))
    for p in src["parents"]:
        con.execute("INSERT OR IGNORE INTO source(url,label,fmt,family,created_at) VALUES(?,?,?,?,?)",
                    (p["url"], p["label"], p["fmt"], "tvbox", now()))
    con.commit()

    added = 0
    for c in probe:
        if not c.get("parent") or not (c.get("url") or "").strip():
            continue
        s = con.execute("SELECT id FROM source WHERE url=?", (c["parent"],)).fetchone()
        if not s:
            continue
        cur = con.execute(
            "INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,lives_n,parses_n,spider,"
            "first_seen,status,detail) VALUES(?,?,?,?,?,?,?,?,?,?,'UNKNOWN',?)",
            (s["id"], c["url"], c.get("name") or "", "", c.get("kind") or "",
             int(c.get("sites") or 0), int(c.get("lives") or 0), int(c.get("parses") or 0),
             c.get("spider") or "", now(), c.get("detail") or ""))
        added += cur.rowcount
    con.commit()
    print("子仓入库 +%d" % added)

    rows = con.execute("SELECT id,url FROM child WHERE kind='SINGLE'").fetchall()
    print("待提取站点: %d 个单仓" % len(rows))

    def work(r):
        st, body, ct, ms, err = fetch(r["url"], timeout=args.timeout)
        if not body:
            return r["id"], None, err or "empty"
        try:
            j = parse_config_body(body)
        except Exception as e:
            return r["id"], None, "parse:%s" % str(e)[:60]
        if not isinstance(j, dict) or "sites" not in j:
            return r["id"], None, "no sites"
        return r["id"], j, ""

    okn = 0
    with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
        for cid, j, err in ex.map(work, rows):
            if j is None:
                con.execute("UPDATE child SET detail=? WHERE id=?", (err[:100], cid))
                continue
            for s in (j.get("sites") or []):
                if isinstance(s, dict) and (s.get("api") or "").strip():
                    sid = upsert_site(con, s)
                    con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid, sid))
            con.execute("UPDATE child SET sites_n=?,lives_n=?,parses_n=?,spider=?,bytes=?,last_check=? WHERE id=?",
                        (len(j.get("sites") or []), len(j.get("lives") or []), len(j.get("parses") or []),
                         str(j.get("spider") or ""), 0, now(), cid))
            okn += 1
    con.commit()
    print("提取成功 %d 个单仓；site 表 %d 条" % (okn, con.execute("SELECT COUNT(*) c FROM site").fetchone()["c"]))


def cmd_ingest_uz(args):
    con = db()
    st, body, ct, ms, err = fetch(UZ_URL, timeout=20)
    if not body:
        print("抓取失败:", err); return
    arr = load_json(decode(body))
    con.execute("INSERT OR IGNORE INTO source(url,label,fmt,family,created_at) VALUES(?,?,?,?,?)",
                (UZ_URL, "uz影视 扩展索引 uzAio", "plugin-index", "uz", now()))
    s = con.execute("SELECT id FROM source WHERE url=?", (UZ_URL,)).fetchone()
    con.execute("INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,sites_n,first_seen,status) "
                "VALUES(?,?,?,?,?,?,?,'ACTIVE')",
                (s["id"], UZ_URL, "uzAio 插件索引", "plugin-index", "PLUGIN_INDEX", len(arr), now()))
    cid = con.execute("SELECT id FROM child WHERE source_id=? AND url=?", (s["id"], UZ_URL)).fetchone()["id"]

    vid = 0
    for it in arr:
        t = int(it.get("type") or 0)
        sid = upsert_site(con, {"name": it.get("name"), "api": it.get("api"), "type": t})
        api = it.get("api") or ""
        eng = engine_of(api)
        if t in (100, 101, 200, 300, 400) and re.search(r"\.(js|txt)(\?|$)", api, re.I):
            eng = "js"            # uz 的 .txt 实际是 JS
        elif t == 10:
            eng = "live"
        elif t == 0 and "provide/vod" in api:
            eng = "cms"
        con.execute("UPDATE site SET uz_type=?,uz_version=?,uz_codeid=?,uz_env=?,engine=? WHERE id=?",
                    (t, str(it.get("version") or ""), it.get("codeID") or "",
                     (it.get("env") or "")[:600], eng, sid))
        con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)", (cid, sid))
        if t in (0, 100, 101):
            vid += 1
    con.execute("UPDATE child SET sites_n=? WHERE id=?", (len(arr), cid))
    con.commit()
    print("uz 入库 %d 条；视频源(type 0/100/101) %d 条" % (len(arr), vid))


# ------------------------------------------------------------------ 复检

def bump(con, table, tid, ok, status, ms, kind, result, target_kind):
    r = con.execute("SELECT ok_streak,fail_streak FROM %s WHERE id=?" % table, (tid,)).fetchone()
    oks, fails = r["ok_streak"], r["fail_streak"]
    if ok:
        oks, fails, st, lo = oks + 1, 0, "ACTIVE", now()
    else:
        fails, oks = fails + 1, 0
        st, lo = ("DEAD" if fails >= 3 else "DEGRADED"), None
    con.execute(
        "UPDATE %s SET status=?,ok_streak=?,fail_streak=?,last_check=?,"
        "last_ok=COALESCE(?,last_ok),latency_ms=?,detail=? WHERE id=?" % table,
        (st, oks, fails, now(), lo, ms, result[:200], tid))
    con.execute("INSERT INTO check_log(target_kind,target_id,ts,ok,status,latency_ms,kind,result) "
                "VALUES(?,?,?,?,?,?,?,?)", (target_kind, tid, now(), 1 if ok else 0, status, ms, kind, result[:200]))


def check_child(row, timeout):
    st, body, ct, ms, err = fetch(row["url"], timeout=timeout)
    info = classify(body) if body else {"kind": "FAIL", "detail": err, "sites": 0, "lives": 0, "parses": 0}
    ok = info["kind"] in ("SINGLE", "MULTI", "STOREHOUSE", "PLUGIN_INDEX")
    if info["kind"] == "SINGLE" and not info["sites"]:
        ok, info["detail"] = False, "sites=0"
    res = "%s %s" % (info["kind"], info.get("detail") or ("sites=%d" % info.get("sites", 0)))
    return row["id"], ok, st, ms, info["kind"], res, info


def check_cms(row, timeout):
    api = (row["api"] or "").strip()
    if not api:
        return row["id"], False, 0, 0, "cms", "api 为空", None
    url = api + ("&" if "?" in api else "?") + "ac=list&pg=1"
    st, body, ct, ms, err = fetch(url, timeout=timeout)
    if not body:
        return row["id"], False, st, ms, "cms", "请求失败 " + err, None
    try:
        j = load_json(decode(body))
    except Exception:
        i = classify(body)
        return row["id"], False, st, ms, "cms", "非JSON(%s)%s" % (i["kind"], i.get("detail", "")[:50]), None
    if isinstance(j, dict) and int(j.get("code") or 0) == 1:
        n = len(j.get("list") or [])
        return row["id"], n > 0, st, ms, "cms", "code=1 list=%d total=%s" % (n, j.get("total")), n
    return row["id"], False, st, ms, "cms", "code=%s %s" % (
        (j.get("code") if isinstance(j, dict) else "?"),
        str((j.get("msg") if isinstance(j, dict) else "") or "")[:40]), 0


def check_asset(row, timeout, want):
    st, body, ct, ms, err = fetch(row["api"], timeout=timeout)
    if not body:
        return row["id"], False, st, ms, want, "请求失败 " + err, None
    if want == "jar":
        ok = body[:4] == PK
        return row["id"], ok, st, ms, want, ("PK jar" if ok else "非jar") + " %dB" % len(body), None
    txt = decode(body)
    ok = len(txt) > 200 and ("(" in txt or "function" in txt)
    return row["id"], ok, st, ms, want, "js %dB %s" % (len(body), "ok" if ok else "内容可疑"), None


def check_live(row, timeout):
    st, body, ct, ms, err = fetch(row["api"], timeout=timeout)
    if not body:
        return row["id"], False, st, ms, "live", "请求失败 " + err, None
    txt = decode(body)
    n = txt.count("#EXTINF") or len([x for x in txt.splitlines() if "," in x])
    return row["id"], n > 0, st, ms, "live", "频道≈%d" % n, n


def probe_site(row, timeout):
    """单个站点探活：jar/js 的非独立 HTTP 资产（csp_ 名、相对 drpy 库）直接跳过，避免误标 DEGRADED"""
    e = row["engine"]
    api = (row["api"] or "").strip()
    if e in ("jar", "js") and not re.match(r"^https?://", api, re.I):
        return row["id"], None, 0, 0, e, "跳过：非独立HTTP资产（csp_/相对drpy库）", None
    if e == "cms":
        return check_cms(row, timeout)
    if e in ("jar", "js"):
        return check_asset(row, timeout, e)
    if e == "live":
        return check_live(row, timeout)
    return row["id"], None, 0, 0, e, "跳过：需要执行引擎，无 HTTP 可验", None


def cmd_recheck(args):
    con = db()
    t0 = time.time()
    if args.target == "child":
        rows = con.execute("SELECT id,url,name FROM child WHERE kind!='PLUGIN_INDEX' ORDER BY id").fetchall()
        if args.limit:
            rows = rows[:args.limit]
        print("复检子仓 %d 条" % len(rows))
        with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
            for cid, ok, st, ms, kind, res, info in ex.map(lambda r: check_child(r, args.timeout), rows):
                bump(con, "child", cid, ok, st, ms, kind, res, "child")
                if ok:
                    con.execute("UPDATE child SET sites_n=?,lives_n=?,parses_n=? WHERE id=?",
                                (info.get("sites", 0), info.get("lives", 0), info.get("parses", 0), cid))
        con.commit()
    else:
        q, p = "SELECT id,name,api,engine FROM site WHERE 1=1", []
        if args.engine:
            q += " AND engine=?"; p.append(args.engine)
        if args.video_only:
            q += " AND uz_type IN (0,100,101)"
        if args.only_unknown:
            q += " AND status='UNKNOWN'"
        q += " ORDER BY id"
        rows = con.execute(q, p).fetchall()
        if args.limit:
            rows = rows[:args.limit]
        print("复检站点 %d 条 (engine=%s)" % (len(rows), args.engine or "全部"))

        with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
            for sid, ok, st, ms, kind, res, _ in ex.map(lambda r: probe_site(r, args.timeout), rows):
                if ok is None:
                    con.execute("UPDATE site SET last_check=?,detail=? WHERE id=?", (now(), res, sid))
                else:
                    bump(con, "site", sid, ok, st, ms, kind, res, "site")
        con.commit()
    print("耗时 %.1fs" % (time.time() - t0))
    cmd_stats(args)


def cmd_ingest_multi(args):
    """Phase 1：任意多仓入库。抓根 → 子仓探测 3 次 → 提取单仓站点 → 只复检关联站点"""
    con = db()
    url = (args.url or "").strip()
    if not url:
        print("url 为空")
        return
    label = (args.label or url).strip()
    st, body, ct, ms, err = fetch(url, timeout=args.timeout)
    info = classify(body) if body else {"kind": "FAIL", "detail": err or "empty", "sites": 0}
    root_kind = info.get("kind", "FAIL")
    root_detail = info.get("detail", "")

    con.execute("INSERT OR IGNORE INTO source(url,label,fmt,family,created_at,note) "
                "VALUES(?,?,?,?,?,?)", (url, label, "multi", args.family, now(), "ingest-multi"))
    src = con.execute("SELECT id,label FROM source WHERE url=?", (url,)).fetchone()
    src_id, src_label = src["id"], (src["label"] or label)
    con.commit()

    child_items = []
    root_ok = False
    if body and root_kind in ("MULTI", "STOREHOUSE"):
        try:
            j = parse_config_body(body)
            arr = j.get("urls") if root_kind == "MULTI" else j.get("storeHouse")
            seen = set()
            for n, u in iter_url_items(arr):
                if u in seen:
                    continue
                seen.add(u)
                child_items.append((u, n))
            root_ok = bool(child_items)
        except Exception as e:
            root_detail = "parse:%s" % str(e)[:80]
    elif body and root_kind == "SINGLE":
        child_items.append((url, label))
        root_ok = True

    if not root_ok:
        detail = ("%s %s" % (root_kind, root_detail or err or "无有效子仓"))[:200]
        con.execute("INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,first_seen,status,detail,fail_streak) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (src_id, url, "(多仓入口)", "", "ROOT_FAIL", now(), "DEAD", detail, 3))
        cid = con.execute("SELECT id FROM child WHERE source_id=? AND url=?", (src_id, url)).fetchone()["id"]
        con.execute("UPDATE child SET last_check=?,latency_ms=?,detail=?,status='DEAD',fail_streak=3 WHERE id=?",
                    (now(), ms, detail, cid))
        con.execute("INSERT INTO check_log(target_kind,target_id,ts,ok,status,latency_ms,kind,result) "
                    "VALUES(?,?,?,?,?,?,?,?)", ("child", cid, now(), 0, 0, ms, root_kind, detail))
        con.commit()
        print("ingest-multi 失败: %s -> %s" % (label, detail))
        return

    child_rows = []
    for cu, cn in child_items:
        rf = risk_of(src_label, cn)
        con.execute("INSERT OR IGNORE INTO child(source_id,url,name,fmt,kind,first_seen,status,risk_flags) "
                    "VALUES(?,?,?,?,?,?,?,?)", (src_id, cu, cn, "", "UNKNOWN", now(), "UNKNOWN", rf))
        if rf:
            con.execute("UPDATE child SET risk_flags=CASE WHEN COALESCE(risk_flags,'')='' THEN ? ELSE risk_flags END "
                        "WHERE source_id=? AND url=?", (rf, src_id, cu))
        cid = con.execute("SELECT id FROM child WHERE source_id=? AND url=?", (src_id, cu)).fetchone()["id"]
        child_rows.append((cid, cu, cn))
    con.commit()

    def probe_child(item):
        cid, cu, cn = item
        st2, body2, ct2, ms2, err2 = fetch(cu, timeout=args.timeout)
        inf = classify(body2) if body2 else {"kind": "FAIL", "detail": err2 or "empty", "sites": 0}
        j2 = None
        if body2 and inf.get("kind") in ("SINGLE", "MULTI", "STOREHOUSE"):
            try:
                j2 = parse_config_body(body2)
            except Exception as e:
                inf = {"kind": "JSON_BROKEN", "detail": "parse:%s" % str(e)[:60], "sites": 0}
        return cid, cu, cn, st2, ms2, inf, j2, len(body2 or b"")

    child_ids = []
    with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
        for cid, cu, cn, st2, ms2, inf, j2, blen in ex.map(probe_child, child_rows):
            child_ids.append(cid)
            kind = inf.get("kind", "FAIL")
            if j2 is not None and kind == "SINGLE" and isinstance(j2, dict) and "sites" in j2:
                sites = [s for s in (j2.get("sites") or [])
                         if isinstance(s, dict) and (s.get("api") or "").strip()]
                if sites:
                    for s in sites:
                        site_id = upsert_site(con, s)
                        con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) VALUES(?,?)",
                                    (cid, site_id))
                    bump(con, "child", cid, True, st2, ms2, "SINGLE", "SINGLE sites=%d" % len(sites), "child")
                    con.execute("UPDATE child SET kind='SINGLE',sites_n=?,lives_n=?,parses_n=?,spider=?,bytes=?,"
                                "detail=? WHERE id=?",
                                (len(sites), len(j2.get("lives") or []), len(j2.get("parses") or []),
                                 str(j2.get("spider") or ""), blen, "sites=%d" % len(sites), cid))
                    continue
                res = "SINGLE sites=0"
            elif j2 is not None and kind in ("MULTI", "STOREHOUSE") and isinstance(j2, dict):
                arr = j2.get("urls") if kind == "MULTI" else j2.get("storeHouse")
                n = valid_url_count(arr)
                bump(con, "child", cid, True, st2, ms2, kind, "%s nested=%d" % (kind, n), "child")
                con.execute("UPDATE child SET kind=?,sites_n=?,bytes=?,detail=? WHERE id=?",
                            (kind, n, blen, "nested multi=%d" % n, cid))
                continue
            else:
                res = "%s %s" % (kind, str(inf.get("detail") or "")[:160])

            bump(con, "child", cid, False, st2, ms2, kind, res, "child")
            con.execute("UPDATE child SET kind=?,bytes=?,detail=? WHERE id=?", (kind, blen, res[:190], cid))
            for _ in range(2):
                time.sleep(0.2)
                st3, body3, ct3, ms3, err3 = fetch(cu, timeout=args.timeout)
                inf3 = classify(body3) if body3 else {"kind": "FAIL", "detail": err3 or "empty"}
                k3 = inf3.get("kind", "FAIL")
                r3 = "%s %s" % (k3, str(inf3.get("detail") or "")[:160])
                bump(con, "child", cid, False, st3, ms3, k3, r3, "child")
                con.execute("UPDATE child SET kind=?,detail=? WHERE id=?", (k3, r3[:190], cid))
    con.commit()

    # 只复检本次关联子仓涉及的站点
    site_rows = []
    for i in range(0, len(child_ids), 500):
        chunk = child_ids[i:i + 500]
        q = ("SELECT DISTINCT s.id,s.name,s.api,s.engine FROM site s "
             "JOIN child_site cs ON cs.site_id=s.id WHERE cs.child_id IN (%s)" % ",".join("?" * len(chunk)))
        site_rows.extend(con.execute(q, chunk).fetchall())

    if site_rows and not getattr(args, "skip_sites", False):
        with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
            for site_id, ok, st4, ms4, kind, res, _ in ex.map(
                    lambda r: probe_site(r, args.timeout), site_rows):
                if ok is None:
                    con.execute("UPDATE site SET last_check=?,detail=? WHERE id=?", (now(), res[:200], site_id))
                else:
                    bump(con, "site", site_id, ok, st4, ms4, kind, res, "site")
        con.commit()

    print("ingest-multi 完成: source=%s(%d) 子仓=%d 关联站点=%d 风险=%s" % (
        src_label, src_id, len(child_ids), len(site_rows),
        ",".join(sorted({risk_of(src_label, cn) for _, _, cn in child_rows if risk_of(src_label, cn)})) or "-"))
    cmd_stats(args)


# ------------------------------------------------------------------ 发布

def cmd_publish(args):
    con = db()
    os.makedirs(DIST, exist_ok=True)
    rows = con.execute("SELECT url,name,sites_n FROM child WHERE kind='SINGLE' AND status='ACTIVE' "
                       "AND sites_n>=? AND COALESCE(risk_flags,'')='' ORDER BY sites_n DESC",
                       (args.min_sites,)).fetchall()
    out = {"urls": [{"url": r["url"], "name": "[%d站] %s" % (r["sites_n"], (r["name"] or r["url"])[:30])}
                    for r in rows]}
    json.dump(out, open(os.path.join(DIST, "tvbox.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    uz = con.execute("SELECT name,api,engine,uz_type,uz_version,status FROM site "
                     "WHERE uz_type IN (0,100,101) ORDER BY uz_type,name").fetchall()
    json.dump([dict(r) for r in uz], open(os.path.join(DIST, "uz-video.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    mirrors = {}
    for r in rows:
        m = mirror_of(r["url"])
        mirrors[m] = mirrors.get(m, 0) + 1
    json.dump({"generated": now(),
               "multi_repo": {"file": "tvbox.json", "count": len(out["urls"]),
                              "policy": "仅 status=ACTIVE 且 sites>=%d，连续 3 次失败剔除，排除风险标记" % args.min_sites,
                              "mirrors": dict(sorted(mirrors.items(), key=lambda x: (-x[1], x[0])))},
               "uz_video": {"file": "uz-video.json", "count": len(uz)}},
              open(os.path.join(DIST, "index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print("tvbox.json %d 条 / uz-video.json %d 条 -> %s" % (len(out["urls"]), len(uz), DIST))


# ------------------------------------------------------------------ 统计

def cmd_stats(_):
    con = db()
    q = lambda s: con.execute(s).fetchall()
    print("\n=== 库存 ===")
    for r in q("SELECT 'source' t,COUNT(*) c FROM source UNION ALL SELECT 'child',COUNT(*) FROM child "
               "UNION ALL SELECT 'site',COUNT(*) FROM site UNION ALL SELECT 'check_log',COUNT(*) FROM check_log"):
        print("  %-10s %d" % (r["t"], r["c"]))
    print("=== 子仓状态 ===")
    for r in q("SELECT status,COUNT(*) c FROM child GROUP BY status ORDER BY c DESC"):
        print("  %-9s %d" % (r["status"], r["c"]))
    print("=== 站点 引擎/状态 ===")
    for r in q("SELECT engine,status,COUNT(*) c FROM site GROUP BY engine,status ORDER BY engine,c DESC"):
        print("  %-6s %-9s %d" % (r["engine"], r["status"], r["c"]))
    print("=== uz 视频源 ===")
    for r in q("SELECT uz_type,COUNT(*) c FROM site WHERE uz_type IS NOT NULL GROUP BY uz_type ORDER BY uz_type"):
        print("  type=%-4s %d" % (r["uz_type"], r["c"]))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("init", "ingest", "ingest-uz", "ingest-multi", "recheck", "publish", "stats"):
        sp = sub.add_parser(name)
        sp.add_argument("--timeout", type=int, default=8)
        sp.add_argument("--conc", type=int, default=24)
        sp.add_argument("--limit", type=int, default=0)
        sp.add_argument("--target", default="child", choices=["child", "site"])
        sp.add_argument("--engine", default="")
        sp.add_argument("--video-only", action="store_true")
        sp.add_argument("--only-unknown", action="store_true")
        sp.add_argument("--min-sites", type=int, default=5)
        if name == "ingest-multi":
            sp.add_argument("--url", required=True)
            sp.add_argument("--label", default="")
            sp.add_argument("--family", default="tvbox")
            sp.add_argument("--skip-sites", action="store_true")
    args = ap.parse_args()
    {"init": cmd_init, "ingest": cmd_ingest, "ingest-uz": cmd_ingest_uz,
     "ingest-multi": cmd_ingest_multi, "recheck": cmd_recheck,
     "publish": cmd_publish, "stats": cmd_stats}[args.cmd](args)


if __name__ == "__main__":
    main()


