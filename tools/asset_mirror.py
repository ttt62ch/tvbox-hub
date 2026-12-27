# -*- coding: utf-8 -*-
"""asset_mirror.py —— 自建 jar/脚本载体镜像（Phase 5）

用法：
  python tools/asset_mirror.py --limit 20 --apply --out data/assets --base https://cdn.example.com/tvbox-assets

说明：
  - 只镜像 site.carrier 中引用到的 jar 载体（含 img+ 图片封装 jar）；
  - 下载后计算 sha256/md5、保存到 out 目录，并写入 asset 表；
  - base 是你自己的对象存储/CDN/服务器上的静态目录地址；导出时 build_export 会把
    spider 自动改写为 asset.mirror_url（保留 img+ 前缀）；
  - 默认只 dry-run 列出待镜像载体，--apply 才真正下载写库。
"""
import argparse
import datetime
import hashlib
import io
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tvbox as T


def _check_asset(body):
    """轻量安全检查：图片封装 / zip+classes.dex，拒绝空文件/伪 jar"""
    if not body:
        return False, "empty body"
    if body[:3] == b"\xff\xd8\xff":
        return True, "image/jpeg"
    if body[:4] == b"\x89PNG":
        return True, "image/png"
    if body[:4] != b"PK\x03\x04":
        return False, "not jar/zip/image"
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            names = z.namelist()
            if not any(n.endswith("classes.dex") for n in names):
                return False, "jar missing classes.dex"
            bad = z.testzip()
            if bad:
                return False, "jar corrupt: %s" % bad
        return True, "jar+dex"
    except Exception as e:
        return False, "bad jar: %s" % str(e)[:80]


def _is_fresh(ts, days):
    if not ts:
        return False
    try:
        t = datetime.datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S")
        return (datetime.datetime.now() - t).total_seconds() < days * 86400
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--out", default=os.path.join(T.ROOT, "data", "assets"))
    ap.add_argument("--base", default="", help="镜像公网基址，如 https://cdn.example.com/tvbox-assets")
    ap.add_argument("--manifest", default=os.path.join(T.ROOT, "data", "assets.json"),
                    help="镜像清单 JSON（提交到仓库后云端导出也会改写 spider）")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--skip-existing", action="store_true", help="跳过 asset 表里已 OK 且已有 mirror_url 的载体")
    ap.add_argument("--refresh-days", type=int, default=0,
                    help="已镜像载体超过 N 天后重新下载校验；0 表示不刷新")
    ap.add_argument("--max-mb", type=int, default=50, help="单个载体最大体积(MB)，超过跳过")
    ap.add_argument("--timeout", type=int, default=20)
    a = ap.parse_args()

    con = T.db()
    urls = []
    seen = set()
    for r in con.execute("SELECT DISTINCT carrier FROM site WHERE carrier LIKE 'jar:%' ORDER BY carrier"):
        car = (r["carrier"] or "").split(":", 1)[1].strip()
        if car.startswith("img+"):
            car = car[4:]
        if not car.startswith(("http://", "https://")) or car in seen:
            continue
        seen.add(car)
        urls.append(car)
    if a.skip_existing or a.refresh_days > 0:
        done = set()
        for r in con.execute("SELECT origin_url,last_check FROM asset WHERE status='OK' AND COALESCE(mirror_url,'')!=''"):
            if a.refresh_days > 0 and not _is_fresh(r["last_check"], a.refresh_days):
                continue
            done.add(r["origin_url"])
        urls = [u for u in urls if u not in done]
    urls = urls[:max(0, a.limit)] if a.limit else urls
    print("asset-mirror: carriers=%d apply=%s base=%s refresh_days=%d max_mb=%d" % (
        len(urls), a.apply, a.base or "(empty)", a.refresh_days, a.max_mb))
    if not a.apply:
        for u in urls[:10]:
            print("  ", u)
        return
    if not a.base:
        print("需要 --base（你的静态镜像地址）才能写 mirror_url；本次只下载到本地。")
    os.makedirs(a.out, exist_ok=True)
    ok = fail = 0
    for u in urls:
        st, body, ct, ms, err = T.fetch(u, timeout=a.timeout)
        if not body:
            fail += 1
            con.execute("INSERT INTO asset(origin_url,kind,status,last_check,detail) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(origin_url) DO UPDATE SET status='FAIL',last_check=excluded.last_check,detail=excluded.detail",
                        (u, "jar", "FAIL", T.now(), str(err)[:200]))
            continue
        if a.max_mb and len(body) > a.max_mb * 1024 * 1024:
            fail += 1
            con.execute("INSERT INTO asset(origin_url,kind,status,last_check,detail) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(origin_url) DO UPDATE SET status='FAIL',last_check=excluded.last_check,detail=excluded.detail",
                        (u, "jar", "FAIL", T.now(), "too large %dB > %dMB" % (len(body), a.max_mb)))
            continue
        ok_body, why = _check_asset(body)
        if not ok_body:
            fail += 1
            con.execute("INSERT INTO asset(origin_url,kind,status,last_check,detail) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(origin_url) DO UPDATE SET status='FAIL',last_check=excluded.last_check,detail=excluded.detail",
                        (u, "jar", "FAIL", T.now(), str(why)[:200]))
            continue
        md5 = hashlib.md5(body).hexdigest()
        sha = hashlib.sha256(body).hexdigest()
        ext = ".jar"
        if body[:3] == b"\xff\xd8\xff":
            ext = ".jpg"
        elif body[:4] == b"\x89PNG":
            ext = ".png"
        fn = md5[:16] + ext
        open(os.path.join(a.out, fn), "wb").write(body)
        mirror = (a.base.rstrip("/") + "/" + fn) if a.base else ""
        con.execute("INSERT INTO asset(origin_url,mirror_url,kind,sha256,md5,size,status,last_check,detail,local_path) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(origin_url) DO UPDATE SET "
                    "mirror_url=excluded.mirror_url,kind=excluded.kind,sha256=excluded.sha256,md5=excluded.md5,"
                    "size=excluded.size,status=excluded.status,last_check=excluded.last_check,detail=excluded.detail,local_path=excluded.local_path",
                    (u, mirror, "jar", sha, md5, len(body), "OK", T.now(),
                     ("%s %dB" % (ct or "", len(body)))[:200], os.path.join(a.out, fn)))
        ok += 1
    con.commit()
    manifest = {}
    if os.path.exists(a.manifest):
        try:
            manifest = json.load(open(a.manifest, encoding="utf-8"))
        except Exception:
            manifest = {}
    for r in con.execute("SELECT origin_url,mirror_url FROM asset WHERE status='OK' AND COALESCE(mirror_url,'')!=''"):
        manifest[r["origin_url"]] = r["mirror_url"]
    os.makedirs(os.path.dirname(os.path.abspath(a.manifest)), exist_ok=True)
    json.dump(manifest, open(a.manifest, "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
    print("asset-mirror: ok=%d fail=%d manifest=%s (%d)" % (ok, fail, a.manifest, len(manifest)))


if __name__ == "__main__":
    main()
