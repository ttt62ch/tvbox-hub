#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tvbox.py —— TVBox / 影视仓 / uz影视 数据源库与复检工具（单文件，纯标准库）

  init                 建库
  ingest               191 条子仓入库 + 抓取各单仓的站点表
  ingest-uz            uzAio.json 作为独立数据源入库，标出视频源
  ingest-multi         任意多仓 URL 入库：抓根→子仓探测 3 次→提取站点→只复检新子仓关联站点
  recheck --target child|site [--engine cms] [--video-only] [--limit N]
  probe-due            按 probe_task 优先级复检到期站点/子仓（Phase 3 调度）
  dedupe-report        输出去重报表：raw/unique/duplicate/来源边际收益/重叠矩阵
  import-l3            导入 ADB/客户端回填的 runtime_ok / play_ok 结果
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
import collections
import concurrent.futures as cf
import hashlib
import json
import os
import re
import sqlite3
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.environ.get("TVBOX_DB") or os.path.join(ROOT, "data", "tvbox.db")
DIST = os.path.join(ROOT, "dist")
UA = "okhttp/3.15"
TZ = timezone(timedelta(hours=8))
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
UZ_URL = "https://cdn.jsdelivr.net/gh/ouhaibo1980/uzVideo-extensions@main/uzAio.json"

# Phase 2：URL 规范化时剔除的跟踪参数（不影响资源身份）
TRACK_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "spm", "from", "ref", "referrer", "share", "_t", "timestamp", "ts",
    "fbclid", "gclid", "yclid", "mc_cid", "mc_eid",
}

# Phase 3：per-host 并发 / 熔断
HOST_CONC = max(1, int(os.environ.get("TVBOX_HOST_CONC", "3") or 3))
HOST_FAIL_LIMIT = 5
HOST_COOLDOWN = 600
_HOST_LOCK = threading.Lock()
_HOST_SEMS = {}
_HOST_STATE = {}   # host -> [fail_count, cooldown_until]


def _host_of(url):
    try:
        return (urllib.parse.urlsplit(ascii_url(url)).hostname or "").lower()
    except Exception:
        return ""


def _host_sem(host):
    if not host:
        return None
    with _HOST_LOCK:
        sem = _HOST_SEMS.get(host)
        if sem is None:
            sem = _HOST_SEMS[host] = threading.Semaphore(HOST_CONC)
        return sem


def _host_fail(host):
    if not host:
        return
    with _HOST_LOCK:
        st = _HOST_STATE.setdefault(host, [0, 0.0])
        st[0] += 1
        if st[0] >= HOST_FAIL_LIMIT:
            st[0] = 0
            st[1] = time.time() + HOST_COOLDOWN


def _host_ok(host):
    if host:
        with _HOST_LOCK:
            _HOST_STATE.pop(host, None)


def _host_cooldown_left(host):
    if not host:
        return 0
    with _HOST_LOCK:
        st = _HOST_STATE.get(host)
        return max(0, int(st[1] - time.time())) if st else 0


def _host_cooldown(host, seconds):
    if not host:
        return
    with _HOST_LOCK:
        st = _HOST_STATE.setdefault(host, [0, 0.0])
        st[1] = max(st[1], time.time() + max(1, int(seconds)))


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
    host = _host_of(url)
    left = _host_cooldown_left(host)
    if left > 0:
        return 0, b"", "", 0, "host 熔断冷却中 %ds" % left
    sem = _host_sem(host)
    if sem:
        sem.acquire()
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
                body = r.read()
                _host_ok(host)
                return r.status, body, r.headers.get("Content-Type", ""), int((time.time() - t0) * 1000), ""
        except urllib.error.HTTPError as e:
            try:
                body = e.read()
            except Exception:
                body = b""
            if e.code == 429:
                ra = e.headers.get("Retry-After") if e.headers else None
                try:
                    secs = int(str(ra).strip()) if ra else 60
                except Exception:
                    secs = 60
                _host_cooldown(host, secs)
            elif e.code >= 500:
                _host_fail(host)
            return e.code, body, "", int((time.time() - t0) * 1000), "HTTP %s" % e.code
        except Exception as e:
            _host_fail(host)
            return 0, b"", "", int((time.time() - t0) * 1000), "%s: %s" % (type(e).__name__, str(e)[:70])
    finally:
        if sem:
            sem.release()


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


def canonical_url(u):
    """Phase 2 URL 规范化：小写 scheme/host、IDNA、默认端口、路径编码统一、去跟踪参数、去 fragment/尾斜杠"""
    u = (u or "").strip()
    if not u:
        return ""
    if not re.match(r"^https?://", u, re.I):
        return u
    try:
        p = urllib.parse.urlsplit(u)
        scheme = p.scheme.lower()
        host = (p.hostname or "").lower()
        if host:
            try:
                host = host.encode("idna").decode("ascii")
            except Exception:
                pass
        port = p.port
        netloc = host
        if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
            netloc = "%s:%d" % (host, port)
        path = re.sub(r"/+", "/", p.path or "/")
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        path = urllib.parse.quote(path, safe="/:@!$&'()*+,;=-._~%")
        path = re.sub(r"%[0-9a-fA-F]{2}", lambda m: m.group(0).upper(), path)
        q = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
        q = [(k, v) for k, v in q if k.lower() not in TRACK_PARAMS]
        q.sort(key=lambda kv: (kv[0].lower(), kv[1]))
        query = urllib.parse.urlencode(q, doseq=True)
        return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    except Exception:
        return u


def canonical_ext(ext):
    if ext is None:
        return ""
    if isinstance(ext, (dict, list)):
        return json.dumps(ext, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    s = str(ext).strip()
    if s.lower() in ("null", "undefined", "none", "[]", "{}"):
        return ""
    if s.startswith(("{", "[")):
        try:
            return json.dumps(json.loads(s), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except Exception:
            pass
    if re.match(r"^https?://", s, re.I):
        return canonical_url(s)
    return s


def sig_v2_of(api, ext):
    """Phase 2 身份：engine + canonical_api + spider_key + ext 变体；返回 (sig_v2, canonical_api, spider_key, canonical_ext)"""
    api_c = canonical_url((api or "").strip())
    eng = engine_of(api_c or api)
    spider_key = api_c if api_c.startswith(("csp_", "py_")) else ""
    ext_c = canonical_ext(ext)
    raw = "|".join([eng, api_c, spider_key, ext_c])
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16], api_c, spider_key, ext_c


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
  risk_flags TEXT DEFAULT '',
  sig_v2 TEXT, canonical_api TEXT, spider_key TEXT, content_hash TEXT, content_cluster TEXT,
  runtime_ok INT DEFAULT 0, play_ok INT DEFAULT 0, runtime_at TEXT, play_at TEXT, runtime_detail TEXT,
  score INT DEFAULT 0,
  verdict_l2 TEXT, verdict_l3 TEXT, verdict_l4 TEXT, verdict_at TEXT,
  last_success_at TEXT, last_fail_at TEXT, confidence REAL DEFAULT 0,
  source_count INT DEFAULT 0, independent INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS carrier(
  carrier_key TEXT PRIMARY KEY, kind TEXT, url TEXT, verdict TEXT, detail TEXT,
  last_check TEXT, fail_streak INT DEFAULT 0, sites_n INT DEFAULT 0, classes_n INT DEFAULT 0,
  md5_ok INT, fp TEXT);
CREATE TABLE IF NOT EXISTS asset(
  origin_url TEXT PRIMARY KEY, mirror_url TEXT, kind TEXT, sha256 TEXT, md5 TEXT,
  size INT, status TEXT DEFAULT 'UNKNOWN', last_check TEXT, detail TEXT, local_path TEXT);
CREATE TABLE IF NOT EXISTS child_site(child_id INT, site_id INT, PRIMARY KEY(child_id, site_id));
CREATE TABLE IF NOT EXISTS check_log(
  id INTEGER PRIMARY KEY, target_kind TEXT, target_id INT, ts TEXT,
  ok INT, status INT, latency_ms INT, kind TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS site_alias(
  alias TEXT PRIMARY KEY, site_id INT, kind TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS probe_task(
  id INTEGER PRIMARY KEY, target_kind TEXT, target_id INT, due_at TEXT,
  priority INT DEFAULT 3, reason TEXT, created_at TEXT, done_at TEXT,
  UNIQUE(target_kind, target_id));
CREATE TABLE IF NOT EXISTS content_cluster(
  cluster_id TEXT PRIMARY KEY, sample TEXT, sites_n INT DEFAULT 0, updated_at TEXT);
CREATE INDEX IF NOT EXISTS ix_log ON check_log(target_kind, target_id, ts);
CREATE INDEX IF NOT EXISTS ix_site_engine ON site(engine);
CREATE INDEX IF NOT EXISTS ix_site_sigv2 ON site(sig_v2);
CREATE INDEX IF NOT EXISTS ix_probe_due ON probe_task(due_at, priority);
"""


def add_alias(con, alias, site_id, kind="api"):
    if not alias or not site_id:
        return
    try:
        con.execute("INSERT OR IGNORE INTO site_alias(alias,site_id,kind,created_at) VALUES(?,?,?,?)",
                    (alias, site_id, kind, now()))
    except Exception:
        pass


def ensure_columns(con):
    """兼容旧库：补 Phase 1/2 新增列与表（只加不删），并回填 sig_v2 身份"""
    try:
        cols = lambda t: {r[1] for r in con.execute("PRAGMA table_info(%s)" % t)}
        if "risk_flags" not in cols("child"):
            con.execute("ALTER TABLE child ADD COLUMN risk_flags TEXT DEFAULT ''")
        for col, typ in (("risk_flags", "TEXT DEFAULT ''"), ("sig_v2", "TEXT"),
                         ("canonical_api", "TEXT"), ("spider_key", "TEXT"),
                         ("content_hash", "TEXT"), ("content_cluster", "TEXT"),
                         ("runtime_ok", "INT DEFAULT 0"), ("play_ok", "INT DEFAULT 0"),
                         ("runtime_at", "TEXT"), ("play_at", "TEXT"),
                         ("runtime_detail", "TEXT"), ("score", "INT DEFAULT 0"),
                         ("verdict_l2", "TEXT"), ("verdict_l3", "TEXT"), ("verdict_l4", "TEXT"),
                         ("verdict_at", "TEXT"), ("last_success_at", "TEXT"), ("last_fail_at", "TEXT"),
                         ("confidence", "REAL DEFAULT 0"), ("source_count", "INT DEFAULT 0"),
                         ("independent", "INT DEFAULT 0")):
            if col not in cols("site"):
                con.execute("ALTER TABLE site ADD COLUMN %s %s" % (col, typ))
        con.executescript("""
CREATE TABLE IF NOT EXISTS carrier(
  carrier_key TEXT PRIMARY KEY, kind TEXT, url TEXT, verdict TEXT, detail TEXT,
  last_check TEXT, fail_streak INT DEFAULT 0, sites_n INT DEFAULT 0, classes_n INT DEFAULT 0,
  md5_ok INT, fp TEXT);
CREATE TABLE IF NOT EXISTS asset(
  origin_url TEXT PRIMARY KEY, mirror_url TEXT, kind TEXT, sha256 TEXT, md5 TEXT,
  size INT, status TEXT DEFAULT 'UNKNOWN', last_check TEXT, detail TEXT, local_path TEXT);
CREATE TABLE IF NOT EXISTS site_alias(
  alias TEXT PRIMARY KEY, site_id INT, kind TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS probe_task(
  id INTEGER PRIMARY KEY, target_kind TEXT, target_id INT, due_at TEXT,
  priority INT DEFAULT 3, reason TEXT, created_at TEXT, done_at TEXT,
  UNIQUE(target_kind, target_id));
CREATE TABLE IF NOT EXISTS content_cluster(
  cluster_id TEXT PRIMARY KEY, sample TEXT, sites_n INT DEFAULT 0, updated_at TEXT);
CREATE INDEX IF NOT EXISTS ix_site_sigv2 ON site(sig_v2);
CREATE INDEX IF NOT EXISTS ix_probe_due ON probe_task(due_at, priority);
""")
        todo = con.execute("SELECT id,sig,api,ext FROM site "
                           "WHERE sig_v2 IS NULL OR sig_v2='' OR canonical_api IS NULL").fetchall()
        if todo:
            for r in todo:
                sv2, api_c, sk, ext_c = sig_v2_of(r["api"], r["ext"])
                con.execute("UPDATE site SET sig_v2=?,canonical_api=?,spider_key=?,engine=? WHERE id=?",
                            (sv2, api_c, sk, engine_of(api_c or r["api"]), r["id"]))
                if api_c:
                    add_alias(con, "api:%s|%s" % (api_c, ext_c), r["id"], "canonical_api")
                if r["sig"]:
                    add_alias(con, "sig:" + r["sig"], r["id"], "old_sig")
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
    api = (s.get("api") or "").strip()
    ext = s.get("ext")
    ext_s = ext if isinstance(ext, str) else json.dumps(ext, ensure_ascii=False)
    sig = sig_of(api, ext_s)
    sv2, api_c, spider_key, ext_c = sig_v2_of(api, ext_s)
    api_alias = "api:%s|%s" % (api_c, ext_c) if api_c else ""
    row = con.execute("SELECT id FROM site WHERE sig=?", (sig,)).fetchone()
    if not row:
        row = con.execute("SELECT id FROM site WHERE sig_v2=?", (sv2,)).fetchone()
    if not row and api_alias:
        a = con.execute("SELECT site_id FROM site_alias WHERE alias=?", (api_alias,)).fetchone()
        if a:
            row = con.execute("SELECT id FROM site WHERE id=?", (a["site_id"],)).fetchone()
    if row:
        con.execute("UPDATE site SET name=?,type=?,engine=?,searchable=?,quicksearch=?,"
                    "sig_v2=COALESCE(NULLIF(sig_v2,''),?),canonical_api=?,spider_key=? WHERE id=?",
                    (s.get("name") or "", type_int(s.get("type")), engine_of(api_c or api),
                     int(s.get("searchable") or 0), int(s.get("quickSearch") or 0),
                     sv2, api_c, spider_key, row["id"]))
        if api_alias:
            add_alias(con, api_alias, row["id"], "canonical_api")
        return row["id"]
    cur = con.execute(
        "INSERT INTO site(sig,sig_v2,canonical_api,spider_key,name,api,ext,type,engine,searchable,quicksearch,first_seen,status) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'UNKNOWN')",
        (sig, sv2, api_c, spider_key, s.get("name") or "", api, ext_s, type_int(s.get("type")),
         engine_of(api_c or api), int(s.get("searchable") or 0), int(s.get("quickSearch") or 0), now()))
    sid = cur.lastrowid
    if api_alias:
        add_alias(con, api_alias, sid, "canonical_api")
    add_alias(con, "sig:" + sig, sid, "old_sig")
    try:
        con.execute("INSERT OR IGNORE INTO probe_task(target_kind,target_id,due_at,priority,reason,created_at) "
                    "VALUES('site',?,?,0,'new',?)", (sid, now(), now()))
    except Exception:
        pass
    return sid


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

def bump(con, table, tid, ok, status, ms, kind, result, target_kind, transient=False):
    """状态机 v2：429 不计 fail；瞬时失败不计 fail；DEAD 恢复先 DEGRADED，连续 2 次成功才 ACTIVE"""
    r = con.execute("SELECT status,ok_streak,fail_streak FROM %s WHERE id=?" % table, (tid,)).fetchone()
    old = (r["status"] or "UNKNOWN") if r else "UNKNOWN"
    oks, fails = (r["ok_streak"] or 0, r["fail_streak"] or 0) if r else (0, 0)
    ts = now()
    if status == 429:
        con.execute("UPDATE %s SET last_check=?,detail=? WHERE id=?" % table,
                    (ts, ("429 限流，不计失败：" + result)[:200], tid))
        con.execute("INSERT INTO check_log(target_kind,target_id,ts,ok,status,latency_ms,kind,result) "
                    "VALUES(?,?,?,?,?,?,?,?)", (target_kind, tid, ts, 0, status, ms, kind, result[:200]))
        return
    if transient and not ok:
        con.execute("UPDATE %s SET last_check=?,detail=? WHERE id=?" % table,
                    (ts, ("瞬时失败，不计失败：" + result)[:200], tid))
        con.execute("INSERT INTO check_log(target_kind,target_id,ts,ok,status,latency_ms,kind,result) "
                    "VALUES(?,?,?,?,?,?,?,?)", (target_kind, tid, ts, 0, status, ms, kind, result[:200]))
        return
    if ok:
        if old == "DEAD":
            if oks >= 1:
                st, oks, fails, lo = "ACTIVE", oks + 1, 0, ts
            else:
                st, oks, fails, lo = "DEGRADED", 1, 0, ts
        else:
            st, oks, fails, lo = "ACTIVE", oks + 1, 0, ts
    else:
        fails, oks = fails + 1, 0
        st, lo = ("DEAD" if fails >= 3 else "DEGRADED"), None
    con.execute(
        "UPDATE %s SET status=?,ok_streak=?,fail_streak=?,last_check=?,"
        "last_ok=COALESCE(?,last_ok),latency_ms=?,detail=? WHERE id=?" % table,
        (st, oks, fails, ts, lo, ms, result[:200], tid))
    con.execute("INSERT INTO check_log(target_kind,target_id,ts,ok,status,latency_ms,kind,result) "
                "VALUES(?,?,?,?,?,?,?,?)", (target_kind, tid, ts, 1 if ok else 0, status, ms, kind, result[:200]))
    if table == "site":
        if ok:
            con.execute("UPDATE site SET last_success_at=?, confidence=MIN(1.0, COALESCE(confidence,0)+0.15) WHERE id=?",
                        (ts, tid))
        else:
            con.execute("UPDATE site SET last_fail_at=?, confidence=MAX(0.0, COALESCE(confidence,0)-0.25) WHERE id=?",
                        (ts, tid))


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
        sample = [(x.get("vod_id"), x.get("vod_name")) for x in (j.get("list") or [])[:5]
                  if isinstance(x, dict)]
        fp = hashlib.md5(json.dumps(sample, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        return row["id"], n > 0, st, ms, "cms", "code=1 list=%d total=%s" % (n, j.get("total")), {"fp": fp, "n": n}
    return row["id"], False, st, ms, "cms", "code=%s %s" % (
        (j.get("code") if isinstance(j, dict) else "?"),
        str((j.get("msg") if isinstance(j, dict) else "") or "")[:40]), 0


def check_asset(row, timeout, want):
    st, body, ct, ms, err = fetch(row["api"], timeout=timeout)
    if not body:
        return row["id"], False, st, ms, want, "请求失败 " + err, None
    fp = hashlib.sha256(body).hexdigest()[:16]
    if want == "jar":
        ok = body[:4] == PK
        return row["id"], ok, st, ms, want, ("PK jar" if ok else "非jar") + " %dB" % len(body), {"fp": fp}
    txt = decode(body)
    ok = len(txt) > 200 and ("(" in txt or "function" in txt)
    return row["id"], ok, st, ms, want, "js %dB %s" % (len(body), "ok" if ok else "内容可疑"), {"fp": fp}


def check_live(row, timeout):
    st, body, ct, ms, err = fetch(row["api"], timeout=timeout)
    if not body:
        return row["id"], False, st, ms, "live", "请求失败 " + err, None
    txt = decode(body)
    n = txt.count("#EXTINF") or len([x for x in txt.splitlines() if "," in x])
    fp = hashlib.md5(("\n".join(x for x in txt.splitlines() if "#EXTINF" in x or "," in x)[:4000]).encode("utf-8")).hexdigest()[:16]
    return row["id"], n > 0, st, ms, "live", "频道≈%d" % n, {"fp": fp, "n": n}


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


PRIORITY = {"UNKNOWN": 0, "DEGRADED": 1, "ACTIVE": 3, "DEAD": 5}
DUE_HOURS = {"UNKNOWN": 0, "DEGRADED": 2, "ACTIVE": 24, "DEAD": 72}


def schedule_probe(con, kind, tid, status="UNKNOWN", reason="auto"):
    hrs = DUE_HOURS.get(status, 24)
    due = (datetime.now(TZ) + timedelta(hours=hrs)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        con.execute("INSERT OR REPLACE INTO probe_task(target_kind,target_id,due_at,priority,reason,created_at,done_at) "
                    "VALUES(?,?,?,?,?,?,NULL)",
                    (kind, tid, due, PRIORITY.get(status, 3), reason, now()))
    except Exception:
        pass


def cmd_probe_due(args):
    """按 probe_task 优先级复检到期目标；新站立即、DEGRADED 2h、ACTIVE 24h、DEAD 72h"""
    con = db()
    kind = getattr(args, "kind", "site") or "site"
    # 补齐缺少调度任务的站点/子仓；非 HTTP 的 jar/js 无独立地址，不进入 HTTP 复检队列
    for r in con.execute("SELECT s.id,s.status,s.engine,s.api FROM site s LEFT JOIN probe_task t "
                         "ON t.target_kind='site' AND t.target_id=s.id WHERE t.target_id IS NULL").fetchall():
        if r["engine"] in ("jar", "js") and not (r["api"] or "").startswith(("http://", "https://")):
            continue
        schedule_probe(con, "site", r["id"], r["status"] or "UNKNOWN", "backfill")
    for r in con.execute("SELECT c.id,c.status FROM child c LEFT JOIN probe_task t "
                         "ON t.target_kind='child' AND t.target_id=c.id WHERE t.target_id IS NULL").fetchall():
        schedule_probe(con, "child", r["id"], r["status"] or "UNKNOWN", "backfill")
    con.commit()
    lim = int(getattr(args, "limit", 0) or 200)
    q = ("SELECT target_kind,target_id FROM probe_task WHERE done_at IS NULL AND due_at<=? "
         "AND (?='all' OR target_kind=?) ORDER BY priority,due_at LIMIT ?")
    tasks = con.execute(q, (now(), kind, kind, lim)).fetchall()
    sites = [t["target_id"] for t in tasks if t["target_kind"] == "site"]
    childs = [t["target_id"] for t in tasks if t["target_kind"] == "child"]
    done = 0
    if sites:
        rows = []
        for i in range(0, len(sites), 400):
            ch = sites[i:i + 400]
            rows += con.execute("SELECT id,name,api,engine FROM site WHERE id IN (%s)" % ",".join("?" * len(ch)), ch).fetchall()
        with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
            for sid, ok, st, ms, k, res, info in ex.map(lambda r: probe_site(r, args.timeout), rows):
                if ok is None:
                    con.execute("UPDATE site SET last_check=?,detail=? WHERE id=?", (now(), res[:200], sid))
                    newst = con.execute("SELECT status FROM site WHERE id=?", (sid,)).fetchone()["status"]
                else:
                    bump(con, "site", sid, ok, st, ms, k, res, "site")
                    if ok and isinstance(info, dict) and info.get("fp"):
                        con.execute("UPDATE site SET content_hash=? WHERE id=?", (info["fp"], sid))
                    newst = con.execute("SELECT status FROM site WHERE id=?", (sid,)).fetchone()["status"]
                con.execute("UPDATE probe_task SET done_at=? WHERE target_kind='site' AND target_id=?", (now(), sid))
                schedule_probe(con, "site", sid, newst or "UNKNOWN", "due")
                done += 1
        con.commit()
    if childs:
        rows = []
        for i in range(0, len(childs), 400):
            ch = childs[i:i + 400]
            rows += con.execute("SELECT id,url,name FROM child WHERE id IN (%s)" % ",".join("?" * len(ch)), ch).fetchall()
        with cf.ThreadPoolExecutor(max_workers=args.conc) as ex:
            for cid, ok, st, ms, k, res, info in ex.map(lambda r: check_child(r, args.timeout), rows):
                bump(con, "child", cid, ok, st, ms, k, res, "child")
                if ok:
                    con.execute("UPDATE child SET sites_n=?,lives_n=?,parses_n=? WHERE id=?",
                                (info.get("sites", 0), info.get("lives", 0), info.get("parses", 0), cid))
                newst = con.execute("SELECT status FROM child WHERE id=?", (cid,)).fetchone()["status"]
                con.execute("UPDATE probe_task SET done_at=? WHERE target_kind='child' AND target_id=?", (now(), cid))
                schedule_probe(con, "child", cid, newst or "UNKNOWN", "due")
                done += 1
        con.commit()
    print("probe-due: 到期任务 %d，完成 %d" % (len(tasks), done))


def refresh_clusters(con):
    """按 content_hash 归并同内容站点（CMS 样本/jar/js 字节哈希）"""
    try:
        con.execute("DELETE FROM content_cluster")
        rows = con.execute("SELECT content_hash,COUNT(*) c,MIN(name) sample FROM site "
                           "WHERE content_hash IS NOT NULL AND content_hash!='' "
                           "GROUP BY content_hash HAVING c>=2").fetchall()
        for r in rows:
            con.execute("INSERT INTO content_cluster(cluster_id,sample,sites_n,updated_at) VALUES(?,?,?,?)",
                        (r["content_hash"], r["sample"] or "", r["c"], now()))
        con.execute("UPDATE site SET content_cluster=NULL WHERE content_cluster IS NOT NULL")
        con.execute("UPDATE site SET content_cluster=content_hash WHERE content_hash IN "
                    "(SELECT cluster_id FROM content_cluster)")
        con.commit()
    except Exception:
        pass


def cmd_dedupe_report(args):
    con = db()
    refresh_clusters(con)
    raw = con.execute("SELECT COUNT(*) c FROM child_site").fetchone()["c"]
    sites = con.execute("SELECT COUNT(*) c FROM site").fetchone()["c"]
    v2 = con.execute("SELECT COUNT(DISTINCT sig_v2) c FROM site WHERE sig_v2 IS NOT NULL AND sig_v2!=''").fetchone()["c"]
    rows = con.execute(
        "SELECT so.id,so.label,so.url,COUNT(*) refs,COUNT(DISTINCT cs.site_id) uniq,"
        "COUNT(DISTINCT si.sig_v2) uniq_v2 "
        "FROM child_site cs JOIN child ch ON ch.id=cs.child_id JOIN source so ON so.id=ch.source_id "
        "JOIN site si ON si.id=cs.site_id GROUP BY so.id ORDER BY refs DESC").fetchall()
    srcmap = collections.defaultdict(set)
    for r in con.execute("SELECT cs.site_id,ch.source_id FROM child_site cs JOIN child ch ON ch.id=cs.child_id"):
        srcmap[r["site_id"]].add(r["source_id"])
    netnew = collections.defaultdict(int)
    for sid, srcs in srcmap.items():
        if len(srcs) == 1:
            netnew[next(iter(srcs))] += 1
    topn = int(getattr(args, "top", 0) or 15)
    srcs = []
    sets = {}
    for r in rows:
        sets[r["id"]] = {x["site_id"] for x in con.execute(
            "SELECT DISTINCT cs.site_id FROM child_site cs JOIN child ch ON ch.id=cs.child_id WHERE ch.source_id=?",
            (r["id"],))}
        srcs.append({"source_id": r["id"], "label": r["label"], "url": r["url"],
                     "refs": r["refs"], "unique_sites": r["uniq"], "unique_sig_v2": r["uniq_v2"],
                     "net_new_sites": netnew.get(r["id"], 0),
                     "marginal_yield": round(netnew.get(r["id"], 0) / r["refs"], 3) if r["refs"] else 0})
    pairs = []
    tops = rows[:topn]
    for i in range(len(tops)):
        for j in range(i + 1, len(tops)):
            a, b = sets[tops[i]["id"]], sets[tops[j]["id"]]
            inter = len(a & b)
            if inter:
                pairs.append({"a": tops[i]["label"], "b": tops[j]["label"], "overlap": inter,
                              "jaccard": round(inter / max(1, len(a | b)), 3)})
    pairs.sort(key=lambda x: -x["overlap"])
    out = {"generated": now(), "raw_refs": raw, "unique_sites": sites, "unique_sig_v2": v2,
           "duplicate_refs": max(0, raw - sites),
           "duplicate_ratio": round(max(0, raw - sites) / raw, 4) if raw else 0,
           "content_clusters": con.execute("SELECT COUNT(*) c FROM content_cluster").fetchone()["c"],
           "clustered_sites": con.execute("SELECT COALESCE(SUM(sites_n),0) c FROM content_cluster").fetchone()["c"],
           "sources": srcs, "top_overlap": pairs[:30]}
    if getattr(args, "json", False):
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print("raw_refs=%d unique_sites=%d unique_sig_v2=%d duplicate_ratio=%.1f%%" % (
            raw, sites, v2, out["duplicate_ratio"] * 100))
        print("Top 来源边际收益:")
        for x in srcs[:topn]:
            print("  %-32s refs=%-5d uniq=%-5d net_new=%-5d yield=%.2f" % (
                (x["label"] or x["url"] or "")[:32], x["refs"], x["unique_sites"],
                x["net_new_sites"], x["marginal_yield"]))
        if pairs:
            print("Top 重叠:")
            for p in pairs[:10]:
                print("  %-24s ∩ %-24s = %d (jaccard %.2f)" % (
                    (p["a"] or "")[:24], (p["b"] or "")[:24], p["overlap"], p["jaccard"]))
    if getattr(args, "out", ""):
        json.dump(out, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("写出:", args.out)


def cmd_merge_duplicates(args):
    """合并同 sig_v2 的重复站点；默认 dry-run，--apply 才写库"""
    con = db()
    groups = con.execute(
        "SELECT sig_v2, GROUP_CONCAT(id) ids FROM site WHERE sig_v2 IS NOT NULL AND sig_v2!='' "
        "GROUP BY sig_v2 HAVING COUNT(*)>1").fetchall()
    vrank = {"OK": 0, "WARN": 1, "FAIL": 2, "DEAD": 3}
    srank = {"ACTIVE": 0, "DEGRADED": 1, "UNKNOWN": 2, "DEAD": 3}
    pairs = []
    for g in groups:
        ids = [int(x) for x in g["ids"].split(",") if x]
        rows = con.execute("SELECT id,verdict,status FROM site WHERE id IN (%s)" % ",".join("?" * len(ids)), ids).fetchall()
        rows = sorted(rows, key=lambda r: (vrank.get(r["verdict"], 9), srank.get(r["status"], 9), r["id"]))
        keep = rows[0]["id"]
        for r in rows[1:]:
            pairs.append((keep, r["id"]))
    print("merge-duplicates: groups=%d pairs=%d apply=%s" % (len(groups), len(pairs), bool(args.apply)))
    if not args.apply or not pairs:
        return
    for keep, dup in pairs:
        con.execute("INSERT OR IGNORE INTO child_site(child_id,site_id) SELECT child_id,? FROM child_site WHERE site_id=?", (keep, dup))
        con.execute("DELETE FROM child_site WHERE site_id=?", (dup,))
        con.execute("UPDATE site_alias SET site_id=? WHERE site_id=?", (keep, dup))
        con.execute("DELETE FROM probe_task WHERE target_kind='site' AND target_id=?", (dup,))
        con.execute("DELETE FROM site WHERE id=?", (dup,))
    con.commit()
    print("merge-duplicates: merged=%d" % len(pairs))


def cmd_import_l3(args):
    """导入 ADB/客户端回填的 L3/L4 结果：runtime_ok / play_ok / detail"""
    con = db()
    data = json.load(open(args.file, encoding="utf-8"))
    if isinstance(data, dict):
        items = data.get("results") if isinstance(data.get("results"), list) else [data]
    elif isinstance(data, list):
        items = data
    else:
        items = []
    ts = now()
    updated = skipped = 0
    for x in items:
        if not isinstance(x, dict):
            skipped += 1
            continue
        sid = x.get("site_id") or x.get("id")
        if not sid:
            for key in ("sig_v2", "sig", "canonical_api", "api"):
                v = x.get(key)
                if not v:
                    continue
                row = con.execute("SELECT id FROM site WHERE %s=? LIMIT 1" % key, (v,)).fetchone()
                if row:
                    sid = row["id"]
                    break
        if not sid or not con.execute("SELECT 1 FROM site WHERE id=?", (sid,)).fetchone():
            skipped += 1
            continue
        sets, vals = [], []
        if "runtime_ok" in x:
            ro = 1 if x.get("runtime_ok") else 0
            sets += ["runtime_ok=?", "runtime_at=?", "verdict_l3=?"]
            vals += [ro, x.get("runtime_at") or ts, "OK" if ro else "FAIL"]
        if "play_ok" in x:
            po = 1 if x.get("play_ok") else 0
            sets += ["play_ok=?", "play_at=?", "verdict_l4=?"]
            vals += [po, x.get("play_at") or ts, "OK" if po else "FAIL"]
        if "detail" in x or "runtime_detail" in x:
            sets += ["runtime_detail=?"]
            vals += [str(x.get("detail") or x.get("runtime_detail") or "")[:300]]
        if not sets:
            skipped += 1
            continue
        vals.append(sid)
        con.execute("UPDATE site SET " + ",".join(sets) + " WHERE id=?", vals)
        updated += 1
    con.commit()
    print("import-l3: updated=%d skipped=%d" % (updated, skipped))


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
            for sid, ok, st, ms, kind, res, info in ex.map(lambda r: probe_site(r, args.timeout), rows):
                if ok is None:
                    con.execute("UPDATE site SET last_check=?,detail=? WHERE id=?", (now(), res, sid))
                else:
                    bump(con, "site", sid, ok, st, ms, kind, res, "site")
                    if ok and isinstance(info, dict) and info.get("fp"):
                        con.execute("UPDATE site SET content_hash=? WHERE id=?", (info["fp"], sid))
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
            for site_id, ok, st4, ms4, kind, res, info in ex.map(
                    lambda r: probe_site(r, args.timeout), site_rows):
                if ok is None:
                    con.execute("UPDATE site SET last_check=?,detail=? WHERE id=?", (now(), res[:200], site_id))
                else:
                    bump(con, "site", site_id, ok, st4, ms4, kind, res, "site")
                    if ok and isinstance(info, dict) and info.get("fp"):
                        con.execute("UPDATE site SET content_hash=? WHERE id=?", (info["fp"], site_id))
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
    for name in ("init", "ingest", "ingest-uz", "ingest-multi", "recheck",
                 "probe-due", "dedupe-report", "merge-duplicates", "import-l3", "publish", "stats"):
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
        if name == "probe-due":
            sp.add_argument("--kind", default="site", choices=["site", "child", "all"])
        if name == "dedupe-report":
            sp.add_argument("--json", action="store_true")
            sp.add_argument("--top", type=int, default=15)
            sp.add_argument("--out", default="")
        if name == "merge-duplicates":
            sp.add_argument("--apply", action="store_true")
        if name == "import-l3":
            sp.add_argument("--file", required=True)
    args = ap.parse_args()
    {"init": cmd_init, "ingest": cmd_ingest, "ingest-uz": cmd_ingest_uz,
     "ingest-multi": cmd_ingest_multi, "recheck": cmd_recheck,
     "probe-due": cmd_probe_due, "dedupe-report": cmd_dedupe_report,
     "merge-duplicates": cmd_merge_duplicates, "import-l3": cmd_import_l3,
     "publish": cmd_publish, "stats": cmd_stats}[args.cmd](args)


if __name__ == "__main__":
    main()


