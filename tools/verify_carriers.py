# -*- coding: utf-8 -*-
"""verify_carriers.py - 站点"能用吗"的批量验证：以 spider 载体为单位验证，而不是逐个站点瞎探

原理：TVBox 系的 jar 站点（csp_Xxx）本身没有可探的播出地址，它的可用性=「spider jar 能不能拿到 + jar 里有没有这个类 + ext 对不对」。
4291 个 jar 站点其实只压在几十个 spider jar 上，验证载体就能一次性判定上千站点。

用法：
  python tools/verify_carriers.py                 # 全量
  python tools/verify_carriers.py --limit 0       # 只验 jar 载体（不验 js/py/cms ext）
  python tools/verify_carriers.py --conc 64
"""
import argparse, concurrent.futures as cf, hashlib, io, json, os, re, sqlite3, sys, zipfile
from urllib.parse import urljoin

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tvbox as T

DB = T.DB
OUT = os.path.join(T.ROOT, "data", "carriers.json")
PK = b"PK\x03\x04"


def split_md5(spider):
    """拆 'url;md5;xxxx' -> (url, md5)"""
    if ";md5;" in spider:
        u, _, m = spider.partition(";md5;")
        return u.strip(), m.strip().lower()[:32]
    return spider.strip(), ""


def abs_url(child_url, ref):
    """相对路径按『配置文件所在目录』解析（TVBox 的 ./spider.jar 语义）"""
    if ref.startswith("./") or ref.startswith("/") or not re.match(r"^[a-z]+://", ref, re.I):
        return urljoin(child_url, ref)
    return ref


def site_cls(api):
    """csp_Xxx -> Xxx（TVBox 约定：类在 com.github.catvod.spider 下）"""
    if api.startswith("csp_"):
        return api[4:].split(".")[0]
    return ""


def dex_has_class(blob, cls):
    if not cls:
        return None
    for pat in ("Lcom/github/catvod/spider/%s;" % cls, "Lcom/github/catvod/crawler/%s;" % cls,
                "/%s;" % cls):
        if pat.encode() in blob:
            return True
    return False


def dex_defined_classes(dex):
    """解析 dex class_defs，返回实际定义的类描述符集合（避免把字符串常量误判为类）"""
    import struct
    try:
        string_ids_size, string_ids_off = struct.unpack_from("<II", dex, 56)
        type_ids_size, type_ids_off = struct.unpack_from("<II", dex, 64)
        class_defs_size, class_defs_off = struct.unpack_from("<II", dex, 96)

        def gs(idx):
            off = struct.unpack_from("<I", dex, string_ids_off + idx * 4)[0]
            i = off
            while dex[i] & 0x80:
                i += 1
            i += 1
            end = dex.index(b"\x00", i)
            return dex[i:end].decode("utf-8", "replace")

        types = [gs(struct.unpack_from("<I", dex, type_ids_off + i * 4)[0]) for i in range(type_ids_size)]
        out = set()
        for i in range(class_defs_size):
            cidx = struct.unpack_from("<I", dex, class_defs_off + i * 32)[0]
            out.add(types[cidx])
        return out
    except Exception:
        return set()


def inspect_zip(blob):
    """返回 (是否zip, dex字节, 条目数, 内部文件名列表)"""
    if blob[:4] != PK:
        return False, b"", 0, []
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        names = z.namelist()
    except Exception:
        return False, b"", 0, []
    dex = b""
    for prefer in ("classes.dex", "classes2.dex"):
        if prefer in names:
            dex += z.read(prefer)
    if not dex:
        for n in names:
            if n.endswith(".dex"):
                dex += z.read(n)
    return True, dex, len(names), names


def build_carriers(con):
    """站点 -> 载体聚合"""
    rows = con.execute("""
        SELECT s.id, s.api, s.ext, s.engine, s.type, ch.url AS child_url, ch.spider AS spider
        FROM site s
        JOIN child_site cs ON cs.site_id = s.id
        JOIN child ch ON ch.id = cs.child_id AND ch.status='ACTIVE'
        GROUP BY s.id
    """).fetchall()
    carriers = {}
    site2car = {}
    for r in rows:
        sid, api, ext, eng = r["id"], r["api"] or "", r["ext"] or "", r["engine"]
        cu, sp = r["child_url"] or "", (r["spider"] or "").strip()
        key = None
        if eng == "jar":
            u, md5 = split_md5(sp) if sp else ("", "")
            key = ("jar", abs_url(cu, u) if u else "", md5)
        elif eng == "py":
            ref = split_md5(sp)[0] if sp else (api if api.startswith(("http", "./", "/")) else "")
            key = ("py", abs_url(cu, ref) if ref else "", "")
        elif eng == "js":
            ref = split_md5(sp)[0] if sp else ""
            if not ref and (api.startswith(("http", "./", "/")) and api.lower().endswith(".js")):
                ref = api
            if not ref and api.startswith("./"):
                ref = api
            key = ("js", abs_url(cu, ref) if ref else "", "")
        elif eng == "cms":
            key = ("cms", api, "")
        else:
            continue
        site2car[sid] = key
        c = carriers.setdefault(key, {"kind": key[0], "url": key[1], "md5": key[2], "sites": []})
        c["sites"].append({"id": sid, "api": api, "ext": ext})
    return carriers, site2car, len(rows)


def probe(car):
    """验证一个载体"""
    kind, url = car["kind"], car["url"]
    res = {"kind": kind, "url": url, "code": 0, "bytes": 0, "ms": 0,
           "md5_ok": None, "zip": False, "dex_bytes": 0, "classes": 0,
           "cls_found": None, "cls_total": 0, "detail": "", "sites": len(car["sites"])}
    if not url:
        res["detail"] = "无载体地址（spider 为空，客户端加载必失败）"
        res["verdict"] = "FAIL"
        return res
    code, body, ctype, ms, err = T.fetch(url, timeout=20)
    res.update(code=code, bytes=len(body), ms=ms, detail=err or ctype)
    if code != 200 or not body:
        res["verdict"] = "DEAD"
        return res
    if car["md5"]:
        got = hashlib.md5(body).hexdigest()
        res["md5_ok"] = (got == car["md5"])
        if not res["md5_ok"]:
            res["detail"] = "md5 不符（期望 %s… 实得 %s…）" % (car["md5"][:8], got[:8])
    blob = body
    # cms：必须返回带 code/list 或 vod_ 的 JSON，光 200 不算活
    if kind == "cms":
        txt = T.decode(body).strip()
        obj = None
        try:
            obj = T.load_json(txt)
        except Exception:
            obj = None
        if isinstance(obj, dict) and any(k in obj for k in ("list", "code", "data", "vod", "vodid")):
            res["verdict"] = "OK"
            try:
                sample = [(x.get("vod_id"), x.get("vod_name")) for x in (obj.get("list") or [])[:5]
                          if isinstance(x, dict)]
                if sample:
                    res["fp"] = hashlib.md5(json.dumps(sample, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
            except Exception:
                pass
        elif isinstance(obj, list):
            res["verdict"] = "OK"
        else:
            head = txt[:80].replace("\n", " ")
            res["verdict"] = "FAIL"
            res["detail"] = "非 JSON 接口（%s）" % (head or "空")
        return res
    # 图片封装载体（img+ / 直接返回 jpg 的 jar）
    if blob[:3] == b"\xff\xd8\xff" or blob[:4] == b"\x89PNG":
        import base64
        k = blob.find(b"**")
        if k > 0:
            pay = re.sub(rb"[^A-Za-z0-9+/=]", b"", blob[k + 2:])
            pay += b"=" * (-len(pay) % 4)
            try:
                blob = base64.b64decode(pay)
                res["detail"] = "图片封装解出 %dB" % len(blob)
            except Exception:
                pass
    iszip, dex, n, names = inspect_zip(blob)
    res.update(zip=iszip, dex_bytes=len(dex))
    if iszip:
        res["classes"] = n
        if kind == "jar" and dex:
            defined = dex_defined_classes(dex)
            simple = {d.rsplit("/", 1)[-1][:-1] for d in defined if d.endswith(";")}
            clss = [site_cls(s["api"]) for s in car["sites"] if site_cls(s["api"])]
            uniq = sorted(set(clss))
            found = [c for c in uniq if c in simple]
            res["cls_total"] = len(uniq)
            res["cls_found"] = len(found)
            res["cls_missing"] = [c for c in uniq if c not in found]
    # 判定
    if kind == "jar" and dex and ("本地文件MD5".encode() in dex and "开始检查本地文件".encode() in dex):
        # 自更新 jar：运行时下载 JSON 指定的 jar 并校验 MD5，上游不一致时会直接失败，无法静态保证
        res["verdict"] = "FAIL"
        res["detail"] = "自更新 jar（运行时下载 MD5 校验不稳定）"
    elif kind == "jar":
        ok = iszip and dex and (res["md5_ok"] is not False)
        if not iszip:
            res["verdict"] = "FAIL"; res["detail"] = "不是 zip/jar（%s）" % res["detail"]
        elif not dex:
            res["verdict"] = "FAIL"; res["detail"] = "jar 内没有 classes.dex"
        elif res["md5_ok"] is False:
            res["verdict"] = "WARN"
        elif res["cls_total"] and res["cls_found"] == 0:
            res["verdict"] = "FAIL"; res["detail"] = "jar 里找不到站点类（版本错配）"
        else:
            res["verdict"] = "OK"
    else:
        res["verdict"] = "OK" if code == 200 else "DEAD"
    try:
        res["fp"] = hashlib.md5(blob).hexdigest()[:16]
    except Exception:
        pass
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--conc", type=int, default=48)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    carriers, site2car, nsite = build_carriers(con)
    print("参与判定的站点 %d 个，聚合为 %d 个载体" % (nsite, len(carriers)))
    from collections import Counter
    print("载体类型:", dict(Counter(k[0] for k in carriers)))
    todo = list(carriers.values())
    if a.limit:
        todo = [c for c in todo if c["kind"] == "jar"]
        print("只验 jar 载体: %d 个" % len(todo))
    results = []
    with cf.ThreadPoolExecutor(max_workers=a.conc) as ex:
        futs = {ex.submit(probe, c): c for c in todo}
        done = 0
        for f in cf.as_completed(futs):
            done += 1
            try:
                results.append(f.result())
            except Exception as e:
                c = futs[f]
                results.append({"kind": c["kind"], "url": c["url"], "verdict": "ERROR",
                                "detail": str(e)[:80], "sites": len(c["sites"])})
            if done % 20 == 0:
                print("  ... %d/%d" % (done, len(todo)))
    results.sort(key=lambda r: (r.get("verdict") != "OK", -r.get("sites", 0)))
    # 汇总
    print("\n=== 载体判定汇总 ===")
    agg = {}
    for r in results:
        k = r.get("verdict")
        agg.setdefault(k, [0, 0])
        agg[k][0] += 1
        agg[k][1] += r.get("sites", 0)
    for k, (c, s) in sorted(agg.items(), key=lambda x: -x[1][1]):
        print("  %-6s 载体 %-4d 影响站点 %d" % (k, c, s))
    print("\n=== 站点级可用数（按载体判定折算）===")
    ok_sites = sum(r.get("sites", 0) for r in results if r.get("verdict") == "OK")
    print("  载体 OK 覆盖站点:", ok_sites, "/", nsite)
    print("\n=== TOP 载体（按影响站点数）===")
    for r in results[:15]:
        cls = ""
        if r.get("cls_total"):
            cls = " 类 %s/%s" % (r.get("cls_found"), r["cls_total"])
        print("  [%s] %-5s 站点%-5d %s%s %s" % (r.get("verdict"), r.get("kind"), r.get("sites", 0),
              (r.get("url") or "(空)")[:78], cls, ("| " + r.get("detail", "")) if r.get("detail") else ""))
    json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n明细 -> %s" % OUT)
    # 回写 site.verdict / site.carrier / 分层证据 / carrier 表
    T.ensure_columns(con)
    ts = T.now()
    for r in results:
        ck = "%s:%s" % (r.get("kind") or "", r.get("url") or "")
        con.execute(
            "INSERT INTO carrier(carrier_key,kind,url,verdict,detail,last_check,fail_streak,sites_n,classes_n,md5_ok,fp) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(carrier_key) DO UPDATE SET "
            "verdict=excluded.verdict,detail=excluded.detail,last_check=excluded.last_check,"
            "sites_n=excluded.sites_n,classes_n=excluded.classes_n,md5_ok=excluded.md5_ok,fp=excluded.fp",
            (ck, r.get("kind"), r.get("url"), r.get("verdict"), str(r.get("detail") or "")[:200], ts,
             r.get("fail_streak", 0), r.get("sites", 0), r.get("classes", 0),
             1 if r.get("md5_ok") is not False else 0, r.get("fp") or ""))
    # 用 site2car 反查
    car2res = {(r["kind"], r.get("url")): r for r in results}
    for sid, key in site2car.items():
        r = car2res.get((key[0], key[1]))
        if not r:
            continue
        v = r.get("verdict")
        # 类名精细判定：jar 里没有这个类 -> 单站 FAIL
        if v == "OK" and r.get("cls_total"):
            api = None
            for c in carriers[key]["sites"]:
                if c["id"] == sid:
                    api = c["api"]; break
            cls = site_cls(api or "")
            if cls and cls in (r.get("cls_missing") or []):
                v = "FAIL"
        con.execute(
            "UPDATE site SET carrier=?, verdict=?, verdict_l2=?, verdict_at=?, "
            "last_success_at=CASE WHEN ?='OK' THEN ? ELSE last_success_at END, "
            "last_fail_at=CASE WHEN ?!='OK' THEN ? ELSE last_fail_at END, "
            "content_hash=COALESCE(NULLIF(content_hash,''), ?) WHERE id=?",
            (key[0] + ":" + (key[1] or ""), v, v, ts, v, ts, v, ts, r.get("fp") or "", sid))
    con.commit()
    con.close()
    print("已回写 site.carrier / site.verdict")


if __name__ == "__main__":
    main()
