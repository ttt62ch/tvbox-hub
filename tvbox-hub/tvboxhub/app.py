# -*- coding: utf-8 -*-
"""tvboxhub.app —— 程序入口

用法（二选一）：
  双击 启动TVBox数据源工坊.bat        → 起界面（默认 http://127.0.0.1:8809）
  python -m tvboxhub --auto          → 无人值守：跑一遍每日流水线后自动退出（给计划任务用）
  python -m tvboxhub --run probe     → 命令行跑单个任务（daily/ingest/probe/verify/repair/export）
"""
import argparse
import json
import os
import sys
import threading
import time
import webbrowser

from . import core, engine, server


def _run_once(kind):
    t = engine.Task(kind, kind)
    fn = {
        "daily": core.daily,
        "ingest": lambda x: core.ingest(x),
        "probe": lambda x: core.probe_children(x),
        "verify": lambda x: {k: v for k, v in core.verify_sites(x).items() if k != "detail"},
        "repair": lambda x: core.repair_dead(x),
        "l3": lambda x: {k: v for k, v in core.verify_sites_l3(x).items() if k != "detail"},
        "export": lambda x: {k: v for k, v in core.build_export(x).items() if k != "index"},
    }[kind]
    t.log_line("开始任务 %s" % kind)
    try:
        r = fn(t)
        t.state = "done"
        t.log_line("完成 %s" % kind)
    except Exception as e:
        t.state = "error"
        t.error = str(e)[:300]
        engine.log("任务失败 %s" % e, "ERROR")
        r = None
    t.finished = time.strftime("%Y-%m-%d %H:%M:%S")
    engine._save(t)
    print("\n=== 结果 ===")
    print(engine.json.dumps(r, ensure_ascii=False, indent=1, default=str) if r else t.error)
    return 0 if t.state == "done" else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true", help="无人值守跑一遍每日流水线后退出")
    ap.add_argument("--run", default="", help="只跑一个任务后退出")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()

    ok, pid = engine.acquire_lock()
    owned = ok
    if not ok and (a.auto or a.run) and os.environ.get("TVBOX_AUTO_FORCE") == "1":
        # 本地每周计划任务：界面常驻时允许无人值守运行；若已有任务在跑则仍跳过
        busy = False
        try:
            st = json.load(open(engine.STATE, encoding="utf-8")).get("task") or {}
            busy = st.get("state") == "running"
        except Exception:
            busy = False
        if not busy:
            ok = True
            engine.log("auto-force 忽略界面实例锁（PID %s），继续执行" % pid)
    if not ok:
        msg = "已有一个实例在运行（PID %s）" % pid
        engine.log(msg, "WARN")
        if a.auto or a.run:
            print(msg + "，本次跳过")
            return 0
        print(msg + "，直接打开界面：http://127.0.0.1:%d" % (a.port or core.load_settings()["port"]))
        if not a.no_browser:
            webbrowser.open("http://127.0.0.1:%d" % (a.port or core.load_settings()["port"]))
        return 0

    try:
        if a.run:
            return _run_once(a.run)
        if a.auto:
            t = engine.Task("daily", "每日流水线(auto)")
            try:
                core.daily(t)
                t.state = "done"
            except Exception as e:
                t.state = "error"
                t.error = str(e)[:300]
                engine.log("auto 失败 %s" % e, "ERROR")
            t.finished = time.strftime("%Y-%m-%d %H:%M:%S")
            engine._save(t)
            engine.log("auto 模式完成，退出")
            return 0 if t.state == "done" else 1
        # 常驻界面
        s = core.load_settings()
        port = a.port or s["port"]
        engine.Scheduler(server.hub()).start()
        if not a.no_browser:
            threading.Thread(target=lambda: (time.sleep(1.2),
                                             webbrowser.open("http://127.0.0.1:%d" % port)),
                             daemon=True).start()
        server.serve(port)
        return 0
    finally:
        if owned:
            engine.release_lock()


if __name__ == "__main__":
    sys.exit(main())
