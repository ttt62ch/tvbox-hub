# -*- coding: utf-8 -*-
"""add_s13.py - 向《TVBox数据源写法规范与客户端原理.html》插入第 13 节（三端二进制级实证），幂等"""
import io, os, re, sys

P = r"D:\PPT\TV点播软件\TVBox数据源写法规范与客户端原理.html"
html = io.open(P, encoding="utf-8").read()

if 'id="s13"' in html:
    print("已存在 s13，跳过插入")
else:
    SEC = u"""
<section id="s13">
  <h2><span class="num">13</span>三端客户端二进制级实证：影视仓 6.2.8 / OK影视 3.7.3 / TVBoxOS 2026-11-11</h2>
  <p class="lede">这一节不看文档、不看源码仓库，只看<b>你机器上那 13 个 APK 本身</b>：反编译 + dex/so 字符串双编码扫描，确认每个客户端"到底读哪个键、多仓怎么进来"。结论先说：<b>三端唯一共同的多仓形态是 <code>urls</code> 数组</b>；<code>storeHouse</code> 只有老 TVBox 血统认；影视仓 6.2.8 已经换了一套自己的多仓 bean。</p>

  <h3>13.1 方法：为什么"看类名"会误判</h3>
  <div class="grid g3">
    <div class="card"><b>① 反编译</b><br><span class="small">jadx 1.5.1（<code>tools/bin/jadx</code>）。TVBoxOS java64 产出 5,808 个 .java（3 个类失败）；影视仓 6.2.8 产出 9,116 个 .java（7 个类失败）。</span></div>
    <div class="card"><b>② 字符串扫描</b><br><span class="small"><code>tools/deep_scan.py</code> 直接扫 dex/so/assets 的二进制，UTF-8 与 UTF-16LE 双编码计数——绕开混淆。</span></div>
    <div class="card"><b>③ 结构核验</b><br><span class="small">解 APK 看 ABI、assets、dex 数量，判断"代码在不在 Java 层"。</span></div>
  </div>
  <div class="callout">
    <b>两个必须警惕的坑：</b><br>
    ① <b>R8/ProGuard 混淆</b>只改类名方法名，<b>字符串常量还在</b>——TVBoxOS 的类被压成 <code>j0.java</code>、<code>ge0.java</code>，但 <code>"urls"</code>、<code>jarCache</code>、<code>echo-skip</code> 照样能在 dex 里数出来。<br>
    ② <b>dex2c 本地化</b>会把方法体编译进 .so，Java 层只剩 native 声明——影视仓 6.2.8 就是这种，所以"dex 里搜不到 <code>sites</code>"<b>不等于</b>"不支持单仓"。
  </div>

  <h3>13.2 三端特征矩阵（证据都指向具体文件）</h3>
  <table>
    <thead><tr><th style="width:24%">特征 / 键</th><th>影视仓 6.2.8（64 位）</th><th>OK影视 3.7.3</th><th>TVBoxOS 2026-11-11（java64）</th></tr></thead>
    <tbody>
      <tr><td><code>storeHouse</code></td><td><span class="tag t-bad">0</span></td><td><span class="tag t-bad">0</span></td><td><span class="tag t-bad">0</span></td></tr>
      <tr><td><code>"urls"</code></td><td>dex 内 <span class="tag t-bad">0</span>（仅 drpy2.js 里 18 处）</td><td><span class="tag t-ok">classes.dex ×2</span></td><td><span class="tag t-ok">classes.dex ×2</span></td></tr>
      <tr><td><code>"sites"</code></td><td>dex 内 <span class="tag t-bad">0</span></td><td><span class="tag t-ok">classes.dex ×1</span></td><td><span class="tag t-ok">classes.dex ×1</span></td></tr>
      <tr><td>自有仓结构</td><td><code>MoreSourceBean</code>（<code>sourceName</code>/<code>sourceUrl</code>）+ 偏好键 <code>custom_store_house</code></td><td><code>Depot</code> ×2（FongMi 原生类型）</td><td><code>SourceBean</code>（TVBox 原生类型）</td></tr>
      <tr><td>多仓判定逻辑</td><td>dex2c 本地化，<b>Java 层不可见</b></td><td>FongMi <code>VodConfig</code>：读 <code>urls</code>(Depot) + <code>sites</code></td><td><code>j0.java:1025</code>：<code>!has("sites") &amp;&amp; has("urls") &amp;&amp; urls.isJsonArray()</code></td></tr>
      <tr><td><code>jarCache</code></td><td><span class="tag t-bad">0</span></td><td><span class="tag t-bad">0</span></td><td><span class="tag t-ok">×2</span></td></tr>
      <tr><td><code>;md5;</code> / <code>img+</code></td><td><span class="tag t-ok">各 ×1</span></td><td><code>;md5;</code> ×1 / <code>img+</code> 0</td><td><span class="tag t-ok">各 ×1</span></td></tr>
      <tr><td>调试日志串</td><td><code>echo-*</code> 被裁</td><td><code>echo-*</code> 被裁</td><td><code>echo-skip incomplete site config</code> ×1</td></tr>
      <tr><td>内置引擎（.so 证据）</td><td>chaquopy Python（<code>libpython3.8</code>/<code>libjp.so</code>，<code>py_</code>×298）+ QuickJS（<code>js_</code>×46）+ ijkffmpeg + <b>TVBus</b> + cronet + 迅雷 SDK</td><td>chaquopy Python（<code>py_</code>×293）+ QuickJS（<code>js_</code>×78 in dex）+ ijk + mitv</td><td>Python（<code>py_</code>×298）+ QuickJS（<code>js_</code>×44）+ ijk + cronet + 迅雷 SDK</td></tr>
      <tr><td>加固/壳</td><td><b>dex2c</b>（<code>com/dex2c/ShellApplication</code>、<code>ShellNative</code>、<code>ShellDexLoader</code>）</td><td>未见壳（FongMi 直编）</td><td>未见壳，仅 R8 混淆</td></tr>
      <tr><td>ABI</td><td>仅 <code>arm64-v8a</code>（32 位版仅 <code>armeabi-v7a</code>）</td><td>仅 <code>armeabi-v7a</code></td><td>仅 <code>arm64-v8a</code>（java 通用版含双 ABI）</td></tr>
    </tbody>
  </table>

  <h3>13.3 影视仓 6.2.8 的三条新发现（本轮最有价值的实证）</h3>
  <table>
    <thead><tr><th style="width:22%">发现</th><th>证据</th><th style="width:26%">对你的写作用意</th></tr></thead>
    <tbody>
      <tr>
        <td><b>① 关键解析被 dex2c 本地化</b></td>
        <td><code>sources/com/dex2c/ShellApplication.java</code>、<code>ShellNative.java</code>、<code>ShellDexLoader.java</code> 存在；全 APK 扫 <code>storeHouse</code> = 0、dex 内 <code>"urls"</code>/<code>"sites"</code> = 0。方法体被搬进 <code>libjp.so</code>/<code>libnc.so</code>，<b>Java 层只剩 native 桩</b>。</td>
        <td>不能凭"dex 里没这个字符串"判定客户端不支持某种格式——要拿真实配置<b>跑一遍</b>看 UI 是否出仓。</td>
      </tr>
      <tr>
        <td><b>② 它有自己的多仓 bean：MoreSourceBean</b></td>
        <td><code>x1/l.java</code>：<code>com.blankj.utilcode.util.m.a(str, MoreSourceBean.class)</code> 把一段 JSON 解成 <code>MoreSourceBean</code>，随后 <code>Hawk.put("api_url_bean", …)</code>、<code>Hawk.put("api_url", bean.getSourceUrl())</code>；历史列表偏好键 <code>api_history_list</code>；自定义多仓偏好键 <code>custom_store_house</code>；<code>y1/m0.java</code> 里还有 <code>getSourceName().endsWith(".zip")</code> 的**zip 仓**分支。</td>
        <td>影视仓 6.2.8 内部登录的多仓是"名字 + 地址"列表（可 .zip 打包），跟 <code>storeHouse</code> 无关；<b>但你对外发的仍应是标准 urls 多仓</b>，兼容面最大。</td>
      </tr>
      <tr>
        <td><b>③ 内置 HTTP 服务可远程推仓</b></td>
        <td><code>x1/l.java</code> 用 <b>NanoHTTPD</b>（<code>iHTTPSession</code>）接 <code>parms.get("storeData")</code>、<code>parms.get("liveUrls")</code>，把 POST 上来的多仓列表写成 <code>List&lt;MoreSourceBean&gt;</code> 并落地到 <code>custom_store_house</code>。</td>
        <td>官方就支持"局域网网页/APP 一次性推送整套仓"，说明<b>多仓就是一份可下发 JSON</b>——你的复检系统可以直接产这份 JSON，让它一键导入。</td>
      </tr>
    </tbody>
  </table>

  <h3>13.4 OK影视 3.7.3：FongMi 血统，只吃 urls / sites</h3>
  <p>包名证据 <code>com.fongmi.android.tv</code> ×10，<code>classes.dex</code> 里同时有 <code>Depot</code>（FongMi 的多仓类型）×2、<code>"urls"</code>×2、<code>"sites"</code>×1，而 <code>storeHouse</code>=0、<code>MoreSourceBean</code>=0。对照第 1 节的 FongMi <code>VodConfig</code> 源码：</p>
  <pre><code>// com.fongmi.android.tv.api.config.VodConfig（已知源码结构）
urls(Depot)  → 每个元素 name + url  → 拉取后按 Site.objectFrom 注入
sites        → 直接注入 + distinct() 去重
// 没有 storeHouse 分支；jar/js/py/node/spider 五种加载器</code></pre>
  <p class="small">所以给 OK影视 用的多仓，<b>元素必须是 <code>{"name":…,"url":…}</code> 对象</b>（写裸字符串它也能吃，但丢了仓名）；子仓必须是纯单仓，不能再套 urls。</p>

  <h3>13.5 TVBoxOS 2026-11-11：多仓靠 urls，storeHouse 已彻底消失</h3>
  <p>反编译后类名被 R8 压成 <code>j0</code>/<code>ge0</code>/<code>wx</code>，但 <code>androidx/base/j0.java</code> 把判定逻辑暴露得很干净：</p>
  <pre><code>// j0.java:1025 附近（TVBoxOS java64 反编译）
if (!TextUtils.isEmpty(O) &amp;&amp; (jsonObject = t.fromJson(O, JsonObject.class)) != null
        &amp;&amp; !jsonObject.has("sites") &amp;&amp; jsonObject.has("urls")
        &amp;&amp; jsonObject.get("urls").isJsonArray()) {
    for (JsonElement next : jsonObject.get("urls").getAsJsonArray()) {
        if (next.isJsonObject()) {           // {"name":…,"url"|"api":…}
            str3 = lc.e(o,"name",""); str4 = lc.e(o,"url","");
            if (TextUtils.isEmpty(str4)) str4 = lc.e(o,"api","");
        } else if (next.isJsonPrimitive()) { // 裸字符串
            str4 = next.getAsString(); str3 = "";
        }
    }
}
// j0.java:695 附近：另一种入口用 split("\\$") 拆 “名字$地址”
// j0.java:1343 起：jarCache 命中则直接 load，否则 img+ 解图下载 jar</code></pre>
  <p class="small"><b>三个可直接落地的结论：</b>① 有 <code>sites</code> 就<b>不再</b>当多仓（优先级 sites &gt; urls）；② <code>urls</code> 元素写对象或裸字符串都行，给了 <code>name</code> 才有仓名；③ 也支持 <code>"名字$地址"</code> 单串写法（<code>$</code> 分隔），但只建议做兜底，别当主格式。</p>

  <h3>13.6 由此得出的"三端通吃"写法（改第 7 节的取舍）</h3>
  <table>
    <thead><tr><th style="width:26%">项</th><th>推荐</th><th>理由</th></tr></thead>
    <tbody>
      <tr><td>多仓外层</td><td><code>{"urls":[{"name":"仓A","url":"https://…/a.json"}, …]}</code></td><td>影视仓（老版）/OK影视/TVBoxOS 三端都认；<code>storeHouse</code> 只有老 TVBox 血统认，TVBoxOS 与 FongMi 系完全不认</td></tr>
      <tr><td>子仓</td><td>纯单仓：只有 <code>sites</code>（+ 可选 <code>spider</code>/<code>logo</code>/<code>notice</code>）</td><td>任何一端误当多仓再套一层就会解析失败</td></tr>
      <tr><td>仓名</td><td>必须给 <code>name</code>，别用裸字符串</td><td>裸串在 TVBoxOS 里仓名为空，界面显示成"源1/源2"</td></tr>
      <tr><td>兜底</td><td>额外提供一份 <code>storeHouse</code> 版放在同一目录</td><td>照顾 5.x/6.1.x 老影视仓与老 TVBox；但<b>不要</b>把它当主入口</td></tr>
      <tr><td>spider</td><td>直链 + <code>;md5;</code>，或 <code>img+</code> 图床</td><td>TVBoxOS 有 <code>jarCache</code> 会缓存一周；<code>img+</code> 只有 TVBoxOS / 影视仓 6.x 认</td></tr>
      <tr><td>zip 仓</td><td>可选：整包 <code>.zip</code>（内含多份单仓）</td><td>影视仓 6.2.8 认 <code>.zip</code> 结尾条目；其他端不认，属"额外能力"</td></tr>
    </tbody>
  </table>

  <h3>13.7 实际验证：Win11 上到底要不要装模拟器</h3>
  <div class="grid g3">
    <div class="card"><b>官方模拟器</b><br><span class="kpi">已装</span><br><span class="small"><code>%LOCALAPPDATA%\\Android\\Sdk\\emulator</code> 与 <code>platform-tools\\adb</code> 都在；但 <code>system-images</code> 为空、<code>-list-avds</code> 无输出，等于<b>有引擎没系统</b>。</span></div>
    <div class="card"><b>架构不匹配</b><br><span class="kpi">致命</span><br><span class="small">13 个 APK <b>全是 arm</b>（arm64-v8a 或 armeabi-v7a），没有一个含 x86/x86_64。x86_64 镜像装包直接 <code>INSTALL_FAILED_NO_MATCHING_ABIS</code>。</span></div>
    <div class="card"><b>Hyper-V</b><br><span class="kpi">可用</span><br><span class="small"><code>HypervisorPresent=True</code>（WHPX 可加速 x86 镜像）；<code>VirtualizationFirmwareEnabled=False</code> 只影响老 HAXM。</span></div>
  </div>
  <table>
    <thead><tr><th style="width:22%">APK</th><th>ABI</th><th>在 x86_64 模拟器</th></tr></thead>
    <tbody>
      <tr><td>影视仓 6.2.8-64 / 3.0.9.1</td><td>arm64-v8a</td><td><span class="tag t-bad">装不上</span></td></tr>
      <tr><td>影视仓 6.2.8-32 / 5.0.28.1 / 6.1.9</td><td>armeabi-v7a</td><td><span class="tag t-bad">装不上</span></td></tr>
      <tr><td>OK影视 3.7.3</td><td>armeabi-v7a</td><td><span class="tag t-bad">装不上</span></td></tr>
      <tr><td>TVBoxOS java（通用）/ python（通用）</td><td>arm64-v8a + armeabi-v7a</td><td><span class="tag t-bad">装不上</span></td></tr>
      <tr><td>TVBoxOS java32 / python32</td><td>armeabi-v7a</td><td><span class="tag t-bad">装不上</span></td></tr>
      <tr><td>TVBoxOS java64 / python64</td><td>arm64-v8a</td><td><span class="tag t-bad">装不上</span></td></tr>
    </tbody>
  </table>
  <div class="callout">
    <b>结论：Win11 上不需要再装第三方模拟器，官方 emulator 也帮不上忙——因为卡点不是"有没有模拟器"，而是"这些 APK 只有 arm 原生库"。</b><br>
    三条可选路线，按性价比排序：<br>
    ① <b>真机/电视盒子 + adb（推荐）</b>：你本机已有两套 adb（SDK <code>platform-tools</code> 与"开心电视助手"自带）。已交付 <code>tools/adb_verify.ps1</code>，一条命令完成：连设备 → 打印 <code>ro.product.cpu.abilist</code> → 装包 → 启动 → 遥控器粘接口 → 自动抓 logcat（筛 <code>echo/skip/spider/json/Exception</code>）→ 截图 → 可选 root 拉 <code>shared_prefs</code>（影视仓的 <code>custom_store_house</code> 就在里面）。<br>
    ② <b>arm 镜像 AVD</b>：<code>sdkmanager "system-images;android-30;google_apis;arm64-v8a"</code>（1GB+），在 x86 主机上纯软件翻译，慢到几乎不可用，且仍可能缺 arm64 指令支持。<br>
    ③ <b>不动态验证</b>：只做静态 + 用 Python 复刻解析规则（本项目 <code>tools/tvbox.py</code> 已覆盖三端的键规则），代价是"客户端真的接受吗"这一层永远只能推断。
  </div>
  <p class="small">关于你提到的另外两个软件：<code>Craft Anything</code> 已定位到 Electron 用户目录（<code>%APPDATA%\\craft-anything</code>、<code>ai.storyteller.craft-anything</code>），它是桌面端 AI 助手，<b>不对外提供 CLI/API</b>，塞不进这套自动验证链；<b>"ERA" 未找到</b>——本机 <code>LOCALAPPDATA\\Programs</code>、<code>Program Files</code>、<code>Program Files (x86)</code>、开始菜单、卸载表里都没有名为 ERA 的条目，需要你给个全名（如 ERA 播放器 / Era 模拟器？）我再接。</p>
</section>
"""
    # 插入到 footer 之前
    marker = "<footer>"
    assert marker in html, "未找到 footer 标记"
    html = html.replace(marker, SEC.strip() + "\n\n" + marker, 1)
    # 导航补一行
    nav_old = '<a href="#s12">12 全库汇总账本</a>'
    nav_new = nav_old + '\n    <a href="#s13">13 三端二进制级实证（6.2.8 / OK影视 / TVBoxOS）</a>'
    if nav_old in html:
        html = html.replace(nav_old, nav_new, 1)
    # footer 文案升级
    html = html.replace(u"第 5 轮分析 · 数据口径", u"第 6 轮分析 · 数据口径", 1)
    html = html.replace(u"客户端证据 data/clients/*.java 与 app.asar 解包 · 2026-12-27",
                        u"客户端证据 data/clients/*.java、app.asar 解包、jadx 反编译（data/dec/）与 dex/so 字符串扫描 · 2026-12-27", 1)
    io.open(P, "w", encoding="utf-8").write(html)
    print("已插入 s13，新长度 = %d 字节" % os.path.getsize(P))
