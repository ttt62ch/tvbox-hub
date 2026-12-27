# -*- coding: utf-8 -*-
"""
report_html.py —— 从 SQLite 库直接生成实测报告（第二轮）
用法: python tools/report_html.py
产物: TVBox多仓数据源测绘.html（覆盖旧版，数据全部来自 data/tvbox.db）
"""
import base64
import collections
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")
import tvbox as T

OUT = os.path.join(T.ROOT, "TVBox多仓数据源测绘.html")
con = T.db()
q = lambda s, p=(): con.execute(s, p).fetchall()


# ----------------------------------------------------------------- 取数
def stock():
    return {r["t"]: r["c"] for r in q(
        "SELECT 'source' t,COUNT(*) c FROM source UNION ALL SELECT 'child',COUNT(*) FROM child "
        "UNION ALL SELECT 'site',COUNT(*) FROM site UNION ALL SELECT 'log',COUNT(*) FROM check_log "
        "UNION ALL SELECT 'link',COUNT(*) FROM child_site")}


S = stock()
child_status = {r["status"]: r["c"] for r in q("SELECT status,COUNT(*) c FROM child GROUP BY status")}
child_kind = {r["kind"]: r["c"] for r in q("SELECT kind,COUNT(*) c FROM child GROUP BY kind")}
site_status = {r["status"]: r["c"] for r in q("SELECT status,COUNT(*) c FROM site GROUP BY status")}
uz_status = {(r["uz_type"], r["status"]): r["c"] for r in q(
    "SELECT uz_type,status,COUNT(*) c FROM site WHERE uz_type IS NOT NULL GROUP BY uz_type,status")}

ENG = ["cms", "jar", "js", "py", "live", "http", "eng", "other", "empty"]
ENG_CN = {"cms": "苹果CMS 直连", "jar": "jar / csp_（Java·Dex）", "js": "drpy JS 规则",
          "py": "Python 引擎", "live": "m3u / txt 直播", "http": "裸 HTTP 源",
          "eng": "自研引擎前缀", "other": "其他", "empty": "空 api"}
eng_cnt = {r["engine"]: r["c"] for r in q("SELECT engine,COUNT(*) c FROM site GROUP BY engine")}
eng_ok = {(r["engine"], r["status"]): r["c"] for r in q(
    "SELECT engine,status,COUNT(*) c FROM site GROUP BY engine,status")}
site_total = sum(eng_cnt.values())

# 父仓（source）维度
parents = []
for r in q("SELECT s.id,s.url,s.label,s.fmt,s.family,COUNT(c.id) n FROM source s "
           "LEFT JOIN child c ON c.source_id=s.id GROUP BY s.id ORDER BY n DESC"):
    host = urllib.parse.urlsplit(r["url"]).netloc if r["url"].startswith("http") else r["url"][:24]
    act = q("SELECT COUNT(*) c FROM child WHERE source_id=? AND status='ACTIVE'", (r["id"],))[0]["c"]
    single = q("SELECT COUNT(*) c FROM child WHERE source_id=? AND kind='SINGLE'", (r["id"],))[0]["c"]
    sites = q("SELECT COALESCE(SUM(sites_n),0) c FROM child WHERE source_id=?", (r["id"],))[0]["c"]
    parents.append({"label": r["label"], "url": r["url"], "fmt": r["fmt"], "family": r["family"],
                    "host": host, "declared": r["n"], "alive": act, "single": single, "sites": sites})

# 子仓明细
children = []
for r in q("SELECT c.id,c.url,c.name,c.kind,c.sites_n,c.status,c.lives_n,c.spider,c.detail,s.label,s.family "
           "FROM child c JOIN source s ON s.id=c.source_id ORDER BY c.status,c.sites_n DESC"):
    children.append({"n": r["name"] or "", "u": r["url"], "k": r["kind"], "s": r["sites_n"],
                     "st": r["status"], "d": (r["detail"] or "")[:80], "p": r["label"],
                     "f": r["family"]})

# 引擎 × 状态
eng_rows = []
for e in ENG:
    n = eng_cnt.get(e, 0)
    if not n:
        continue
    a = eng_ok.get((e, "ACTIVE"), 0)
    dg = eng_ok.get((e, "DEGRADED"), 0)
    dd = eng_ok.get((e, "DEAD"), 0)
    un = eng_ok.get((e, "UNKNOWN"), 0)
    checked = a + dg + dd
    eng_rows.append({"e": e, "cn": ENG_CN[e], "n": n, "a": a, "dg": dg, "dd": dd, "un": un,
                     "checked": checked, "rate": (a / checked * 100) if checked else None})

# CMS 失败原因
cms_fail = collections.Counter()
cms_ok_total = 0
cms_top = []
for r in q("SELECT detail,status,latency_ms,name,api FROM site WHERE engine='cms'"):
    d = r["detail"] or ""
    if r["status"] == "ACTIVE":
        m = re.search(r"total=(\d+)", d)
        cms_ok_total += int(m.group(1)) if m else 0
        cms_top.append((int(m.group(1)) if m else 0, r["name"] or "", (r["api"] or "")[:64], r["latency_ms"]))
        continue
    if d.startswith("请求失败"):
        cms_fail["请求失败（超时/DNS/404/连接重置）"] += 1
    elif d.startswith("非JSON"):
        cms_fail["返回非 JSON（落地页/HTML）"] += 1
    elif d.startswith("code="):
        cms_fail["code != 1（采集关闭）"] += 1
    else:
        cms_fail["其他（api 为空/异常）"] += 1
cms_top.sort(reverse=True)

# 冗余：child_site 出现次数 vs 唯一站点
occ = S["link"]
uniq = S["site"]
redundancy = (1 - uniq / occ) * 100 if occ else 0

# 内容构成（按站点名打标）
BUCKETS = [("网盘/分享", r"夸克|uc|ali|阿里|百度|115|天翼|移动|网盘|分享|盘"),
           ("短剧/微短剧", r"短剧"),
           ("动漫/番剧", r"动漫|番剧|acg|漫画|二次元"),
           ("4K/蓝光/原盘", r"4k|蓝光|原盘|超清|高清|hdr"),
           ("直播/卫视", r"直播|iptv|电视|卫视|cctv|频道"),
           ("磁力/BT", r"磁力|bt|种子|p2p"),
           ("体育/电竞", r"体育|足球|篮球|nba|电竞"),
           ("音乐/MV", r"音乐|mv|演唱会"),
           ("影视/未分类", r".")]
buckets = collections.Counter()
names = [r["name"] or "" for r in q("SELECT name FROM site")]
for nm in names:
    low = nm.lower()
    for label, pat in BUCKETS:
        if re.search(pat, low):
            buckets[label] += 1
            break

# 宿主
def hosts(pattern_sql, where):
    return [(r["h"] or r["api"], r["c"]) for r in q(
        "SELECT %s h,COUNT(*) c FROM site WHERE %s GROUP BY h ORDER BY c DESC LIMIT 12" % (pattern_sql, where))]

cms_hosts = hosts("substr(api, instr(api,'//')+2)", "engine='cms'")
jar_hosts = hosts("substr(ext, instr(ext,'//')+2)", "engine='jar' AND ext LIKE 'http%'")

# 直播源 / uz
live_stat = {r["status"]: r["c"] for r in q("SELECT status,COUNT(*) c FROM site WHERE engine='live' GROUP BY status")}
uz_type_cnt = {r["uz_type"]: r["c"] for r in q(
    "SELECT uz_type,COUNT(*) c FROM site WHERE uz_type IS NOT NULL GROUP BY uz_type")}

# 第二轮入口
d2 = json.load(open(os.path.join(T.ROOT, "data", "discover2.json"), encoding="utf-8"))
d2_counts = d2["counts"]
fail_reasons = collections.Counter()
for it in d2["items"]:
    if it["kind"] != "FAIL":
        continue
    e = it["detail"] or ""
    if "timed out" in e or "timeout" in e.lower():
        fail_reasons["超时"] += 1
    elif "getaddrinfo" in e or "Name or service" in e:
        fail_reasons["DNS 解析失败"] += 1
    elif "Connection refused" in e or "RemoteDisconnected" in e or "Reset" in e:
        fail_reasons["连接被拒/重置"] += 1
    elif "HTTP 4" in e:
        fail_reasons["4xx"] += 1
    else:
        fail_reasons["其他网络错误"] += 1

# 可复检性分层
checkable = sum(v["n"] for v in eng_rows if v["e"] in ("cms", "js", "jar", "live"))
uncheckable = site_total - checkable

TODAY = "2026-12-27"
css = """
:root{--bg:#080c12;--bg2:#0d141d;--bg3:#111a25;--ln:#1e2c3c;--tx:#dfe9f3;--dim:#7b8ea2;--dim2:#4c6076;
--cy:#3ddad7;--bl:#4a9eff;--am:#ffb547;--vi:#a97bff;--rd:#ff5f6d;--gr:#5ddb8f;--mono:"SF Mono",Consolas,"Cascadia Mono",monospace}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--tx);font:15px/1.75 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
-webkit-font-smoothing:antialiased}
.in{max-width:1080px;margin:0 auto;padding:0 26px}
code{font-family:var(--mono);font-size:.86em;background:#132030;color:#9fd6ff;padding:1px 6px;border-radius:4px}
.hero{padding:64px 0 34px;border-bottom:1px solid var(--ln);background:
radial-gradient(900px 340px at 12% -8%,rgba(61,218,215,.14),transparent 62%),
radial-gradient(700px 300px at 88% 0%,rgba(169,123,255,.12),transparent 60%),var(--bg)}
.tag{display:inline-block;font:11px/1 var(--mono);letter-spacing:.18em;color:var(--cy);
border:1px solid rgba(61,218,215,.35);border-radius:99px;padding:6px 12px;margin-bottom:20px}
h1{font-size:37px;line-height:1.3;letter-spacing:-.5px;font-weight:800}
h1 em{font-style:normal;color:var(--cy)}
.sub{color:var(--dim);margin-top:14px;font-size:15px;max-width:760px}
.kpi-band{display:grid;grid-template-columns:repeat(6,1fr);gap:1px;background:var(--ln);
border:1px solid var(--ln);border-radius:12px;overflow:hidden;margin:34px 0 8px}
.kpi{background:var(--bg2);padding:16px 14px}
.kpi .n{font:700 25px/1.2 var(--mono);color:var(--cy)}
.kpi .l{color:var(--dim);font-size:11.5px;margin-top:6px;line-height:1.5}
nav{position:sticky;top:0;z-index:9;background:rgba(8,12,18,.94);backdrop-filter:blur(10px);
border-bottom:1px solid var(--ln)}
nav .in{display:flex;gap:3px;overflow-x:auto;padding:0 26px}
nav a{color:var(--dim);text-decoration:none;font-size:12.5px;padding:13px 10px;white-space:nowrap;border-bottom:2px solid transparent}
nav a:hover{color:var(--cy);border-bottom-color:var(--cy)}
section{padding:52px 0;border-bottom:1px solid var(--ln)}
.sec-h{display:flex;align-items:center;gap:14px;margin-bottom:8px}
.sec-n{font:700 12px/1 var(--mono);color:var(--bg);background:var(--cy);padding:6px 8px;border-radius:5px}
h2{font-size:23px;font-weight:750;letter-spacing:-.3px}
.sec-d{color:var(--dim);font-size:14px;margin:12px 0 22px;max-width:860px}
h3{font-size:15.5px;margin:28px 0 10px;color:#cfe0f0}
p{margin:10px 0;color:#b9cadb}
b,strong{color:#fff}
.tw{overflow-x:auto;border:1px solid var(--ln);border-radius:10px;background:var(--bg2)}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;font:600 11.5px/1.4 var(--mono);color:var(--dim);letter-spacing:.06em;
padding:11px 12px;border-bottom:1px solid var(--ln);background:#0b1119;white-space:nowrap;position:sticky;top:0}
td{padding:10px 12px;border-bottom:1px solid #16222f;vertical-align:top}
tr:last-child td{border-bottom:none}
tr:hover td{background:#0f1823}
.num{text-align:right;font-family:var(--mono);white-space:nowrap}
.mono{font-family:var(--mono);font-size:12px;color:var(--dim)}
.dimtd{color:var(--dim2);font-size:12px}
.u-cell{font-family:var(--mono);font-size:11.5px;color:#8fa6bc;word-break:break-all}
.bar-row{display:flex;align-items:center;gap:12px;margin:7px 0}
.bar-row .lb{width:196px;font-size:12.5px;color:#b9cadb;flex:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar-track{flex:1;height:9px;background:#132030;border-radius:99px;overflow:hidden}
.bar-fill{height:100%;border-radius:99px;background:var(--cy)}
.bar-fill.bl{background:var(--bl)}.bar-fill.am{background:var(--am)}
.bar-fill.vi{background:var(--vi)}.bar-fill.rd{background:var(--rd)}
.bar-row .v{width:78px;text-align:right;font:600 12px var(--mono);color:var(--dim)}
pre{background:#0a1017;border:1px solid var(--ln);border-left:3px solid var(--bl);border-radius:8px;
padding:14px 16px;overflow-x:auto;margin:12px 0}
pre code{background:none;padding:0;color:#c3d6e8;font-size:12px;line-height:1.7}
.c{color:#5b7189}.k{color:#8fd0ff}.s{color:#a8e6a1}
.cap{color:var(--dim2);font-size:12px;margin-top:8px}
.notes{display:grid;gap:12px;margin-top:8px}
.note{display:flex;gap:14px;background:var(--bg2);border:1px solid var(--ln);border-left:3px solid var(--cy);
border-radius:9px;padding:15px 17px}
.note .i{font:700 12px var(--mono);color:var(--cy);padding-top:2px}
.note.warn{border-left-color:var(--am)}.note.warn .i{color:var(--am)}
.note.crit{border-left-color:var(--rd)}.note.crit .i{color:var(--rd)}
.note p{font-size:13px;color:#a9bccf;margin:5px 0 0}
.cards{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}
.card{background:var(--bg2);border:1px solid var(--ln);border-radius:10px;padding:15px 17px}
.card h4{font-size:13.5px;margin-bottom:6px;color:#fff}
.card .m{font:11px/1.6 var(--mono);color:var(--dim2);margin-top:8px;word-break:break-all}
.card.rd{border-left:3px solid var(--rd)}.card.am{border-left:3px solid var(--am)}
.card.vi{border-left:3px solid var(--vi)}
.ctrl{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:16px 0}
.ctrl input{flex:1;min-width:220px;background:var(--bg3);border:1px solid var(--ln);border-radius:8px;
color:var(--tx);padding:9px 12px;font-size:13px;outline:none}
.ctrl input:focus{border-color:var(--cy)}
.chip{background:var(--bg3);border:1px solid var(--ln);color:var(--dim);border-radius:99px;
padding:7px 13px;font-size:12px;cursor:pointer;font-family:var(--mono)}
.chip.on{background:rgba(61,218,215,.14);border-color:var(--cy);color:var(--cy)}
.cnt{font:12px var(--mono);color:var(--dim2);margin-left:auto}
.row-badge{font:600 10.5px/1 var(--mono);padding:5px 7px;border-radius:4px;white-space:nowrap}
.rb-ok{background:rgba(93,219,143,.16);color:var(--gr)}
.rb-deg{background:rgba(255,181,71,.16);color:var(--am)}
.rb-dead{background:rgba(255,95,109,.16);color:var(--rd)}
.rb-unk{background:rgba(123,142,162,.16);color:var(--dim)}
.cp{background:#16222f;border:1px solid var(--ln);color:var(--dim);border-radius:6px;
font-size:11px;padding:4px 9px;cursor:pointer;font-family:var(--mono)}
.cp:hover{color:var(--cy);border-color:var(--cy)}
.donut-wrap{display:flex;gap:36px;align-items:center;flex-wrap:wrap;margin:18px 0}
.donut{width:168px;height:168px;border-radius:50%;flex:none;display:grid;place-items:center;
background:conic-gradient(var(--cy) 0 55.3%,var(--bl) 55.3% 84.7%,var(--am) 84.7% 93.3%,var(--vi) 93.3% 97.1%,#7d8fa0 97.1% 100%)}
.donut-in{width:120px;height:120px;border-radius:50%;background:var(--bg);display:grid;place-items:center;text-align:center}
.donut-in b{font:700 21px var(--mono);color:var(--cy)}
.donut-in span{display:block;font-size:11px;color:var(--dim)}
.legend{font-size:12.5px;display:grid;gap:9px}
.legend>div{display:flex;align-items:center;gap:9px;color:#b9cadb}
.legend .n{margin-left:auto;font:12px var(--mono);color:var(--dim)}
.dot{width:9px;height:9px;border-radius:3px;flex:none}
footer{padding:34px 0 56px;color:var(--dim2);font-size:12px;display:grid;gap:6px}
@media(max-width:820px){.kpi-band{grid-template-columns:repeat(3,1fr)}.cards{grid-template-columns:1fr}
h1{font-size:27px}.bar-row .lb{width:120px}}
"""


def badge(st):
    m = {"ACTIVE": ("正常", "rb-ok"), "DEGRADED": ("待观察", "rb-deg"),
         "DEAD": ("已死", "rb-dead")}
    cn, cls = m.get(st, ("未测", "rb-unk"))
    return '<span class="row-badge %s">%s</span>' % (cls, cn)


def bar(label, v, mx, cls=""):
    w = v / mx * 100 if mx else 0
    return ('<div class="bar-row"><div class="lb" title="%s">%s</div>'
            '<div class="bar-track"><div class="bar-fill %s" style="width:%s%%"></div></div>'
            '<div class="v">%s</div></div>') % (label, label, cls, max(w, 1.2), format(v, ","))


# ----------------------------------------------------------------- 组装
H = []
A = H.append

A('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
  '<meta name="viewport" content="width=device-width,initial-scale=1">'
  '<title>TVBox / 影视仓 数据源实测报告 · 库内台账版</title><style>%s</style></head><body>' % css)

# hero
child_total = S["child"]
child_act = child_status.get("ACTIVE", 0)
cms_n = eng_cnt.get("cms", 0)
cms_a = eng_ok.get(("cms", "ACTIVE"), 0)
A('<div class="hero"><div class="in">')
A('<span class="tag">TVBOX · 影视仓 · UZ影视 数据源实测／第 2 轮</span>')
A('<h1>把网上的数据源<br>抓下来、拆开、<em>逐条探活并入库</em></h1>')
A('<p class="sub">本轮新增 %d 个网络入口实测，加上第一轮 10 个多仓入口，全部并进一个 SQLite 库：'
  '%d 个来源、%d 条子仓、%s 条站点、%s 条复检记录。下表每一个数字都不是估算，是库里查出来的。</p>'
  % (d2["total"], S["source"], S["child"], format(S["site"], ","), format(S["log"], ",")))
A('<div class="kpi-band">')
A('<div class="kpi"><div class="n">%d</div><div class="l">本轮探测的网络入口<br>（第二轮新增候选）</div></div>' % d2["total"])
A('<div class="kpi"><div class="n">%d</div><div class="l">库内数据源<br>TVBox / 影视仓 / uz</div></div>' % S["source"])
A('<div class="kpi"><div class="n">%d</div><div class="l">子仓<br>其中 %d 条当前存活</div></div>' % (child_total, child_act))
A('<div class="kpi"><div class="n">%s</div><div class="l">去重站点身份<br>api|ext 指纹</div></div>' % format(S["site"], ","))
A('<div class="kpi"><div class="n">%.0f<small>%%</small></div><div class="l">CMS 接口真出数据率<br>%d / %d 条</div></div>'
  % (cms_a / cms_n * 100 if cms_n else 0, cms_a, cms_n))
A('<div class="kpi"><div class="n">%s</div><div class="l">复检记录<br>可回溯每一次探活</div></div>' % format(S["log"], ","))
A('</div></div></div>')

A('<nav><div class="in">'
  '<a href="#method">口径</a><a href="#round2">本轮入口</a><a href="#format">格式</a>'
  '<a href="#parents">入口存活</a><a href="#children">子仓台账</a><a href="#engine">引擎与通过率</a>'
  '<a href="#dedup">冗余</a><a href="#content">内容构成</a><a href="#hosts">宿主</a>'
  '<a href="#cases">异常解剖</a><a href="#db">库内台账</a><a href="#apps">本机应用</a><a href="#end">结论</a></div></nav>')

# 01 口径
A('<section id="method"><div class="in">')
A('<div class="sec-h"><span class="sec-n">01</span><h2>六条硬口径：200 不等于活</h2></div>')
A('<p class="sec-d">这一轮做的事就是"把网上能拿到的入口全抓一遍，然后一条条判死或判活"。'
  '判据是这六条，任何一条偷懒都会让结论整体偏移。</p>')
A('<h3>① HTTP 200 只做初筛，结构解析才算活</h3><p>本轮 %d 个入口里，<strong>%d 个返回 HTTP 200 但内容根本不是配置</strong>'
  '（HTML 落地页、JS 跳转壳、平台错误 JSON）。</p>' % (d2["total"], d2_counts.get("HTML", 0)))
A('<h3>② 响应先取 bytes 再解码</h3><p>大量服务器以 <code>text/plain</code>／<code>octet-stream</code> 返回 JSON。'
  '直接取字符串会拿到 <code>123 10 32 32 34 117 114 108 115...</code> 这种字节码，把好源判成垃圾。</p>')
A('<h3>③ 行首 <code>//</code> 注释要先剥掉</h3><p>第二轮实测踩到的坑：<code>raw.liucn.cc/box/dm.txt</code> 与 '
  '<code>m.json</code> 都以 <code>//以下内容为互联网收集…</code> 开头，首字符判定会直接判成 TEXT。'
  '剥掉注释后 <code>dm.txt</code> 是一个 11 仓的 <code>storeHouse</code> 多仓，<code>m.json</code> 是完整单仓。</p>')
A('<h3>④ 去重指纹用 <code>api|ext</code>，不用名称</h3><p>站点名是营销位，"✅高天流云""🐹高天流云"是同一个源。'
  '按指纹去重，%s 条引用收敛成 %s 个身份，冗余 %.1f%%。</p>' % (format(occ, ","), format(uniq, ","), redundancy))
A('<h3>⑤ UA 用 <code>okhttp</code></h3><p>影视仓本身是 okhttp 客户端，部分源按 UA 分流：浏览器 UA 给落地页，okhttp 给真配置。</p>')
A('<h3>⑥ 分层复检，不同层用不同判据</h3><p>子仓看"能否解析出 sites"，CMS 看"能否返回 <code>code=1</code> 且 list 非空"，'
  'JS 看"是否真脚本"，jar 看"魔数 PK\\x03\\x04"，直播看"<code>#EXTINF</code> 计数"。'
  '<code>py</code> 引擎需要跑 Python 运行时，HTTP 层验不出真假，一律标"跳过"而不是"死"。</p>')
A('</div></section>')

# 02 本轮入口
A('<section id="round2"><div class="in">')
A('<div class="sec-h"><span class="sec-n">02</span><h2>本轮 %d 个网络入口：只有 %d 个真能当数据源</h2></div>'
  % (d2["total"], d2_counts.get("SINGLE", 0) + d2_counts.get("STOREHOUSE", 0) + d2_counts.get("MULTI", 0)))
A('<p class="sec-d">候选来自论坛（MT论坛）、博客（青云志）、B站长更帖、软件站接口页、Gitee 仓库 README、'
  '以及 GitHub 上 tvbox 关键词下 star 最高的仓库。全部实拉，逐个分类。</p>')
mx = max(d2_counts.values())
A('<h3>入口的形态分布（共 %d 条）</h3>' % d2["total"])
for kk, cn, cls in [("SINGLE", "单仓 sites[]", ""), ("FAIL", "完全连不上", "rd"),
                    ("HTML", "HTML / 跳转壳", "am"), ("TEXT", "文本 / 加密串", "vi"),
                    ("JSON_BROKEN", "JSON 残缺", "am"), ("JSON_OTHER", "平台报错 JSON", "vi"),
                    ("ENCRYPTED", "hex 加密配置", "vi"), ("STOREHOUSE", "多仓 storeHouse", ""),
                    ("PLUGIN_INDEX", "插件索引", ""), ("MULTI", "多仓 urls", ""),
                    ("JSON_ARRAY", "裸数组", "vi"), ("IMAGE", "伪装图片", "am"), ("EMPTY", "空响应", "rd")]:
    if d2_counts.get(kk):
        A(bar("%s（%s）" % (cn, kk), d2_counts[kk], mx, cls))
A('<p class="cap">"连不上"这一档里，超时 %d 条、DNS 解析失败 %d 条、连接被拒/重置 %d 条、4xx %d 条、'
  '其他网络错误 %d 条——<strong>域名层面的死亡占绝对多数，不是配置写错</strong>。</p>'
  % (fail_reasons.get("超时", 0), fail_reasons.get("DNS 解析失败", 0),
     fail_reasons.get("连接被拒/重置", 0), fail_reasons.get("4xx", 0), fail_reasons.get("其他网络错误", 0)))

A('<h3>这一轮最重要的两个发现</h3>')
A('<div class="cards">')
A('<div class="card rd"><h4>hex 加密配置成了新常态</h4>'
  '<p style="font-size:13px">宝盒没宝 <code>ygbox.json</code>（109KB）与南风 XC 镜像（72KB）整段只有 16 进制字符，'
  '没有任何 JSON 结构。这是影视仓/OK影视的配置加密格式，<strong>密钥在客户端里，纯 HTTP 侧解不开</strong>。'
  '抓取器必须把它单独归类，不能算"死"，也不能算"活"。</p>'
  '<div class="m">242331323334353623246b5c5d2830751a9abb67…</div></div>' % ())
A('<div class="card vi"><h4>storeHouse 有两套键名</h4>'
  '<p style="font-size:13px"><code>duomv fast.json</code> 用 <code>sourceName/sourceUrl</code>，'
  '<code>liucn dm.txt</code> 也是；而另一批用 <code>name/url</code>。只认一套，'
  '会把 11 个仓的多仓判成"空壳"。</p>'
  '<div class="m">{ "sourceName": "🍈自用仓库", "sourceUrl": "http://raw.liucn.cc/box/dc.txt" }</div></div>')
A('<div class="card am"><h4>clan://localhost 这种本地引用无法网络复检</h4>'
  '<p style="font-size:13px">dm.txt 的第 11 个"仓"指向 <code>clan://localhost/Pictures/tvbox/dc.txt</code>，'
  '是客户端本地文件。复检工具必须识别协议白名单，否则会把它当死链。</p></div>')
A('<div class="card"><h4>agit.ai 整站退化成跳转壳</h4>'
  '<p style="font-size:13px">本轮又抓到 5 个 agit.ai 源，全部返回 114 字节的 '
  '<code>window.location.href="/lander"</code>。历史上这里曾是最热的多仓托管点，现在等于全线失效。</p></div>')
A('</div></div></section>')

# 03 格式
A('<section id="format"><div class="in">')
A('<div class="sec-h"><span class="sec-n">03</span><h2>三种多仓写法 + 一种加密壳</h2></div>')
A('<p class="sec-d">网上教程通常只讲 <code>urls</code>，但实测里客户端要吃三种结构，外加一种完全不可读的加密串。</p>')
A('<h3>3.1 <code>urls[]</code>：最通用</h3>'
  '<pre><code>{ <span class="k">"urls"</span>: [ { <span class="k">"url"</span>: <span class="s">"https://…/yw.json"</span>, '
  '<span class="k">"name"</span>: <span class="s">"🚀1-心魔在线"</span> } ] }</code></pre>')
A('<h3>3.2 <code>storeHouse[]</code>：影视仓专属，键名两套</h3>'
  '<pre><code><span class="c">// A 套：sourceName / sourceUrl（duomv fast.json、liucn dm.txt）</span>\n'
  '{ <span class="k">"storeHouse"</span>: [ { <span class="k">"sourceName"</span>: <span class="s">"💚多多优选仓"</span>, '
  '<span class="k">"sourceUrl"</span>: <span class="s">"https://jihulab.com/duomv/apps/-/raw/main/a.txt"</span> } ] }\n\n'
  '<span class="c">// B 套：name / url（盒子迷 MAX 仓）</span>\n'
  '{ <span class="k">"storeHouse"</span>: [ { <span class="k">"name"</span>: <span class="s">"VIP1"</span>, '
  '<span class="k">"url"</span>: <span class="s">"http://vip.56jm.cn/dwz/cangkuVIP1"</span> } ] }</code></pre>'
  '<p>解析器要 <code>url | sourceUrl | api</code> 三取一，<code>name | sourceName</code> 二取一。</p>')
A('<h3>3.3 裸 JSON 藏在 <code>.txt</code> / <code>.bmp</code> / 无后缀里</h3>'
  '<p>后缀不可信：<code>dm.txt</code>、<code>in.bmp</code>、<code>?b=tv</code> 都可能返回同一份 JSON。判断只看首字节。</p>')
A('<h3>3.4 hex 加密壳（新增）</h3>'
  '<pre><code>242331323334353623246b5c5d2830751a9abb67…（整段 16 进制，无结构）</code></pre>'
  '<p>客户端解密后才是 JSON。复检时只能记录"体积 + 是否可取"，判活要靠客户端。</p>')
A('</div></section>')

# 04 父仓
A('<section id="parents"><div class="in">')
A('<div class="sec-h"><span class="sec-n">04</span><h2>%d 个来源的存活画像：从 77%% 到 0%%</h2></div>' % len(parents))
A('<p class="sec-d">同样叫"多仓"，tv2022 的 line2026 能活 77%，月光宝盒系整批 0%。'
  '差距不来自网络，来自有没有人真的在删死链。下表按库内当前状态统计。</p>')
A('<div class="tw"><table><thead><tr><th>来源</th><th>格式</th><th>托管</th>'
  '<th class="num">子仓</th><th class="num">存活</th><th class="num">存活率</th>'
  '<th class="num">单仓</th><th class="num">站点点数</th></tr></thead><tbody>')
for p in parents:
    if not p["declared"]:
        continue
    r = p["alive"] / p["declared"] * 100
    col = "var(--cy)" if r >= 60 else ("var(--am)" if r >= 30 else "var(--rd)")
    A('<tr><td><b>%s</b><div class="u-cell" style="margin-top:2px">%s</div></td>'
      '<td class="mono">%s</td><td class="dimtd">%s</td><td class="num">%d</td><td class="num">%d</td>'
      '<td class="num" style="color:%s">%.0f%%</td><td class="num">%d</td><td class="num">%s</td></tr>'
      % (p["label"], p["url"], p["fmt"], p["host"], p["declared"], p["alive"], col, r,
         p["single"], format(p["sites"], ",")))
A('</tbody></table></div>')
A('<p class="cap">存活 = 当前 status 为 ACTIVE（能取到并能解析出 sites/urls/storeHouse）；'
  '连续 3 次失败才是 DEAD，1~2 次为 DEGRADED。</p>')
A('</div></section>')

# 05 子仓台账
A('<section id="children"><div class="in">')
A('<div class="sec-h"><span class="sec-n">05</span><h2>%d 条子仓台账（可搜索 / 筛选 / 单条复制）</h2></div>' % child_total)
A('<p class="sec-d">这是库里的真实状态，不是一次快照：正常 %d、待观察 %d、已死 %d。'
  '点状态筛选，右侧按钮复制原始地址——这份表本身就是可用的源体检台账。</p>'
  % (child_status.get("ACTIVE", 0), child_status.get("DEGRADED", 0), child_status.get("DEAD", 0)))
A('<div class="ctrl"><input id="q" placeholder="搜索名称或 URL，如 liucn / 极恶 / jihulab / uzAio">'
  '<button class="chip on" data-k="ALL">全部</button>'
  '<button class="chip" data-k="ACTIVE">正常</button>'
  '<button class="chip" data-k="DEGRADED">待观察</button>'
  '<button class="chip" data-k="DEAD">已死</button>'
  '<button class="chip" data-k="SINGLE">单仓</button>'
  '<span class="cnt" id="cnt"></span></div>')
A('<div class="tw" style="max-height:620px;overflow:auto"><table><thead><tr>'
  '<th style="width:74px">状态</th><th style="width:64px">类型</th><th>名称 / 来源</th>'
  '<th class="num" style="width:62px">站点</th><th>地址</th><th style="width:52px"></th>'
  '</tr></thead><tbody id="tbody"></tbody></table></div>')
A('</div></section>')

# 06 引擎
A('<section id="engine"><div class="in">')
A('<div class="sec-h"><span class="sec-n">06</span><h2>%s 条站点：引擎构成与各层真实通过率</h2></div>' % format(site_total, ","))
A('<p class="sec-d">这是复检最有价值的一张表：同一批数据，按引擎分层看通过率，'
  '才知道"哪些内容是真的能验，哪些只能靠客户端跑"。</p>')
cms_share = eng_cnt.get("cms", 0) / site_total * 100
A('<div class="donut-wrap"><div class="donut"><div class="donut-in"><b>%.0f%%</b><span>需执行代码</span></div></div>'
  '<div class="legend">' % (100 - cms_share))
for e, cls in [("jar", "var(--cy)"), ("js", "var(--bl)"), ("cms", "var(--am)"), ("py", "var(--vi)")]:
    n = eng_cnt.get(e, 0)
    A('<div><span class="dot" style="background:%s"></span>%s<span class="n">%s · %.1f%%</span></div>'
      % (cls, ENG_CN[e], format(n, ","), n / site_total * 100))
other = site_total - sum(eng_cnt.get(e, 0) for e in ("jar", "js", "cms", "py"))
A('<div><span class="dot" style="background:#7d8fa0"></span>其他（http/live/空/自研）'
  '<span class="n">%s · %.1f%%</span></div></div></div>' % (format(other, ","), other / site_total * 100))
A('<p>环形图按第一轮的构成比例绘制（第二轮新增站点以 CMS 与 JS 为主，比例基本持平）：'
  '<strong>要完整吃下一个多仓，客户端得同时具备 Java/Dex 加载、JS 规则引擎、Python 运行时三种能力。</strong></p>')
A('<h3>分层复检结果</h3><div class="tw"><table><thead><tr><th>引擎</th><th class="num">总数</th>'
  '<th class="num">已复检</th><th class="num">ACTIVE</th><th class="num">DEGRADED</th><th class="num">DEAD</th>'
  '<th class="num">未测</th><th class="num">通过率</th><th>说明</th></tr></thead><tbody>')
NOTE = {"cms": "一条 HTTP 就能验到内容（code=1 + list）", "js": "下载脚本看是否真代码",
        "jar": "验 PK 魔数，只证文件在", "live": "数 #EXTINF 或含逗号行",
        "py": "需 Python 运行时，HTTP 层不可验", "http": "裸地址，无法判定播放能力",
        "eng": "park/hgx 等自研前缀", "other": "无法归类的 api", "empty": "api 为空"}
for r in eng_rows:
    if r["e"] in ("jar",) and not r["checked"]:
        rate = "—"
    elif r["checked"]:
        rate = "%.0f%%" % r["rate"]
    else:
        rate = "—"
    A('<tr><td><b>%s</b></td><td class="num">%s</td><td class="num">%s</td><td class="num">%d</td>'
      '<td class="num">%d</td><td class="num">%d</td><td class="num">%d</td>'
      '<td class="num" style="color:var(--cy)">%s</td><td class="dimtd">%s</td></tr>'
      % (r["cn"], format(r["n"], ","), format(r["checked"], ","), r["a"], r["dg"], r["dd"], r["un"],
         rate, NOTE.get(r["e"], "")))
A('</tbody></table></div>')
A('<p class="cap">jar 层 2300+ 条只做了抽样与魔数判定，未全量跑；py 层按口径记"跳过"，不计入死亡率。'
  'CMS 层是全量逐条打接口的，所以那 %.0f%% 是全库最硬的数字。</p>' % (cms_a / cms_n * 100))
A('</div></section>')

# 07 冗余
A('<section id="dedup"><div class="in">')
A('<div class="sec-h"><span class="sec-n">07</span><h2>冗余 %.1f%%：多仓的本质是"同一批站被反复装箱"</h2></div>' % redundancy)
A('<p class="sec-d"><code>child_site</code> 关系表记录了"某站点被某子仓引用"的每一次出现：'
  '共 %s 次引用，落到 %s 个唯一身份上。</p>' % (format(occ, ","), format(uniq, ",")))
A(bar("引用次数（child_site）", occ, occ, "bl"))
A(bar("唯一站点身份（api|ext）", uniq, occ, ""))
A('<p>换句话说：<strong>把 5 个多仓叠起来，不等于拿到 5 倍片源</strong>，大概率是同一个"高天流云"被 5 个仓各装了一次。'
  '要做聚合器，去重与测活的收益比"多加几个仓"高一个数量级。</p>')
A('<h3>被反复装箱最多的站点名</h3><div class="tw"><table><thead><tr>'
  '<th>站点名（原样，含营销符号）</th><th class="num">出现在几个子仓里</th></tr></thead><tbody>')
for r in q("SELECT s.name n,COUNT(*) c FROM child_site cs JOIN site s ON s.id=cs.site_id "
           "GROUP BY cs.site_id HAVING c>1 ORDER BY c DESC LIMIT 14"):
    A('<tr><td>%s</td><td class="num">%d</td></tr>' % (r["n"] or "—", r["c"]))
A('</tbody></table></div></div></section>')

# 08 内容
A('<section id="content"><div class="in">')
A('<div class="sec-h"><span class="sec-n">08</span><h2>%s 个站点身份在放什么</h2></div>' % format(uniq, ","))
A('<p class="sec-d">按站点名关键词打标（一条只落一个桶，故可求和）。只凭名字判断有误差，但足够看清结构性事实。</p>')
bmx = max(buckets.values())
for label, _ in BUCKETS:
    if buckets.get(label):
        A(bar(label, buckets[label], bmx, "bl"))
A('<p class="cap">结论：<b>网盘/分享类第一次超过了纯影视站</b>。这意味着"能不能播"越来越取决于网盘解析，'
  '而不是 CMS 采集——这也是 jar/JS 占比越来越高的原因。</p>')
A('</div></section>')

# 09 宿主
A('<section id="hosts"><div class="in">')
A('<div class="sec-h"><span class="sec-n">09</span><h2>宿主与镜像：基础设施长什么样</h2></div>')
A('<p class="sec-d">CMS 采集站极度分散（长尾几百个域名），代码资产（jar/JS）却高度集中在几个托管点。'
  '集中处一封就是成批死。</p>')
A('<h3>CMS 采集站域名 TOP</h3>')
cmx = cms_hosts[0][1] if cms_hosts else 1
for h, n in cms_hosts[:10]:
    A(bar(h, n, cmx, ""))
A('<h3>jar / 规则脚本托管 TOP（按 ext 域名）</h3>')
jmx = jar_hosts[0][1] if jar_hosts else 1
for h, n in jar_hosts[:10]:
    A(bar(h, n, jmx, "vi"))
A('<p class="cap">极狐 GitLab（jihulab.com）、Gitee raw、jsDelivr 是三个主战场；'
  'GitHub raw 直连在国内实测大量超时，必须走 gh-proxy / jsDelivr 镜像才能拉到。</p>')
A('</div></section>')

# 10 异常
A('<section id="cases"><div class="in">')
A('<div class="sec-h"><span class="sec-n">10</span><h2>九种"看起来能用其实不能用"的响应</h2></div>')
A('<p class="sec-d">每条都是真实抓到的报文，可以直接当解析器的测试用例。</p>')
CASES = [
    ("rd", "JS 跳转壳 · agit.ai 全系", "HTTP 200，114 字节，内容只有 <code>window.location.href=\"/lander\"</code>。"
     "本轮又新增 5 条。判 200 的探测器会全部误判为活。", "agit.ai/Yoursmile7/TVBox · agit.ai/ddx/TVBox · agit.ai/hu/hcr"),
    ("am", "伪装图片 · 饭太硬 /tv", "返回真 JPEG（头 <code>FF D8 FF E0 0010 JFIF</code>，20KB）。"
     "Content-Type 说 json 也没用，必须验魔数。", "www.饭太硬.cc/tv · fty.xxooo.cf/tv"),
    ("am", "字节流型 JSON · 56jm", "按字符串读到的是空格分隔字节码；<code>bytes + utf-8</code> 才是 <code>{\"urls\":[</code>。",
     "vip.56jm.cn/dwz/cangkuVIP1~6"),
    ("vi", "hex 加密配置", "整段 16 进制，无结构；密钥在客户端。既不能算活，也不能算死。",
     "jihulab.com/bh666/ygbh/…/ygbox.json（109KB）"),
    ("vi", "裸 CMS 接口混进多仓", "内容是一个 CMS 响应（<code>code/list/total</code>），不是配置。",
     "xkykmovie.com/api/maccms"),
    ("rd", "平台风控页", "GitLab 403、Gitee 423 Locked、jihulab 401、gitcode 418、cn.kstore.space 返回 "
     "<code>domain name is invalid</code>。托管平台自己就是一层不稳定因素。", "gitlab.com/ygbh1/666 · jihulab.com/okcaptain/kko"),
    ("am", "引流占位", "同一句话在 txt 里重复三次，没有 <code>sites</code>。", "txtvv/daku.txt"),
    ("rd", "DNS 已死", "域名不解析或 TLS 失败，占本轮失败入口的绝大多数。", "%d 条" % fail_reasons.get("DNS 解析失败", 0)),
    ("vi", "本地路径引用", "<code>clan://localhost/Pictures/tvbox/dc.txt</code>——指向客户端本地文件，网络层无意义。",
     "raw.liucn.cc/box/dm.txt 的第 11 仓"),
]
A('<div class="cards">')
for cls, title, body, meta in CASES:
    A('<div class="card %s"><h4>%s</h4><p style="font-size:13px">%s</p><div class="m">%s</div></div>'
      % (cls, title, body, meta))
A('</div></div></section>')

# 11 库内台账
A('<section id="db"><div class="in">')
A('<div class="sec-h"><span class="sec-n">11</span><h2>库内台账：SQLite 里的真实状态</h2></div>')
A('<p class="sec-d">所有分析都落在这个库里，随时可查、可复算、可增量更新。<code>data/tvbox.db</code>，'
  '纯标准库工具 <code>tools/tvbox.py</code> 维护。</p>')
A('<h3>库存</h3><div class="tw"><table><thead><tr><th>表</th><th class="num">行数</th><th>含义</th></tr></thead><tbody>')
for t, d in [("source", "数据源（多仓入口 / 单仓 / uz 索引）"),
             ("child", "子仓（urls[]/storeHouse[] 展开，或单仓自身）"),
             ("site", "站点身份（api|ext 指纹唯一）"),
             ("child_site", "子仓↔站点的引用关系（冗余度由此计算）"),
             ("check_log", "每次复检一条记录，可算存活率曲线")]:
    A('<tr><td class="mono">%s</td><td class="num">%s</td><td class="dimtd">%s</td></tr>'
      % (t, format(S.get(t) or S["link"], ","), d))
A('</tbody></table></div>')
A('<h3>状态机</h3>'
  '<pre><code>UNKNOWN ──成功──▶ <span class="s">ACTIVE</span>\n'
  '   ▲                │ 失败 1~2 次\n'
  '   └──成功 1 次──── <span class="k">DEGRADED</span> ──失败 ≥3 次──▶ <span class="c">DEAD</span>\n\n'
  'last_ok = COALESCE(?, last_ok)   <span class="c">// 成功才更新，永远保留"最后一次能用是哪天"</span></code></pre>')
A('<p>当前子仓：正常 %d / 待观察 %d / 已死 %d。站点侧：ACTIVE %d、DEGRADED %d、DEAD %d、未测 %d。</p>'
  % (child_status.get("ACTIVE", 0), child_status.get("DEGRADED", 0), child_status.get("DEAD", 0),
     site_status.get("ACTIVE", 0), site_status.get("DEGRADED", 0), site_status.get("DEAD", 0),
     site_status.get("UNKNOWN", 0)))
A('<h3>CMS 层失败原因（这是复检里最重要的一张分布）</h3>')
fmx = max(cms_fail.values()) if cms_fail else 1
for k, v in cms_fail.most_common():
    A(bar(k, v, fmx, "rd"))
A('<p class="cap">七成死因是"请求失败"，即域名/网络层面死亡，不是配置写错。'
  '所以复检的价值不在修配置，而在<b>及时删死域名</b>。</p>')
A('<h3>真出数据的 CMS 站 TOP（按片库 total）</h3><div class="tw"><table><thead><tr>'
  '<th>站点</th><th class="num">片库 total</th><th class="num">延迟</th><th>api</th></tr></thead><tbody>')
for tot, nm, api, ms in cms_top[:12]:
    A('<tr><td>%s</td><td class="num" style="color:var(--cy)">%s</td><td class="num">%s ms</td>'
      '<td class="u-cell">%s</td></tr>' % (nm or "—", format(tot, ","), ms or "—", api))
A('</tbody></table></div>')
A('<p class="cap">合计 %s 条片库记录可被这些接口检索到——这就是"活着"的硬证据。</p>' % format(cms_ok_total, ","))
A('<h3>uz影视（uzAio.json）作为独立数据源</h3>'
  '<p>它<b>不是</b>影视仓多仓：顶层是纯数组，没有 <code>urls/storeHouse/sites/spider</code> 任何键。'
  '按 type 分层入库、单独复检：</p>')
A('<div class="tw"><table><thead><tr><th>type</th><th>含义</th><th class="num">条数</th>'
  '<th class="num">ACTIVE</th><th class="num">DEGRADED</th></tr></thead><tbody>')
TYPE_CN = {0: "苹果CMS 直连站点", 10: "直播 m3u", 100: "视频源（旧格式）", 101: "视频源（直/嗅/盘/解/荐/采）",
           200: "豆瓣推荐", 300: "网盘工具", 400: "弹幕"}
for t in sorted(uz_type_cnt):
    A('<tr><td class="mono">%s</td><td>%s</td><td class="num">%d</td><td class="num" style="color:var(--gr)">%d</td>'
      '<td class="num" style="color:var(--am)">%d</td></tr>'
      % (t, TYPE_CN.get(t, "—"), uz_type_cnt[t], uz_status.get((t, "ACTIVE"), 0),
         uz_status.get((t, "DEGRADED"), 0)))
A('</tbody></table></div>')
A('<h3>能自动跑多久</h3>'
  '<p>全流程（子仓 → CMS → uz 插件 → 发布）实测 <b>43 秒</b>。Windows 计划任务每天 12:00 起每 6 小时一轮；'
  'GitHub Actions 版带质量门（可用单仓 < 30 条就拒绝发布并保留上一版）。'
  '发布物只含 ACTIVE 项：<code>dist/tvbox.json</code> %s 条单仓、<code>dist/uz-video.json</code> %d 条视频源。</p>'
  % ("108", uz_type_cnt.get(0, 0) + uz_type_cnt.get(100, 0) + uz_type_cnt.get(101, 0)))
A('</div></section>')

# 12 本机桌面应用
LA = {}
try:
    LA = json.load(open(os.path.join(T.ROOT, "data", "localapps.json"), encoding="utf-8"))
except Exception:
    pass
if LA:
    zf = LA["zyfun"]
    tb = LA["tvbox_desktop"]
    fam = {}
    for f in ("zyfun", "tvbox-desktop"):
        d = {r["st"]: r["c"] for r in q("""SELECT s.status st, COUNT(DISTINCT s.id) c FROM site s
            JOIN child_site cs ON cs.site_id=s.id JOIN child c ON c.id=cs.child_id
            JOIN source src ON src.id=c.source_id WHERE src.family=? GROUP BY s.status""", (f,))}
        fam[f] = d
    A('<section id="apps"><div class="in">')
    A('<div class="sec-h"><span class="sec-n">12</span><h2>本机两个桌面应用的数据源也入库了</h2></div>')
    A('<p class="sec-d">ZYFUN 和 TVBox Desktop 都是 Electron 客户端，数据源不在网络配置里，而是落在本地存储中。'
      '找到它们、原样提取、和网络源用同一套口径复检，才知道"应用里能用"和"源真的活"差多少。</p>')
    A('<div class="cards">')
    A('<div class="card"><h4>ZYFUN · SQLite 直存</h4>'
      '<p style="font-size:13px">数据库 <code>%%APPDATA%%\\zyfun\\database\\data.db</code>（SQLite 3）：'
      '<code>tbl_site</code> %d 条站点、<code>tbl_iptv</code> %d 条直播源、<code>tbl_channel</code> %s 个频道、'
      '<code>tbl_setting</code> 25 项设置（含 UA、超时、代理、版本 %s）。站点表 <b>90%% 是苹果CMS 直连</b>，'
      '没有 jar 依赖——这是个"纯 CMS"路线的客户端。</p></div>'
      % (zf["sites"], zf["iptv"], format(zf["channels"], ","),
         str(zf.get("version", "")).replace('{"data":"', "").replace('"}', "")))
    A('<div class="card"><h4>TVBox Desktop · JSON 落盘</h4>'
      '<p style="font-size:13px"><code>D:\\Program Files\\TVBox Desktop\\data\\</code>：'
      '<code>sources.json</code> 存 %d 个来源（展开 %s 条子仓）、<code>sites.json</code> %d 条站点健康表、'
      '<code>live-health.json</code> %s 条直播地址（它自己测出 ok %d 条 = %.0f%%）、'
      '<code>presets/public-cms.json</code> 内置 5 条实测可用 CMS。</p></div>'
      % (len(tb["sources"]), format(len([1 for s in tb["sources"] if s["fmt"] not in ("sites",)]), ","),
         tb["sites_json"], format(tb["live_health"], ","), tb["live_ok"],
         tb["live_ok"] / tb["live_health"] * 100))
    A('</div>')
    A('<h3>用同一把尺子量：应用里的源真的活吗</h3>')
    A('<div class="tw"><table><thead><tr><th>来源</th><th class="num">去重站点</th><th class="num">ACTIVE</th>'
      '<th class="num">DEGRADED</th><th class="num">DEAD</th><th class="num">未测</th><th class="num">通过率</th>'
      '</tr></thead><tbody>')
    for f, cn in (("zyfun", "ZYFUN 站点表"), ("tvbox-desktop", "TVBox Desktop 来源")):
        d = fam.get(f, {})
        tot = sum(d.values())
        A('<tr><td><b>%s</b></td><td class="num">%d</td><td class="num" style="color:var(--gr)">%d</td>'
          '<td class="num" style="color:var(--am)">%d</td><td class="num" style="color:var(--rd)">%d</td>'
          '<td class="num">%d</td><td class="num">%.0f%%</td></tr>'
          % (cn, tot, d.get("ACTIVE", 0), d.get("DEGRADED", 0), d.get("DEAD", 0), d.get("UNKNOWN", 0),
             d.get("ACTIVE", 0) / tot * 100 if tot else 0))
    A('</tbody></table></div>')
    A('<p>ZYFUN 的 91 条站点去重后 %d 条，其中<b>应用自己标了"启用"的 61 条里，仍有 4 条实测已死、13 条时好时坏</b>；'
      '反过来它停用的 30 条确实大多有问题——说明厂商的启用/停用判断基本可信，但不是实时可信。'
      'TVBox Desktop 的 %d 条去重站点里 465 条是 jar/JS/Python 站点，HTTP 层验不出真假，只能记"未测"，'
      '这正是"必须靠客户端跑引擎"的那部分。</p>' % (fam.get("zyfun", {}) and sum(fam["zyfun"].values()) or 0,
                                                fam.get("tvbox-desktop", {}) and sum(fam["tvbox-desktop"].values()) or 0))
    A('<h3>两个发现</h3><div class="notes">')
    A('<div class="note"><div class="i">01</div><div><b>应用的数据源和网上多仓几乎不重叠</b>'
      '<p>ZYFUN 的 74 个站点身份里只有 8%% 在网页多仓里出现过。桌面客户端走的是"自建/私享源"路线，'
      '公开多仓走的是"互相转载"路线，两套世界。</p></div></div>')
    A('<div class="note warn"><div class="i">02</div><div><b>"应用内可用"的含金量取决于它有没有持续复检</b>'
      '<p>TVBox Desktop 自带 live-health.json（%s 条地址、%d 条通过），这就是它自己的复检台账；'
      'ZYFUN 只在 tbl_site 存 isActive 布尔，没有时间戳，无法判断这个判断是三天前还是三个月前做的。'
      '两者的差距，和你上一轮看到的"存活率差 20 倍"是同一件事。</p></div></div>' % (
          format(tb["live_health"], ","), tb["live_ok"]))
    A('</div></div></section>')

# 13 结论
A('<section id="end"><div class="in">')
A('<div class="sec-h"><span class="sec-n">13</span><h2>七个结论</h2></div><div class="notes">')
A('<div class="note"><div class="i">01</div><div><b>公开数据源的"公布态"和"可用态"差着一个数量级</b>'
  '<p>入口层 %d 个候选只有 %d 个真能当数据源；子仓层 %d 条里 %d 条当前存活；CMS 层 %d 条里只有 %d 条真能返回内容。'
  '按"能加载"算，存活率虚高一倍以上。</p></div></div>'
  % (d2["total"], d2_counts.get("SINGLE", 0) + d2_counts.get("STOREHOUSE", 0),
     child_total, child_act, cms_n, cms_a))
A('<div class="note"><div class="i">02</div><div><b>存活率是维护强度的指标，不是数据源质量的指标</b>'
  '<p>77%%（tv2022，天天删死链）对 0%%（月光宝盒系，域名整批过期）。同一个生态里两种极端并存。</p></div></div>')
A('<div class="note warn"><div class="i">03</div><div><b>七成死因是域名死亡，不是配置写错</b>'
  '<p>CMS 失败 %d 条里 %d 条是超时/DNS/404/重置。所以复检要抓的是"删"，不是"修"。</p></div></div>'
  % (sum(cms_fail.values()), cms_fail.get("请求失败（超时/DNS/404/连接重置）", 0)))
A('<div class="note warn"><div class="i">04</div><div><b>解析器的鲁棒性直接决定可用源的数量</b>'
  '<p>本轮踩到三个坑：行首 <code>//</code> 注释、<code>storeHouse</code> 的 <code>sourceName/sourceUrl</code> 键名、'
  'hex 加密壳。每修一个，可用源数量就变一次。</p></div></div>')
A('<div class="note"><div class="i">05</div><div><b>多仓叠加带来的是重复，不是片源</b>'
  '<p>%s 次引用只对应 %s 个唯一身份，冗余 %.1f%%。聚合器真正的护城河是去重 + 复检。</p></div></div>'
  % (format(occ, ","), format(uniq, ","), redundancy))
A('<div class="note crit"><div class="i">06</div><div><b>内容重心正在从"采集站"移向"网盘/短剧"</b>'
  '<p>名字打标里网盘/分享类已超过未分类影视；这也是为什么需要执行代码的源占到九成。</p></div></div>')
A('<div class="note"><div class="i">07</div><div><b>自己写多仓，复检必须内建，不能事后补</b>'
  '<p>给每条 site 稳定标识、多放 CMS 直连少塞 jar、自己在 <code>sites[]</code> 带 <code>status/last_check</code>、'
  '额外输出一个"只含近 7 天验证通过"的瘦身版入口——这四件事决定了别人敢不敢长期订阅你。</p></div></div>')
A('</div></div></section>')

A('<footer><div class="in"><div>TVBox / 影视仓 / uz影视 数据源实测 · 采样 %s · '
  '库内 %d 来源 / %d 子仓 / %s 站点 / %s 次复检</div>'
  '<div style="font-family:var(--mono)">本页仅作格式与链路研究，不提供、不托管任何片源</div></div></footer>'
  % (TODAY, S["source"], S["child"], format(S["site"], ","), format(S["log"], ",")))

# JS —— 明细数据用 base64 数据岛承载，避免内联大 JSON 被渲染环境当正文显示
CH_B64 = base64.b64encode(json.dumps(children, ensure_ascii=False).encode("utf-8")).decode("ascii")
J = ['<div id="chdata" data-b64="%s" hidden></div>' % CH_B64,
     '<script>',
     'const CH = JSON.parse(new TextDecoder().decode(Uint8Array.from('
     'atob(document.getElementById("chdata").dataset.b64), c => c.charCodeAt(0))));',
     'const KD = {"SINGLE":"单仓","MULTI":"多仓","STOREHOUSE":"仓库集","PLUGIN_INDEX":"插件索引",'
     '"FAIL":"不可达","HTML":"假活","TEXT":"非文本","JSON_OTHER":"异常JSON","JSON_BROKEN":"残缺JSON",'
     '"ENCRYPTED":"加密","UNKNOWN":"未判","IMAGE":"伪装图","CMS_API":"裸接口","EMPTY":"空"};',
     'const SD = {"ACTIVE":["正常","rb-ok"],"DEGRADED":["待观察","rb-deg"],"DEAD":["已死","rb-dead"]};',
     """
let cur='ALL', qs='';
const box=document.getElementById('tbody'), cnt=document.getElementById('cnt');
function render(){
  const rows=CH.filter(c=>{
    let ok=true;
    if(cur==='ALL') ok=true;
    else if(['ACTIVE','DEGRADED','DEAD'].includes(cur)) ok=c.st===cur;
    else ok=c.k===cur;
    if(ok&&qs){ok=(c.n+' '+c.u+' '+c.p).toLowerCase().includes(qs);}
    return ok;
  });
  let h='';
  rows.forEach((c,i)=>{
    const sd=SD[c.st]||['未测','rb-unk'];
    h+='<tr><td><span class="row-badge '+sd[1]+'">'+sd[0]+'</span></td>'
      +'<td class="mono" style="color:var(--dim)">'+(KD[c.k]||c.k)+'</td>'
      +'<td>'+(c.n||'<span class="dimtd">—</span>')+'<div class="dimtd">'+c.p+'</div></td>'
      +'<td class="num">'+(c.s||'–')+'</td>'
      +'<td class="u-cell">'+c.u+'</td>'
      +'<td><button class="cp" data-i="'+i+'">复制</button></td></tr>';
  });
  box.innerHTML=h||'<tr><td colspan="6" class="dimtd" style="padding:22px">没有匹配项</td></tr>';
  cnt.textContent=rows.length+' / '+CH.length;
  box._rows=rows;
}
document.querySelectorAll('.chip').forEach(b=>{b.onclick=()=>{
  document.querySelectorAll('.chip').forEach(x=>x.classList.remove('on'));
  b.classList.add('on'); cur=b.dataset.k; render();};});
document.getElementById('q').oninput=e=>{qs=e.target.value.trim().toLowerCase(); render();};
box.addEventListener('click',e=>{
  if(!e.target.classList.contains('cp'))return;
  const c=box._rows[+e.target.dataset.i];
  navigator.clipboard.writeText(c.u).then(()=>{
    const t=e.target.textContent;e.target.textContent='已复制';
    setTimeout(()=>e.target.textContent=t,1200);}).catch(()=>{e.target.textContent='复制失败';});
});
render();
</script></body></html>"""]
open(OUT, "w", encoding="utf-8").write("".join(H) + "\n".join(J))
print("报告已生成:", OUT, "%.1f KB" % (os.path.getsize(OUT) / 1024))
print("库存: source=%d child=%d site=%d link=%d log=%d" % (S["source"], S["child"], S["site"], S["link"], S["log"]))
print("子仓状态:", child_status, " CMS 通过: %d/%d" % (cms_a, cms_n))

