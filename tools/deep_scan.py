# -*- coding: utf-8 -*-
"""deep_scan.py - 在 APK 的 dex / so / assets 二进制里扫关键字（UTF-8 与 UTF-16LE 双编码）
用法: python tools/deep_scan.py <apk路径> [关键字...]
"""
import sys, zipfile, re

KEYS = ["storeHouse", "storeHouses", "sourceUrl", "sourceName", "sourceBean",
        "urls", "sites", "spider", "jarCache", "custom_store_house",
        "MoreSourceBean", "SiteBean", "SourceBean", "Depot", "parseApi",
        "echo-skip", "csp_", "py_", "js_", "md5;", "img+", "MoreSourceBean"]

def patterns(k):
    return [k.encode("utf-8"), k.encode("utf-16-le")]

def scan(apk, keys):
    z = zipfile.ZipFile(apk)
    targets = [e for e in z.namelist()
               if e.endswith(".dex") or e.endswith(".so")
               or e.startswith("assets/") and e.endswith((".json", ".js", ".jar", ".txt", ".py"))]
    hits = {k: {} for k in keys}
    for name in targets:
        try:
            data = z.read(name)
        except Exception:
            continue
        for k in keys:
            c = 0
            for p in patterns(k):
                c += data.count(p)
            if c:
                hits[k][name] = c
    print("== APK: %s ==" % apk)
    print("扫描条目数: %d" % len(targets))
    for k in keys:
        d = hits[k]
        total = sum(d.values())
        top = sorted(d.items(), key=lambda x: -x[1])[:4]
        print("%-18s total=%-6d %s" % (k, total, ", ".join("%s:%d" % (n.split("/")[-1], c) for n, c in top)))
    z.close()

if __name__ == "__main__":
    apk = sys.argv[1]
    keys = sys.argv[2:] or KEYS
    scan(apk, keys)
