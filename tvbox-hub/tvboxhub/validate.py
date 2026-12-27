# -*- coding: utf-8 -*-
"""tvboxhub.validate —— 自建仓交付物校验器（纯标准库）

用法:
  python -m tvboxhub.validate --dir dist/mine
  python -m tvboxhub.validate --dir dist/mine --base https://user.github.io/repo/
  python -m tvboxhub.validate --dir dist/mine --fetch

校验重点:
  1. 单仓/多仓结构不混写：单仓有 sites 无 urls；多仓有 urls 无 sites
  2. key/type/api 必填，key 文件内唯一
  3. api/ext 不允许残留 ./ 或 / 相对路径
  4. 图片伪装 jar 的 spider 必须带 img+；spider 必须是 http(s)
  5. multi.json 必须是公网绝对地址，且指向存在的单仓文件
  6. index.json 与真实文件、站点总数一致
"""
import argparse
import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request

PLACEHOLDER = "你的域名"


def _is_http(u):
    p = urllib.parse.urlsplit(u or "")
    return p.scheme in ("http", "https") and bool(p.netloc)


def _fetch(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "okhttp/3.15", "Accept": "*/*"})
    ctx = ssl._create_unverified_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.status, r.read()


def validate_export(out_dir, allow_placeholder=False, base="", fetch=False):
    errors, warnings = [], []
    stats = {}
    if not os.path.isdir(out_dir):
        return {"ok": False, "errors": ["目录不存在: %s" % out_dir], "warnings": [], "stats": {}}

    names = sorted(f for f in os.listdir(out_dir) if f.endswith(".json"))
    multi_roots = ("multi.json", "tvbox.json")
    singles = [f for f in names if f not in ("index.json",) + multi_roots]
    if not singles:
        errors.append("没有单仓文件")

    total = 0
    sites_by_file = {}
    no_md5 = 0
    for fn in singles:
        path = os.path.join(out_dir, fn)
        try:
            j = json.load(open(path, encoding="utf-8"))
        except Exception as e:
            errors.append("%s: JSON 解析失败 %s" % (fn, str(e)[:80]))
            continue
        if not isinstance(j, dict):
            errors.append("%s: 顶层不是对象" % fn)
            continue
        if "urls" in j:
            errors.append("%s: 单仓文件不应包含 urls" % fn)
        sites = j.get("sites")
        if not isinstance(sites, list) or not sites:
            errors.append("%s: sites 缺失或为空" % fn)
            sites = sites if isinstance(sites, list) else []

        spider = j.get("spider")
        if spider:
            if not isinstance(spider, str):
                errors.append("%s: spider 不是字符串" % fn)
            else:
                raw = spider[4:] if spider.startswith("img+") else spider
                if not _is_http(raw):
                    errors.append("%s: spider 不是 http(s) 地址: %s" % (fn, spider[:80]))
                p = urllib.parse.urlsplit(raw).path.lower()
                if re.search(r"\.(jpe?g|png|webp)$", p) and not spider.startswith("img+"):
                    errors.append("%s: 图片伪装 jar 的 spider 缺少 img+ 前缀: %s" % (fn, spider[:90]))
                if ";md5;" not in spider:
                    no_md5 += 1

        seen = set()
        for idx, s in enumerate(sites):
            loc = "%s[%d]" % (fn, idx)
            if not isinstance(s, dict):
                errors.append("%s: 站点不是对象" % loc)
                continue
            key, api, typ = s.get("key"), s.get("api"), s.get("type")
            if not isinstance(key, str) or not key.strip():
                errors.append("%s: 缺 key" % loc)
            elif key in seen:
                errors.append("%s: key 重复 %s" % (loc, key))
            else:
                seen.add(key)
            if not isinstance(api, str) or not api.strip():
                errors.append("%s: 缺 api" % loc)
            else:
                api = api.strip()
                if api.startswith(("./", "../", "/")):
                    errors.append("%s: api 仍是相对路径: %s" % (loc, api[:80]))
                elif not (api.startswith(("csp_", "py_", "img+")) or _is_http(api)):
                    errors.append("%s: api 既不是 http 也不是 csp_/py_: %s" % (loc, api[:80]))
            if isinstance(typ, bool) or not isinstance(typ, int):
                errors.append("%s: type 不是整数: %r" % (loc, typ))

            ext = s.get("ext")
            if ext not in (None, ""):
                if not isinstance(ext, str):
                    errors.append("%s: ext 不是字符串" % loc)
                elif ext.strip().startswith(("./", "../", "/")):
                    errors.append("%s: ext 仍是相对路径: %s" % (loc, ext[:80]))

            if isinstance(key, str) and key.startswith("csp_") and typ not in (0, 3):
                warnings.append("%s: csp_ 前缀但 type=%r" % (loc, typ))
            if isinstance(key, str) and key.startswith("py_") and typ not in (3, 100, 101, 300, 400):
                warnings.append("%s: py_ 前缀但 type=%r" % (loc, typ))

        sites_by_file[fn] = len(sites)
        total += len(sites)

    if no_md5:
        warnings.append("%d 份单仓 spider 未带 ;md5;，jarCache 可能缓存一周" % no_md5)

    # multi.json / tvbox.json（两者都是多仓入口，内容应一致）
    for root in multi_roots:
        mp = os.path.join(out_dir, root)
        if not os.path.exists(mp):
            if root == "multi.json":
                errors.append("缺少 multi.json")
            continue
        try:
            m = json.load(open(mp, encoding="utf-8"))
        except Exception as e:
            errors.append("%s 解析失败: %s" % (root, str(e)[:80]))
            m = None
        if isinstance(m, dict):
            if "sites" in m:
                errors.append("%s 不应包含 sites" % root)
            urls = m.get("urls")
            if not isinstance(urls, list) or not urls:
                errors.append("%s.urls 缺失或为空" % root)
                urls = []
            seen_urls, referenced = set(), set()
            base = (base or "").strip().rstrip("/")
            for i, u in enumerate(urls):
                if not isinstance(u, dict):
                    errors.append("%s.urls[%d] 不是对象" % (root, i))
                    continue
                url = u.get("url")
                if not isinstance(url, str) or not url.strip():
                    errors.append("%s.urls[%d] 缺 url" % (root, i))
                    continue
                url = url.strip()
                if PLACEHOLDER in url:
                    if not allow_placeholder:
                        errors.append("%s.urls[%d] 仍是占位域名: %s" % (root, i, url))
                elif not _is_http(url):
                    errors.append("%s.urls[%d] 不是 http(s): %s" % (root, i, url))
                elif base and not url.startswith(base + "/"):
                    errors.append("%s.urls[%d] 不以 public_base 开头: %s" % (root, i, url))
                if url in seen_urls:
                    errors.append("%s.urls[%d] 重复: %s" % (root, i, url))
                seen_urls.add(url)
                fn = os.path.basename(urllib.parse.urlsplit(url).path)
                if fn not in singles:
                    errors.append("%s.urls[%d] 指向不存在的单仓: %s" % (root, i, fn))
                referenced.add(fn)
            missing = sorted(set(singles) - referenced)
            if missing:
                errors.append("%s 未引用单仓: %s" % (root, ", ".join(missing[:8])))
        elif m is not None:
            errors.append("%s 顶层不是对象" % root)

    # index.json
    ip = os.path.join(out_dir, "index.json")
    if not os.path.exists(ip):
        errors.append("缺少 index.json")
    else:
        try:
            idx = json.load(open(ip, encoding="utf-8"))
        except Exception as e:
            errors.append("index.json 解析失败: %s" % str(e)[:80])
            idx = None
        if isinstance(idx, dict):
            if idx.get("total_sites") != total:
                errors.append("index.total_sites=%r 与实际 %d 不一致" % (idx.get("total_sites"), total))
            idx_files = {f.get("file"): f for f in (idx.get("files") or []) if isinstance(f, dict)}
            if set(idx_files) != set(singles):
                errors.append("index.files 与实际单仓文件不一致")
            for fn in singles:
                if fn in idx_files and idx_files[fn].get("sites") != sites_by_file.get(fn):
                    errors.append("index 中 %s 站点数不一致" % fn)

    # 可选：公网抓取验证
    if fetch and not errors:
        try:
            m = json.load(open(os.path.join(out_dir, "multi.json"), encoding="utf-8"))
            for u in m.get("urls") or []:
                url = u.get("url")
                if not _is_http(url) or PLACEHOLDER in url:
                    errors.append("fetch: 非公网地址 %s" % url)
                    continue
                st, body = _fetch(url)
                if st != 200 or not body:
                    errors.append("fetch: %s -> HTTP %s" % (url, st))
                    continue
                try:
                    j = json.loads(body.decode("utf-8-sig"))
                except Exception as e:
                    errors.append("fetch: %s 不是 JSON: %s" % (url, str(e)[:60]))
                    continue
                if "sites" not in j and "urls" not in j:
                    errors.append("fetch: %s 缺少 sites/urls" % url)
        except Exception as e:
            errors.append("fetch 失败: %s" % str(e)[:120])

    stats.update({"single_files": len(singles), "total_sites": total, "sites_by_file": sites_by_file})
    return {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dist", "mine"))
    ap.add_argument("--base", default=os.environ.get("TVBOX_PUBLIC_BASE", ""))
    ap.add_argument("--allow-placeholder", action="store_true")
    ap.add_argument("--fetch", action="store_true")
    a = ap.parse_args()
    r = validate_export(a.dir, allow_placeholder=a.allow_placeholder, base=a.base, fetch=a.fetch)
    print(json.dumps(r, ensure_ascii=False, indent=1, default=str))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
