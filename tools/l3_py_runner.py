# -*- coding: utf-8 -*-
"""l3_py_runner.py -- 在隔离的 Python 环境中真实执行 TVBox Python 爬虫，验证首页/分类是否有内容

用法: python l3_py_runner.py <spider.py> <ext>
输出: {"result":"OK|EMPTY|ERROR","detail":"..."}
"""
import importlib.util
import json
import os
import sys
import tempfile
import traceback

SHIM = '''# -*- coding: utf-8 -*-
import requests
import urllib3
urllib3.disable_warnings()

class Spider(object):
    def __init__(self):
        self.header = {}
        self.config = {}
        self.extend = ""

    def fetch(self, url, headers=None, timeout=10):
        h = dict(getattr(self, "header", {}) or {})
        if headers:
            h.update(headers)
        r = requests.get(url, headers=h, timeout=timeout, verify=False)
        r.encoding = r.apparent_encoding or r.encoding
        return r.text

    def getProxyUrl(self, *a, **k):
        return ""

    def getDftPwd(self, *a, **k):
        return ""

    def getCache(self, *a, **k):
        return None

    def setCache(self, *a, **k):
        return "ok"

    def delCache(self, *a, **k):
        return "ok"

    def log(self, *a, **k):
        return None

    def getItem(self, *a, **k):
        return ""

    def setItem(self, *a, **k):
        return ""

    def req(self, url, headers=None, timeout=10):
        return self.fetch(url, headers, timeout)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: ""
'''


def make_shim():
    d = tempfile.mkdtemp(prefix="tvbox_pyshim_")
    os.makedirs(os.path.join(d, "base"), exist_ok=True)
    open(os.path.join(d, "base", "__init__.py"), "w", encoding="utf-8").write("")
    open(os.path.join(d, "base", "spider.py"), "w", encoding="utf-8").write(SHIM)
    return d


def non_empty_list(v):
    return isinstance(v, list) and len(v) > 0


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"result": "ERROR", "detail": "no script"}, ensure_ascii=False))
        return 0
    path = sys.argv[1]
    ext = sys.argv[2] if len(sys.argv) > 2 else ""
    shim = make_shim()
    sys.path.insert(0, shim)
    sys.path.insert(0, os.path.dirname(os.path.abspath(path)))
    try:
        spec = importlib.util.spec_from_file_location("l3_spider_mod", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as e:
        print(json.dumps({"result": "ERROR",
                          "detail": "load:%s:%s" % (type(e).__name__, str(e)[:100])},
                         ensure_ascii=False))
        return 0
    cls = None
    for name in dir(mod):
        obj = getattr(mod, name)
        if isinstance(obj, type) and hasattr(obj, "homeContent"):
            cls = obj
            break
    if cls is None:
        print(json.dumps({"result": "ERROR", "detail": "no Spider class"}, ensure_ascii=False))
        return 0
    try:
        sp = cls()
        try:
            sp.init(ext)
        except Exception:
            pass
        home = None
        try:
            home = sp.homeContent(False)
        except Exception:
            try:
                home = sp.homeContent(None)
            except Exception:
                home = None
        items = []
        classes = []
        if isinstance(home, dict):
            items = home.get("list") or home.get("videoList") or []
            classes = home.get("class") or home.get("classes") or []
        if non_empty_list(items):
            print(json.dumps({"result": "OK", "detail": "home list=%d" % len(items)},
                             ensure_ascii=False))
            return 0
        if non_empty_list(classes):
            tid = ""
            first = classes[0]
            if isinstance(first, dict):
                tid = first.get("type_id") or first.get("id") or ""
            else:
                tid = str(first)
            try:
                cat = sp.categoryContent(tid, "1", False, {})
                if isinstance(cat, dict):
                    lst = cat.get("list") or cat.get("videoList") or []
                    if non_empty_list(lst):
                        print(json.dumps({"result": "OK",
                                          "detail": "category %s list=%d" % (tid, len(lst))},
                                         ensure_ascii=False))
                        return 0
                    print(json.dumps({"result": "EMPTY",
                                      "detail": "category %s empty" % tid}, ensure_ascii=False))
                    return 0
            except Exception as e:
                print(json.dumps({"result": "EMPTY",
                                  "detail": "category:%s:%s" % (type(e).__name__, str(e)[:80])},
                                 ensure_ascii=False))
                return 0
        # 回退：homeVideoContent
        try:
            hv = sp.homeVideoContent()
            if isinstance(hv, dict) and non_empty_list(hv.get("list") or []):
                print(json.dumps({"result": "OK", "detail": "homeVideo list=%d" %
                                  len(hv.get("list") or [])}, ensure_ascii=False))
                return 0
        except Exception:
            pass
        print(json.dumps({"result": "EMPTY", "detail": "no content"}, ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"result": "ERROR",
                          "detail": "%s:%s" % (type(e).__name__, str(e)[:100])},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
