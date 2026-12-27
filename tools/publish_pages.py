# -*- coding: utf-8 -*-
"""publish_pages.py -- 把本地导出的 dist/mine 发布到 gh-pages 分支（本地为主方案）

用法：
  python tools/publish_pages.py
  python tools/publish_pages.py --dist tvbox-hub/dist/mine --branch gh-pages

说明：
  - 只把 dist/mine 内容（JSON + assets + dashboard + .nojekyll）提交到 gh-pages；
  - 不改 main 分支，不提交数据库；GitHub Pages 从 gh-pages 分支发布；
  - 需要本机 Git 已配置可非交互推送 GitHub 的凭据（Windows Credential Manager / SSH）。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _get(url, tries=4, timeout=30):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tvbox-publish-verify"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read(), r.status
        except Exception as e:
            last = e
            time.sleep(2 * (i + 1))
    raise last


def verify_public(base):
    """发布后抽查公网交付物：多仓、看板、首/中/尾单仓及被引用资产"""
    base = base.rstrip("/") + "/"
    errs = []
    raw, _ = _get(base + "multi.json")
    m = json.loads(raw)
    urls = [x.get("url") if isinstance(x, dict) else x for x in (m.get("urls") or [])]
    if not urls:
        raise RuntimeError("public multi.json has no urls")
    for name in ("tvbox.json", "dashboard.html"):
        b, _ = _get(base + name)
        if len(b) < 20:
            errs.append("%s too small" % name)
    picks = sorted({0, len(urls) // 2, len(urls) - 1})
    assets = set()
    for idx in picks:
        u = urls[idx]
        if not str(u).startswith(base):
            errs.append("multi url not under base: %s" % u)
            continue
        b, _ = _get(u)
        j = json.loads(b)
        if "sites" not in j or "urls" in j:
            errs.append("not single repo: %s" % u)
        sp = j.get("spider") or ""
        if isinstance(sp, str) and sp.startswith(base + "assets/"):
            assets.add(sp)
    for au in sorted(assets):
        b, _ = _get(au)
        if not b:
            errs.append("empty asset: %s" % au)
    if errs:
        raise RuntimeError("public verify failed: " + "; ".join(errs[:5]))
    print("publish-pages: public verify ok urls=%d sampled=%d assets=%d" % (len(urls), len(picks), len(assets)))


def run(args, cwd=ROOT, check=True, env=None, retries=1):
    p = None
    for attempt in range(max(1, retries)):
        p = subprocess.run(args, cwd=cwd, text=True, capture_output=True, env=env)
        if p.returncode == 0:
            return p
        if attempt + 1 < retries:
            time.sleep(4 * (attempt + 1))
    if check and p.returncode != 0:
        raise RuntimeError("cmd failed (%s): %s\n%s\n%s" % (p.returncode, " ".join(args), p.stdout[-2000:], p.stderr[-2000:]))
    return p


def git(args, **kw):
    return run(["git", "-c", "http.version=HTTP/1.1"] + args, **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", default=os.path.join(ROOT, "tvbox-hub", "dist", "mine"))
    ap.add_argument("--branch", default="gh-pages")
    ap.add_argument("--message", default="")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--base", default="https://ttt62ch.github.io/tvbox-hub/")
    ap.add_argument("--no-verify", action="store_true")
    a = ap.parse_args()

    dist = os.path.abspath(a.dist)
    if not os.path.isdir(dist):
        raise SystemExit("dist not found: %s" % dist)
    if not os.path.exists(os.path.join(dist, "multi.json")):
        raise SystemExit("multi.json not found in %s" % dist)

    env = os.environ.copy()
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    # 避免外部环境里无权限的 GITHUB_TOKEN 覆盖本机凭据管理器
    env.pop("GITHUB_TOKEN", None)
    env.pop("GH_TOKEN", None)
    # 本地凭据管理器在计划任务里也能取到；如果设置了 GH_CONFIG_DIR 则保留
    branch = a.branch
    tmp = tempfile.mkdtemp(prefix="tvbox-pages-")
    os.rmdir(tmp)
    created = False
    try:
        ls = git(["ls-remote", "--heads", "origin", branch], check=False, env=env, retries=4)
        exists = bool(ls.stdout.strip())
        if exists:
            git(["fetch", "origin", "+refs/heads/%s:refs/remotes/origin/%s" % (branch, branch)],
                env=env, retries=4)
            git(["worktree", "add", "-B", branch, tmp, "origin/" + branch], env=env)
        else:
            git(["worktree", "add", "-B", branch, tmp], env=env)
        created = True

        for name in os.listdir(tmp):
            if name == ".git":
                continue
            p = os.path.join(tmp, name)
            if os.path.isdir(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
        for name in os.listdir(dist):
            src = os.path.join(dist, name)
            dst = os.path.join(tmp, name)
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
        manifest = os.path.join(ROOT, "data", "assets.json")
        if os.path.exists(manifest):
            shutil.copy2(manifest, os.path.join(tmp, "assets.json"))
        open(os.path.join(tmp, ".nojekyll"), "w").write("")

        git(["add", "-A"], cwd=tmp, env=env)
        st = git(["status", "--porcelain"], cwd=tmp, env=env)
        if not st.stdout.strip():
            print("publish-pages: no changes")
            if not a.no_verify and not a.no_push:
                verify_public(a.base)
            return
        msg = a.message or ("pages: publish %s" % os.path.basename(dist))
        git(["-c", "user.name=ttt62ch", "-c", "user.email=ttt62ch@users.noreply.github.com",
             "commit", "-m", msg], cwd=tmp, env=env)
        if a.no_push:
            print("publish-pages: committed (no-push) %s" % msg)
            return
        git(["push", "origin", "HEAD:refs/heads/" + branch], cwd=tmp, env=env, retries=5)
        print("publish-pages: pushed %s -> %s" % (msg, branch))
        if not a.no_verify:
            verify_public(a.base)
    finally:
        if created:
            git(["worktree", "remove", "--force", tmp], check=False, env=env)
            git(["branch", "-D", branch], check=False, env=env)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
