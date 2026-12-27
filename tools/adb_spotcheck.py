# -*- coding: utf-8 -*-
"""adb_spotcheck.py -- L4 真机抽查：通过 ADB 在机顶盒上实际打开 Top N 站点

用法：
  python tools/adb_spotcheck.py --ip 192.168.3.12:5555 --limit 3
  python tools/adb_spotcheck.py --check-only

说明：
  - 需要机顶盒已开启 ADB 调试，且 adb root 可用（用于临时切换 api_url 并在结束后恢复）；
  - 未连接设备 / 无 root 时只写 skipped 结果并返回 0，不阻断周任务；
  - 结果写到 data/device/spotcheck.json，截图在 data/device/spotcheck-*.png。
"""
import argparse
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

PRJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PRJ, "tools"))
sys.path.insert(0, os.path.join(PRJ, "tvbox-hub"))
import adb_probe as AP          # noqa: E402
from tvboxhub import core as C  # noqa: E402


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def run(adb, serial, *args, timeout=30):
    cmd = [adb] + (["-s", serial] if serial else []) + list(args)
    return AP.run(cmd, timeout=timeout)


def sh(adb, serial, cmd, timeout=30):
    return run(adb, serial, "shell", cmd, timeout=timeout)


def connect(adb, ip):
    if ip:
        run(adb, "", "connect", ip, timeout=15)
    code, out = run(adb, "", "devices", timeout=15)
    for line in (out or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            return parts[0]
    return ""


def read_prefs(adb, serial, pkg):
    code, out = run(adb, serial, "exec-out", "cat",
                    "/data/data/%s/shared_prefs/spUtils.xml" % pkg, timeout=15)
    if code != 0 or "<map" not in (out or ""):
        return None
    return out


def write_prefs(adb, serial, pkg, xml, stat):
    tmp = os.path.join(tempfile.gettempdir(), "l4_spUtils.xml")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(xml)
    code, out = run(adb, serial, "push", tmp, "/data/local/tmp/l4_spUtils.xml", timeout=15)
    if code != 0:
        return False
    path = "/data/data/%s/shared_prefs/spUtils.xml" % pkg
    uid, gid, mode = (stat or "0 0 660").split()[:3]
    cmd = "cp /data/local/tmp/l4_spUtils.xml %s && chown %s:%s %s && chmod %s %s" % (
        path, uid, gid, path, mode, path)
    code, _ = sh(adb, serial, cmd, timeout=15)
    return code == 0


def set_api_url(xml, url):
    return re.sub(r'(<string name="api_url">)[^<]*(</string>)',
                  lambda m: m.group(1) + url + m.group(2), xml)


def build_site_config(site, base_url, spider):
    api = C._abs_ref(base_url or "", site["api"] or "") or (site["api"] or "")
    ext = C._abs_ref(base_url or "", site["ext"] or "") or (site["ext"] or "")
    cfg = {
        "spider": spider or "",
        "sites": [{
            "key": "l4", "name": "L4抽查", "type": int(site["type"] or 3),
            "api": api, "searchable": 1, "quickSearch": 1,
            "filterable": 1, "ext": ext,
        }],
        "lives": [], "parses": [],
    }
    return json.dumps(cfg, ensure_ascii=False)


def ui_texts(adb, serial):
    sh(adb, serial, "uiautomator dump /sdcard/l4_ui.xml", timeout=20)
    code, xml = run(adb, serial, "exec-out", "cat", "/sdcard/l4_ui.xml", timeout=15)
    if code != 0 or not xml:
        return [], ""
    texts = [m.group(1) for m in re.finditer(r'text="([^"]*)"', xml) if m.group(1).strip()]
    return texts, xml


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default=os.environ.get("TVBOX_ADB_IP", ""))
    ap.add_argument("--pkg", default="com.huawei.himovceie")
    ap.add_argument("--activity", default="com.github.tvbox.osc.ui.activity.HomeActivity")
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--engine", default="", help="可选：jar/js/py/cms，只抽查指定引擎")
    ap.add_argument("--wait", type=int, default=16)
    ap.add_argument("--out", default=os.path.join(PRJ, "data", "device", "spotcheck.json"))
    ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args()

    res = {"generated_at": now(), "status": "skipped", "device": a.ip, "pkg": a.pkg,
           "results": [], "detail": ""}
    adb = AP.find_adb()
    if not adb:
        res["detail"] = "未找到 adb.exe"
        AP.write_out(a.out, res)
        print("adb-spotcheck: skipped (no adb)")
        return 0
    serial = connect(adb, a.ip)
    if not serial:
        res["detail"] = "未连接 ADB 设备（机顶盒未开机或未开启 ADB 调试）"
        AP.write_out(a.out, res)
        print("adb-spotcheck: skipped (no device)")
        return 0
    res["device"] = serial
    _, uid = sh(adb, serial, "id")
    if "uid=0" not in (uid or ""):
        res["detail"] = "ADB 无 root 权限，跳过真机切换站点抽查"
        AP.write_out(a.out, res)
        print("adb-spotcheck: skipped (no adb root)")
        return 0
    orig = read_prefs(adb, serial, a.pkg)
    if orig is None:
        res["detail"] = "读取 spUtils.xml 失败"
        AP.write_out(a.out, res)
        print("adb-spotcheck: skipped (read prefs failed)")
        return 0
    _, stat = sh(adb, serial, "stat -c '%%u %%g %%a' /data/data/%s/shared_prefs/spUtils.xml" % a.pkg)
    stat = (stat or "").strip()

    # 选 Top N：L3 OK 的 jar 站点，优先内容指纹/多来源
    con = C.con_open()
    q = ("SELECT s.id,s.name,s.api,s.ext,s.type,s.engine,s.carrier,s.content_hash,s.source_count,ch.url AS base_url "
         "FROM site s LEFT JOIN child_site cs ON cs.site_id=s.id LEFT JOIN child ch ON ch.id=cs.child_id "
         "WHERE s.verdict='OK' AND s.verdict_l3='OK' AND COALESCE(s.risk_flags,'')='' ")
    params = []
    if a.engine:
        q += "AND s.engine=? "
        params.append(a.engine)
    q += ("GROUP BY s.id ORDER BY (s.content_hash IS NULL), COALESCE(s.source_count,0) DESC, s.id LIMIT ?")
    params.append(max(1, a.limit))
    rows = con.execute(q, tuple(params)).fetchall()
    mm = C._asset_mirror_map(con)
    tasks = []
    for r in rows:
        site = dict(r)
        site["ext"] = C._abs_ref(r["base_url"] or "", r["ext"] or "") or (r["ext"] or "")
        spider = C._spider_of(r["carrier"] or "", mm) if (r["carrier"] or "").startswith("jar:") else ""
        tasks.append((site, build_site_config(site, r["base_url"], spider)))
    if a.check_only or not tasks:
        res["status"] = "ok"
        res["detail"] = "check-only: adb/root 正常，候选 %d 个" % len(tasks)
        AP.write_out(a.out, res)
        print("adb-spotcheck: ok (%s)" % res["detail"])
        return 0

    tmpdir = tempfile.mkdtemp(prefix="tvbox_l4_")
    for i, (site, cfg) in enumerate(tasks):
        with open(os.path.join(tmpdir, "l4_%d.json" % i), "w", encoding="utf-8") as f:
            f.write(cfg)
    handler = lambda *x, **kw: http.server.SimpleHTTPRequestHandler(*x, directory=tmpdir, **kw)
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 8899), handler)
    srv.allow_reuse_address = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    run(adb, serial, "reverse", "tcp:8899", "tcp:8899", timeout=10)
    outdir = os.path.dirname(a.out)
    os.makedirs(outdir, exist_ok=True)
    try:
        for i, (site, _) in enumerate(tasks):
            url = "http://127.0.0.1:8899/l4_%d.json" % i
            item = {"site_id": site["id"], "name": site["name"], "api": site["api"],
                    "verdict_l3": site.get("verdict_l3"), "result": "", "detail": ""}
            try:
                xml = set_api_url(orig, url)
                sh(adb, serial, "am force-stop %s" % a.pkg)
                time.sleep(1)
                if not write_prefs(adb, serial, a.pkg, xml, stat):
                    item.update(result="ERROR", detail="write prefs failed")
                    res["results"].append(item)
                    continue
                run(adb, serial, "logcat", "-c")
                sh(adb, serial, "am start -n %s/%s" % (a.pkg, a.activity))
                time.sleep(max(5, a.wait))
                texts, _ = ui_texts(adb, serial)
                if "请选择首页数据源" in " ".join(texts):
                    sh(adb, serial, "input keyevent 23")
                    time.sleep(6)
                    texts, _ = ui_texts(adb, serial)
                _, log = run(adb, serial, "logcat", "-d", "-v", "time", timeout=20)
                png = os.path.join(outdir, "spotcheck-%s.png" % site["id"])
                try:
                    with open(png, "wb") as f:
                        p = subprocess.run([adb, "-s", serial, "exec-out", "screencap", "-p"],
                                           capture_output=True, timeout=20)
                        if p.returncode == 0 and p.stdout[:4] == b"\x89PNG":
                            f.write(p.stdout)
                except Exception:
                    pass
                joined = " ".join(texts)
                if "ClassNotFoundException" in (log or ""):
                    item.update(result="ERROR", detail="ClassNotFoundException")
                elif "没找到数据" in joined or "加载失败" in joined:
                    item.update(result="EMPTY", detail="UI: 没找到数据/加载失败")
                elif len(texts) >= 6:
                    item.update(result="OK", detail="UI texts=%d" % len(texts))
                else:
                    item.update(result="EMPTY", detail="UI texts=%d" % len(texts))
            except Exception as e:
                item.update(result="ERROR", detail="%s:%s" % (type(e).__name__, str(e)[:80]))
            res["results"].append(item)
    finally:
        try:
            sh(adb, serial, "am force-stop %s" % a.pkg)
            time.sleep(1)
            write_prefs(adb, serial, a.pkg, orig, stat)
            sh(adb, serial, "am start -n %s/%s" % (a.pkg, a.activity))
            run(adb, serial, "reverse", "--remove", "tcp:8899", timeout=10)
        except Exception:
            pass
        srv.shutdown()
    res["status"] = "ok"
    res["detail"] = "tested=%d ok=%d empty=%d error=%d" % (
        len(res["results"]),
        sum(1 for x in res["results"] if x["result"] == "OK"),
        sum(1 for x in res["results"] if x["result"] == "EMPTY"),
        sum(1 for x in res["results"] if x["result"] == "ERROR"))
    AP.write_out(a.out, res)
    print("adb-spotcheck: %s" % res["detail"])
    for x in res["results"]:
        print("  [%s] %s %s | %s" % (x["result"], x["site_id"], x["name"], x["detail"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
