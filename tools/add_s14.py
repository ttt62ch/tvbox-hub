# -*- coding: utf-8 -*-
"""add_s14.py - 向规范报告插入第 14 节：怎么写单仓才保证站点是活的（载体验证法）"""
import io, os

P = r"D:\PPT\TV点播软件\TVBox数据源写法规范与客户端原理.html"
html = io.open(P, encoding="utf-8").read()

if 'id="s14"' in html:
    print("已存在 s14，跳过")
else:
    SEC = u"""
<section id="s14">
  <h2><span class="num">14</span>写自己的单仓：怎么保证放进去的站点是真能用的</h2>
  <p class="lede">"先有活站点，再写单仓"这个顺序是对的，但<b>站点根本没有可探的地址</b>——jar 站点的本质是一段要在客户端里跑的代码。所以判活不能靠"逐个 GET 站点"，只能<b>换个验证单元：验证它依赖的载体</b>。本节就是这套方法在 7,809 个站点上的实测。</p>

  <h3>14.1 三层证据强度（先认清能证明到什么程度）</h3>
  <table>
    <thead><tr><th style="width:16%">引擎</th><th style="width:30%">能验证什么</th><th>证据强度</th></tr></thead>
    <tbody>
      <tr><td><b>jar</b>（csp_Xxx）</td><td>① spider jar 能不能下载 ② <code>;md5;</code> 是否对得上 ③ jar 里 <b>有没有这个站点类</b>（<code>Lcom/github/catvod/spider/Xxx;</code>）</td><td><span class="tag t-ok">强</span> 三条全过，客户端加载基本不会失败；剩下只有"接口挂了"这类运行时问题</td></tr>
      <tr><td><b>cms</b>（type=1）</td><td>直接 GET <code>api</code>，必须返回带 <code>list/code/vod_*</code> 的 JSON</td><td><span class="tag t-ok">强</span> 这就是它真实的数据出口</td></tr>
      <tr><td><b>py / js</b></td><td>脚本文件能不能下载（<code>py_</code>/<code>drpy_x.js</code>，相对路径按<b>配置文件目录</b>解析）</td><td><span class="tag t-warn">中</span> 只能证明"文件在"，脚本逻辑对不对要客户端跑</td></tr>
      <tr><td><b>http / live</b></td><td>直接探播放列表/直播源</td><td><span class="tag t-ok">强</span> 但和"站点能不能出片"是两件事</td></tr>
    </tbody>
  </table>

  <h3>14.2 实测：7,809 个站点 → 939 个载体 → 4,680 个可信站点</h3>
  <div class="grid g3">
    <div class="card"><b>聚合比</b><span class="kpi">8.3 : 1</span><br><span class="small">7,809 个站点只压在 <b>939</b> 个载体上（jar 112 / js 141 / py 220 / cms 466）。验 939 次就能判 7,809 个站点，这就是"批量判活"的关键。</span></div>
    <div class="card"><b>载体判定</b><span class="kpi">459 OK</span><br><span class="small">OK 459（覆盖 4,680 站）· DEAD 416（1,886 站）· FAIL 59（850 站）· WARN 5（178 站，md5 不符）</span></div>
    <div class="card"><b>可用站点</b><span class="kpi">4,490</span><br><span class="small">jar 2,707 · js 835 · py 788 · cms 160（已按 sig 去重，且站点类在 jar 里存在的才留）</span></div>
  </div>
  <p class="small">最典型的两个"一票否决"案例：某个返回 JPEG 的图片封装 jar 挂着 <b>255 个站点类</b>，jar 里实际只有 <b>31 个</b>——其余 224 个站点不是"网络不通"，而是<b>版本错配，客户端加载会直接 ClassNotFound</b>，这类必须按站点逐个降级为 FAIL，不能因为 jar 活着就全放行。</p>

  <h3>14.3 单仓最大的坑：<code>spider</code> 是全局字段</h3>
  <div class="callout">
    <b>一份单仓只能挂一个 spider。</b>你把 A jar 的 <code>csp_Aaa</code> 和 B jar 的 <code>csp_Bbb</code> 写进同一个 <code>sites</code> 里，客户端只会拿那一个 jar 去找两个类，必然有一个 <code>ClassNotFound</code>。<br>
    所以正确姿势不是"写一份大单仓"，而是：<b>按 jar 分组，一组一份单仓，再用 <code>urls</code> 多仓串起来</b>。而 cms / py / js 站点不吃 spider，可以随便混放。
  </div>

  <h3>14.4 已生成的自建仓（dist/mine，直接可用）</h3>
  <table>
    <thead><tr><th style="width:26%">产物</th><th>内容</th><th class="num-col">站点</th></tr></thead>
    <tbody>
      <tr><td><code>main.json</code></td><td>最大一组 jar（图片封装的 spider.jar）+ 一批 cms/js/py 站点混放</td><td class="num-col">200</td></tr>
      <tr><td><code>stash_02 … stash_NN.json</code></td><td>其余每个 jar 一份，各自带自己的 spider</td><td class="num-col">共 1,100+</td></tr>
      <tr><td><code>loose_01 … loose_09.json</code></td><td>纯 cms/js/py（无需 spider），按 200 一片切分</td><td class="num-col">共 1,783</td></tr>
      <tr><td><code>multi.json</code></td><td>多仓入口：<code>urls</code> 数组，指向上面每份文件</td><td class="num-col">69 条</td></tr>
    </tbody>
  </table>
  <p class="small">合计 <b>69 份单仓 / 4,123 个站点 / 879 KB</b>，结构自检 0 问题（无重复 key、无缺字段、无空 api）。剩下 367 个站点在超过 60 份的 jar 组里，需要就调 <code>--max</code> 再跑。</p>

  <h3>14.5 怎么让它上电视（三步）</h3>
  <ol>
    <li><b>把 dist/mine 挂到可访问的 HTTP 端点</b>：丢 GitHub 仓库走 jsDelivr（<code>https://cdn.jsdelivr.net/gh/用户/仓@main/main.json</code>）、Gitee raw、或本机 nginx/内网 IP。电视端<b>读不了本地文件</b>。</li>
    <li><b>改 multi.json 里的域名</b>：把 <code>https://你的域名/</code> 换成上一步的真实地址，仓名可自定义。</li>
    <li><b>电视里填 multi.json 的地址</b>（影视仓 / OK影视 / TVBoxOS 都认 urls 多仓）；如果只想试一份，直接填 <code>main.json</code> 也行。</li>
  </ol>

  <h3>14.6 复检闭环：把"载体验证"接进每日流水线</h3>
  <pre><code>python tools/verify_carriers.py     # 939 次探测 → 判定全部站点（约 1 分钟）
python tools/build_stash.py         # 只用 verdict=OK 的站点重生成整仓
# 建议接在 daily.ps1 里：verify → build → （可选）deploy 到你自己的仓库</code></pre>
  <p class="small">为什么不做"逐站探活"：4,490 个 jar 站点要 4,490 次请求且<b>探不出真假</b>（探的是 jar 不是站点）；载体验证只要 <b>112 次</b>，还能抓出"jar 在、类不在"这种最坑的错配。载体一死，它下面所有站点在一轮里全部下线，比人工巡检快两个数量级。</p>
</section>
"""
    html = html.replace("<footer>", SEC.strip() + "\n\n<footer>", 1)
    nav_old = '<a href="#s13">13 三端二进制级实证（6.2.8 / OK影视 / TVBoxOS）</a>'
    if nav_old in html:
        html = html.replace(nav_old, nav_old + '\n    <a href="#s14">14 写单仓：怎么保证站点是活的（载体验证法）</a>', 1)
    io.open(P, "w", encoding="utf-8").write(html)
    print("已插入 s14，长度 %d 字节" % os.path.getsize(P))
