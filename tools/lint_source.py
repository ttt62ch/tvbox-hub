#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
lint_source.py —— TVBox / 影视仓 数据源体检工具（单仓 + 多仓）

用法:
  python tools/lint_source.py <URL 或本地文件> [--probe 5] [--json]

检查项（对应报告第 11 节验收清单）：
  L1  能否下载 / 读取
  L2  能否严格解析为 JSON（区分"严格通过"与"需客户端容错"）
  L3  结构类型（single / urls 多仓 / storeHouse 多仓 / TXT / 加密 / 其他）
  L4  sites 与 urls/storeHouse 是否混写
  L5  每个 site 是否 key+type+api 齐全
  L6  type 是否为数字（0/1/3/4）
  L7  key 是否唯一
  L8  key 前缀与 type 是否自洽（csp_ / py_）
  L9  ext 是否为字符串
  L10 spider 是否直链、是否带 ;md5;
  L11 所有 URL 是否为纯 ASCII（无中文域名/中文路径/空格）
  L12 站点数是否过多（>200 提示）
  L13 是否存在重复 api（同一站点多次包装）
  L14 --probe 时抽检 cms 站点是否返回合法采集 JSON
输出: PASS / WARN / FAIL 三级 + 退出码（有 FAIL 返回 1）
"""
import argparse
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tvbox as T

R = []          # (level, code, msg)


def add(level, code, msg):
    R.append((level, code, msg))


def is_ascii(u):
    try:
        (u or "").encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def load_input(src):
    if re.match(r"^https?://", src, re.I):
        st, body, ct, ms, err = T.fetch(src, timeout=20)
        if not body:
            return None, "下载失败: %s" % (err or "empty")
        text = T.unwrap_image(body)
        note = ""
        if text:
            note = "图片封装(图片+**+base64)已解包"
        else:
            text = T.decode(body)
        return text, note
    if os.path.exists(src):
        raw = open(src, "rb").read()
        text = T.unwrap_image(raw) or T.decode(raw)
        return text, ""
    return None, "既不是 http(s) 地址，也不是存在的文件"


def check_site(idx, s, seen, apis):
    tag = "#%d(%s)" % (idx, (s.get("name") or s.get("key") or "?")[:16])
    for f in ("key", "type", "api"):
        if f not in s or s.get(f) in ("", None):
            add("FAIL", "L5", "%s 缺字段 %s —— TVBoxOS 会静默跳过" % (tag, f))
            return
    key = str(s.get("key")).strip()
    api = str(s.get("api")).strip()
    t = s.get("type")
    if not isinstance(t, int) or isinstance(t, bool):
        add("WARN", "L6", "%s type=%r 不是数字（建议 0/1/3/4）" % (tag, t))
        t = None
    if key in seen:
        add("FAIL", "L7", "%s key 重复：%s（FongMi distinct 只留一个）" % (tag, key))
    seen.add(key)
    if t is not None:
        if key.startswith("csp_") and t not in (0, 3):
            add("WARN", "L8", "%s key 以 csp_ 开头但 type=%s" % (tag, t))
        if key.startswith("py_") and t != 4:
            add("WARN", "L8", "%s key 以 py_ 开头但 type=%s" % (tag, t))
    if "ext" in s and s["ext"] not in (None, "") and not isinstance(s["ext"], str):
        add("WARN", "L9", "%s ext 不是字符串（TVBoxOS 用 safeJsonString 取，对象会丢）" % tag)
    if not is_ascii(api) and not api.startswith("csp_"):
        add("WARN", "L11", "%s api 含非 ASCII 字符：%s" % (tag, api[:60]))
    if s.get("searchable") in (0, "0") and s.get("quickSearch") in (0, "0"):
        add("WARN", "L0", "%s searchable=quickSearch=0，搜索里完全不可见" % tag)
    if api.startswith("http"):
        apis[api] = apis.get(api, 0) + 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="配置 URL 或本地文件路径")
    ap.add_argument("--probe", type=int, default=0, help="抽检 N 个 cms 站点是否可请求")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    a = ap.parse_args()

    text, note = load_input(a.src)
    if text is None:
        add("FAIL", "L1", note)
        return report(a.src, a.json)
    if note:
        add("INFO", "L3", note)

    # L2 严格 / 容错
    strict = True
    try:
        j = json.loads(text.strip().lstrip("\ufeff"))
    except Exception:
        strict = False
        try:
            j = T.load_json(text)
        except Exception as e:
            add("FAIL", "L2", "无法解析为 JSON：%s" % str(e)[:70])
            return report(a.src, a.json)
    if not strict:
        add("WARN", "L2", "宽松 JSON（含注释/尾逗号/裸换行/前后脏字节）——客户端多能容错，第三方导入器可能判死")

    # L3 结构
    kind, sites = "other", []
    if isinstance(j, dict):
        if "sites" in j and "urls" in j:
            add("FAIL", "L4", "同时含 sites 与 urls —— TVBoxOS 会整体当单仓，urls 全部丢弃")
        if "sites" in j:
            kind, sites = "single", j.get("sites") or []
        elif "urls" in j:
            kind = "urls-multi"
        elif "storeHouse" in j:
            kind = "storehouse-multi"
    add("INFO", "L3", "结构判定：%s" % kind)

    if kind == "single":
        seen, apis = set(), {}
        for i, s in enumerate(sites, 1):
            if isinstance(s, dict):
                check_site(i, s, seen, apis)
            else:
                add("FAIL", "L5", "#%d 不是对象" % i)
        n = len(sites)
        add("INFO", "L12", "站点数 %d" % n)
        if n > 200:
            add("WARN", "L12", "站点数 %d > 200，首屏与搜索会变慢，建议按主题拆分" % n)
        dups = {k: v for k, v in apis.items() if v > 1}
        if dups:
            add("WARN", "L13", "%d 个 api 被多个站点复用（同一站点重复包装）" % len(dups))
        sp = str(j.get("spider") or "")
        if sp:
            if not re.match(r"^https?://", sp):
                add("WARN", "L10", "spider 非 http 直链：%s" % sp[:60])
            if ";md5;" not in sp:
                add("WARN", "L10", "spider 未带 ;md5; —— 客户端 jarCache 按周缓存，更新后可能不生效")
            if not is_ascii(sp):
                add("WARN", "L11", "spider 含非 ASCII 字符")
        else:
            need = [s for s in sites if isinstance(s, dict) and s.get("type") in (0, 3)]
            if need:
                add("WARN", "L10", "%d 个 jar/js 站点但顶层无 spider，需每个站点自带 jar" % len(need))
        # L14 抽检
        if a.probe:
            targets = [s for s in sites if isinstance(s, dict)
                       and str(s.get("api", "")).startswith("http")][:a.probe]
            for s in targets:
                st, body, ct, ms, err = T.fetch(s["api"], timeout=15)
                ok = False
                if body:
                    try:
                        d = T.load_json(T.decode(body))
                        ok = isinstance(d, dict) and ("list" in d or "vod_play_url" in d
                                                      or "class" in d or "code" in d)
                    except Exception:
                        ok = False
                add("INFO" if ok else "WARN", "L14",
                    "抽检 %s → HTTP %s %s" % (str(s.get("name") or s.get("key"))[:14], st,
                                            "OK" if ok else "非采集 JSON"))
    elif kind in ("urls-multi", "storehouse-multi"):
        arr = j.get("urls") if kind == "urls-multi" else j.get("storeHouse")
        if not isinstance(arr, list):
            add("FAIL", "L3", "%s 不是数组" % ("urls" if kind == "urls-multi" else "storeHouse"))
        else:
            add("INFO", "L12", "子仓 %d 个" % len(arr))
            for i, it in enumerate(arr, 1):
                if isinstance(it, str):
                    u = it
                elif isinstance(it, dict):
                    u = it.get("url") or it.get("sourceUrl") or it.get("api") or ""
                    if kind == "storehouse-multi" and not (it.get("sourceUrl") or it.get("sourceName")):
                        add("WARN", "L3", "#%d storeHouse 项缺 sourceUrl/sourceName（键名写错=空仓）" % i)
                else:
                    add("FAIL", "L3", "#%d 子仓项类型异常" % i)
                    continue
                if not u:
                    add("FAIL", "L3", "#%d 子仓 URL 为空" % i)
                elif not is_ascii(u):
                    add("WARN", "L11", "#%d 子仓 URL 含非 ASCII：%s" % (i, u[:60]))
            if kind == "storehouse-multi":
                add("WARN", "L4", "storeHouse 仅影视仓/宝盒系识别；TVBoxOS、FongMi、TVBox Desktop 都不认")
    else:
        add("FAIL", "L3", "不是 TVBox 配置结构（顶层缺少 sites / urls / storeHouse）")

    return report(a.src, a.json)


def report(src, as_json):
    rank = {"FAIL": 0, "WARN": 1, "INFO": 2}
    R.sort(key=lambda x: (rank[x[0]], x[1]))
    if as_json:
        print(json.dumps({"src": src, "items": [{"level": l, "code": c, "msg": m} for l, c, m in R]},
                         ensure_ascii=False, indent=1))
    else:
        print("体检对象：%s" % src)
        print("-" * 64)
        for l, c, m in R:
            print("[%-4s] %-4s %s" % (l, c, m))
        nf = sum(1 for l, _, _ in R if l == "FAIL")
        nw = sum(1 for l, _, _ in R if l == "WARN")
        print("-" * 64)
        print("结论：FAIL %d · WARN %d %s" % (nf, nw, "—— 不建议发布" if nf else
                                            ("—— 可发布，按 WARN 优化" if nw else "—— 通过")))
    return 1 if any(l == "FAIL" for l, _, _ in R) else 0


if __name__ == "__main__":
    sys.exit(main())
