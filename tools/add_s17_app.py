# -*- coding: utf-8 -*-
"""add_s17_app.py - 插入第 17 节：把"采集-探活-修复-出仓"做成桌面应用（tvbox-hub）"""
import io, os

P = r"D:\PPT\TV点播软件\TVBox数据源写法规范与客户端原理.html"
html = io.open(P, encoding="utf-8").read()

if 'id="s17"' in html:
    print("已存在 s17，跳过")
else:
    SEC = u"""
<section id="s17">
  <h2><span class="num">17</span>把闭环做成桌面应用：tvbox-hub</h2>
  <p class="lede">前面 16 节回答的是"数据源长什么样、怎么写不踩坑"。但真正要长期维护自建仓，靠手敲命令是不行的——<b>每天抓新源、探活、修死链、重生成单仓/多仓，必须有人（或者一个程序）天天做</b>。这一节是把这套流程做成和 <span class="mono-s">radio-hub</span> 同构的本地桌面应用：<span class="mono-s">D:\\PPT\\TV点播软件\\tvbox-hub\\</span>。</p>

  <h3>17.1 为什么要"应用"而不是"一堆脚本"</h3>
  <table>
    <thead><tr><th style="width:22%">需求</th><th style="width:34%">脚本形态的问题</th><th>应用形态的解法</th></tr></thead>
    <tbody>
      <tr><td>每天自动跑</td><td>要记命令、记得加参数、忘了就跑漏</td><td>Windows 计划任务调 <span class="mono-s">--auto</span>，跑完自己退出，不常驻</td></tr>
      <tr><td>跑挂了能查</td><td>窗口一关日志就没了</td><td>日志落 <span class="mono-s">logs\\hub-日期.log</span>，界面里随时翻；任务中断能被识别出来</td></tr>
      <tr><td>想临时只跑一段</td><td>要改脚本或背子命令</td><td>界面 6 个按钮：采集 / 探活 / 校验 / 修复 / 导出 / 全流程</td></tr>
      <tr><td>跑太久想停</td><td>只能 Ctrl+C，还未必干净</td><td>单实例锁 + 任务状态机，界面能看到进度和当前步骤</td></tr>
      <tr><td>数据只有一份</td><td>各脚本各自算，口径打架</td><td>全部读写同一个 <span class="mono-s">data\\tvbox.db</span>，口径与 <span class="mono-s">tools\\</span> 那套完全一致</td></tr>
    </tbody>
  </table>

  <h3>17.2 结构：和 radio-hub 一一对应</h3>
  <table>
    <thead><tr><th style="width:30%">tvbox-hub 文件</th><th style="width:22%">对应 radio-hub</th><th>职责</th></tr></thead>
    <tbody>
      <tr><td><span class="mono-s">tvboxhub/core.py</span></td><td><span class="mono-s">radihub/db.py·probe.py·export.py</span></td><td>业务六件事：ingest / probe_children / extract_missing / verify_sites / repair_dead / build_export / daily</td></tr>
      <tr><td><span class="mono-s">tvboxhub/engine.py</span></td><td><span class="mono-s">radioapp/engine.py</span></td><td>Task（进度+步骤）/ TaskHub（一次只跑一个）/ Scheduler（每日定点）/ 单实例锁 / 日志</td></tr>
      <tr><td><span class="mono-s">tvboxhub/server.py</span></td><td><span class="mono-s">radioapp/server.py</span></td><td>纯 <span class="mono-s">http.server</span> 的 JSON API + 静态页，127.0.0.1:8809</td></tr>
      <tr><td><span class="mono-s">tvboxhub/web/index.html</span></td><td><span class="mono-s">radioapp/web/*</span></td><td>7 个页签单页：总览 / 数据源 / 子仓 / 站点库 / 自建仓 / 日志 / 设置</td></tr>
      <tr><td><span class="mono-s">启动TVBox数据源工坊.bat</span></td><td><span class="mono-s">启动RadioHub播放器.bat</span></td><td>双击即开；已在运行就直接开到浏览器，不起第二个进程</td></tr>
      <tr><td><span class="mono-s">scripts/run_daily.ps1</span> · <span class="mono-s">register_task.ps1</span></td><td>同名脚本</td><td>计划任务每天 12:10 跑一遍 daily 后退出</td></tr>
    </tbody>
  </table>
  <p class="small">复用而非重写：<span class="mono-s">core.py</span> 直接把 <span class="mono-s">tools\\tvbox.py</span> 与 <span class="mono-s">tools\\verify_carriers.py</span> 当库 import，探活判定、URL 归一化、IDNA、图片伪装 jar 识别、载体验证这些逻辑只有一份实现——不会出现"应用里算一套、脚本里算另一套"。</p>

  <h3>17.3 一次真实的全流程实跑（2026-12-27 10:50 起，402 秒）</h3>
  <div class="grid g3">
    <div class="card"><b>抓取</b><span class="kpi">74 入口</span><br><span class="small">内置 11 条常青地址 + 库里已有入口，48.8 s 抓完，新增子仓 8 个（老入口没新货）</span></div>
    <div class="card"><b>探活</b><span class="kpi">329 / 615</span><br><span class="small">615 个子仓 84 秒探完，ACTIVE 329（53.5%）、其余按 fail_streak 累进 DEGRADED→DEAD</span></div>
    <div class="card"><b>载体验证</b><span class="kpi">457 OK</span><br><span class="small">937 个载体（覆盖 7,762 站点）→ OK 457 / DEAD 414 / FAIL 61 / WARN 5，可用站点 4,588</span></div>
    <div class="card"><b>修死链</b><span class="kpi">10 / 216</span><br><span class="small">216 个死仓逐个试候选地址，10 个换地址后重新可用（约 4.6%）</span></div>
    <div class="card"><b>出仓</b><span class="kpi">88 份</span><br><span class="small">88 份单仓 + multi.json，站点合计 3,964（只收 verdict=OK）</span></div>
    <div class="card"><b>耗时</b><span class="kpi">402 s</span><br><span class="small">一台普通 PC 上 6 分 42 秒跑完整个闭环，适合每天定时无人值守</span></div>
  </div>
  <p class="small">注意 v1 埋的一个真 bug：<b>探活只更新了子仓的 sites_n 计数，没把站点抽进 site 表</b>——新发现的仓永远是"有站点数、没站点"。修法是加了一个 <span class="mono-s">extract_missing</span> 阶段（只挑 <span class="mono-s">kind='SINGLE' 且 sites_n&gt;0 且还没有 child_site 关联</span>的仓去补抽），排在 probe 之后、verify 之前。这次实跑它返回 0，说明历史数据早已抽全，但这一步不能省。</p>

  <h3>17.4 修死链：能修什么、修不了什么（这节的结论最该记住）</h3>
  <p>第一版修复只做"换传输通道"（github raw → gh 代理 / jsDelivr），实测对 10 条死链的修复数是 <b>0</b>。原因不是代码错，而是<b>死因不对</b>：库里死掉的大多是自建小域名（<span class="mono-s">*.欧.我爱你</span>、<span class="mono-s">9xi4o.tk</span>、<span class="mono-s">tv.nxog.top</span>），根本没有镜像可换。改成三类候选后才有 4.6% 的命中：</p>
  <table>
    <thead><tr><th style="width:26%">候选类型</th><th style="width:34%">怎么找</th><th>适用与命中</th></tr></thead>
    <tbody>
      <tr><td>① 换传输通道</td><td>github raw ↔ gh-proxy / jsDelivr 前缀互转、http↔https</td><td>治"被墙/证书/协议"类失效，<b>对整站跑路无效</b></td></tr>
      <tr><td>② 同路径换域名</td><td>库里 ACTIVE 子仓里，路径+query 完全相同（或末段文件名≥10 字符且带扩展名）的那条</td><td>治"同一个仓换域名"（仓主搬家最常见），<b>命中最多</b></td></tr>
      <tr><td>③ 同指纹换镜像</td><td>按两仓站点 sig 集合重合度 ≥80% 认定"同一份仓的另一个地址"</td><td>理论上最准，但<b>死仓往往从没抽过站点</b>（238 个死仓里只有 3 个有站点关联），实际命中几乎为 0</td></tr>
    </tbody>
  </table>
  <div class="callout">
    <b>踩过的坑（已修）：</b>②号策略第一版把<b>空路径的裸域名</b>也拿去按路径匹配——路径键是空串，于是"任意裸域名"全部互相匹配，实测把 <span class="mono-s">http://肥猫.live</span> 改成了另一个毫不相干的仓 <span class="mono-s">http://tvbox.王二小放牛娃.top</span>，而对方恰好返回合法 JSON，内容验真<b>没能拦住</b>。<br>
    两道修正：① 路径键长度 &lt;4 不参与路径匹配，末段匹配要求带扩展名；② 换地址时若目标 URL 已存在同源记录会撞 <span class="mono-s">UNIQUE(source_id,url)</span>，改为"合并掉这条死仓"而不是报错中断（第一次全流程就是在这里 IntegrityError 挂掉的）。<br>
    <b>结论：自动修复只能治"同一份仓换了地址"，治不了"站点关了"。后者只能从库里下架、等新采集补进等价站点。</b>
  </div>

  <h3>17.5 判活口径（应用里同样不能混着算）</h3>
  <table>
    <thead><tr><th style="width:18%">层</th><th style="width:26%">状态分布（本次实跑后）</th><th>能得出什么结论</th></tr></thead>
    <tbody>
      <tr><td><b>入口 / 子仓</b></td><td>613 子仓：ACTIVE 337 / DEAD 206</td><td><b>唯一可靠的判活层</b>，出仓时只认这层和载体层</td></tr>
      <tr><td><b>站点</b></td><td>7,879 站：OK 4,443 / WARN 178 / FAIL 1,043 / DEAD 1,930 / UNKNOWN 285</td><td>OK 才进自建仓；UNKNOWN（jar/js/py 站点本质是代码）<b>不进分母</b>、不算死</td></tr>
      <tr><td><b>载体</b></td><td>937 载体 → OK 457 / DEAD 414 / FAIL 61 / WARN 5</td><td>jar 站点靠它判活：能下载 + md5 对得上 + jar 里真有这个类</td></tr>
    </tbody>
  </table>

  <h3>17.6 怎么用</h3>
  <pre><code>双击 启动TVBox数据源工坊.bat            # 打开 http://127.0.0.1:8809（已在跑就复用它）
py -3 -m tvboxhub --run daily          # 只跑一遍全流程（采集→探活→补抽→校验→修复→出仓）
py -3 -m tvboxhub --run export         # 只按当前库重生成单仓/多仓
py -3 -m tvboxhub --auto --no-browser  # 无人值守（计划任务用）

powershell -ExecutionPolicy Bypass -File scripts\\register_task.ps1 -Time 12:10
# 注册「TVBox数据源工坊-每日流水线」，每天到点跑完自动退出</code></pre>
  <table>
    <thead><tr><th style="width:34%">产物 / 位置</th><th>说明</th></tr></thead>
    <tbody>
      <tr><td><span class="mono-s">dist\\mine\\multi.json</span></td><td>多仓入口，直接填进影视仓 / OK影视 / TVBoxOS</td></tr>
      <tr><td><span class="mono-s">dist\\mine\\main.json · stash_NN.json · loose_NN.json</span></td><td>88 份单仓（一个 jar 一份；cms/js/py 按 200 一片）</td></tr>
      <tr><td><span class="mono-s">dist\\mine\\index.json</span></td><td>本次导出清单：每份文件几个站点、挂哪个 spider</td></tr>
      <tr><td><span class="mono-s">data\\reports\\daily-日期.json</span></td><td>每天一份流水线台账，数字可回溯</td></tr>
      <tr><td><span class="mono-s">logs\\hub-日期.log</span></td><td>界面「日志」页看到的同一份文件</td></tr>
    </tbody>
  </table>
  <p class="small">要把 multi.json 送上电视，仍走 16.5 那三步：挂到可访问的 HTTP 端点（jsDelivr / Gitee raw / 内网）→ 改 multi.json 里的域名 → 电视端填地址。应用只负责"持续产出正确的内容"，不负责对外托管。</p>

  <h3>17.7 和 radio-hub 的取舍差异</h3>
  <table>
    <thead><tr><th style="width:26%">维度</th><th style="width:37%">radio-hub</th><th>tvbox-hub</th></tr></thead>
    <tbody>
      <tr><td>判定单元</td><td>电台 = 一条流，逐条探</td><td>子仓 + 载体，站点<b>不逐条探</b>（jar 站点的本质是代码，探不出来）</td></tr>
      <tr><td>修复死链</td><td>换镜像/重测即可</td><td>只能治"同仓换地址"，整站跑路无解（17.4）</td></tr>
      <tr><td>导出形态</td><td>一份 m3u / 网页清单</td><td>88 份单仓 + 一份多仓（<b>一个 spider 一份</b>，这是 TVBox 的硬约束）</td></tr>
      <tr><td>数据源数</td><td>约 7 万条流</td><td>74 入口 / 613 子仓 / 7,879 站点，规模小但结构深三层</td></tr>
    </tbody>
  </table>
</section>
"""
    html = html.replace("<footer>", SEC.strip() + "\n\n<footer>", 1)
    nav_old = '<a href="#s16">16 写单仓：怎么保证站点是活的（载体验证法）</a>'
    if nav_old in html:
        html = html.replace(nav_old, nav_old + '\n    <a href="#s17">17 把闭环做成桌面应用：tvbox-hub</a>', 1)
    io.open(P, "w", encoding="utf-8").write(html)
    print("已插入 s17，长度 %d 字节" % os.path.getsize(P))
