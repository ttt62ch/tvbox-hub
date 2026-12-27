# -*- coding: utf-8 -*-
"""tvboxhub.server —— 本地 HTTP 服务（纯标准库，127.0.0.1）"""
import json
import os
import posixpath
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import core, engine

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
HUB = engine.TaskHub()


def _json_rows(rows):
    return [dict(r) for r in rows]


class Handler(BaseHTTPRequestHandler):
    server_version = "TVBoxHub/1.0"

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        p = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(p.query).items()}
        try:
            if p.path.startswith("/api/"):
                return self._api_get(p.path[5:], q)
            return self._static(p.path)
        except Exception as e:
            return self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:200])}, 500)

    def do_POST(self):
        p = urllib.parse.urlsplit(self.path)
        body = self._body()
        try:
            if p.path == "/api/settings":
                s = core.save_settings(body)
                return self._json({"ok": True, "settings": s})
            if p.path == "/api/run":
                kind = body.get("kind") or "daily"
                if kind == "unarchive":
                    return self._json({"ok": True, **core.unarchive(body.get("q") or None)})
                if kind == "archive":
                    return self._json({"ok": True, **core.archive_dead(None)})
                fn = {
                    "daily": core.daily,
                    "ingest": lambda t: core.ingest(t),
                    "probe": lambda t: core.probe_children(t),
                    "verify": lambda t: {k: v for k, v in core.verify_sites(t).items() if k != "detail"},
                    "repair": lambda t: core.repair_dead(t),
                    "extract": lambda t: core.extract_missing(t),
                    "export": lambda t: {k: v for k, v in core.build_export(t).items() if k != "index"},
                }.get(kind)
                if not fn:
                    return self._json({"ok": False, "error": "未知任务 %s" % kind}, 400)
                r = HUB.submit(kind, fn, {"daily": "每日流水线", "ingest": "采集入口", "probe": "子仓探活",
                                          "verify": "载体验证", "repair": "修复死链", "extract": "补抽站点",
                                          "export": "生成自建仓"}.get(kind, kind))
                return self._json(r, 200 if r.get("ok") else 409)
            return self._json({"ok": False, "error": "not found"}, 404)
        except Exception as e:
            return self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:200])}, 500)

    # ------------------------------------------------------------ API
    def _api_get(self, p, q):
        lim = int(q.get("limit") or 300)
        if p == "overview":
            c = core.con_open()
            st = core.stats(c)
            t = HUB.latest()
            return self._json({"ok": True, "stats": st, "task": t.to_dict() if t else None,
                               "interrupted": engine.check_interrupted(),
                               "settings": core.load_settings()})
        if p == "sources":
            c = core.con_open()
            kw = q.get("q") or ""
            row = c.execute(
                "SELECT s.id,s.label,s.url,s.fmt,s.family,s.created_at,"
                " (SELECT COUNT(*) FROM child c WHERE c.source_id=s.id) child_n,"
                " (SELECT COUNT(*) FROM child c WHERE c.source_id=s.id AND c.status='ACTIVE') child_ok"
                " FROM source s WHERE (?='' OR s.label LIKE ? OR s.url LIKE ?) ORDER BY s.id DESC LIMIT ?",
                (kw, "%" + kw + "%", "%" + kw + "%", lim)).fetchall()
            return self._json({"ok": True, "rows": _json_rows(row)})
        if p == "children":
            c = core.con_open()
            st = q.get("status") or ""
            kw = q.get("q") or ""
            row = c.execute(
                "SELECT c.id,c.name,c.url,c.kind,c.status,c.sites_n,c.ok_streak,c.fail_streak,"
                "c.latency_ms,c.last_check,c.detail,s.label"
                " FROM child c LEFT JOIN source s ON s.id=c.source_id"
                " WHERE (?='' OR c.status=?) AND (?='' OR c.name LIKE ? OR c.url LIKE ?)"
                " ORDER BY CASE c.status WHEN 'ACTIVE' THEN 0 WHEN 'UNKNOWN' THEN 1 ELSE 2 END, c.id DESC LIMIT ?",
                (st, st, kw, "%" + kw + "%", "%" + kw + "%", lim)).fetchall()
            return self._json({"ok": True, "rows": _json_rows(row)})
        if p == "sites":
            c = core.con_open()
            eng = q.get("engine") or ""
            vd = q.get("verdict") or ""
            kw = q.get("q") or ""
            row = c.execute(
                "SELECT id,name,api,ext,type,engine,verdict,carrier,status,latency_ms,last_check"
                " FROM site WHERE (?='' OR engine=?) AND (?='' OR verdict=?)"
                " AND (?='' OR name LIKE ? OR api LIKE ?)"
                " ORDER BY CASE verdict WHEN 'OK' THEN 0 WHEN 'WARN' THEN 1 WHEN 'UNKNOWN' THEN 2 ELSE 3 END, id LIMIT ?",
                (eng, eng, vd, vd, kw, "%" + kw + "%", "%" + kw + "%", lim)).fetchall()
            return self._json({"ok": True, "rows": _json_rows(row)})
        if p == "settings":
            return self._json({"ok": True, "settings": core.load_settings()})
        if p == "task":
            t = HUB.latest()
            if not t and os.path.exists(engine.STATE):
                try:
                    return self._json({"ok": True, "task": json.load(open(engine.STATE, encoding="utf-8")).get("task")})
                except Exception:
                    pass
            return self._json({"ok": True, "task": t.to_dict() if t else None})
        if p == "logs":
            lines = engine.recent_logs(int(q.get("limit") or 300))
            return self._json({"ok": True, "lines": lines})
        if p == "files":
            d = os.path.join(core.EXPORT, "mine")
            out = []
            if os.path.isdir(d):
                for f in sorted(os.listdir(d)):
                    if f.endswith(".json"):
                        pth = os.path.join(d, f)
                        out.append({"name": f, "size": os.path.getsize(pth),
                                    "mtime": os.path.getmtime(pth)})
            idx = {}
            ip = os.path.join(d, "index.json")
            if os.path.exists(ip):
                try:
                    idx = json.load(open(ip, encoding="utf-8"))
                except Exception:
                    pass
            return self._json({"ok": True, "dir": d, "files": out, "index": idx})
        if p == "file":
            name = q.get("name") or ""
            d = os.path.join(core.EXPORT, "mine")
            pth = os.path.join(d, os.path.basename(name))
            if not os.path.exists(pth):
                return self._json({"ok": False, "error": "not found"}, 404)
            body = open(pth, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", 'inline; filename="%s"' % os.path.basename(pth))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if p == "preview":
            name = q.get("name") or "main.json"
            d = os.path.join(core.EXPORT, "mine")
            pth = os.path.join(d, os.path.basename(name))
            if not os.path.exists(pth):
                return self._json({"ok": False, "error": "not found"}, 404)
            try:
                j = json.load(open(pth, encoding="utf-8"))
            except Exception as e:
                return self._json({"ok": False, "error": str(e)[:100]})
            sites = j.get("sites") or []
            return self._json({"ok": True, "spider": j.get("spider"), "count": len(sites),
                               "urls": j.get("urls"),
                               "sites": sites[:60], "notice": j.get("notice")})
        return self._json({"ok": False, "error": "unknown api " + p}, 404)

    # ------------------------------------------------------------ 静态
    def _static(self, p):
        if p in ("/", ""):
            p = "/index.html"
        name = posixpath.normpath(p).lstrip("/")
        pth = os.path.join(WEB, name)
        if not os.path.isfile(pth):
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        ctype = {"html": "text/html; charset=utf-8", "js": "application/javascript; charset=utf-8",
                 "css": "text/css; charset=utf-8", "svg": "image/svg+xml",
                 "png": "image/png", "ico": "image/x-icon"}.get(name.rsplit(".", 1)[-1], "application/octet-stream")
        self._send(200, open(pth, "rb").read(), ctype)


def serve(port=None):
    port = int(port or core.load_settings()["port"])
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    engine.log("服务已启动 http://127.0.0.1:%d" % port)
    srv.serve_forever()


def hub():
    return HUB
