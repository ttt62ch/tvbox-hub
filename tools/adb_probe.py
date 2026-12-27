# -*- coding: utf-8 -*-
"""adb_probe.py —— L3/L4 客户端验证（ADB 真机 / 模拟器）

用法：
  python tools/adb_probe.py --check-only
  python tools/adb_probe.py --ip 192.168.1.50:5555 --pkg com.fongmi.android.tv --wait 20
  python tools/adb_probe.py --ip 192.168.1.50:5555 --site-id 123 --sig-v2 abcdef0123456789 --wait 20

说明：
  - 只做“设备可用 / 应用能启动 / 日志无致命异常 / 出现播放关键词”的客户端侧验证；
  - 不会自动替用户粘贴数据源，`--config-url` 仅写入结果提示，仍需在电视端接口设置里粘贴；
  - 结果写到 data/device/l3-result.json，可用 `python tools/tvbox.py import-l3 --file ...` 回填数据库。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

PRJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def find_adb():
    cands = [
        os.environ.get("ADB"),
        shutil.which("adb"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", "adb.exe"),
        r"D:\迅雷云盘\开心电视助手8.2版本By剑心\Release\adb.exe",
    ]
    for p in cands:
        if p and os.path.exists(p):
            return p
    return ""


def run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return 1, "%s: %s" % (type(e).__name__, e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default="")
    ap.add_argument("--ip", default="", help="如 192.168.1.50:5555")
    ap.add_argument("--pkg", default="com.fongmi.android.tv")
    ap.add_argument("--apk", default="", help="可选：先 adb install -r -g")
    ap.add_argument("--config-url", default="", help="提示用多仓地址，不自动粘贴")
    ap.add_argument("--site-id", type=int, default=0)
    ap.add_argument("--sig-v2", default="")
    ap.add_argument("--wait", type=int, default=15)
    ap.add_argument("--out", default=os.path.join(PRJ, "data", "device", "l3-result.json"))
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()

    res = {
        "generated_at": now(), "status": "", "device": "", "pkg": args.pkg,
        "site_id": args.site_id or None, "sig_v2": args.sig_v2 or None,
        "config_url": args.config_url or "",
        "runtime_ok": False, "play_ok": False, "detail": "",
        "adb": "", "log": "",
    }
    adb = find_adb()
    res["adb"] = adb
    if not adb:
        res["status"] = "no_adb"
        res["detail"] = "未找到 adb.exe（请安装 SDK platform-tools 或设置 ADB 环境变量）"
        write_out(args.out, res)
        return 0

    base = [adb]
    if args.serial:
        base += ["-s", args.serial]
    if args.ip:
        run(base + ["connect", args.ip], timeout=15)
        time.sleep(0.8)
    code, dev = run(base + ["devices", "-l"], timeout=15)
    lines = [x.strip() for x in dev.splitlines() if x.strip() and not x.startswith("List of devices")]
    online = [x for x in lines if "\tdevice" in x or re.search(r"\bdevice\b", x)]
    if not online:
        res["status"] = "no_device"
        res["detail"] = "adb 未发现在线设备：" + ("; ".join(lines[:2]) or "empty")
        write_out(args.out, res)
        return 0
    res["device"] = online[0].split()[0]

    if args.check_only:
        res["status"] = "ok"
        res["detail"] = "设备在线（check-only，不启动应用）"
        write_out(args.out, res)
        return 0

    if args.apk and os.path.exists(args.apk):
        run(base + ["install", "-r", "-g", args.apk], timeout=180)

    run(base + ["logcat", "-c"], timeout=10)
    code, out = run(base + ["shell", "monkey", "-p", args.pkg,
                            "-c", "android.intent.category.LAUNCHER", "1"], timeout=20)
    launched = code == 0 and "Events injected" in out
    if not launched:
        code, out = run(base + ["shell", "am", "start", "-n",
                                args.pkg + "/.ui.activity.HomeActivity"], timeout=20)
        launched = code == 0 and "Error" not in out and "Exception" not in out
    time.sleep(max(1, args.wait))
    _, logtxt = run(base + ["logcat", "-d", "-v", "time"], timeout=30)
    logdir = os.path.join(PRJ, "data", "device")
    os.makedirs(logdir, exist_ok=True)
    logpath = os.path.join(logdir, "logcat_%s.txt" % time.strftime("%Y%m%d_%H%M%S"))
    open(logpath, "w", encoding="utf-8").write(logtxt)
    res["log"] = logpath
    fatal = bool(re.search(r"FATAL EXCEPTION|AndroidRuntime.*(FATAL|Exception)", logtxt))
    play_kw = bool(re.search(r"onPrepared|MediaPlayer|ExoPlayer|play success|开始播放|MEDIA_INFO", logtxt, re.I))
    res["runtime_ok"] = bool(launched and not fatal)
    res["play_ok"] = bool(res["runtime_ok"] and play_kw)
    res["status"] = "ok" if res["runtime_ok"] else "launch_failed"
    parts = []
    if not launched:
        parts.append("应用启动失败")
    if fatal:
        parts.append("logcat 出现 FATAL/AndroidRuntime")
    if play_kw:
        parts.append("logcat 出现播放关键词")
    if args.config_url:
        parts.append("请在电视端接口设置粘贴：" + args.config_url)
    res["detail"] = "；".join(parts) or "应用已启动，未捕获到明确播放关键词（L3 运行通过，L4 待人工确认）"
    write_out(args.out, res)
    return 0


def write_out(path, res):
    payload = dict(res)
    payload["results"] = [res]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(payload, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: res.get(k) for k in ("status", "device", "pkg", "runtime_ok", "play_ok", "detail")},
                     ensure_ascii=False))
    print("result ->", path)


if __name__ == "__main__":
    sys.exit(main())
