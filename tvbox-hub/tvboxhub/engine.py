# -*- coding: utf-8 -*-
"""tvboxhub.engine —— 日志 / 后台任务 / 每日调度 / 单实例锁

范式照搬 radio-hub：任务可观察（步骤+进度+日志）、中断可续、单实例，
支持 --auto（跑完自动退出，给 Windows 计划任务用）。
"""
import datetime as dt
import json
import os
import threading
import time
import traceback

from . import core

LOG_DIR = core.LOGS
STATE = os.path.join(core.DATA, "task_state.json")
_lock_fh = None


def log(msg, level="INFO"):
    line = "%s [%s] %s" % (dt.datetime.now().strftime("%H:%M:%S"), level, msg)
    path = os.path.join(LOG_DIR, "hub-%s.log" % dt.date.today().isoformat())
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


def recent_logs(limit=300):
    d = LOG_DIR
    files = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith(".log")), reverse=True)
    out = []
    for p in files[:3]:
        try:
            out = open(p, encoding="utf-8", errors="replace").read().splitlines()[-limit:] + out
        except Exception:
            pass
        if len(out) >= limit:
            break
    return out[-limit:]


class Task:
    def __init__(self, kind, title=""):
        self.id = "%s-%d" % (kind, int(time.time() * 1000))
        self.kind = kind
        self.title = title or kind
        self.state = "running"
        self.started = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.finished = None
        self.steps = []
        self.done = 0
        self.total = 0
        self.msg = ""
        self.logs = []
        self.result = None
        self.error = None

    def step(self, name, state="running"):
        if self.steps and self.steps[-1]["state"] == "running":
            self.steps[-1]["state"] = "done"
        self.steps.append({"name": name, "state": state,
                           "at": dt.datetime.now().strftime("%H:%M:%S")})
        self.msg = name
        self.log_line(name)

    def progress(self, done, total, msg=""):
        self.done, self.total = done, total
        if msg:
            self.msg = msg

    def log_line(self, s, level="INFO"):
        line = "%s [%s] %s" % (dt.datetime.now().strftime("%H:%M:%S"), level, s)
        self.logs.append(line)
        if len(self.logs) > 800:
            self.logs = self.logs[-800:]
        log(s, level)

    def to_dict(self, with_logs=True):
        d = {"id": self.id, "kind": self.kind, "title": self.title, "state": self.state,
             "started": self.started, "finished": self.finished, "steps": self.steps,
             "done": self.done, "total": self.total, "msg": self.msg,
             "result": self.result, "error": self.error}
        if with_logs:
            d["logs"] = self.logs[-300:]
        return d


class TaskHub:
    """同一时刻只跑一个重任务，避免并发写库互相锁死"""

    def __init__(self):
        self.cur = None
        self.history = []
        self._l = threading.Lock()

    def busy(self):
        return self.cur is not None and self.cur.state == "running"

    def submit(self, kind, fn, title=""):
        with self._l:
            if self.busy():
                return {"ok": False, "error": "已有任务在跑：%s" % self.cur.title}
            t = Task(kind, title)
            self.cur = t
            threading.Thread(target=self._run, args=(t, fn), daemon=True).start()
            return {"ok": True, "task": t.id}

    def _run(self, t, fn):
        _save(t)
        try:
            t.result = fn(t)
            t.state = "done"
        except Exception as e:
            t.state = "error"
            t.error = "%s: %s" % (type(e).__name__, str(e)[:300])
            t.log_line("失败 " + t.error, "ERROR")
            log(traceback.format_exc()[:2000], "ERROR")
        t.finished = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if t.steps and t.steps[-1]["state"] == "running":
            t.steps[-1]["state"] = "done" if t.state == "done" else "error"
        self.history.insert(0, t)
        self.history = self.history[:20]
        _save(t)

    def latest(self):
        if self.cur:
            return self.cur
        return self.history[0] if self.history else None


def _save(t):
    try:
        json.dump({"task": t.to_dict(False), "at": dt.datetime.now().isoformat()},
                  open(STATE, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass


def check_interrupted():
    """上次没跑完就退出的任务，提示一下（不自动重跑）"""
    if not os.path.exists(STATE):
        return None
    try:
        d = json.load(open(STATE, encoding="utf-8"))
        t = d.get("task") or {}
        if t.get("state") == "running":
            return "上次任务 %s（%s）在 %s 未完成，可能被中断" % (t.get("id"), t.get("title"), t.get("started"))
    except Exception:
        pass
    return None


# ---------------------------------------------------------------- 每日调度
class Scheduler(threading.Thread):
    def __init__(self, hub):
        super().__init__(daemon=True)
        self.hub = hub
        self.stop_flag = False
        self.last_run_day = None

    def run(self):
        log("调度器启动，每日 %s 执行采集→探活→修复→生成" % core.load_settings()["daily_time"])
        while not self.stop_flag:
            try:
                s = core.load_settings()
                hh, mm = (s["daily_time"] or "12:10").split(":")
                now = dt.datetime.now()
                target = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
                today = now.date().isoformat()
                if now >= target and self.last_run_day != today and not self.hub.busy():
                    self.last_run_day = today
                    log("到点触发每日流水线")
                    self.hub.submit("daily", core.daily, "每日流水线")
            except Exception as e:
                log("调度异常 %s" % e, "ERROR")
            for _ in range(120):          # 60s 粒度，可被 stop 打断
                if self.stop_flag:
                    return
                time.sleep(0.5)

    def stop(self):
        self.stop_flag = True


# ---------------------------------------------------------------- 单实例
def acquire_lock():
    global _lock_fh
    try:
        if os.path.exists(core.LOCK):
            old = open(core.LOCK, encoding="utf-8").read().strip()
            if old.isdigit():
                import ctypes
                k = ctypes.windll.kernel32
                h = k.OpenProcess(0x1000, False, int(old))
                if h:
                    k.CloseHandle(h)
                    return False, int(old)
    except Exception:
        pass
    _lock_fh = open(core.LOCK, "w", encoding="utf-8")
    _lock_fh.write(str(os.getpid()))
    _lock_fh.flush()
    return True, os.getpid()


def release_lock():
    global _lock_fh
    try:
        if _lock_fh:
            _lock_fh.close()
        if os.path.exists(core.LOCK):
            os.remove(core.LOCK)
    except Exception:
        pass
