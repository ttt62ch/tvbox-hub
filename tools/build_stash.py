# -*- coding: utf-8 -*-
"""build_stash.py - 用"载体验证通过"的站点，生成可直接用的单仓 / 多仓配置文件

核心约束（这决定的产物结构）：
  单仓的 spider 是**全局字段**，一份配置只能挂一个 jar；
  所以不同 jar 的 csp_ 站点必须分文件，再用 urls 多仓串起来。
  而 cms / py / js 站点不吃 spider，可以随便混放。

用法: python tools/build_stash.py [--max 200]
产出: dist/mine/*.json  + dist/mine/multi.json
"""
import argparse, collections, json, os, re, sqlite3, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tvbox as T

OUTDIR = os.path.join(T.ROOT, "dist", "mine")


def clean_ext(ext):
    if ext is None:
        return ""
    e = str(ext).strip()
    if e.lower() in ("null", "undefined", "none", "[]", "{}"):
        return ""
    return e


def key_of(api, ext, used):
    base = api
    m = re.match(r"^(https?://|\./)", api)
    if m:
        host = re.sub(r"^https?://", "", api).split("/")[0]
        base = "cms_" + re.sub(r"[^0-9A-Za-z._-]", "_", host)[:24]
    if not base:
        base = "site"
    k = base
    n = 2
    while k in used:
        k = "%s_%d" % (base, n)
        n += 1
    used.add(k)
    return k


def site_obj(r, used):
    api = (r["api"] or "").strip()
    o = {"key": key_of(api, r["ext"], used), "name": r["name"] or api[:30], "type": int(r["type"] or 3), "api": api}
    e = clean_ext(r["ext"])
    if e:
        o["ext"] = e
    if r["searchable"] == 0:
        o["searchable"] = 0
    if r["quicksearch"] == 0:
        o["quickSearch"] = 0
    return o


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=200, help="单文件站点上限")
    a = ap.parse_args()
    os.makedirs(OUTDIR, exist_ok=True)
    con = sqlite3.connect(T.DB, timeout=30)
    con.row_factory = sqlite3.Row
    rows = con.execute("""
        SELECT id, sig, name, api, ext, type, engine, searchable, quicksearch, carrier, verdict
        FROM site WHERE verdict='OK'
    """).fetchall()
    print("verdict=OK 的站点: %d" % len(rows))

    # 按 sig 去重（同 api+ext 只留一条）
    seen = {}
    for r in rows:
        seen.setdefault(r["sig"], r)
    rows = list(seen.values())
    print("去重后: %d" % len(rows))

    groups = collections.defaultdict(list)   # carrier -> sites
    loose = []                                # cms/py/js 等不吃 spider 的
    for r in rows:
        car = r["carrier"] or ""
        kind = car.split(":")[0]
        if kind == "jar":
            groups[car].append(r)
        else:
            loose.append(r)

    files = []
    # 1) jar 分组：每组一份单仓
    ordered = sorted(groups.items(), key=lambda kv: -len(kv[1]))
    for i, (car, items) in enumerate(ordered):
        jar = car.split(":", 1)[1]
        # 主文件带上全部 loose 站点
        take = items[:a.max]
        use_loose = (i == 0)
        used = set()
        sites = [site_obj(r, used) for r in take]
        if use_loose:
            for r in loose[: max(0, a.max - len(sites))]:
                sites.append(site_obj(r, used))
        body = {
            "spider": jar,
            "sites": sites,
            "notice": "自建仓 · 站点经载体验证（jar可下载+类存在）· %s · 本轮有效 %d 个" % (
                T.now()[:10], len(sites)),
        }
        name = "stash_%02d.json" % (i + 1) if i else "main.json"
        open(os.path.join(OUTDIR, name), "w", encoding="utf-8").write(
            json.dumps(body, ensure_ascii=False, indent=1))
        files.append({"file": name, "jar": jar, "sites": len(sites), "loose": use_loose})
        print("  %-14s 站点 %-4d jar=%s" % (name, len(sites), jar[:70]))
        if i + 1 >= 60:          # 最多出 60 份，剩下的跳过
            print("  （已达 60 份上限，其余 jar 略）")
            break

    # 2) 纯 loose 单仓（不带 spider），按 max 分片
    if loose:
        chunks = [loose[i:i + a.max] for i in range(0, len(loose), a.max)]
        for j, ch_items in enumerate(chunks):
            used = set()
            sites = [site_obj(r, used) for r in ch_items]
            body = {"sites": sites,
                    "notice": "自建仓 · 仅 cms/js/py 站点（无需 spider）· %s · 第 %d/%d 片" % (
                        T.now()[:10], j + 1, len(chunks))}
            nm = "loose.json" if len(chunks) == 1 else "loose_%02d.json" % (j + 1)
            open(os.path.join(OUTDIR, nm), "w", encoding="utf-8").write(
                json.dumps(body, ensure_ascii=False, indent=1))
            files.append({"file": nm, "jar": "", "sites": len(sites), "loose": True})
            print("  %-14s 站点 %-4d （cms/js/py，无 spider）" % (nm, len(sites)))

    # 3) 多仓入口
    multi = {"urls": [{"name": f["file"].replace(".json", ""), "url": "https://你的域名/" + f["file"]}
                      for f in files]}
    open(os.path.join(OUTDIR, "multi.json"), "w", encoding="utf-8").write(
        json.dumps(multi, ensure_ascii=False, indent=1))

    # 4) 统计
    print("\n=== 产物构成 ===")
    cnt = collections.Counter()
    for r in rows:
        cnt[r["engine"]] += 1
    print("  引擎:", dict(cnt))
    print("  单仓文件 %d 份（多仓入口 multi.json，%d 条 urls）" % (len(files), len(multi["urls"])))
    print("\n注意：这些文件里所有 URL 都是线上绝对地址；本地产物要装进电视必须放到可访问的 HTTP 端点")
    print("（GitHub/Gitee/jsDelivr/自己的 web 服务），multi.json 里的『https://你的域名/』记得替换。")
    con.close()


if __name__ == "__main__":
    main()
