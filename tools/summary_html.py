# -*- coding: utf-8 -*-
"""从库里生成"全库汇总"表片段（供报告嵌入）"""
import sys, io, os, html, json, collections
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, r'D:\PPT\TV点播软件\tools')
import tvbox as T

con = T.db()
q = lambda s, *a: con.execute(s, a).fetchall()

# 每个入口的汇总
rows = q("""
SELECT s.id, s.label, s.fmt, s.family,
       COUNT(c.id) AS n_child,
       SUM(CASE WHEN c.status='ACTIVE' THEN 1 ELSE 0 END) AS n_act,
       SUM(CASE WHEN c.status='DEAD'   THEN 1 ELSE 0 END) AS n_dead,
       COALESCE((SELECT COUNT(*) FROM child_site cs JOIN child c2 ON cs.child_id=c2.id
                 WHERE c2.source_id=s.id),0) AS n_site,
       MAX(c.last_check) AS last
FROM source s LEFT JOIN child c ON c.source_id=s.id
GROUP BY s.id ORDER BY n_child DESC, s.id
""")
tot = dict(
    src=len(rows),
    child=sum(r['n_child'] for r in rows),
    act=sum((r['n_act'] or 0) for r in rows),
    dead=sum((r['n_dead'] or 0) for r in rows),
    cs=q("SELECT COUNT(*) FROM child_site")[0][0],
    site=q("SELECT COUNT(*) FROM site")[0][0],
    ck=q("SELECT COUNT(*) FROM check_log")[0][0],
)
FMT = {'single': '单仓 sites', 'urls': '多仓 urls', 'multi': '多仓 urls',
       'storeHouse': '多仓 storeHouse', 'app-db': '本机应用库', 'uz': 'uz 扩展索引',
       'plugin-index': '插件索引'}
FAM = {'tvbox': '首轮', 'tvbox-r2': '第 2 轮', 'tvbox-r5': '第 5 轮',
       'tvbox-desktop': 'TVBox Desktop', 'zyfun': 'ZYFUN', 'uz': 'uz'}

out = []
out.append('<section id="s12">')
out.append('<h2><span class="num">12</span>全库汇总：%d 个入口逐条账本</h2>' % tot['src'])
out.append('<p class="lede">这张表是整库总账，按"入口 → 子仓 → 站点"三层展开。'
           '口径：<span class="mono-s">data/tvbox.db</span>，最后一次复检 2026-12-27 09:13。</p>')
out.append('<div class="grid g3">')
for k, label, sub in [('%d' % tot['src'], '入口 source', '含单仓/多仓/应用库/uz'),
                      ('%d' % tot['child'], '子仓 child', 'ACTIVE %d · DEAD %d' % (tot['act'], tot['dead'])),
                      ('%d' % tot['site'], '站点 site', '关联记录 %d（冗余 %.1f%%）'
                       % (tot['cs'], (1 - tot['site'] / max(1, tot['cs'])) * 100)),
                      ('%d' % tot['ck'], '复检记录', '单轮全库约 43 秒')]:
    out.append('<div class="card"><b>%s</b><span class="kpi">%s</span><br><span>%s</span></div>' % (label, k, sub))
out.append('</div>')

out.append('<table><thead><tr><th>#</th><th>入口</th><th>格式</th><th>来源批次</th>'
           '<th class="num-col">子仓</th><th class="num-col">活</th><th class="num-col">死</th>'
           '<th class="num-col">站点</th><th>最近复检</th></tr></thead><tbody>')
for i, r in enumerate(rows, 1):
    n = r['n_child'] or 0
    cls = 't-bad' if n and not r['n_act'] else ('t-ok' if n and r['n_act'] == n else 't-warn')
    out.append('<tr><td>%d</td><td>%s<div class="small mono-s">%s</div></td><td>%s</td><td>%s</td>'
               '<td class="num-col">%d</td><td class="num-col"><span class="tag %s">%d</span></td>'
               '<td class="num-col">%d</td><td class="num-col">%d</td><td class="small">%s</td></tr>'
               % (i, html.escape((r['label'] or '')[:34]), html.escape(str(r['id'])),
                  FMT.get(r['fmt'], r['fmt'] or '—'), FAM.get(r['family'], r['family'] or '—'),
                  n, cls, r['n_act'] or 0, r['n_dead'] or 0, r['n_site'], (r['last'] or '—')[:16]))
out.append('</tbody></table>')
out.append('<p class="small">读法：<b>子仓 0 的多半是单仓入口</b>（自身即一个 child）；'
           '"活"= 至少一次复检 HTTP 200 且内容可解析；单仓的"站点"是它携带的唯一站点数。</p>')
out.append('</section>')

frag = '\n'.join(out)
open(r'D:\PPT\TV点播软件\data\summary_fragment.html', 'w', encoding='utf-8').write(frag)
print('生成片段 %d 字节，入口 %d 行' % (len(frag), len(rows)))
