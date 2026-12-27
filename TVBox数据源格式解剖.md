# TVBox / 影视仓 数据源格式解剖（2026-12-27 调研）

> 目的：看清"数据源"到底是怎么写出来的，为自研点播软件定接口。
> 说明：本文只做格式与生态的技术分析。公开采集站绝大多数转存盗版片源，自用研究之外不要商用分发。

---

## 0. 一句话结论

TVBox 的"数据源"不是一份频道列表，而是 **三层套娃**：

```
配置仓 JSON（多仓 urls[] → 单仓 sites[]/lives[]/parses[]）
   └─ 站点条目 site（api 字段决定用哪种引擎）
        ├─ 苹果CMS v10 采集接口（纯 HTTP，返回 JSON/XML）   ← 最多、最"标准"
        ├─ spider 爬虫（jar/dex、drpy JS、Python）           ← 抓没有 API 的站
        └─ 网盘搜索（夸克/阿里/115/PikPak…）                 ← 靠爬虫+分享链接
             └─ 最终产物：m3u8 / mp4 直链 + header
```

真正能"直接抄格式"的是第 2 层之后的**苹果CMS 协议**；第 1 层只是索引。

---

## 1. 多仓（multi-repo）：顶层只有 urls

真实样例（`cdn.jsdelivr.net/gh/noimank/tvbox/tvboxmuti.json`，365 字节全文）：

```json
{
  "urls": [
    { "url": "https://gh-proxy.com/raw.githubusercontent.com/yw88075/tvbox/main/yw.json", "name": "🚀1-心魔在线" },
    { "url": "http://www.饭太硬.cc/tv", "name": "🚀2-饭太硬推荐" },
    { "url": "https://xkykmovie.com/api/maccms", "name": "🚀4-星光影库" },
    { "url": "https://gitlab.com/noimank/tvbox/-/raw/main/tvbox1.json", "name": "🚀15-健康家用" }
  ]
}
```

要点：
- `urls[].url` 可以指向 JSON，也可以直接指向 `/api.php/provide/vod` 这种裸接口或 `/api/maccms` 这种短路径；
- 客户端（FongMi/影视仓）拉下来先让用户勾选子仓，再逐个当单仓解析合并；
- 分享链接常把 JSON 做 Base64/AES 包装，`@whyun/tv-tools` 这类库就是专门解这个的。

---

## 2. 单仓：spider / sites / lives / parses 八张透传表

真实样例（`raw.githubusercontent.com/gaotianliuyun/gao/master/js.json`，12.3 KB，节选）：

```json
{
  "spider": "./jar/pg.jar;md5;dffec63fb83a2b31b8606bd4bf6bead9",
  "wallpaper": "https://jianbian.chuqiuyu.workers.dev",
  "lives": [
    { "name": "初秋语", "type": 0, "url": "./list.txt", "playerType": 2,
      "epg": "http://epg.112114.xyz/?ch={name}&date={date}",
      "logo": "https://epg.112114.xyz/logo/{name}.png" }
  ],
  "sites": [
    { "key": "drpy_js_豆瓣", "name": "搜索 | 豆瓣[js]", "type": 3,
      "api": "./lib/drpy2.min.js", "ext": "./js/drpy.js",
      "searchable": 1, "quickSearch": 0, "changeable": 0 },

    { "key": "豆瓣", "name": "搜索 | 豆瓣[jar]", "type": 3,
      "api": "csp_Douban", "indexs": 1, "searchable": 0,
      "changeable": 1, "ext": "./json/douban.json" },

    { "key": "QuarkShare", "name": "弹幕 | 夸克分享[jar]", "type": 3,
      "api": "csp_QuarkShare", "searchable": 1, "quickSearch": 1,
      "changeable": 1, "filterable": 0, "timeout": 60,
      "ext": "./lib/token.json$$$./json/quarkshare.txt" }
  ]
}
```

### 2.1 顶层字段

| 键 | 作用 |
|---|---|
| `spider` | 爬虫 dex jar 地址，格式 `url;md5;<32位hex>`；客户端下载后校验 md5 |
| `sites` | 点播站点表（核心） |
| `parses` | 网页解析器表（把分享页/网页地址解成真 m3u8） |
| `lives` | 直播源表 |
| `rules` | HLS 分片广告过滤（按 host 子串匹配 + regex 删片段） |
| `ads` | 整域屏蔽（行业共享库，各家高度重合） |
| `proxy` | 强制走代理的 host，支持正则 `.*nivod.*` |
| `hosts` | DNS 改写 `原域名=替换域名`，不是代理，只解决被污染/限区 CDN |
| `doh` | DoH 服务 + 引导 IP（避免"解析 DoH 域名本身又要 DNS"） |
| `headers` | 某 host 的默认请求头（TV 端按 host，Web 端扁平表） |
| `wallpaper` / `logo` / `notice` / `danmaku` | 纯 UI，可缺 |

### 2.2 sites[] 字段

```json
{
  "key": "唯一key",          // 必须唯一；同一 api 多个 ext 要起不同 key，如 Bili / Bili#2
  "name": "展示名",
  "type": 3,                 // 1=CMS 直连  3=spider  0=直播
  "api": "csp_XXX",
  "ext": "传给爬虫的参数",
  "searchable": 1,           // 是否参与聚合搜索
  "quickSearch": 1,          // 是否参与"边打边搜"
  "filterable": 1,           // 是否有筛选（类型/地区/年份）
  "changeable": 1,           // 是否允许换源
  "indexs": 1,               // 是否上首页
  "hide": 0,                 // 列表隐藏
  "timeout": 60,
  "playerType": 2,
  "jar": "站点级 jar 地址（可选，缺省回退顶层 spider）",
  "style": { "type": "rect", "ratio": 1.77 }   // 卡片样式
}
```

### 2.3 `api` 前缀就是"用哪个引擎"的路由表

| api 写法 | 引擎 | 说明 |
|---|---|---|
| `http(s)://…/api.php/provide/vod` | 苹果CMS 直连 | 不用任何引擎，纯 HTTP JSON |
| `csp_XXX` | jar 里的 Java/Dex 类 | 必须是 `csp_` 开头，少了不报错但拿不到内容（静默退化） |
| `./lib/drpy2.min.js` + `ext:./js/xxx.js` | drpy JS 引擎 | `api` 是引擎壳，`ext` 才是规则文件 |
| `https://…/xxx.js` / `.mjs` | drpy（新版直挂规则） | 可带 `?v=3` |
| `xxx.py` / `py:` | Python 引擎（Chaquopy） | 安卓端要打包 Python |
| `park:` / `hgx:` / `hpp:` | 各家自研引擎 | 猫窝、HGhubX、HPP |
| `cat:node` | 猫源（Node bundle） | 需要 Node 运行时，QuickJS 跑不了 |

`ext` 的多参数分隔：`$$$`。例：`token.json$$$https://站点/$$$proxy$$$1$$$筛选.json` —— 位置由各爬虫自己约定，**没有统一规范**，这是 TVBox 生态最脏的地方。

---

## 3. 最大头：苹果CMS v10（MacCMS）采集协议

所有"XX影视"站底层基本都是苹果CMS，接口是公开的：

```
列表  https://域名/api.php/provide/vod/?ac=list&pg=1&t=1
详情  https://域名/api.php/provide/vod/?ac=detail&ids=123,456
搜索  https://域名/api.php/provide/vod/?ac=detail&wd=关键词&pg=1
XML   https://域名/api.php/provide/vod/at/xml/?ac=detail&wd=关键词
```

参数：`ac`(list/videolist/detail)、`t`分类、`pg`页、`wd`关键词、`h`最近N小时、`isend`是否完结、`year`年份区间、`pagesize`（≤100）。

返回（真实结构，字段名固定）：

```json
{
  "code": 1, "msg": "数据列表",
  "page": 1, "pagecount": 8, "limit": "20", "total": 157,
  "list": [{
    "vod_id": 94393,
    "vod_name": "以爱为铭",
    "type_id": 4, "type_name": "动漫",
    "vod_pic": "http://img.xxx/upload/vod/xxx.jpg",
    "vod_remarks": "更新到06集",
    "vod_year": "2019", "vod_area": "大陆", "vod_lang": "国语",
    "vod_actor": "…", "vod_director": "…",
    "vod_content": "<p>简介 HTML</p>",
    "vod_play_from": "youku$$$qq",
    "vod_play_url": "正片$http://v.youku.com/xxx.m3u8#第01集$http://…m3u8"
  }],
  "class": [{ "type_id": 1, "type_pid": 0, "type_name": "日本动漫" }]
}
```

**播放地址的编码规则（关键）**：

```
vod_play_from : 线路名，多条用  $$$  分隔
vod_play_url  : 集名 $ 地址 # 集名 $ 地址
                线路之间同样用  $$$  分隔
```

即 `线路A集1$url#集2$url$$$线路B集1$url`。客户端 split 两次就出选集列表。
约束：地址必须是可直接播的 `.m3u8/.mp4` 或网盘直链；`/share/xxx` 这类网页分享页放不了，必须再过 `parses` 解析。

XML 版本（`/at/xml/`）是同一份数据的 RSS 包装：`<rss version="5.1"><list><video>…<dl><dd flag="线路名">…`，解析器一般两种都吃（注意屏蔽 DOCTYPE/ENTITY 防 XXE）。

---

## 4. spider 第 2 种写法：drpy JS 规则（"道长"体系）

`api: ./lib/drpy2.min.js` + `ext: ./js/规则.js`，规则文件本身是一个大对象，**字段名是中文，且"一级/二级/推荐/搜索"的值是字符串化的 JS 代码**：

```javascript
var rule = {
  title: 'drpy',
  host: 'https://frodo.douban.com',
  homeUrl: '',
  url: '/?pg=fypage&class=fyclass&douban=2297669',   // fypage=页码 fyclass=分类
  searchUrl: '',
  searchable: 1, quickSearch: 1, filterable: 1,
  headers: { "Referer": "…", "User-Agent": "…" },
  timeout: 5000,
  class_name: '我的豆瓣&热门电影&热播剧集',
  class_url: 'interests&hot_gaia&tv_hot',            // & 分隔，与 class_name 一一对应
  filter: { 'hot_gaia': [{ key:'sort', name:'排序',
            value:[{n:'热度',v:'recommend'},{n:'评分',v:'rank'}] }] },
  limit: 20,
  play_parse: false,
  推荐: "js:let d=[];…VODS=subject_real_time_hotest();setResult(d)",
  一级: "js:let d=[];…setResult2(res)",              // MY_CATE/MY_PAGE/MY_FL 内置变量
  二级: "",
  搜索: "",
  lazy: "js:…"                                        // 取播放地址
}
```

要点：
- `一级` / `二级` / `搜索` / `推荐` / `lazy` 都支持两种写法：CSS 选择器字符串（老式）
  `'.hl-vod-list;li;a&&title;a&&data-original;.remarks&&Text;a&&href'`（标题;图片;备注;链接，`&&` 取属性）
  或 `"js:"` 开头的完整脚本；
- 老式选择器就靠 `;` 分列、`&&` 取属性，非常脆弱，站点改版即废；
- `play_parse: true` + `lazy` 用来把网页地址过解析器；
- 项目源头：`github.com/hjdhnx/dr_py`（Python 实现，可本地起 Flask 服务 `localhost:5705` 调试，admin/drpy）。

---

## 5. spider 第 3 种：jar / dex

- 主力：`github.com/FongMi/TV`（OK影视）、`q215613905/TVBoxOS`、`catvod/CatVodOpen`、`takagen99/Box`；
- 接口抽象在 `com.github.catvod.spider.*`，实现 `homeContent/categoryContent/detailContent/playerContent/searchContent`；
- 新版 CatVodSpider 同时支持 Java / QuickJS / Python 三套运行时，`Vod.create().id(...).name(...)` 链式填值，用 Gson 出标准 JSON；
- **给自研软件的启示：这一层不要碰**。要跑 jar 就得在安卓里塞 DexClassLoader + 一整套 bean/UI 兼容层，工作量远超收益。

---

## 6. 直播层：m3u / txt / json 三兄弟

```json
{ "name": "初秋语", "type": 0, "url": "./list.txt", "playerType": 2,
  "epg": "http://epg.112114.xyz/?ch={name}&date={date}",
  "logo": "https://epg.112114.xyz/logo/{name}.png",
  "ua": "okhttp/3.12.13" }
```

| 格式 | 写法 |
|---|---|
| M3U | `#EXTM3U` + `#EXTINF:-1 tvg-id="CCTV1" tvg-logo="…" group-title="央视",CCTV-1` + 下一行 url |
| TXT | `央视频道,#genre#` 先一行分组，再 `CCTV-1,http://…` 每行一台 |
| JSON | 猫窝归一格式 `[{name:"央视",channel:[{name:"CCTV1",urls:["…","…$备用名"]}]}]` |

- `{name}` / `{date}` 是 EPG、台标的模板变量；`epg` 支持 `.xml` / `.xml.gz`（XMLTV）；
- `type: 3` 的直播走 spider（jar 里要有 Live 类），`type: 0` 才是纯 M3U；
- `playerType`：1 硬解/IJK，2 ExoPlayer 之类，各家数值含义不统一。

---

## 7. 解析层 parses（把网页变成 m3u8）

```json
{ "name": "聚合", "type": 1, "url": "https://jx.xxx.com/?url=",
  "ext": { "flag": ["qq", "youku", "mgtv"] } }
```

| type | 含义 |
|---|---|
| 0 | WebView 嗅探（仅 TV 端可行，服务端做不了） |
| 1 | 直接 GET `parseUrl + 播放页url`，返回 JSON/HTML |
| 2 / 3 | jar 里的 `Json*` / `Mix*` 解析类 |
| 4 | 超级解析（多解析器并发，取最快可用） |

`ext.flag` 限定该解析器只对哪些线路标识生效，**必须原样透传**，否则客户端用错解析器。

---

## 8. 五个仓库的真实情况（按用户点名）

| 平台 | 有什么 | 判断 |
|---|---|---|
| **GitHub** | 主战场。播放器：`FongMi/TV`、`q215613905/TVBoxOS`、`catvod/CatVodOpen`、`takagen99/Box`；源/规则：`gaotianliuyun/gao`、`qist/tvbox`、`lm317379829/PyramidStore`、`hjdhnx/dr_py`；直播：`Guovin/iptv-api`、`fanmingming/live`、`YanG-1989/m3u`、`lizongying/my-tv` | 唯一完整生态，引擎+源+直播都有 |
| **Gitee** | 镜像与"私有化"仓库最多：`ouguoqiang/tvbox`（api.json）、`gitsharp/tvbox_tools`（把在线接口去重私有化到自己 git）、`M_Free/gao`（12 套配置说明+大佬清单）、`zhen-xin/tv-box`（自研 Kotlin/Compose 播放器）、大量 IPTV/m3u 清单 | 国内可直连，是"能拿到文件"的地方 |
| **GitLab** | 少量，如 `gitlab.com/noimank/tvbox`（`tvboxmuti.json` 的 15 号子仓就托管在这）；`jihulab.com/okcaptain/kko` | 只当免费静态托管用，raw 链接直接填进 urls[] |
| **Codeberg** | 搜不到 TVBox/影视源相关内容 | 生态几乎为零（偏欧洲 FOSS 圈，不做这个） |
| **SourceForge** | 没有 TVBox，只有 IPTV 播放器与其 GitHub 镜像：`Megacubo`、`my-tv.mirror`、`my-tv-0.mirror`、`IPTVnator`、`OwnTV`、`Tuvora` | 只能参考播放器架构，拿不到源 |
| **npm** | `tvbox-cli`（命令行搜/详情/播放，支持多仓+jar）、`@whyun/tv-tools`（解 Base64/hex/AES 配置 + 去注释，导出 `TVBoxConfig`/`Site`/`Live` 类型） | 想用 Node 解析配置，这两个直接抄 |
| **PyPI** | 没有成熟 tvbox 包；Python 侧走 `hjdhnx/dr_py` 源码 + Docker | 需要自己起服务 |

---

## 9. 这些源"写"出来的共同套路（反抓/反失效）

1. **镜像链**：所有 GitHub raw 都套一层代理 —— `gh-proxy.com`、`github.moeyy.xyz`、`ghproxy.net`、`gh.llkk.cc`、`jsdelivr`。配置文件里写的是镜像后的地址，因为客户端在国内直连 raw 大概率失败。
2. **jar 后缀改名**：部分 CDN 禁 `.jar`，`tvbox_tools` 提供 `jar_suffix` 改成 `txt/json/js/css/html` 绕过缓存策略。
3. **加密配置**：分享链接常见 Base64 前缀；再狠一点用 `configKey` 做 AES-128-ECB(hex)，必须客户端持有 key 才能解（`@whyun/tv-tools` 就是干这个）。
4. **完整性校验**：`spider` 的 `;md5;`。拿不到 md5 时宁可留空（客户端"总是下载"），写错 md5 反而全站挂掉。
5. **域名漂移**：`饭太硬` 同时挂 `.top/.cc/.net/tv` 多个域名；`hosts[]` 直接把被污染的域名改写到可用 CDN。
6. **失效极快**：公开源的核心矛盾不是"找不到"而是"活不久"，所以整个生态演化出 `tvbox_tools` 去重、`tvbox-stable` 测速+健康账本、每小时重聚合这类工程。

---

## 10. 对自研"TV点播软件"的最小可行架构

按可落地程度分三档：

**A. 能自己写、也够用的（推荐起步）**
1. 配置层：吃 `sites[]`，只认 `type:1` 的 CMS 直连 + `lives[]` 的 m3u/txt；
2. 采集层：实现 `ac=list / ac=detail / ac=videolist` 三件套，JSON+XML 双解析，`$$$`/`#`/`$` 三段切分；
3. 直播层：m3u/txt 解析 + XMLTV EPG + `{name}` 台标模板；
4. 巡检层：并发探活 + 死链台账（这套你在 RadioHub 已经做过一遍，逻辑可直接复用）。

**B. 需要引擎、可选（按需）**
5. drpy JS：找现成 QuickJS/Node 壳，把 `rule` 对象喂进去，只支持"选择器式"和 `js:` 两种入口；
6. 网盘搜索：接口不稳定，优先级最低。

**C. 不建议做**
7. dex jar 加载、`csp_*` 类兼容、`parses` 的 WebView 嗅探 —— 依赖安卓环境，收益低。

**第三方客户端的兼容取舍可以照抄 LibreTV 的做法（很干净的参考）**：
只导入 `sites` 里 `type:1` 或地址命中 `api.php/provide/vod` 的条目，跳过 `searchable:0`；`lives` 只取 `type:0/省略` 的 M3U；`type:3` 的 spider 一律跳过并计数提示（"跳过 96 个不可用条目（Spider 引擎 92、XML 接口 4）"）；顶层 `urls` 多仓不支持，要求填单仓；注释、尾随逗号、字符串内未转义换行自动修正。

---

## 附：可直接拉取的样本地址

- 单仓（jar 大户）：`https://raw.githubusercontent.com/gaotianliuyun/gao/master/js.json`
- 单仓（drpy 大户）：`https://raw.githubusercontent.com/gaotianliuyun/gao/master/0827.json`
- 多仓：`https://cdn.jsdelivr.net/gh/noimank/tvbox/tvboxmuti.json`
- Gitee 单仓带注释版：`https://gitee.com/ouguoqiang/tvbox/raw/master/api.json`
- 格式规范（社区整理，字段语义最全）：`https://upchr.github.io/meow/ecosystem/source-format.html`
- 兼容实现参考：`https://www.libre-tv.cn/docs.html`
