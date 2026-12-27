# -*- coding: utf-8 -*-
"""discover_entries.py —— 主动发现新的 TVBox 入口（多代码托管站点）

支持站点：
  github   api.github.com            搜索 10 次/分钟（未认证，公网 NAT 下是共享额度）
  gitlab   gitlab.com/api/v4         宽松，直接把项目名搜出来
  codeberg codeberg.org/api/v1       经常 429，带重试；失败不影响其它站点

不支持自动发现（已在报告里说明原因）：
  cnb.cool  —— 搜索接口要授权（api.cnb.cool 401），网页是 SPA
  gitee     —— 搜索接口要 access_token，网页搜索被 JS 挑战

用法：
  python tools/discover_entries.py                          # 默认 github+gitlab+codeberg
  python tools/discover_entries.py --hosts github,gitlab
  python tools/discover_entries.py --repos 20 --per-repo 6 --merge
产出：data/discovered.json
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

PRJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PRJ, "tools"))
import tvbox as T  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 tvbox-hub-discover"}
QUERIES = ["tvbox", "tvbox json", "影视仓"]
BAD_PATH = re.compile(r"(node_modules|\.github/|/\.git/|package\.json|package-lock|tsconfig|"
                      r"settings\.json|manifest\.json|composer\.json|\.eslintrc|app\.json)", re.I)
GOOD_HINT = re.compile(r"(tvbox|api|multi|duo|dc|dang|json|index|box|ysc|ying|store|line|lib)", re.I)
SKIP_PATH = re.compile(r"(samples/|/demo|selftest|public-sources|\.min\.)", re.I)


def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


# ---------------------------------------------------------------- 各站点适配
def gh_repos(limit):
    out, seen = [], set()
    for q in QUERIES:
        url = ("https://api.github.com/search/repositories?q=%s&sort=stars&per_page=40"
               % urllib.parse.quote(q + " in:name,description"))
        j = None
        for attempt in range(3):
            try:
                j = http_json(url)
                break
            except Exception as e:
                print("  [github retry %d] %s -> %s" % (attempt + 1, q, e))
                time.sleep(12)
        if not j:
            continue
        for it in j.get("items") or []:
            fn = it.get("full_name")
            if fn and fn not in seen:
                seen.add(fn)
                out.append({"host": "github", "repo": fn, "id": fn,
                            "branch": it.get("default_branch") or "main",
                            "stars": it.get("stargazers_count") or 0,
                            "push": it.get("pushed_at") or ""})
        time.sleep(7)
    return out[:limit]


def gl_repos(limit):
    out, seen = [], set()
    for q in QUERIES:
        url = ("https://gitlab.com/api/v4/projects?search=%s&per_page=40&order_by=last_activity_at"
               % urllib.parse.quote(q))
        j = None
        for attempt in range(3):
            try:
                j = http_json(url)
                break
            except Exception as e:
                print("  [gitlab retry %d] %s -> %s" % (attempt + 1, q, e))
                time.sleep(15)
        if not j:
            continue
        for it in j or []:
            p = it.get("path_with_namespace")
            if p and p not in seen:
                seen.add(p)
                out.append({"host": "gitlab", "repo": p, "id": it.get("id"),
                            "branch": it.get("default_branch") or "main",
                            "stars": it.get("star_count") or 0,
                            "push": it.get("last_activity_at") or ""})
        time.sleep(2)
    return out[:limit]


def cb_repos(limit):
    out, seen = [], set()
    for q in QUERIES:
        url = "https://codeberg.org/api/v1/repos/search?q=%s&limit=40&sort=updated" % urllib.parse.quote(q)
        j = None
        for attempt in range(3):
            try:
                j = http_json(url)
                break
            except Exception as e:
                print("  [codeberg retry %d] %s -> %s" % (attempt + 1, q, e))
                time.sleep(20)
        if not j:
            continue
        for it in j.get("data") or []:
            fn = it.get("full_name")
            if fn and fn not in seen:
                seen.add(fn)
                out.append({"host": "codeberg", "repo": fn, "id": fn,
                            "branch": it.get("default_branch") or "main",
                            "stars": it.get("stars_count") or 0,
                            "push": it.get("updated_at") or ""})
        time.sleep(3)
    return out[:limit]


def list_files(rep):
    """列仓库里的候选配置文件（每个仓库 1 次 API 调用）"""
    h = rep["host"]
    try:
        if h == "github":
            j = http_json("https://api.github.com/repos/%s/git/trees/%s?recursive=1"
                          % (rep["repo"], rep["branch"]))
            nodes = [(n.get("path"), n.get("type"), n.get("size") or 0) for n in (j.get("tree") or [])]
        elif h == "gitlab":
            nodes = []
            page = 1
            while page <= 3:
                j = http_json("https://gitlab.com/api/v4/projects/%s/repository/tree?recursive=true"
                              "&per_page=100&page=%d" % (rep["id"], page))
                if not j:
                    break
                for n in j:
                    nodes.append((n.get("path"), n.get("type"), 0))
                if len(j) < 100:
                    break
                page += 1
        else:  # codeberg (gitea)
            j = http_json("https://codeberg.org/api/v1/repos/%s/git/trees/%s?recursive=true"
                          % (rep["repo"], rep["branch"]))
            nodes = [(n.get("path"), n.get("type"), n.get("size") or 0) for n in (j.get("tree") or [])]
    except Exception:
        return []
    files = []
    for path, typ, size in nodes:
        if not path or typ not in ("blob", None):
            continue
        low = path.lower()
        if not low.endswith((".json", ".txt")) or BAD_PATH.search(path) or path.count("/") > 3:
            continue
        if not GOOD_HINT.search(path.rsplit("/", 1)[-1]) and not GOOD_HINT.search(path):
            continue
        files.append({"path": path, "size": size})
    files.sort(key=lambda x: x["size"])
    return files


def raw_urls(rep, path):
    p = urllib.parse.quote(path)
    h, repo, br = rep["host"], rep["repo"], rep["branch"]
    if h == "github":
        raw = "https://raw.githubusercontent.com/%s/%s/%s" % (repo, br, p)
        return [raw, "https://gh-proxy.com/" + raw,
                "https://cdn.jsdelivr.net/gh/%s@%s/%s" % (repo, br, path)]
    if h == "gitlab":
        raw = "https://gitlab.com/%s/-/raw/%s/%s" % (repo, br, p)
        return [raw, "https://jihulab.com/%s/-/raw/%s/%s" % (repo, br, p), raw]
    raw = "https://codeberg.org/%s/raw/branch/%s/%s" % (repo, br, p)
    return [raw, raw]


def check_one(item):
    rep, f = item
    for u in raw_urls(rep, f["path"]):
        st, body, ct, ms, err = T.fetch(u, timeout=10)
        if not body or len(body) < 40:
            continue
        info = T.classify(body)
        kind = info.get("kind")
        if kind in ("MULTI", "STOREHOUSE"):
            try:
                n = len(T.load_json(T.decode(body)).get("urls") or [])
            except Exception:
                n = 0
            if n >= 2:
                return {"url": u, "host": rep["host"], "repo": rep["repo"], "path": f["path"],
                        "kind": kind, "children": n, "sites": 0,
                        "label": "%s/%s" % (rep["repo"].split("/")[-1], n)}
        if kind == "SINGLE":
            s = info.get("sites") or 0
            if s >= 5:
                return {"url": u, "host": rep["host"], "repo": rep["repo"], "path": f["path"],
                        "kind": kind, "children": 0, "sites": s,
                        "label": "%s %d站" % (rep["repo"].split("/")[-1], s)}
    return None


def discover(hosts=("github", "gitlab", "codeberg"), repos_per_host=15, per_repo=6, say=print):
    repos = []
    for h in hosts:
        fn = {"github": gh_repos, "gitlab": gl_repos, "codeberg": cb_repos}.get(h)
        if not fn:
            continue
        say("  搜索 %s …" % h)
        try:
            got = fn(repos_per_host)
        except Exception as e:
            say("  %s 搜索失败：%s" % (h, e))
            continue
        for r in got:
            r["stars"] = r.get("stars") or 0
        repos += got[:repos_per_host]
        say("    %s 命中 %d 个仓库" % (h, len(got)))
    if not repos:
        return []

    tasks = []
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        for rep, files in zip(repos, ex.map(list_files, repos)):
            if not files:
                continue
            for f in files[:per_repo]:
                if f["size"] and f["size"] > 4_000_000:
                    continue
                tasks.append((rep, f))
    say("  候选文件 %d 个" % len(tasks))

    found = []
    with cf.ThreadPoolExecutor(max_workers=24) as ex:
        for r in ex.map(check_one, tasks):
            if r:
                found.append(r)
    seen, keep = set(), []
    for r in sorted(found, key=lambda x: (-x["children"], -x["sites"])):
        k = r["repo"] + r["path"]
        if k in seen:
            continue
        seen.add(k)
        keep.append(r)
    return keep


def merge_into_settings(keep, say=print):
    sys.path.insert(0, os.path.join(PRJ, "tvbox-hub"))
    from tvboxhub import core  # noqa
    cand = list(core.load_settings().get("candidates") or [])
    have = {line.partition("|")[0].strip() for line in cand}
    c = core.con_open()
    try:
        for r in c.execute("SELECT url FROM source"):
            have.add((r["url"] or "").strip())
    except Exception:
        pass
    # 池里已验证过的都一起并（本次被限流时也不至于空手）
    allk = list(keep)
    try:
        for x in json.load(open(os.path.join(PRJ, "data", "discovered_pool.json"), encoding="utf-8")):
            if x.get("url") and x["url"] not in {k["url"] for k in allk}:
                allk.append(x)
    except Exception:
        pass
    allk.sort(key=lambda x: (-x.get("children", 0), -x.get("sites", 0)))
    per_repo, add = {}, 0
    for r in allk:
        if SKIP_PATH.search(r["path"]) or r["url"] in have or per_repo.get(r["repo"], 0) >= 2:
            continue
        if len(cand) >= 90:
            break
        per_repo[r["repo"]] = per_repo.get(r["repo"], 0) + 1
        cand.append("%s|%s" % (r["url"], r["label"]))
        have.add(r["url"])
        add += 1
    core.save_settings({"candidates": cand})
    say("  已并入采集清单：新增 %d 条，清单共 %d 条" % (add, len(cand)))
    return add


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", default="github,gitlab,codeberg")
    ap.add_argument("--repos", type=int, default=15, help="每个站点最多取多少个仓库")
    ap.add_argument("--per-repo", type=int, default=6)
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--merge-only", action="store_true", help="不联网，只把已发现的池子并进清单")
    a = ap.parse_args()
    if a.merge_only:
        print("只并从池子并清单 …")
        merge_into_settings([])
        return
    hosts = [h.strip() for h in a.hosts.split(",") if h.strip()]

    print("① 搜索仓库（%s）…" % ",".join(hosts))
    keep = discover(hosts, a.repos, a.per_repo)
    print("② 有效入口 %d 个" % len(keep))
    out = os.path.join(PRJ, "data", "discovered.json")
    json.dump(keep, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # 累积池：避免下次被限流时把上次的战果冲掉
    pool_path = os.path.join(PRJ, "data", "discovered_pool.json")
    pool = []
    try:
        pool = json.load(open(pool_path, encoding="utf-8"))
    except Exception:
        pool = []
    urls = {x.get("url") for x in pool}
    for r in keep:
        if r["url"] not in urls:
            pool.append(r)
    json.dump(pool, open(pool_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("   累积池共 %d 条（本次新增 %d）" % (len(pool), len(pool) - len(urls)))
    print("③ 已写 %s" % out)
    for r in keep[:25]:
        print("   [%s/%s] children=%s sites=%s  %s" % (r["host"], r["kind"], r["children"], r["sites"], r["label"]))
        print("        %s" % r["url"][:110])
    if a.merge:
        print("④ 并入清单 …")
        merge_into_settings(keep)


if __name__ == "__main__":
    main()
