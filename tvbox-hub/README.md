# TVBox 数据源工坊（tvbox-hub）

对标 `D:\PPT\网络收音机\radio-hub` 的 TVBox 版：**采集 → 探活 → 补抽站点 → 载体验证 → 修死链 → 归档死仓 → 生成单仓/多仓**，可每天定时无人值守跑完。
纯 Python 标准库，无第三方依赖，数据落在同项目根目录的 SQLite 库 `..\data\tvbox.db`（与 `tools\` 下的脚本共用同一份库和同一套判定口径）。

## 启动

- 双击 `启动TVBox数据源工坊.bat`：浏览器自动打开 `http://127.0.0.1:8809`
- 已在运行时再双击不会起第二个进程，会直接开浏览器（单实例锁 `data\hub.lock`）
- 命令行：
  - `py -3 -m tvboxhub` 常驻服务
  - `py -3 -m tvboxhub --run daily` 只跑一次每日流水线（跑完退出，不常驻）
  - `py -3 -m tvboxhub --run export` 只重新生成自建仓
  - `py -3 -m tvboxhub --auto --no-browser` 无人值守模式（计划任务用）

> 注：`.bat` 必须是 CRLF + GBK(936)，`.ps1` 必须是 UTF-8 with BOM，否则 cmd / Windows PowerShell 5.1 会按 GBK 解析中文报出莫名错误。

## 每日采集抓的是什么（三类入口，全部可在界面「设置 → 采集入口清单」里改）

| 来源 | 数量 | 说明 |
|---|---|---|
| ① 内置常青入口 | 11 条 | 写在设置里的兜底清单（tv2022 / noimank / 应用多多 / 大佬多仓 / 安忆 / 老刘备 / qist / 分享者0 / Clun / jk9 / uz 扩展索引），即使库被清空也能冷启动 |
| ② 库内已登记入口 | 174 条 | `source` 表里历次采集过的入口，每天重新抓一遍，看有没有新子仓、新站点 |
| ③ 深挖入口（`deep_ingest`） | 动态 | 把库中**仍在 ACTIVE 的多仓**本身当成下一层入口再抓一遍，能发现二、三层的新仓。关掉它采集量会明显变小 |

当前 174 条入口的家族分布：`hub` 100 / `tvbox-r2` 31 / `tvbox` 17 / `tvbox-r5` 16 / `tvbox-desktop` 7 / `zyfun` 2 / `uz` 1。

**还有其他来源吗？有。** 除了你手工往清单里加，程序还带一个**入口主动发现**：`tools\discover_entries.py` 会去 GitHub / GitLab / Codeberg 搜 TVBox 仓库，把仓库里的候选 json 抓下来真分类验真，只把能解析出 sites/urls 的地址并进清单（每月 1 日自动跑，详见下一节）。目前清单 33 条：`raw.githubusercontent` 13 / `gitlab.com` 12 / jsDelivr 2 / jihulab 1 / gitee 1 / cnb.cool 1 / 自建站 3。

只能手工加的：
- cnb.cool、Gitee：搜索接口要授权或直接给 JS 挑战页，无法自动发现（技术原因见报告 17.11）
- 影视仓、TVBoxOS、OK影视、ZYFUN 客户端里的默认接口与"自定义多仓"历史（本机 APK/桌面版已解析入库）
- 公众号 / 网盘 / 论坛分享页里的多仓短链（稳定性差，适合一次性捞，不适合每天抓）

## 入口主动发现（每月 1 日 09:30）

`tools\discover_entries.py` 负责"发现新入口"，和每日流水线是两个节奏：

| 项 | 值 |
|---|---|
| 跑什么 | `--hosts github,gitlab,codeberg --repos 12 --per-repo 2 --merge` |
| 做什么 | 搜索仓库 → 列 json → 三通道下载（raw/代理/jsDelivr）→ `classify()` 验真 → 每仓限 2 条并进清单 |
| 多宿主 raw 规则 | GitHub `raw.githubusercontent`；GitLab `/-/raw/`（+ jihulab 镜像）；Codeberg `/raw/branch/` |
| 落盘 | `data\discovered.json` 本轮快照；`data\discovered_pool.json` **累积池（只增不减）** |
| 月度任务 | `TVBox-Hub-Discover`，脚本 `scripts\run_discover.ps1`，每月 1 日 09:30，跑完只做采集+探活/补抽，导出交给每日任务 |

- 池子机制的意义：某轮被 429 全线限流时，上一轮的战果不会被冲掉；`--merge-only` 可以离线只把池子并进清单。
- 宿主的现实：GitLab 可用且量大（本轮 18 条已验证入口、其中一份 `0825.json` 就有 135 站），Codeberg 长期 429（本轮 0 命中，保留通道失败不算错），cnb.cool / Gitee 无法自动发现。
- 注册用 `schtasks`（`New-ScheduledTaskTrigger` **没有** `-Monthly` 参数）：

```
schtasks /Create /TN "TVBox-Hub-Discover" /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"D:\PPT\TV点播软件\tvbox-hub\scripts\run_discover.ps1\"" /SC MONTHLY /D 1 /ST 09:30 /F
```

## 六个动作 + 归档

| 动作 | 做什么 | 会不会写库 |
|---|---|---|
| 采集 ingest | 抓三类入口 → 拆多仓 → 拆单仓 → 抽站点；**曾被归档的仓若再次被抓到会自动解除归档** | 会 |
| 探活 probe | 对子仓逐个 GET/解析，ACTIVE/DEGRADED/DEAD 三态累计（**跳过已归档**） | 会 |
| 补抽 extract | 探活后确认是单仓、但还没抽过站点的，补进 site 表 | 会 |
| 载体验证 verify | jar/js/py/cms 按"载体"聚合并验真（jar 看 md5+dex 类名，cms 看真 JSON） | 会 |
| 修死链 repair | 三类候选：换传输通道、同路径换域名、同指纹换镜像 | 会 |
| 归档 archive | 连续 N 轮 DEAD（默认 5）→ 状态改 ARCHIVED：不再探活、不再导出，记录保留可一键恢复 | 会 |
| 生成自建仓 export | 只取 verdict=OK 的站点，按 jar 分组成多份单仓，再串成 multi.json | 不写库 |
| 每日流水线 daily | ingest → probe → extract → verify → repair → archive → export | 会 |

导出目录：`dist\mine\`（`main.json` / `stash_NN.json` / `loose_NN.json` / `multi.json` / `index.json`）。

## 死仓策略

- 归档阈值 `dead_rounds`（界面可调，默认 5）：`fail_streak` 是"连续失败轮次"，每轮探活失败 +1、成功清零。
- 归档后：**探活列表里不再出现**（省时间）、**导出里不再出现**（不污染自建仓），但行还在库里，界面「子仓」页选 `ARCHIVED` 能查。
- 恢复：界面「设置 → 恢复全部归档」，或 `core.unarchive(关键词)`。
- 新采集再次抓到同一地址 → 自动解除归档，回到 UNKNOWN 重新排队探活。这就是"新采集→探活→再入库"的闭环。
- 注意：归档不影响站点层。某站点若靠载体验证判定 OK，即使它来源的仓被归档，站点仍可能可用（jar 能下载、类存在）。

## 自动定时

两种方式，二选一或并存（**谁先占到锁谁跑，另一个安全跳过**）：

```
# A. 应用内置调度：服务常驻时，每天 daily_time（默认 12:10）自动跑
# B. Windows 计划任务（服务没开也能跑）
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Time 12:10
```
任务名 `TVBox-Hub-Daily`。查看 `Get-ScheduledTask -TaskName 'TVBox-Hub-Daily'`，
删除 `Unregister-ScheduledTask -TaskName 'TVBox-Hub-Daily' -Confirm:$false`。

### GitHub Actions 云端每周自动更新（推荐，不依赖本机）

仓库里的 `.github/workflows/recheck.yml`（`tvbox-weekly`）已改为每周一北京时间 12:00 在云端跑统一流水线；代码改动也会自动触发一次：

`采集 → 探活 → 补抽 → 载体验证 → 修死链 → 归档 → 导出 → 交付物校验 → 提交 → 发布 GitHub Pages`

首次启用只需做两件事：
1. 把项目推到 GitHub 仓库（建议公开；`data/tvbox.db` 一起提交，云端才能延续历史状态）。
2. 打开仓库 `Settings → Pages → Build and deployment → Source`，选择 **GitHub Actions**。

之后不需要电脑开机，也不需要提供 GitHub 密码：Action 使用仓库内置 `GITHUB_TOKEN` 提交，
并用 `actions/deploy-pages` 发布 `tvbox-hub/dist/mine`。电视端填 Pages 地址下的 **多仓入口** `multi.json`（或别名 `tvbox.json`）即可；不要填 `main.json`/`stash_*.json` 这类单仓文件。
云端会自动把 `TVBOX_DB` 指向仓库里的 `data/tvbox.db`、把 `TVBOX_PUBLIC_BASE` 指向 Pages 地址。

本地手动校验交付物：

```
python -m tvboxhub.validate --dir dist/mine --base https://user.github.io/repo/
```

导出前会快照上一版到 `data/snapshots/`；校验失败或站点数骤降超过 30% 会自动回滚，不会静默发布坏版本。
`multi.json` 不再使用占位域名：本地导出请在设置里填「公网基址 public_base」，云端由 Action 自动注入。

## 判定口径（别拿它当"死链率"用）

- 站点分三态：`UNKNOWN` = jar/js/py 这类**站点是代码**、没法单独 GET 的，不算死也不算活
- 子仓/入口的存活才是判活的唯一可靠层
- 修复死链只治得了"同一份仓换了地址"。**整站跑路（域名不解析、站点关闭）修不了**——这类靠归档下架 + 新采集补进等价站点

## 去重与测活 Phase 2/3（`tools/tvbox.py`）

- 站点身份升级为 `sig_v2`（engine + canonical_api + spider_key + ext），旧 `sig` 保留兼容；旧库首次打开自动回填。
- `canonical_url()` 统一大小写/IDNA/默认端口/尾斜杠/中文编码/跟踪参数；`site_alias` 让同一 API 的变体命中同一站点。
- 去重报表：`python tools/tvbox.py dedupe-report --top 15`（可加 `--json` / `--out`）。
- 状态机：429 与瞬时失败不计 fail；`DEAD` 先降级为 `DEGRADED`，连续 2 次成功才恢复 `ACTIVE`。
- `fetch()` 内置 per-host 并发限制（默认 3，可用 `TVBOX_HOST_CONC` 调整）、5 次失败冷却 600 秒、429 遵守 `Retry-After`。
- 到期调度：`python tools/tvbox.py probe-due --kind site --limit 200`；新站立即、DEGRADED 2h、ACTIVE 24h、DEAD 72h。
- 内容指纹写入 `site.content_hash`，`dedupe-report` 会刷新 `content_cluster`；导出同时生成 `dist/health.json`。
- Phase 4：`site` 增加 `runtime_ok/play_ok/runtime_at/play_at/runtime_detail`；`python tools/tvbox.py import-l3 --file data/device/l3-result.json` 回填客户端结果。
- 客户端验证：`python tools/adb_probe.py --check-only`（无设备优雅返回）；有电视/模拟器时用 `--ip 192.168.1.50:5555 --pkg com.fongmi.android.tv --site-id <id> --wait 20`，结果 JSON 可直接 `import-l3`。
- 看板：每次导出自动生成 `dist/mine/dashboard.html`，Pages 地址 `https://ttt62ch.github.io/tvbox-hub/dashboard.html`；含 KPI、引擎×状态、来源边际收益、风险标记、L3/L4 覆盖。
- 当前边界：`tvbox-hub` 每日流水线仍走全量/载体复检，尚未切换到 `probe-due`；ADB 验证需真实设备且配置地址仍需在电视端手动粘贴一次。

## 多仓交付与周更

- 导出同时生成 `multi.json` 与 `tvbox.json`（等价多仓入口），都引用全部校验通过的单仓分片；电视端填 `https://ttt62ch.github.io/tvbox-hub/multi.json`（或 `tvbox.json`），不要填 `main.json` / `stash_*.json` / `loose_*.json`。
- 本地 `data/settings.json` 的 `public_base` 已设为 Pages 地址，本地导出也会生成真实多仓 URL。
- 云端 `tvbox-weekly` 每周一北京时间 12:00 自动更新；`tools/**`、`tvbox-hub/tvboxhub/**`、workflow 改动也会触发一次。
- 发布前校验器会检查两个多仓入口和全部单仓分片，失败自动回滚，不会把坏分片发到 Pages。

## 质量门与增量调度

- 导出质量门：`verdict=OK` + 来源子仓 ACTIVE + 无风险 + 子仓最近探活 ≤7 天 + `score>=60`；子仓活跃率低于 `min_active_ratio` 拒绝导出。
- 导出按 `sig_v2` 去重并写回 `site.score`；每日流水线自动 `merge-duplicates` 收敛重复站点。
- 每日流水线在载体验证后跑 `probe_due`（默认 200 个到期站点），回填 `status/last_check/content_hash`；非 HTTP jar/js 不占 HTTP 队列。
- 可调设置：`min_score`、`min_active_ratio`、`max_child_age_days`、`due_limit`。
- 手工命令：`python tools/tvbox.py merge-duplicates`（dry-run）/ `--apply`；`python tools/tvbox.py probe-due --kind site --limit 200`。

## 站点质量六维与自建载体

- 分层存活：`verdict_l2 / verdict_l3 / verdict_l4 / verdict_at`；`verify_carriers` 写 L2，`import-l3` 写 L3/L4。
- 新鲜度/衰减：`last_success_at / last_fail_at / confidence`，由 `bump` 更新。
- 载体健康：`carrier` 表记录每个 jar/cms/js/py 载体的 verdict、sites_n、classes_n、md5、fp。
- 内容去重：`content_hash / content_cluster`；`verify_carriers` 与 `refresh_quality` 回填。
- 来源独立性：`source_count / independent`，多来源站点评分 +5。
- 自建载体镜像：`python tools/asset_mirror.py --limit 20 --apply --out data/assets --base https://你的CDN/tvbox-assets`；`asset` 表记录镜像，导出时自动改写 `spider` 为镜像地址（保留 `img+`）。CMS/API 仍为外部多源冗余，不强行自建。

## 本地 Windows 每周定时任务

- 任务名：`TVBox-Hub-Weekly`，每周一 12:10 运行 `tvbox-hub/scripts/run_weekly.ps1`，执行完整流水线（采集→探活→载体验证→修复→归档→导出→写回本地 `data/tvbox.db`）。
- 日志：`tvbox-hub/logs/weekly-YYYY-MM-DD.log`。
- 重新注册：`powershell -ExecutionPolicy Bypass -File tvbox-hub\scripts\register_task.ps1 -Weekly -TaskName TVBox-Hub-Weekly -Time 12:10`。
- 原 `TVBox-Hub-Daily` 每日任务已停用（可随时启用）；云端 `tvbox-weekly` 仍独立每周一 12:00 运行。

## 发布方式：本地为主 + GitHub Pages（gh-pages 分支）

当前采用方案 A：**本地完成采集、复检、导出和 jar 镜像，GitHub 只做静态托管**。

- 本地定时任务：`TVBox-Hub-Weekly` → `tvbox-hub/scripts/run_weekly.ps1`
  1. `tools/asset_mirror.py --limit 5 --apply --skip-existing --out tvbox-hub/dist/mine/assets --base https://ttt62ch.github.io/tvbox-hub/assets --manifest data/assets.json`
  2. `python -m tvboxhub --auto --no-browser`
  3. `python -m tvboxhub.validate --dir dist/mine --base https://ttt62ch.github.io/tvbox-hub/`
  4. `tools/publish_pages.py --dist tvbox-hub/dist/mine --branch gh-pages`
- GitHub Pages：`Settings → Pages → Source = gh-pages 分支 /`（不是 GitHub Actions）
- 云端 `tvbox-weekly` 工作流已禁用，避免和本地任务重复推送；仅作为手动备用
- 本地 Git 凭据：Windows Credential Manager + `gh auth git-credential`；gh 配置已放在默认用户配置目录，计划任务无需交互登录
- `publish_pages.py` 只推送 `dist/mine`（JSON、assets、dashboard、`.nojekyll`）到 `gh-pages`，不改 `main`，不推送数据库
- 电脑关机时不会更新；可手动执行 `Start-ScheduledTask -TaskName 'TVBox-Hub-Weekly'`
- 电视端地址不变：`https://ttt62ch.github.io/tvbox-hub/multi.json`
- 周任务顺序：统一流水线 → jar 镜像（默认 20 个、`--refresh-days 30`）→ 重新导出 → 校验 → 发布；镜像新增大小/zip+dex 校验
- 界面常驻时周任务通过 `TVBOX_AUTO_FORCE=1` 仍可运行；若有任务正在执行则跳过
- 发布后自动抽查公网多仓/看板/单仓/镜像资产，并同步 `assets.json` 清单到 gh-pages

## L3/L4 真机验证操作步骤

1. 电视/盒子开启「开发者选项 → USB 调试/网络调试」，与电脑同一局域网。
2. 电脑执行 `adb connect 电视IP:5555`、`adb devices`，确认设备在线；包名可用 `adb shell pm list packages | findstr fongmi` 确认（影视仓通常为 `com.fongmi.android.tv`）。
3. 在电视里填 `https://ttt62ch.github.io/tvbox-hub/multi.json`，手动打开一个站点并播放一部片。
4. 电脑执行（把 `<id>`、`<sig_v2>` 换成目标站点，可从 `site` 表查）：
   `python tools/adb_probe.py --ip 电视IP:5555 --pkg com.fongmi.android.tv --site-id <id> --sig-v2 <sig_v2> --wait 20`
5. 回填数据库：
   `python tools/tvbox.py import-l3 --file data/device/l3-result.json`
6. 注意：`adb_probe.py` 只验证“应用能启动 + logcat 无致命异常 + 出现播放关键词”；L4 必须真实点播，无法在云端无设备自动完成。无设备时脚本返回 `no_device`，不会报错。

## 自建 jar 镜像操作步骤

### 方案 A：直接放本项目 GitHub Pages（推荐，无需 COS/OSS）

```powershell
python tools/asset_mirror.py --limit 5 --apply --out tvbox-hub/dist/mine/assets --base https://ttt62ch.github.io/tvbox-hub/assets
```

- jar 文件放在 `tvbox-hub/dist/mine/assets/`，随 Pages 一起发布；
- `data/assets.json` 清单提交后，云端导出自动把 `spider` 改写成 `https://ttt62ch.github.io/tvbox-hub/assets/...`；
- 导出快照会忽略 `assets` 目录，不会重复复制 jar；
- 建议先 `--limit 5` / `--limit 20`，避免仓库/Pages 体积过大；国内访问慢时再迁移对象存储/CDN。

### 方案 B：自有对象存储 / 服务器

1. 准备一个公开可读的静态目录：腾讯云 COS / 阿里云 OSS + CDN / Cloudflare R2 / 自建服务器均可；目录例如 `tvbox-assets`，得到基址 `https://你的域名/tvbox-assets`。
2. 小范围试跑（只下载并写 `asset` 表 + `data/assets.json`，不会自动上传）：
   `python tools/asset_mirror.py --limit 5 --apply --out data/assets --base https://你的域名/tvbox-assets`
3. 把 `data/assets/` 里的文件上传到你的 `tvbox-assets` 目录（保持文件名不变）；检查 `data/assets.json` 的 `origin_url -> mirror_url`。
4. 重新导出：`python -m tvboxhub --auto --no-browser`；生成的 `stash_*.json` 的 `spider` 会改写为镜像地址，`img+` 前缀保留。
5. 提交 `data/assets.json` 到 GitHub 后，云端每周导出也会自动使用镜像地址（不需要把 jar 提交进仓库）。
6. 扩大范围：`--limit 0`；只镜像可信来源，注意版权/体积/安全；CMS API 仍不能靠镜像自建，只能多源冗余。
