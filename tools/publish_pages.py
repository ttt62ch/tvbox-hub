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
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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
    a = ap.parse_args()

    dist = os.path.abspath(a.dist)
    if not os.path.isdir(dist):
        raise SystemExit("dist not found: %s" % dist)
    if not os.path.exists(os.path.join(dist, "multi.json")):
        raise SystemExit("multi.json not found in %s" % dist)

    env = os.environ.copy()
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    # 本地凭据管理器在计划任务里也能取到；如果设置了 GH_CONFIG_DIR 则保留
    branch = a.branch
    tmp = tempfile.mkdtemp(prefix="tvbox-pages-")
    os.rmdir(tmp)
    created = False
    try:
        ls = git(["ls-remote", "--heads", "origin", branch], check=False, env=env, retries=4)
        exists = bool(ls.stdout.strip())
        if exists:
            git(["fetch", "origin", branch], env=env, retries=4)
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
        open(os.path.join(tmp, ".nojekyll"), "w").write("")

        git(["add", "-A"], cwd=tmp, env=env)
        st = git(["status", "--porcelain"], cwd=tmp, env=env)
        if not st.stdout.strip():
            print("publish-pages: no changes")
            return
        msg = a.message or ("pages: publish %s" % os.path.basename(dist))
        git(["-c", "user.name=ttt62ch", "-c", "user.email=ttt62ch@users.noreply.github.com",
             "commit", "-m", msg], cwd=tmp, env=env)
        if a.no_push:
            print("publish-pages: committed (no-push) %s" % msg)
            return
        git(["push", "origin", "HEAD:refs/heads/" + branch], cwd=tmp, env=env, retries=5)
        print("publish-pages: pushed %s -> %s" % (msg, branch))
    finally:
        if created:
            git(["worktree", "remove", "--force", tmp], check=False, env=env)
            git(["branch", "-D", branch], check=False, env=env)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
