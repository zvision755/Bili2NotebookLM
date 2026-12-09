# TEST_REPORT

本报告记录每个 Gate 的验证证据。PASS / FAIL / BLOCKED 仅基于可复现实测证据；mock 测试只证明逻辑，不代表真实 B 站 / NotebookLM 通过。

> **阅读指南**：「当前状态」一节是最新结论；之后的各 Gate 小节**按时间顺序保留完整的验证与故障记录**（含已修复的 BLOCKED / FAIL / 进行中状态和技术分析），其中的状态标签是**当时**的状态。真实笔记本与来源 ID 在公开文档中一律用别名（NB-* 为笔记本，SRC-* 为来源）代替，别名对应的真实笔记本不对外提供。

## 当前状态（V1.1）

| Gate | 当前结论 | 关键证据 |
|---|---|---|
| 0 环境与初始化 | PASS | Gate 0 节；ENVIRONMENT.md |
| 1 认证与真实双来源上传 | PASS | Gate 1 节（网页问答验证：音频与 PDF 中的暗号均被正确回答） |
| 2 convert 本地素材 | PASS | Gate 2 节 |
| 3 import 端到端 | PASS | Gate 3 节末“最终真实运行记录”：2 来源 READY、幂等复用、笔记本总数不变 |
| 4 可靠性 / 视觉 / 性能 | PASS | Gate 4 节：benchmark、召回 14/14、重复 0、故障注入、长/短视频真实 import、重复建本根因与修复验证 |
| 5 最终验收（V1.1 修订标准） | PASS | Gate 5 节：CLI 自动导入 + 两来源 READY + NotebookLM 网页版问答（16 题全部通过）；手机端不再是必验项 |

**平台验证范围**（见 V1.1_HARDENING.md 的实测记录）：
- macOS：完整真实验证（真实 Google 登录、真实 NotebookLM 导入、真实 B 站下载）。
- macOS / Windows / Linux：GitHub Actions 自动运行 Ruff、离线 Pytest、`doctor`、`uv tool install` 全局命令冒烟测试。
- Windows / Linux：**尚未**做真实 Google 登录与真实 NotebookLM 导入验证。

**自动化测试数量与最新 CI 结果**以 V1.1_HARDENING.md 的最终报告为准（避免多处文档数字不一致）。

---

## V1.2 验证记录（分支 `v1.2`，草稿 PR #1，2026-11-09；未合并 main）

| 项目 | 结论 | 证据 |
|---|---|---|
| 离线测试 | PASS（549 项，其中 V1.2.1 的 `--part` 范围/列表 71 项） | `uv run pytest -q tests/unit`；Ruff 干净 |
| 登录默认系统浏览器（V1.2.6：检测顺序、无系统浏览器时交互确认/非交互报错且不静默下载、显式 chromium 才下载、不完整登录不覆盖旧 `storage_state.json`、不泄露 Cookie 值、doctor 报告检测结果） | PASS（离线） | `tests/unit/test_login.py`（Mock 子进程与合成 Cookie 文件，不启动浏览器、不访问 Google）。**真实系统浏览器登录尚未验证**（需用户手动） |
| 本机捆绑 Chromium 可启动 | PASS（仅 macOS 27 / arm64） | Chromium 156.0.8078.4，有窗口与无头模式均启动并渲染本地页面；未访问任何网站 |
| Playwright 自带下载器在本机网络下失败 | 已记录（真实现象） | `playwright install chromium` 反复在 0% 报 "server closed connection"，curl 可下载同一文件；错误提示已覆盖重试/代理/改用 chrome 或 msedge |
| 多 P 枚举（一次 API 调用取全部分 P；不退回 P1） | PASS（离线）+ 真实 | `tests/unit/test_parts.py`；真实视频 `BV1W64y147w7`（30 个分 P）一次取到全部 CID |
| 真实 30 个分 P 的逐 P 转换（`--audio-only`，不登录） | PASS | 30/30 成功；30 个 CID 互不相同；各分 P 音频时长与元数据最大相差 1.1 s；顶层 manifest 30 项均为 done；无重复内容；音频合计 191.3 MB |
| 真实 30 个分 P 的音频合并 | PASS | 多数派 44.1 kHz 直接复制，仅第 22 个（48 kHz）单独转换；13.4 s；188.8 MB（< 190 MiB 分组上限、< 200 MiB）；总时长 11833.9 s，与各 P 之和 11833.6 s 相差 0.3 s；整体解码通过。（初版实现整体重编码用时 141 s，真实数据暴露后改为"只转少数派"） |
| 来源额度规划（逐 P / 合并 / 分组 / 不可行） | PASS（离线） | `tests/unit/test_planner.py`；真实 30 P 数据在额度 50 → 逐 P 30 个来源，额度 20 或 1 → 合并为 1 个来源 |
| 多 P 导入引擎（1 个笔记本、重复导入复用、`--force-new`、P2 下载失败、P2 上传失败、Ctrl+C 恢复、超额合并、不可行在建本前失败、计划冻结、分 P 变化） | PASS（**仅 Mock NotebookLM**） | `tests/unit/test_multi_import.py`（25 项） |
| `--part` 范围/列表语法（`8-27`、`1,3,5`、`1-3,7`；V1.2.1） | PASS（**仅离线 / Mock**） | `tests/unit/test_part_selection.py`（71 项）：解析（合法/非法/去重/升序/越界）、子集任务键与 `BV_all`/单 P 键互不串用且对同一选择稳定、子集导入 1 笔记本 2N 来源、重复导入复用、`--force-new`、`PARTS_CHANGED`、`convert` 子集、不连续选择的合并标题、`--json` 纯净、非法写法在任何网络调用前报 `INVALID_URL`（退出码 10） |
| 旧版（V1.0 / V1.1）任务库迁移与兼容 | PASS（离线） | `tests/unit/test_db_migration.py`；V1.1 的全部导入测试未改动即通过 |
| GitHub Actions（含新增的三平台 Chromium 安装/启动任务） | PASS（14/14，草稿 PR #1，提交 `f544b8f`，运行 42663338976） | 5 个 `test`（Ubuntu 3.11/3.12、Windows 3.11/3.12、macOS 3.12）、4 个 `tool install`、README 逐字执行、负向对照，以及新增的 3 个 `bundled Chromium`：Ubuntu（xvfb 虚拟显示）、macOS、Windows 均输出 `OK: bundled Chromium 156.0.8078.4 launched`。注意：runner 自带 Chrome/Edge，这只证明捆绑 Chromium 可经本工具的安装路径装上并启动，**不**证明干净机器可登录 |
| **真实 NotebookLM 多 P 导入**（读取真实 `source_limit`、真实来源命名与 READY） | **PASS**（自动核对 + 用户网页问答反馈“可以答对”） | 2026-11-10 第三次真实运行（20 个分 P：`BV1z3NY66EY1` 的 P8–P27，`--part 8-27`）：1 个笔记本、40 个来源全部 READY、`source_limit`=300（server）、`per_part`、云端 40/40 标题与记录一致、幂等重跑 `reused: true`。前两次（2 P 视频）的 FAIL 与修复见下方“V-2 真实多 P 导入记录”；用户网页问答反馈“可以答对”（概括反馈，见“V-2 第三次”小节） |
| Windows / Linux 真实登录与导入；无 Chrome/Edge 的干净机器 | **BLOCKED** | 未验证 |

### V-2 真实多 P 导入记录（2026-11-10，用户逐次授权；真实 ID 不入库）

测试视频：`BV1nqZqYxEzH`（公开，2 个分 P：642 s + 107 s）。本地 `convert` 演练 PASS（每个分 P 一个子目录、manifest 正确、音频时长 641.7 s / 106.3 s 与元数据一致）。账号来源上限：**`source_limit` = 300，`limit_origin` = `server`**（真实读到），计划 `per_part`、4 个来源。

| 步骤 | 结论 | 证据 |
|---|---|---|
| 首次真实导入 `bili2nb BV1nqZqYxEzH --json` | **FAIL（严重缺陷）** | 笔记本数 28→29（恰好 +1）；任务返回 `completed`、`source_count: 4`、4 个 READY，但**云端只有 2 个来源**（P01 的音频与 PDF），且标题仍是 `audio.m4a` / `keyframes.pdf`。P02 的两次上传根本没有发生，其 `source_id` 与 P01 相同 |
| 根因 | 已定位 | 多 P 每个分 P 的文件同名（`audio.m4a` / `keyframes.pdf`）；SDK 的来源标题重命名是“尽力而为”、在真实环境常不生效（账号里更早的单 P 笔记本同样如此）；`upload_file` 的“同文件名已存在则复用”把 P02 当成了 P01 已上传的来源。Mock 的多 P adapter 自带 `upload_file`、绕过了这段逻辑，所以离线测试看不出 |
| 修复（先写失败测试） | PASS（离线） | `tests/unit/test_v12_live_regressions.py`：用**真实 `NotebookAdapter` + 仿线上行为的假 SDK 客户端**（标题保持文件名）复现。修复：① 其他条目已占用的来源 ID 不再被复用（`taken`）；② 导入器拒绝把同一云端来源记给两个条目；③ READY 后列出云端核对记录的来源是否都在、缺失则失败并清除记录供 retry，并补做标题重命名（改不成只给警告）；④ 复用路径（已 completed 的任务）也只读核对云端，缺口自愈续传、不再误报 `reused`；⑤ 上传时用同目录硬链接（不支持则复制）给每个分 P 的文件唯一名（`P02_audio.m4a`），上传后删除 |
| 复验真实导入 `bili2nb BV1nqZqYxEzH --force-new --json` | **FAIL（工具如实报失败）** | 笔记本数 29→30（+1）。这次 4 个来源**都真实上传**（4 个不同 `source_id`，P02 不再被吞），标题除 P01 音频外均已生效；但 NotebookLM 把 **P02 音频**处理为 `ERROR`，任务返回 `failed / SOURCE_NOT_READY` 并提示 `retry`。未对该任务重试 |
| P02 音频 ERROR 的诊断（只读） | 结论：**倾向 NotebookLM 对几乎无语音内容的处理失败，而非我们的上传；未做重传，故未 100% 证实** | 本地 P01/P02 音频格式一致（AAC-LC 44.1 kHz 双声道、分片 MP4、`moov` 在前、文件完整）；P02 仅 1.76 MB，小于 2 MiB 分块，是单块上传，无“分块不完整”可能；云端 ERROR 来源无 `word_count`/mime，创建后约 13 s 失败；同视频 P01 音频 READY，但 `word_count` 仅 134（10 分 42 秒），说明这个视频几乎没有可转写的语音 |
| 幂等重跑（同一命令再跑） | **未做** | 复验未成功，无完整任务可复用；旧的被污染任务已由新逻辑（复用前核对云端）覆盖，单元测试验证其会续传而不是 `reused` |
| 用户在网页里核对来源与提问 | **未做** | 待换用信息量大的视频后再做 |

账号里因此留下 **2 个测试笔记本**（标题 `B站｜哥哥变成企鹅了怎么办？`；一个缺 P02，一个的 P02 音频为 ERROR），由用户自行删除；本验证未删除任何云端内容。

**结论**：V-2 目前**不能标 PASS**。已验证的真实事实：账号 `source_limit` 真实读到（300/server）；修复后多 P 来源确实逐个上传并获得不同 ID；工具在 NotebookLM 拒绝一个来源时如实失败。待验证：换用有大量语音、画面为幻灯片/代码的 2–3 P 视频，做到 1 个笔记本、全部来源 READY、标题为 `P01｜…｜音频` 形式、幂等重跑 `reused: true`。

### V-2 第三次：20 个分 P 的真实导入（2026-11-10，用户明确同意；真实 ID 不入库）

测试视频：`BV1z3NY66EY1`（尚硅谷 LangGraph 教程，132 个分 P、约 21.3 小时；只取 **P8–P27 共 20 集**，“入门基础”，总时长 10586 s ≈ 2.94 h，音频合计 122.8 MB）。这次同时验证了新的 `--part 8-27` 范围语法。

| 步骤 | 结论 | 证据 |
|---|---|---|
| 只读核对 | PASS | `fetch_video` 取到 132 个分 P；P8–P27 共 20 个，时长之和 10586 s |
| 本地演练（`convert --part 8-27`，不登录） | PASS | 20/20 成功，5 分 26 秒；20 个分 P 子目录（`P008_…`–`P027_…`）；manifest `selection=P8-27`、20 项 done；各分 P 音频时长与元数据最多差约 1 s（如 P8 429 vs 428.7 s）；关键帧 PDF 共 48 MB |
| 关键帧质量（如实观察） | 可用 | 每集 4–34 张截图（P9 4 张、P13 34 张、P18 31 张）；1280×720 原生分辨率，抽看 P9（HTML 运行图演示）与 P17（Typora 笔记，含代码块与参数说明）均清晰可读。相邻页近似重复仅 4 对（P14 三对、P22 一对）；没有发现明显漏掉的关键画面，但只抽看了两集，未逐页核对 |
| 导入前后笔记本数 | PASS | `auth check`：30 → 31（恰好 +1） |
| 真实导入 `bili2nb BV1z3NY66EY1 --part 8-27 --json` | **PASS** | exit 0，stdout 仅一个 JSON 对象；`status=completed`、`selection=P8-27`、`part_count=132`、`source_count=40`、`mode=frames:auto`、`attempts=1`、`warnings=[]`；`upload_plan = {per_part, source_limit 300, limit_origin server}`；40 个来源 ID 互不相同、全部 READY；来源标题均为 `P08｜…｜音频` / `P08｜…｜关键帧PDF` 形式，P08–P27 各 2 个；任务键 `BV1z3NY66EY1_P8-27` |
| 云端核对（只读） | PASS | 列出笔记本来源：40 个、状态全为 READY、ID 集合与任务记录一致、40/40 标题与记录一致；没有来源被处理为 ERROR |
| 耗时 | — | 总计 36 分 10 秒：转换 316 s（含下载）、建本 8 s、**上传 1617 s（约 27 分钟，占大头）**、等待 READY 217 s |
| 过程中的瞬时错误 | 已自愈 | 上传 P15 PDF、P17 音频、P24 PDF 时各出现 1 次 `NETWORK_ERROR`，3 s 后按“先核对云端再重试”的逻辑重试成功，没有产生重复来源（40 个 ID 互不相同、云端恰好 40 个） |
| 幂等重跑（同一命令） | PASS | `reused: true`，同一 `job_id` 与笔记本，`source_count` 仍为 40，来源 ID 集合不变；15 秒；`auth check` 笔记本数仍为 31 |
| 用户在网页里的问答 | **PASS（用户概括反馈）** | 用户在该笔记本里问了 4 类问题（来源能否打开、语音内容题、画面信息点题、跨分 P 题），原话反馈：“可以答对”。**说明**：这是用户的概括性反馈，未逐题记录问题原文、答案正误细节，也未记录每个回答引用了哪些来源；因此只能确认“用户认为 4 类问题回答正确”，不能据此断言逐题全对或引用了正确来源 |

账号里因此多了 **1 个测试笔记本**（31 个中的最后一个，标题以 `B站｜尚硅谷LangGraph教程` 开头），由用户自行删除；本验证未删除任何云端内容。

## V1.2.2：`--merge-sources`（离线部分，2026-11-10）

| 项目 | 结果 | 证据 |
|---|---|---|
| 单元测试 | **PASS** | 569 项全绿（原 549 + 新增 20：`tests/unit/test_merge_sources.py`）；`ruff check src tests scripts` 干净 |
| 开关生效 | PASS | 3 个分 P、来源额度充足：`--merge-sources` → 2 个来源（`P01-P03｜音频`、`P01-P03｜关键帧PDF`），1 个笔记本；`upload_plan = {strategy: merged, merge_requested: true}` |
| 默认不变 | PASS | 不加开关 → `per_part`、6 个来源、`merge_requested: false`；超额合并的旧路径不变 |
| 单 P 忽略 | PASS | `--part 2` / `--part 2-2` 加开关 → 正常导入 2 个来源，日志恰好 1 行提示 |
| 计划冻结 | PASS | 上传失败后改小账号额度再 `retry`，计划与 `merge_requested` 不变 |
| 幂等键不变 | PASS | 先逐 P 再加开关 → `reused: true`、同一 job、仍 6 个来源，并提示 `--force-new`；先合并再不加开关同理；`--force-new` + 开关只新建 1 个笔记本 |
| 大小上限 | PASS | 合并后每个来源 ≤ 190 MiB；600 MB 音频拆成 4 组，成员无丢失且保持顺序 |
| 目录页 | PASS | 合并 PDF 目录页包含各分 P 及其在合并音频中的起始时间 |
| CLI / `--json` | PASS | `import`/默认入口接受开关，stdout 仅一个 JSON 对象；`convert` 不接受（退出码 2）；旧任务无该字段时 `merge_requested` 显示为 false |

B1 离线分析（预期）见 [V1.2_MERGE_SOURCES.md](V1.2_MERGE_SOURCES.md)。真实对比试验见“V-3：合并来源对比试验”（已执行：未观察到提速）。

## V-3：合并来源对比试验（真实 NotebookLM，2026-11-10，用户授权的这一次）

命令：`bili2nb BV1z3NY66EY1 --part 8-27 --merge-sources --force-new --json`（与 V-2 第三次同一视频、同一选择；只此一次，未追加运行）。

| 项目 | 结果 |
|---|---|
| 笔记本数（`auth check`） | 31 → 32（恰好 +1） |
| 任务 | exit 0，`completed`，`attempts=1`，`upload_plan = {merged, source_limit 300, server, merge_requested: true}` |
| 来源 | 2 个：`P08-P27｜音频`（122.5 MB）、`P08-P27｜关键帧PDF`（48.1 MB），**均 READY**（2.9 小时的长音频被 NotebookLM 正常处理，无 ERROR） |
| 过程中的网络错误 | 合并音频上传出现 **4 次 `NETWORK_ERROR`**（退避 3+9+27+81=120 s 后第 5 次成功）；PDF 一次成功。每次是整次上传重来（新会话），重传了多少字节无法从日志得知 |

**与上一次逐 P 运行对比（同视频同选择，单次各一，网络波动大）**

| | 逐 P（40 来源） | 合并（2 来源） |
|---|---|---|
| 转换 | 316 s | 323 s |
| 合并文件生成（含在总耗时里，未单独计时） | — | ≈ 18 s（总耗时差额推算） |
| 建本 | 8.5 s | 8.6 s |
| **上传** | **1617 s** | **1830 s（+13%）** |
| 等待 READY | 217 s | 173 s |
| 总耗时 | 36 分 10 秒 | 39 分 13 秒 |
| 传输字节 | ≈172 MB | ≈170.6 MB |
| 有效吞吐（字节/上传耗时） | ≈0.106 MB/s | ≈0.093 MB/s（扣除 120 s 退避 ≈0.100 MB/s） |
| 网络错误 | 3 次（各自 1 次重试成功） | 4 次（同一个文件连续失败） |

**结论（如实）**
- 在本机网络下，合并 **没有提速**：上传耗时反而略长（+13%），有效吞吐几乎相同（≈0.1 MB/s）。这支持 B1 里的 **H2（字节吞吐是瓶颈）**，而不是 H1（每来源固定开销主导）。每来源固定开销即使存在，也远小于 1617 s 里的总量。
- 合并的代价：大文件连续 4 次整次失败，失败代价大（每次从头重传）；READY 阶段略快（173 s vs 217 s），但差异在波动范围内。
- **置信度低**：每种方式只有 1 次真实运行，网络波动本身就能造成 ±20% 以上的差异；本次只能说“没有观察到提速”，不能证明合并必然更慢。更严格的 A/B 需要在同一时段交替各跑 ≥3 次、固定同一网络，并记录上传的实际字节数；本任务不再追加真实运行。
- 建议：不改默认（仍逐 P，超限才合并）；`--merge-sources` 仅作可选项，不推荐作为提速手段。提速若有需要，应评估并行上传（需先确认 NotebookLM 的并发限制），而不是合并。
- 网页问答（合并后笔记本的引用能否看出分 P、目录页是否有帮助）：**待用户反馈**。

## 测试笔记本清理（用户授权）
- 2026-11-10 已按用户授权删除 **2 个**测试笔记本（V-2 前两次真实运行、标题以 `B站｜哥哥变成企鹅了怎么办？` 开头；依据任务库记录的笔记本 ID 逐个核对后删除）。核对：`auth check` 32 → 30。
- 仍保留、待用户说“可以删了”：LangGraph 逐 P 笔记本（标题以 `B站｜尚硅谷LangGraph教程` 开头）与本次合并试验笔记本。

## 历史验证记录（按时间顺序）

## Gate 0 — 环境可用与项目初始化

- 结果：**PASS**
- 日期 / 环境：2026-11-08；macOS 27.0.1 arm64；Python 3.12.15（uv venv）；代码版本：未提交的初始骨架 v0.1.0（git init 后尚无提交）
- 真实外部 API 调用：无（仅 curl HEAD 连通性与 PyPI 元数据查询；未触及 Google 账号）

| # | 条件 | 命令 / 证据 | 结果 |
|---|---|---|---|
| 1 | 记录 arch、Python≥3.11、uv、yt-dlp、ffmpeg、ffprobe、Git、磁盘、DNS/连通性 | 见 docs/ENVIRONMENT.md §1 | PASS |
| 2 | 隔离 venv 安装；`bili2nb --help` / `import --help` / `convert --help` exit 0 | `uv sync --python 3.12`（首次因网络 TLS 中断失败，重试成功）；三条 help 命令均 `exit=0`，显示 `url` 参数与 `--help` | PASS（见下注） |
| 3 | 无越权操作 | 未改代理/DNS/系统设置/其他项目；未登录 Google；唯一副作用为 `notebooklm doctor` 创建空目录 `~/.notebooklm`(0700) | PASS |
| 4 | .gitignore 覆盖凭证/Cookie/日志/音视频/PDF/SQLite | 创建 `.env a.sqlite storage_state.json cookies.txt x.mp4 y.m4a z.pdf app.log` 后 `git check-ignore -v` 全部命中规则后删除 | PASS |
| 5 | 不需要 Google 登录 | — | PASS |

发现并修复的缺陷：初版 `.gitignore` 中 `media/` 未锚定，会误忽略源码目录 `src/bili2nb/media/`；已改为 `/media/` 等根锚定规则，`git check-ignore src/bili2nb/media/audio.py` 验证不再被忽略，根目录 `media/` 仍被忽略。

注：Gate 0 的 CLI 仅为骨架，`convert`/`import` 目前 `exit 2` 占位，**其真实参数（--frames、--json 等）在 Gate 2/3 实现并带测试后才出现在 --help**（遵循 PRD“未做的选项不出现在 help”）。
自动化测试：0（Gate 0 无要求）。
遗留风险：opencv-python 与 headless 并存（见 ENVIRONMENT.md §2）。

---

## Gate 1 — NotebookLM 认证与真实双来源上传

- 结果：**PASS（带保留项）**。条件 1–4 均有真实证据；条件 5 的上传异常/会话失效诊断已在真实环境观察到并有离线测试，系统化错误注入留到 Gate 4。默认 httpx 传输下 PDF 上传三次失败；改用 SDK 的 `curl_cffi` 传输后成功。
- 日期 / 环境：2026-11-08；macOS 27.0.1 arm64；Python 3.12.15；notebooklm-py 0.8.6

已完成并实测（无需 Google 账号）：

| 项 | 证据 | 结果 |
|---|---|---|
| SDK 版本/许可证/方法签名核验 | `inspect.signature` + PyPI 元数据，见 ENVIRONMENT.md §3 | 完成 |
| NotebookAdapter 最小实现 | `src/bili2nb/notebook/adapter.py`：check_auth / create_notebook / upload_file(wait=False) / list_sources / wait_ready(READY 才返回) / notebook_url；SDK 异常映射为稳定错误码 | 代码完成，**未经真实账号验证** |
| `bili2nb auth login / check [--json]` | 命令存在；`login` 仅委托 SDK 的交互式浏览器登录，不读 Cookie | 代码完成 |
| 无会话时 AUTH_REQUIRED（真实命令，无 mock） | `bili2nb auth check` → `[AUTH_REQUIRED] NotebookLM 未登录或会话已失效。请运行: bili2nb auth login`，exit=20；`--json` stdout 恰为一行 JSON，不含敏感字段 | PASS（条件 1 的“无会话”半边） |
| 离线单元测试 | `pytest -q` → 11 passed / 0 failed / 0 skipped；`ruff check .` 通过；测试默认禁止 socket 连接 | PASS（仅逻辑，mock） |
| 测试素材 | `tmp/gate1/gate1_audio.m4a`（macOS `say` 合成英文语音，8.8s，AAC，76 KB，暗号 “green giraffe”）；`tmp/gate1/gate1_page.pdf`（1 页，可见文字暗号 “purple owl 7421”）。均非敏感，目录已被 .gitignore | 就绪 |
| 真实验证脚本 | `scripts/gate1_live.py`：幂等（状态存 `tmp/gate1/state.json`，重跑不会重复建本/重复上传），未登录时 exit 20 | 就绪 |

尚未完成（需要用户）：
1. 条件 1：用户本人完成 Google 登录后，`bili2nb auth check` 对真实会话返回成功。
2. 条件 2–3：经用户同意后创建 1 个测试笔记本、上传音频+PDF、取得不同 source_id、两者轮询至 READY。
3. 条件 4：网页端打开 notebook URL，各问一题（音频暗号、PDF 暗号）并记录。
4. 条件 5：上传超时场景的诊断（部分以注入错误测试，待 Gate 4 完善）。
5. 验证 notebook URL 格式 `https://notebooklm.google.com/notebook/<id>` 是否真实可打开。


### Gate 1 真实运行记录（用户已本人登录并明确同意创建 1 个测试笔记本、上传 2 个文件）

| 步骤 | 命令/动作 | 实际结果 |
|---|---|---|
| 登录 | 用户在本机终端执行 `bili2nb auth login --browser chrome` | `storage_state.json` 权限 0600，目录 0700，位于 `~/.notebooklm/profiles/default/`（不在项目内） |
| auth check（真实） | `bili2nb auth check` | **PASS**：`Auth OK (account has 23 notebooks)`，exit 0 |
| 创建笔记本 | `scripts/gate1_live.py` | **PASS**：notebook_id `NB-T`，耗时 9.5s（含 auth check） |
| 上传音频 | `sources.add_file(wait=False)` | SDK 报 `NetworkError (upload_finalize): Server disconnected without sending a response`；**但**随后列表显示该来源已存在且 **READY**（source `SRC-1`，word_count 26，READY 耗时 4.3s）。即“服务端已接收、响应被丢”，属 **误报失败** |
| 诊断重试（诊断操作造成） | 为查原因再次 `add_file` 同一音频 | 同样报错且服务端再次接收 → 笔记本内出现**重复**音频来源 `SRC-6`（READY）。教训：失败后必须先查询来源再重试 |
| 上传 PDF #1 | `add_file` | 报 `ADD_SOURCE_FILE … Server disconnected`（0.41s，SDK 内部重试用尽）；来源已注册（`SRC-5`）但**停在 PREPARING 超过 10 分钟**（字节从未上传，孤儿） |
| 上传 PDF #3 | 用户重新执行 `auth login` 得到全新会话（`auth check` 通过，24 本）后，经适配层再试一次 | 仍报断开连接；又产生孤儿 `SRC-7`（PREPARING）。**排除“会话过旧”原因** |
| 上传 PDF #4（改用 curl_cffi） | `NOTEBOOKLM_TRANSPORT=curl_cffi`，`pip` extra `impersonate`（curl-cffi 0.17.0），单次尝试 | **成功**：上传耗时 18.0s，source `SRC-2`，**READY**（等待 4.3s）；音频 `SRC-1` 同为 READY。两个不同 source_id，均 READY；`sources.list` 另显示 4 个 PREPARING 孤儿（其中 1 个 `SRC-4` 是 SDK 内部重试在某次失败中额外注册的，非人为主动上传） |
| 上传 PDF #2 | 经新适配层（对账后重试一次） | 仍报断开连接；又产生孤儿 `SRC-3`（PREPARING）。**PDF 尚无任何 READY 来源** |

结论与已验证事实：
1. 认证与创建笔记本链路可用；音频来源可达 READY。
2. NotebookLM 上传端点在本机网络上**间歇性断开连接且不返回响应**，服务端有时已落地（音频）、有时只注册未收字节（PDF，卡在 PREPARING）。**PDF 路径未打通 → Gate 1 条件 3 未满足，条件 4（网页问答）、条件 5 未执行。**
3. 适配层已修复为“上传前按文件名查重、网络类错误先对账再决定是否重传、孤儿来源不复用并在错误 detail 中报告”，新增 5 个离线测试（共 16 个全部通过，ruff 通过）。该修复尚未被一次成功的真实 PDF 上传验证。
4. 当前测试笔记本中遗留：1 个重复 READY 音频来源、3 个 PREPARING 孤儿 PDF 来源。**未删除任何云端内容**（待用户决定）。
5. 未验证：notebook URL `https://notebooklm.google.com/notebook/<notebook-id>` 是否可在网页打开（需用户目检）。

待决定的方案（均未执行）：A) 等待一段时间/换网络后再试一次 PDF；B) 启用 SDK 官方可选传输 `curl_cffi`（需安装 `notebooklm-py[impersonate]`，改变 TLS 指纹）；C) 先推进 Gate 2，同时保留 Gate 1 为 FAIL/BLOCKED。


### Gate 1 更新（curl_cffi 之后）
- 结论：PDF 上传失败的原因在**传输层**，不是账号/会话/文件问题；换成 curl_cffi（浏览器式 TLS 指纹）后一次成功。SDK 自己把该传输标注为 PoC，已记录为风险；适配层默认启用，可用环境变量 `NOTEBOOKLM_TRANSPORT=httpx` 覆盖。
- 离线测试：17 passed，ruff 通过。
- 测试笔记本现状：2 个 READY 音频（含 1 个诊断操作造成的重复）、1 个 READY PDF、4 个 PREPARING 孤儿。均未删除。
- **仍需用户**：在网页打开测试笔记本，对音频问“暗号是什么”（应答 green giraffe）、对 PDF 问“PDF 暗号是什么”（应答 purple owl 7421），并回告结果；同时确认网址能打开。


### Gate 1 用户网页核验（2026-11-08，用户本人在 NotebookLM 网页完成，提供截图）
- 笔记本网址 `https://notebooklm.google.com/notebook/<id>` 格式**真实可打开**（截图地址栏确认）。
- 问“暗号是什么” → 回答“录音中的暗号是 green giraffe”（带来源引用）→ **音频转录与问答 PASS**。
- 问“PDF 里的暗号是什么” → 回答“purple owl 7421”（带来源引用）→ **PDF 文字问答 PASS**。
- 截图还显示：2 个 `gate1_audio.m4a`（含诊断操作造成的重复）、1 个正常 PDF（标题已被 SDK 改为 `gate1-pdf`），以及 4 个 `gate1_page.pdf` 红色错误孤儿（即此前失败上传留下的壳，网页上显示为不可用）。
- 条件 5 保留项：无会话时 `AUTH_REQUIRED`（真实命令）✔；上传断连时给出 `UPLOAD_FAILED` + orphan id 且不重复上传（真实观察 + 5 个离线测试）✔；上传超时、429/5xx、SIGINT 的系统化注入留 Gate 4。
- Gate 1 结论：**PASS**。后续 Gate 2 起不再需要对 Gate 1 做额外云端上传。


---

## Gate 2 — bili2nb convert 真正可用（本地素材）

- 结果：**PASS（带保留项，见末尾）**
- 日期 / 环境：2026-11-08；macOS 27.0.1 arm64；Python 3.12.15；yt-dlp 2026.10.26；ffmpeg 9.0.2；opencv 5.0.0；代码版本：工作区（未提交）
- 真实外部调用：仅访问公开 B 站（yt-dlp + 公开 view 接口 `api.bilibili.com/x/web-interface/view`），**不涉及 Google 账号、未做任何 NotebookLM 调用**。样本均为公开视频，仅在本机转换用于验收，未再分发。
- 自动化测试：**95 passed / 0 failed / 0 skipped**（`pytest -q`，默认禁止 socket 连接）；`ruff check .` 通过。其中 Gate 2 新增 77 个，覆盖 URL 校验/SSRF、选帧算法（合成视频）、PDF、音频保留/转码/截断/解码、流水线、缓存与原子发布、CLI。

### 真实样本（`bili2nb convert URL --output tmp/gate2/final --json`）

| 项 | 样本 A：短视频（官方 MV） | 样本 B：软件操作演示（多 P 合集 P5） |
|---|---|---|
| URL | `https://www.bilibili.com/video/BV1GJ411x7h7` | `https://www.bilibili.com/video/BV1W64y147w7?p=5`（合集共 30 P） |
| 视频时长（元数据） | 212.4 s | 199.6 s |
| video_key | `BV1GJ411x7h7_137649199`（BV+CID） | `BV1W64y147w7_367119405`（BV+CID，P5） |
| 音频 | `audio.m4a`，AAC，5.41 MB，**直接保留，未转码**（单测证明字节一致） | `audio.m4a`，AAC，3.18 MB，保留 |
| ffprobe 时长 | 212.31 s，误差 0.09 s（容差 2.12 s）**OK** | 199.62 s，误差 0.02 s（容差 2.00 s）**OK** |
| PDF | 9 页（封面+8 图），0.81 MB，书签 9 | 9 页（封面+8 图），1.41 MB，书签 9 |
| 选帧方式 | slides 检测 0 张（连续运动画面）→ 自动补充定时取帧，**给出 warning** | slides 检测，无需回退，无 warning |
| 截图时刻 | 全部在 0–212 s 内 | 64–198 s，全部在时长内 |
| 下载字节 | 51.9 MB（音频 5.4 + 视频 46.5） | 8.8 MB（仅 P5，没下整个合集） |
| 阶段耗时 | metadata 9.2s / audio 6.4s / video 15.9s / frames 1.1s / pdf 0.1s = **32.6 s** | 9.7 / 6.6 / 6.8 / 0.7 / 0.2 = **24.1 s** |

PDF 内容核验：封面有可选中提取的中文标题、作者、原视频 URL、处理日期、时长、截图数量；每页首有 `[HH:MM:SS]` 时间戳，链接为 `…?t=秒`（多 P 为 `?p=5&t=秒`）并可点击；pypdf 独立解析页数/文本/书签通过。渲染页面目检（PyMuPDF 60–75 dpi 预览）：样本 B 的每张截图对应一个操作步骤（资源管理器→PowerPoint 插入音频），界面文字在原生 1280×720 嵌入下可辨认。成品位于 `tmp/gate2/final/<video_key>/`，**请用户用 PDF 阅读器目检**。

### 硬性条件对照

| # | 条件 | 证据 | 结果 |
|---|---|---|---|
| 1 | 公开 URL → 可播放音频 + 非空 PDF，不依赖 Google | 上表；无 Google 调用 | PASS |
| 2 | 先下独立音频流；ffprobe 有音频流且时长误差 ≤ max(2s,1%)；不截断 | 上表；单测 `truncated_audio_is_rejected`（元数据 60s、文件 5s → MEDIA_ERROR） | PASS |
| 3 | 受支持格式保留/remux，不无条件重编码；扩展名与编码一致；符合 200MB | AAC 保留；FLAC 单测转为 AAC 且扩展名 .m4a；超限单测不截断并报错 | PASS |
| 4 | PDF 可打开、可选文本标题/URL、≥1 张清晰截图、时间戳、时刻在时长内 | 上表 | PASS |
| 5 | 多 P 只下指定 P；b23.tv 至少测一个安全重定向 | 样本 B 仅下载 8.8 MB；`https://b23.tv/BV1GJ411x7h7` 真实 302→bilibili.com，转换成功；单测验证跳转到外域被拒 | PASS |
| 6 | ≥2 类样本，记录音频大小/页数/PDF 大小/帧数/分阶段耗时 | 上表（短视频 + 软件演示） | PASS |
| 7 | 错误链接/不可用视频/缺 ffmpeg/解码失败 非 0 + 明确错误码；半成品不当作缓存 | 下表 | PASS |

### 异常路径（真实命令）

| 场景 | 命令要点 | 实际 |
|---|---|---|
| 非 B 站域名 | `convert https://evil.com/video/BV…` | `INVALID_URL`，exit 10 |
| 非单视频链接 | `…/bangumi/play/ep1` | `INVALID_URL`，exit 10 |
| 视频不存在 | `…/video/BV1zzzzzzzzz` | `VIDEO_UNAVAILABLE`，exit 11，信息含 B 站返回码 |
| 分 P 越界 | `BV1W64y147w7 --part 99` | `VIDEO_UNAVAILABLE`“该视频只有 30 个分 P，没有 P99”，exit 11 |
| 缺 ffmpeg | `PATH=/usr/bin:/bin bili2nb convert …` | `TOOL_MISSING`，exit 13，提示 `brew install ffmpeg`；**下载前即失败** |
| 解码失败/截断/超限/磁盘不足 | 单元测试（注入） | `MEDIA_ERROR` / `DISK_FULL`；失败后无半成品目录、临时目录已清理（真实运行后 `work/` 为空） |

发现并修复的缺陷（均由测试/真实运行发现）：
1. 回退定时取帧在视频短于 15 秒时返回空列表，会被误判为“无画面”——已改为按时长均分且至少 1 帧（有回归测试）。
2. yt-dlp 对不存在视频/分 P 越界只给无意义报错（`KeyError('bvid')` / `No video formats found`）——改为先用 view 接口预检，给出明确原因；风控返回码（-412 等）不会被误判为“视频不存在”。
3. yt-dlp 不暴露 CID——改从 view 接口取 CID 构造 `BV+CID` 的 video_key，失败时降级为 `BV_p<N>` 并给 warning。
4. 多 P 标题重复拼接分 P 名——已去重。

### 保留项与已知限制（诚实记录）
- 尚未测试：30–60 分钟长视频、课件讲座（PPT）类样本、关键页召回率/重复率量化 → 属 **Gate 4**（本关卡要求“短视频、课件讲座或软件演示其中两类”，已满足：短视频 + 软件演示）。
- b23.tv 仅测了 `b23.tv/BV…` 形式的真实跳转；形如 `b23.tv/xxxxxx` 的分享短码走同一代码路径（逐跳校验主机），但未用真实分享码实测。
- 样本 A（MV）无幻灯片，依赖定时取帧兜底，截图仅为均匀采样，不代表“重要画面”判断。
- 真实 SIGINT 中断、B 站限速 412 的真实触发留 Gate 4（目前仅单元测试覆盖）。
- opencv-python 与 opencv-python-headless 并存（均 5.0.0.93），当前运行正常，未处理。


---

## Gate 3 — bili2nb import 端到端自动入库

- 结果：**PASS（自动化部分；真实端到端已完成，见本节末“Gate 3 最终真实运行记录”）**。本节中间的 BLOCKED 记录是历史过程，保留作证据；待办的网页确认归入 Gate 5。
- 日期 / 环境：2026-11-08；macOS 27.0.1 arm64；Python 3.12.15
- 自动化测试：**130 passed / 0 failed / 0 skipped**（`pytest -q`，断网，NotebookLM 为内存假实现）；`ruff check .` 通过。⚠️ 这些仅证明编排逻辑，**不代表真实 NotebookLM 通过**。

### 已实现
`bili2nb import / status / retry / jobs`；SQLite 任务库（`~/Library/Application Support/Bili2NotebookLM/jobs.sqlite`，权限 0600，只存 id/路径/状态，无凭证）；阶段检查点 `created → converted → notebook_created → uploaded → ready → done`，notebook_id 与每个 source_id 在返回后**立即落库**。

### 离线逻辑测试覆盖（对应 Gate 3 条件）
| 条件 | 测试证据 |
|---|---|
| 2 下载前预检登录 | `test_auth_preflight_happens_before_any_download`：未登录时 fetch/convert/建本调用数均为 0，且不创建任务；变异测试（把预检挪到取元数据之后）会使该测试失败 |
| 2/3 两条来源各自 source_id 持久化；READY 才完成；audio-only 明确标注 | `test_import_creates_notebook_and_two_ready_sources`、`test_audio_only_has_one_source_and_says_so`、`test_visual_skipped_yields_audio_only…` |
| 4 中途失败/Ctrl+C/超时可 status+retry；已成功来源不重传、复用原 notebook | `test_pdf_upload_failure_then_retry_does_not_duplicate_anything`（音频只上传 1 次、建本 1 次、最终恰好 2 个来源）、`test_ctrl_c_marks_interrupted_and_retry_resumes`、`test_not_ready_timeout_keeps_ids_and_retry_only_waits`、`test_source_rejected_by_notebooklm_is_reuploaded_on_retry`、`test_files_lost_between_failure_and_retry_are_regenerated`；变异测试（取消“已上传则跳过”）使其中 5 项失败 |
| 5 同视频/同分 P/同账号再次 import 不重复建本；仅 `--force-new` 重建 | `test_second_import_of_same_video_reuses_job_and_notebook`、`test_force_new_creates_another_notebook`、`test_different_mode_or_account_is_a_different_job`、`test_deleted_notebook_makes_new_job…`、`test_rerun_import_resumes_unfinished_job…` |
| 6 `--json` stdout 恰为一个 JSON 对象、进度走 stderr、无凭证 | `test_cli_import_json_success_single_object`、`test_cli_import_failure_json_has_job_and_codes`、`test_job_dict_has_no_secret_fields` |
| 7 所有已公开命令有测试；不支持选项不在 `--help` | `test_cli_status_retry_jobs_commands`、`test_cli_help_shows_only_implemented_options`（`--no-wait` 未公开）；auth check / convert 见 Gate 1/2 测试 |
| 限次退避（PRD §3.5） | `test_rate_limit_backs_off_then_succeeds`（等待 5s、15s）、`test_persistent_rate_limit_stops_after_limit…`（3 次后失败、保留可恢复 Job，无无限循环）、`test_ambiguous_upload_failure_is_not_blindly_retried` |
| 防重复建本（Gate 1 教训） | `test_create_notebook_lost_response_but_created_is_found`（挑选新建的而非同名旧笔记本）、`…nothing_created_not_auto_retried`（歧义建本失败不自动重试） |
| 非交互安全（PRD §2） | `test_cli_auth_required_is_non_interactive_in_json_mode`、`…never_prompts_when_not_a_tty`：`--json`/非 TTY 绝不弹登录交互 |

### 尚未完成（需要用户授权，故 BLOCKED）
1. 条件 1–3：真实 B 站 URL → NotebookLM 新笔记本，两个来源 READY，notebook_url 可打开并看到来源。
2. 条件 5 真实版：同链接二次运行返回原笔记本、不新建。
3. 条件 4 真实版：真实 Ctrl+C / 失败后的 `status` / `retry`（逻辑已由离线测试覆盖）。


### Gate 3 真实运行记录（用户已同意：用 `BV1W64y147w7?p=5` 新建 1 个正式笔记本）

| # | 动作 | 实际结果 |
|---|---|---|
| 1 | `bili2nb auth check` | OK（24 本） |
| 2 | `bili2nb import "…BV1W64y147w7?p=5" --json` | **FAIL**，exit 22 `UPLOAD_FAILED`（原始异常 `httpx.RequestError`，被当作“未知错误”）。转换成功（音频 3.2 MB、PDF 9 页/1.4 MB，15 s）；笔记本已建；**任务已持久化**（job `20261108-175358-200f`，stage=notebook_created，0 个来源） |
| 3 | 云端核查（只读） | 账号笔记本数 24→**26**：出现**两本同名笔记本**，创建时间只差 2 秒（`NB-1` 被任务记录；`NB-D1` 为**重复的空笔记本**） |
| 4 | 定位 | SDK 内置的服务端错误自动重试（`server_error_max_retries=3`）在第一次“创建笔记本”响应丢失后**又发了一次非幂等的创建请求**。当时的对账逻辑只包住了 SDK 之外的调用，拦不住 SDK 内部重试 |
| 5 | 修复（先写失败测试再修） | ① `create_notebook` 用 `server_error_max_retries=0` 的客户端，重试交给本项目自己的对账；② `httpx.RequestError`（curl_cffi 抛出的原始网络错误）纳入网络类错误，创建/上传都会先对账再决定是否重试，并映射为可退避的 `NETWORK_ERROR`。新增 4 个回归测试（修复前 4 个全部失败），全套 **134 passed**，ruff 通过 |
| 6 | `bili2nb retry 20261108-175358-200f` | **FAIL**，exit 25 `NETWORK_ERROR`：预检/查笔记本连续网络错误，按设计退避 5 s、15 s 后停止，任务保持可恢复，未新建任何笔记本 |
| 7 | 网络诊断（只读，未改任何网络设置） | 同一时段：SDK 列表请求 curl_cffi 8 次失败 6 次（`curl: (56) Connection closed abruptly`）、httpx 8 次失败 6 次（`incomplete chunked read`）；**纯 `curl https://www.google.com/` 10 次失败 7 次（`curl: (18) Transferred a partial file`）**。结论：本机到 Google 的网络路径在传输中途截断响应（本机无系统代理，但存在多个 utun 虚拟网卡），属环境问题，非本项目代码。Gate 1 当时的“服务端断开”很可能同源 |

**云端遗留（均未删除，待用户决定）**：重复的空笔记本 `NB-D1`；目标笔记本 `NB-1`（目前 0 个来源，等待 retry 填充）；Gate 1 测试笔记本及其孤儿来源。

**Gate 3 状态：仍 BLOCKED**——真实端到端未完成（两个来源 READY、二次运行不重复、真实恢复），原因是上述网络不稳定；但这次真实运行**发现并修复了一个会重复建本的严重缺陷**（验收一票否决项的同类风险）。

**后续重试记录（同一任务 `20261108-175358-200f`，均在用户同意范围内）**

| # | 动作 | 结果 |
|---|---|---|
| 8 | 后台探测（`curl google.com` 6/6 成功）后自动 `retry` | FAIL exit 25：查笔记本 2 次、上传音频 3 次均 `NETWORK_ERROR`（虽然同一时刻纯 curl 正常，说明 NotebookLM 的 POST 请求被截断的概率高于普通下载） |
| 9 | 加固：幂等操作退避上限 3→5 次（3/9/27/81 s）；上传网络中断且云端确认未收到文件时标记为可重试 `NETWORK_ERROR`，仅发现孤儿来源时才用 `UPLOAD_FAILED`。135 passed | — |
| 10 | 再次 `retry` | FAIL exit 22：已走到上传阶段，音频**注册成功但字节上传被断开**，留下孤儿来源（PREPARING）。**同一时段账号笔记本总数保持 26，没有再新建笔记本**（重复建本修复有效） |
| 11 | 诊断：纯 curl 大 POST（20 KB–3 MB 到 google.com）6/6 基本都能发完 | 排除“请求体过大被切”；失败呈**按连接随机**发生，约三到五成连接被中途切断 |

目标笔记本当前状态（只读核查）：2 个孤儿音频来源（PREPARING），0 个 READY 来源；同名笔记本共 2 本（含上文重复的空本）。每次上传在“注册之后”失败都会多留一个孤儿来源。

**Gate 3 仍 BLOCKED。** 待决策：是否授权工具自动清理“本任务自己创建的、卡在 PREPARING/ERROR 的孤儿来源”，以便在不稳定网络下安全地反复重试（当前不会删除任何云端内容）。

### Gate 3 补充记录（19:20，FDM 已停止下载后重试）
- 用户确认 FDM 下载结束（脚本实测 fdm 入站速率 0 KB/s）后，对同一任务执行 `bili2nb retry 20261108-175358-200f`。
- 结果：仍 `UPLOAD_FAILED`（音频注册成功后，字节上传被服务端断开）。**带宽被占用不是唯一原因**。
- 云端核对（只读）：笔记本 `NB-1` 现有 4 个 `audio.m4a` 孤儿来源（均 PREPARING），0 个 READY；账号笔记本总数未增加。
- 结论：Gate 3 仍为 **BLOCKED**，未做任何云端删除。

### Gate 3 补充记录（授权清理孤儿后重试）
- 用户授权“只清理本工具自己留下的、卡在 PREPARING/ERROR 的来源”。实现：`upload_file` 上传前清理同名卡住来源，失败后删除本次孤儿并改为可重试的 `NETWORK_ERROR`；新增 5 项测试（共 140 项通过，ruff 通过）。只删 PREPARING/ERROR 且文件名匹配者，READY/PROCESSING 与他人来源不动。
- 已清理笔记本 `NB-1` 中 4 个 `audio.m4a` PREPARING 孤儿（真实删除，核对后笔记本来源数 0）。
- 随后 `retry`：5 次自动退避（3/9/27/81s）上传音频仍均被服务端断开，每次孤儿都被自动清理；最终 `NETWORK_ERROR`（可安全重试），无孤儿残留，笔记本总数未增加。
- 结论：清理机制验证有效；上传本身仍受本机到 Google 的连接不稳影响，Gate 3 仍为 **BLOCKED**。

### Gate 3 最终真实运行记录（2026-11-08 22:3x，`BV1W64y147w7?p=5`）
**根因诊断（实测）**：上传“完成上传”一步约 8 秒后连接被对端断开（`curl: (56) Connection closed abruptly`）。同一音频剪出不同大小对比：≤76 KB 正常；约 96 KB–2 MB 客户端报错但服务端已收下并变 READY（约 30 秒）；3.2 MB 当次未收下。每次尝试还会多出一个卡住的 PREPARING 孪生来源。结论：客户端“报错”不等于失败，必须在足够长的窗口内核对云端再决定。
**修复**：核对窗口 30s→90s；`_reconcile` 优先采用 READY/PROCESSING 的来源（不被卡住的孪生挡住）；仅在窗口结束仍未可用时才清理本次孤儿。新增回归测试，共 141 项通过，ruff 通过。
**结果**：
- `retry 20261108-175358-200f`：音频经 4 次退避后（共 attempts=7）上传成功，PDF 复用此前已被服务端收下的来源；两个来源均 **READY**；任务 `completed`，输出 NotebookLM URL；成功后本地媒体已清理（files_cleaned=true）。
- 幂等：再次 `import` 同一链接，返回 `reused: true`、原笔记本 URL、source_count=2；账号笔记本总数前后均为 26（未新建）。
- 已清理本工具遗留的卡住来源（PREPARING，同名）共 5 个，未触碰 READY 来源。
**Gate 3 状态：PASS（自动化部分，真实证据如上）；待办**：① 用户在网页确认笔记本内含 2 个来源且问答可用；② 笔记本中另有 2 个诊断时上传的 `gate1_audio.m4a` 测试来源（READY），超出已授权的删除范围，待用户同意后删除；③ 第一次失败遗留的空重复笔记本 `NB-D1` 仍待用户决定。
- 用户已同意后，删除了任务笔记本 `NB-1` 中诊断时上传的 2 个 `gate1_audio.m4a` 测试来源（READY）。核对：笔记本现仅含 `audio.m4a`（READY）与 `keyframes.pdf`（READY）共 2 个来源。仍待：用户网页确认；空重复笔记本 `NB-D1` 待用户决定。

## Gate 4 — 可靠性、视觉效果及性能回归（2026-11-08/09，结论见本节末）

结果：**PASS**（过程中的“进行中/待验证”表述是历史记录，最终结论见“Gate 4 结论”）。

### 1. 三类真实样本 benchmark（convert，仅本地，不触碰 Google；公开视频，仅本机测试，素材未分发）
| 类型 | 视频 | 时长 | 总耗时 | 峰值内存(RSS) | 音频 | PDF | 截图数 | warning |
|---|---|---|---|---|---|---|---|---|
| 屏幕教程（Excel 演示） | BV1VV4y1V7Pz | 6.3 min | 22.9 s | 346 MB | 6.1 MB | 2.2 MB | 16→17 | 无 |
| 普通口播（播音课，含叠加文字页） | BV1M34y1B71N | 19.8 min | 102 s（视频下载 63 s） | 468 MB | 47.4 MB | 10.0 MB | 42 | “画面变化很少…已补充定时取帧”（如实提示，非静默） |
| **PPT 讲座（长，38 min）** | BV1QW4y1e7iC?p=2 | 38.1 min | 51.5 s → 41.9 s | 462 MB | 37.2 MB | 2.9 MB → 2.3 MB | 17 → 14 | 补充定时取帧（如实提示） |
（耗时取 `/usr/bin/time -l`；CPU user 时间 9–55 s；原始数据：`tmp/gate4/*.json/*.err`。）

### 2. PPT 样本召回/重复（人工参照 + 仅作对照的程序统计）
- 参照清单建立方法：对该 38 分钟视频每 4 秒密采样，按画面主体变化>3%分出独立页，**人工逐张目视核对联系表**，确认共 **14 个独立页面**（标题页、目录、章节页、陆九渊页、阳明心学页…谢谢观赏；联系表：`tmp/gate4/ref/lecture_states.jpg`）。局限：4 秒采样可能漏掉短于 4 秒的页；参照由人工核对，可复核（联系表见开发记录）。
- **发现的缺陷**：该视频带烧录字幕，同一页因字幕变化被当成多页——修复前 17 页：召回 13/14=93%，**重复 4 页=24%（超过 ≤10% 目标）**。
- **修复**：比较帧时忽略底部 14% 字幕带（保存的截图不裁剪）；先写 4 项失败测试再改代码。
- **修复后 14 页：召回 14/14=100%，重复 0 页=0%**（均与参照逐页对应，差异 0.000）。目标 召回≥90% / 重复≤10%：**达成（仅限此测试样本，不外推）**。
- 清晰度：1280×720 原帧写入 PDF，PPT 正文、小字号引文肉眼可读（人工查看联系表）。PDF 2.3 MB（口播 10 MB），未为压缩牺牲可读性。

### 3. 回退与 warning（条件 4）
SceneDetect 失败 → 回退定时取帧并写 warning（单元测试覆盖）；幻灯片检测过少 → 补充定时取帧并写 warning（真实样本已触发并如实显示）；全黑/纯色才会判定“无视觉内容”。

### 4. 故障注入（条件 5）——真实运行 + 单元测试
| 场景 | 真实运行结果 | 单元测试 |
|---|---|---|
| ffmpeg 缺失（PATH 去掉 Homebrew） | `TOOL_MISSING` 退出码 13，下载前即失败 | ✓ |
| Google 未登录（不存在的 profile） | `import` → `AUTH_REQUIRED` 退出码 20，**未下载**（work 目录 0 条）；同环境 `convert` 仍成功 | ✓ |
| SIGINT（下载阶段 Ctrl-C） | 退出码 **130**，`INTERRUPTED`，无半成品、无 work 残留；重跑 convert 成功 | ✓ |
| 无效链接 / 不存在视频 | `INVALID_URL`(10) / `VIDEO_UNAVAILABLE`(11，含明确原因) | ✓ |
| B站 403/412/429 限速 | —（未能真实触发） | ✓ 分类为 `RATE_LIMITED`/`VIDEO_UNAVAILABLE` |
| NotebookLM 429/5xx、上传卡死（超时）、持续失败 | —（真实 Gate 3 已遇大量网络类失败：最多 5 次指数退避后保留任务，retry 恢复且不重复建本） | ✓ 新增矩阵测试：ServerError/TimeoutError/RateLimitError 映射为可重试码；持续失败**恰好 5 次**后停止、任务可恢复、重试不重复建本；不可重试错误不退避 |
| 磁盘不足 | —（未真实触发） | ✓ 下载前检测 |
注：SIGINT 真实测试需用子进程发送信号（shell 后台任务会忽略 SIGINT，第一次尝试因此无效，已改用 Python subprocess）。

### 5. 自动化与干净环境复现（条件 6、7）
- `pytest`：**151 passed**（默认离线，socket 被禁）；`ruff check`：All checks passed。
- 干净环境复现：把项目拷到全新临时目录（不含 .venv/tmp/.git），`uv sync` → `uv run bili2nb --help` → `uv run pytest`（151 passed）→ `ruff` → README 示例 `convert`（真实下载，status ok）→ `auth check`（未登录返回 AUTH_REQUIRED/20）全部成功。
- 未引入 Whisper/VLM/OCR/Agent 依赖/后台服务（依赖清单见 ENVIRONMENT.md）。
- README 已完成：安装、登录、convert/import、失败恢复、登录失效修复、退出码、已知限制。

### 6. 尚未完成（需要用户参与）
- **长视频真实 import**：上述 38 分钟讲座音频 37 MB。Gate 3 发现“约 96 KB 以上上传最后一步会被断开，服务端对 ≤2 MB 的文件仍会收下，3.2 MB 需多次重试才成功”。37 MB 很可能触及同一问题，需真实验证（将新建 1 个笔记本，不删除任何内容）。**若失败，需实现分块断点续传或其他方案，否则 Gate 4 不能 PASS。**

### Gate 4 补充：长视频真实导入（用户同意，2026-11-09）与两个根因
**样本**：BV1QW4y1e7iC?p=2（PPT 讲座 38 分钟，音频 37.2 MB，PDF 2.3 MB/14 张）。
**第一次 `import`（修复前）失败**：音频上传 5 次均 `NETWORK_ERROR`（3.2 MB 以上的单请求上传会被断开），每次失败遗留的卡住来源已被自动清理。
**根因 1：大文件单请求上传在本链路上约 8 秒被断开** → 新增 `notebook/chunked_upload.py`：按 Google 断点续传协议每 2 MB 一块上传（`upload` + offset，最后一块 `upload, finalize`），每块失败先 `query` 服务端已收字节再从服务端偏移量续传，每块最多 4 次、有界。10 项离线逻辑测试（用模拟服务器注入“回执丢失/未收到/最终化丢失/持续失败/不可重试”）。
**真实验证**：测试笔记本中 37 MB 音频一次成功（68 s，约 140 s 后 READY）；随后 `retry` 任务：音频+PDF 上传共 135.8 s、**首轮零网络错误**、READY 用 39.7 s，任务 `completed`，两个来源均 READY，本地文件已清理。笔记本 `NB-2` 含 `audio.m4a`（READY）与关键帧 PDF（READY）。
**根因 2（严重，Gate 4 否决项类）：重复建本**。本次导入又出现两个同名笔记本（创建时间相差 2 秒；Gate 3 首次也是同样模式）。SDK 自身已声明创建“只发一次”且禁用内部重试，所以问题在更底层：用本地探针 `scripts/probe_curl_post_retry.py` 复现——**libcurl 在“被复用的长连接无响应断开”时会静默重发 POST**（本机服务端收到 2 次 POST；加 `FRESH_CONNECT`+`FORBID_REUSE` 后为 1 次）。Google 常常处理完请求后才断开连接，于是创建被执行两次；同一机制也解释了每次上传都多出一个卡住的“孪生”来源。
**修复**：`NotebookAdapter` 对非幂等写（创建笔记本、上传）强制每个请求使用新连接（`_fresh_connections`），只读/幂等调用不受影响；上传成功后顺带清理同名卡住孪生。单元测试 164 项通过，ruff 通过。
**⚠ 未完成的真实验证**：根因 2 的修复**尚未在真实“创建笔记本”上验证**（本次长视频笔记本是修复前创建的）。账号笔记本现 28 个：其中 `NB-D1`（Gate 3）与 `NB-D2`（本次）是修复前产生的**空重复笔记本**，均未删除，待用户决定。
**Gate 4 当前判定：尚不能标 PASS**——硬性条件 1–7 的本地与真实证据已具备，但“严重重复建本”是 Gate 4 的 FAIL 条件，修复需用一次真实导入确认只产生 1 个笔记本后，才能通过。

### Gate 4 修复后真实验证（用户同意，2026-11-09）
样本：BV1VV4y1V7Pz（Excel 屏幕教程，6.3 分钟，音频 6.1 MB，PDF 2.3 MB/17 张）。修复后的代码，`import` 一次：
- 账号笔记本数 **28 → 29**，同名笔记本 **恰好 1 个**（`NB-3`），**无重复**；
- 两个来源 `audio.m4a`、关键帧 PDF 均 **READY**，且**没有卡住的孪生来源**（修复前每次上传都会多出一个）；
- `attempts=1`，零网络错误/零重试；用时：转换 13.3 s、建本 6.6 s、上传 56.9 s、READY 8.2 s；
- 再次 `import` 同一链接：`reused: true`，返回原笔记本 URL，笔记本总数仍为 29。
局限：仅 1 次真实创建；修复前 2/2 次导入出现重复，修复后 1/1 次无重复，样本量小，Gate 5 的第二条视频会再次观察。账号中仍有 2 个修复前遗留的空重复笔记本（`NB-D1`、`NB-D2`），未删除，待用户决定。

## Gate 4 结论：**PASS**
- 条件 1：三类真实样本（含 38 分钟长视频）完成 benchmark，并**完成长视频与短视频的真实 import**（两者来源均 READY）。
- 条件 2：PPT 样本召回 14/14=100%，重复 0%（修复字幕重复缺陷后；修复前 24%）。
- 条件 3：截图 1280×720，文字清晰，PDF 2.3–10 MB。
- 条件 4：回退并带 warning（单测 + 真实样本触发）。
- 条件 5：故障注入真实演练（ffmpeg 缺失/未登录/SIGINT/无效链接/视频不存在）+ 单元矩阵（5xx/超时/429/持续失败有界且可恢复）。
- 条件 6：pytest **164 passed**，ruff 通过；干净环境按 README 复现通过（本节之前的记录）。
- 条件 7：无 Whisper/VLM/OCR/Agent/后台服务。
- FAIL 条件核对：无数据丢失；无明文凭证泄漏（任务库只存 id 与路径）；**重复建本**在测试中出现过 2 次，已定位根因（libcurl 静默重发 POST）、修复，并经真实创建验证；无不可恢复的网络中断（长视频上传经分块续传成功）。


## Gate 5 — 最终验收（2026-11-09；标准于 V1.1 修订）

**结果：PASS**。V1.1 起验收标准为：CLI 自动完成导入（无人工上传/转录）、两个来源均 READY、NotebookLM **网页版**可对视频语音和至少一个视觉信息点正常问答。手机端 NotebookLM 同步由 Google 负责，不再是必验项（使用者曾自愿在手机上确认过笔记本与来源可见，未计时、不计入判定）。

### 对照 ACCEPTANCE Gate 5 的各项条件
| 条件 | 结果 | 证据 |
|---|---|---|
| 1 首次授权一次后执行 `import` | PASS | Gate 3/4 真实导入（3 条不同视频） |
| 2 无人工步骤；URL 可打开；两来源 READY；网页版语音 + 视觉问答准确 | PASS | 两个笔记本各 8 题（画面 / 语音 / 画面+语音 / 跨来源 / 反例），共 16 题全部通过；题目见 `GATE5_QA.md` |
| 3 手机端可见 | 已取消（V1.1） | — |
| 4 第二条不同视频成功；重启终端后无需重新登录 | PASS | 3 条不同视频真实导入，每次均为新进程/新命令，未重复登录 |
| 5 无认证时 `convert` 成功、`import` 报 `AUTH_REQUIRED` | PASS（用不存在的 profile 模拟；未真实清除登录状态） | `convert` 成功；`import` / `auth check` 退出码 20，下载前即失败 |
| 6 README 示例可复现 | PASS | 干净临时目录 `uv sync` → help → pytest → ruff → convert → auth check；V1.1 起另有 CI 的全局命令冒烟测试 |
| 7 不擅自删除云端内容；Cookie 不进仓库/日志/导出包 | PASS | 云端删除仅在使用者明确同意后进行；凭证扫描（项目文件、日志、文档、任务库、Git 历史）未发现 Cookie 或令牌；任务库无敏感列 |

### 发现并修复：PDF 封面在 NotebookLM 预览中乱码
- 现象：每个 PDF 的第一页（封面，唯一含中文文字的页）在 NotebookLM 来源预览里显示乱码；本地用桌面阅读器查看正常。截图页（图片）不受影响。
- 根因：封面使用 ReportLab 内置 `STSong-Light`——**未嵌入的 CID 字体**。桌面阅读器用本机字体替代所以正常，NotebookLM 的预览/文本提取没有该字体，输出乱码。此前只用 pypdf 验证“文字可提取”，该检查发现不了字体未嵌入（验证盲区）。
- 修复：改为**嵌入 TrueType 字体子集**（macOS：`STHeiti Light` / `Arial Unicode`；Windows：`simhei` / `msyh` / `simsun`；Linux：`wqy-microhei` / `DroidSansFallbackFull`；可用 `BILI2NB_PDF_FONT` 指定）；找不到可嵌入字体时回退旧字体，并在 `convert` / `import` 的 warnings 与 `doctor` 中明确提示。先写失败测试再实现。
- 验证：重新生成的 PDF 封面字体已嵌入且带 ToUnicode，文字提取与渲染均正确；已用新 PDF 替换两个已导入笔记本里的旧 PDF 来源（先上传新 PDF 并等待 READY，再仅删除已知的旧 PDF 来源 ID），使用者确认预览显示正常。
- 云端清理（使用者同意）：删除了 2 个空的重复笔记本（NB-D1、NB-D2，删前核对均为 0 个来源）和 Gate 1 的测试笔记本 NB-T（23 个测试来源）。

## 体验改进：yt-dlp 式使用（2026-11-09）
- 需求：`bili2nb <链接或BV号>` 直接导入；首次使用设置工作目录与 Google 登录；各系统有默认工作目录且可手动修改。
- 实现：第一个参数不是子命令即视为 `import`（选项可放前面）；裸 BV/av 号规范化后仍走原严格 URL 校验；`setup` 命令（交互或 `--work-dir/--no-login/--json`）；首次在终端运行自动引导，非终端从不提问；工作目录优先级 `BILI2NB_HOME` > 已保存设置 > 平台默认；配置文件只存路径，不存凭证；ffmpeg 安装提示按平台区分；命令名为 `bili2nb`（短）与 `bili2notebooklm`（与项目名一致）。
- 验证：先写失败测试再实现；用临时 `uv tool` 目录在项目外运行 `--help`、`<BV号>`（已导入视频 → `reused: true`，未新建笔记本）、无效输入 → `INVALID_URL`（退出码 10）、非交互 `setup`。
- **事故与修复**：验证时 `setup` 在 `BILI2NB_HOME` 沙盒下仍把配置写进真实的默认目录（会让任务库“消失”）。发现后立即删除该 `config.json`（任务库未受影响），并修复为：设置了 `BILI2NB_HOME` 时配置文件放在该目录内；新增回归测试。

## 跨平台自动测试（GitHub Actions，2026-11-09）
- 每次推送在 macOS / Windows / Linux 各运行：安装依赖 → Ruff → 离线 Pytest → `doctor`；另有“安装成全局命令”冒烟测试（`uv tool install . --overrides overrides.txt` 后在项目目录外运行）。V1.1 对 CI 做了加固，详见 V1.1_HARDENING.md。
- CI 实际抓到并促成修复的 Windows 问题：① 离线测试守卫禁止了所有 `connect()`，而 Windows 的 asyncio 用回环 `connect()` 建事件循环，导致所有异步测试失败（现放行回环地址）；② Typer 在 GitHub Actions 强制带颜色码，拆开了帮助文字里的选项名；③ ffmpeg 安装提示、文件权限（0600）的断言是 macOS 专属。
- Windows CI 上 `bili2nb doctor` 实测：Python、ffmpeg、yt-dlp、opencv、notebooklm-py、中文字体（可嵌入）、工作目录（`%APPDATA%\Bili2NotebookLM`）均 OK；Google 登录为 WARN（CI 没有账号，符合预期）。
- **未覆盖**：Windows / Linux 上的真实 Google 浏览器登录、真实 NotebookLM 导入、真实 B 站下载。

## V-4：免费额度模拟（`--source-limit 50`）：`BV1z3NY66EY1` 全部 132 个分 P（真实 NotebookLM，2026-11-10，用户授权的这一次）

命令：`bili2nb BV1z3NY66EY1 --source-limit 50 --json`（不带 `--keep-files` / `--output`）。用户账号实际上限为 300（Pro），本次按免费账号（50）模拟。
前提偏差（如实记录）：任务设想复用 P8–P27 的本地缓存，但开跑前 `output/BV1z3NY66EY1/` 已不存在（此前成功导入后的精确清理已删除），所以 **132 个分 P 全部重新下载**（磁盘剩余约 120 GiB，高于 15 GiB 停止线）。

**结论：PASS（自动核对 + 用户网页问答反馈）；同时发现并修复 1 个缺陷（见下）。**

| 项目 | 结果 |
|---|---|
| 任务 | exit 0，`completed`，`attempts=1`，`reused=false`，`part_count=132`，`selection=all`，总时长 21.28 小时（76609 秒） |
| 计划 | `upload_plan = {strategy: merged, source_limit: 50, limit_origin: override, merge_mode: minimal, merge_group_count: 25}`；组大小 7 组×6 + 18 组×5；音频与 PDF 分组边界一致，覆盖 P1–P132 且不重叠 |
| 来源 | 记录 50 个，全部 `READY`，`orphan_source_ids=[]`；标题形如 `P01-P06｜音频` / `P01-P06｜关键帧PDF`；最大单个来源 56.6 MiB（≤190 MiB），合计 1241 MiB |
| 笔记本数 | 前 30 → 后 31（恰好 +1） |
| 云端独立读回（只读 SDK） | 云端共 51 个来源：记录的 50 个 id 与标题全部吻合且 `READY`；**多出 1 个**卡在 `PREPARING` 的残留（标题 `P113-P117_audio.m4a`），见缺陷 |
| 耗时 | 总 7813 秒（约 2 小时 10 分）：转换 2566 秒（含下载 132 个分 P）、建本 8 秒、上传 4679 秒、等 READY 300 秒；其余为核对与清理 |
| 吞吐 | 约 1241 MiB / 4679 秒 ≈ 0.27 MiB/s（约 2.1 Mbit/s，含逐个来源的往返与重试） |
| 网络错误 | 上传中 4 次瞬时 `NETWORK_ERROR`（P37-P42 音频、P103-P107 PDF、P113-P117 音频、P128-P132 音频），均在第 1 次退避重试内自愈；无 B 站 412 / 限速；无需 `retry` |
| 视觉 warning | P84、P124 画面变化很少，已补充定时取帧 |
| 清理 | `cleanup.status=done`，`freed_bytes=2,600,819,316`，移除 135 项（132 个分 P 目录等），`kept_other_parts=[]`；`output/BV1z3NY66EY1/` 已不存在，其它视频目录未动。上传阶段输出目录抽样峰值约 2.4 GB。`df` 前后对比（可用 120.4 → 138.5 GiB）受本机其它进程影响，不能归因于清理，仅以 `freed_bytes` 为准 |
| 幂等复跑 | 同一命令再跑：17 秒，`reused: true`，笔记本数仍为 31 |
| 未验证 | 合并 PDF 的目录页（本地文件已被清理，未在本次再读）；请见用户网页检查 |

### 发现并修复的缺陷：上传中断残留的 PREPARING 空壳来源不会被清掉
- 现象：云端笔记本多出 1 个 `PREPARING` 空壳（`P113-P117_audio.m4a`，创建于 P113-P117 音频第一次上传 NETWORK_ERROR 的时刻）。程序自己的核对只检查"记录的来源都在"，所以仍报成功。免费账号若已有 50 个来源，这个空壳会占用额度。
- 根因：失败那次尝试没有拿到所有权证据（`GET_NOTEBOOK` 连接错误，事后列表/对账没拿到空壳）；重试时空壳已在上传前快照里，`before` 里的卡住来源只有在 `owned` 里才删，且"上传期间新出现"的判断又把它排除在外。
- 修复（先写失败测试，3 项）：`NotebookAdapter.sweep_stuck_stubs`——收尾核对后，只删**卡住状态（PREPARING/ERROR）、不在任务记录里、且标题恰好等于本任务上传过的文件名**的来源；READY/PROCESSING 与其它来源绝不碰；尽力而为，不会让已完成的导入失败；删了会加一条 warning。离线测试 642 项通过，ruff 干净。
- 已存在的那个空壳：经用户明确同意（2026-11-10）后，用新方法 `sweep_stuck_stubs` 删除（只删这 1 个卡住的、不在记录里的来源）；删后云端读回恰为 50 个来源，id 与任务记录一致，全部 READY。修复只对之后的运行自动生效。

### 用户网页验证反馈
- 用户在 NotebookLM 网页里对该笔记本做了 11 题问答，概括反馈原话：“11题均已通过测试，质量可以接受”。题目由监工会话按分 P 标题设计，覆盖：LangChain/LangGraph 定位与三要素、基础 graph 代码步骤（画面题）、静态/动态扇入、重试/超时/缓存、PostgreSQL 检查点、checkpoint fork 的分 P 定位题、interrupt 人工审批、ToolNode/wrap_tool_call、子图持久化策略、图设计模型（最后一组 P128–P132）、全课知识结构综合题（含"哪一集讲的"定位）。
- 用户在截图里确认笔记本为 50 个来源，标题 `P01-P06` … `P43-P47` 音频与 PDF 成对、边界对齐。
- 局限：这是用户的概括反馈，未逐题记录答案与引用了哪些来源，不能夸大成"逐题全对"；合并 PDF 目录页是否列出各分 P 起始时间，反馈中未单独说明。

## 发布包双击安装 + 真实导入：macOS arm64（真实 NotebookLM，2026-11-12，用户本人操作）

前置：先把这台 Mac 恢复成"没装过"的状态（卸载命令；工作目录、设置、Google 登录状态整体移走备份）。`uv`、`ffmpeg`、Chrome 和 PATH 里的 `~/.local/bin` 原本就在，所以这**不等同于全新电脑**。

| 项目 | 结果 |
|---|---|
| 安装包 | `release/` 的 macOS 发布包（源码版本 `419a643`），内容复制进一个新建的、名字含中文的文件夹 |
| 安装 | 用户双击 `install.command`，回答 y 把该文件夹设为工作目录，再确认安装计划；装出 `bili2nb`、`bili2notebooklm` 两个命令 |
| 工作目录 | 事后只读核对：设置文件里的 `work_dir` 就是那个含中文的文件夹 |
| 登录 | 用户本人在系统 Chrome 的全新隔离窗口里登录 Google；登录状态保存成功（没有下载 Chromium） |
| 导入 | `bili2nb <链接>`，单 P、14 分 17 秒的视频：exit 0，`COMPLETED`，新建 1 个笔记本，2 个来源（音频 13.7 MB、关键帧 PDF 39 页 5.2 MB）全部 `READY` |
| 网络错误 | PDF 上传 1 次瞬时 `NETWORK_ERROR`，第 1 次退避重试内自愈 |
| 耗时 | 转换 22 秒、建本 8 秒、上传 230 秒、等 READY 8 秒 |
| 清理 | 核对云端后清理本地文件，释放 18.1 MiB |
| 网页 | 用户在 NotebookLM 网页打开该笔记本：2 个来源，摘要已生成 |

未验证：没有 `uv` / `ffmpeg` / 浏览器的全新 Mac（安装脚本的这几步没走到）；macOS x86_64；Windows；Linux。证据来自用户提供的终端与网页截图，笔记本与来源的 ID 不写入本仓库。

## 发布包双击安装 + 真实导入：Windows x64（真实 NotebookLM，2026-11-12，用户本人操作）

| 项目 | 结果 |
|---|---|
| 安装包 | `release/` 的 Windows 发布包（源码版本 `419a643`），解压到用户新建的工作目录 |
| 安装与登录 | 用户本人完成安装和 Google 登录；登录状态保存成功 |
| 单 P 导入 | `bili2nb <链接>`，6 分 10 秒的视频：`COMPLETED`，新建 1 个笔记本，2 个来源（音频 6.1 MB、关键帧 PDF 35 页 4.4 MB）全部 `READY`；转换 13 秒、建本 7 秒、上传 94 秒、等 READY 9 秒；核对云端后清理本地文件 10.0 MiB；无网络错误 |
| 多 P 导入 | 用户反馈"测试已经通过"；未提供分 P 数量、耗时等细节 |

局限：单 P 的证据是用户提供的终端截图；多 P 只有用户的口头结论。Windows 版本号、PowerShell 版本、`ffmpeg` 是否由安装脚本通过 winget 装上、是否用了双击 `install.bat` 并回答 y 设工作目录，这些用户没有说明，不能算已验证。笔记本与来源的 ID 不写入本仓库。

## 登录时连接 Google 被掐断：现场失败 + 修复（2026-11-12）

现场（另一台 Mac，用户反馈，源码版本 `aa3215c` 之前的发布包）：隔离的系统 Chrome 正常打开并显示 NotebookLM 未登录首页，一两秒后窗口自行关闭，连续两次。终端输出 `Page.goto: net::ERR_CONNECTION_CLOSED`，目标是 Google 登录主机。原因（读 `notebooklm-py` 0.8.6 源码确认）：登录库在未登录首页上会自动跳转到 Google 登录页，这一次跳转遇到连接错误不重试，直接以 exit 2 退出。当时 bili2nb 的提示说"浏览器没能启动、被关闭或超时"并建议安装 Chrome，与实际不符。那台电脑上连接为何被掐断，没有查明。

修复（`42e188b`）：

| 项目 | 结果 |
|---|---|
| 识别 | 从登录子进程输出里识别 `net::ERR_*` 网络错误（只取错误码和主机名，不取路径和参数）；`ERR_ABORTED` 不算 |
| 自动重试 | 连接被关闭 / 重置 / 空响应 / 网络切换 / 超时这 6 种：整个登录自动再试，最多共 3 次（间隔 2 秒、4 秒），每次都是全新隔离配置，原有登录状态不动 |
| 只解释不重试 | 连接被拒绝、域名解析失败、断网、代理连接失败、隧道失败、SSL 协议错误 |
| 提示 | 网络失败时明确说明"浏览器已正常打开，但连接 Google 登录主机失败"，并提示检查代理是否对所有程序生效（中英文） |
| 测试 | 单元测试，用假的子进程模拟各类输出；全量 828 通过、13 跳过 |

未验证：**没有在真实的网络失败上验证过**，也没有在那台出问题的 Mac 上复测。登录子进程的输出现在经过管道转发（以前直接继承终端），改动后**尚未重新做真实 Google 登录**，需要用户在真机上再登录一次确认。

## macOS：安装器自己下载 ffmpeg + 工具缺失一开始就报（2026-11-12）

现场失败：全新 Mac 上双击安装器后运行 `bili2nb <BV号>`，登录 Google 之后才报 `[TOOL_MISSING] 缺少系统工具: ffmpeg, ffprobe`。原因：macOS 的安装器只用 Homebrew 装 ffmpeg，没有 Homebrew 时只在计划里写一行说明，最后的 `bili2nb doctor` [FAIL] 淹没在英文小字里。

改动：（1）`install.sh` 在 macOS 上自己下载 ffmpeg + ffprobe 9.0.2（Martin Riedl 的已签名静态版，arm64 / x86_64 各一组原生构建，固定 SHA-256，先校验再解压，放进 `~/.local/share/bili2nb/tools`，不用 sudo、不改 PATH）；有 Homebrew 先用 brew，brew 失败也回退到下载；（2）`bili2nb` 用唯一的解析函数 `media/tools.py`：先 PATH，再私有目录（含传给 yt-dlp 的 `ffmpeg_location` 和 `doctor`，`doctor` 显示用的是哪一份）；（3）安装结束时 ffmpeg 仍缺失或 doctor 失败，打印醒目的双语"bili2nb 还没有准备好"块（最后一段输出，退出码 14）；（4）`import` / 裸链接 / `convert` / `retry` 在登录预检、登录提示、setup 和建任务之前先查工具，报 `TOOL_MISSING`（退出码 13），补救提示按系统区分；（5）新退出码 16：下载的压缩包 SHA-256 与固定值不符。

已验证：

| 项目 | 做法 | 结果 |
|---|---|---|
| 来源核查 | 官网 ffmpeg.org 下载页只列 evermeet.cx（仅 Intel，作者明说不做 Apple 芯片）；martin-riedl.de 有 arm64 与 amd64 原生构建、版本化 URL、每个 zip 旁有 `.sha256` | 选 martin-riedl.de 9.0.2；osxexperts.net 标"仅供学习"且 Intel 仍是 8.0，未采用 |
| 真实下载 | 本机 arm64、临时目录：四个 zip 全部下载（该站多次中途断线，需续传），SHA-256 与发布者 `.sha256` 逐个一致 | arm64 ffmpeg `c8ed4c4e…d924`、ffprobe `fcbe8395…7ea6`；amd64 ffmpeg `7c6b4125…acd4`、ffprobe `2322438e…fdfd` |
| 二进制 | arm64：`ffmpeg -version` / `ffprobe -version` 能运行（9.0.2）；`codesign`：Developer ID Application: Martin Riedl（KU3N25YGLU），hardened runtime；`vtool`：minos 12.0；配置含 `--enable-gpl --enable-version3`（GPLv3）。amd64：`file`/`lipo` 为 x86_64、同一签名身份、minos 12.0 | ✓（amd64 未运行） |
| 真实脚本路径 | 沙盒 HOME + 假的 uv/bili2nb + **真实 curl、真实固定 SHA-256**：`install.sh --yes` 下载两个真实 zip（含续传）、校验、解压、冒烟测试，目录里得到 `ffmpeg`、`ffprobe`、`SOURCE.txt`，退出码 0 | ✓（随后删除） |
| 沙盒单元测试 | 无 brew 无 ffmpeg 成功路径（arm64 与 x86_64 的 URL）、校验和不符（退出码 16，无半成品）、下载失败（退出码 14 + 醒目块是最后输出，中英文，英文无汉字）、brew 在但失败→回退下载、brew 成功→不下载、`--dry-run`、`--no-system-packages`、已有私有目录复用、`--uninstall`（含 dry-run） | ✓ |
| 解析与顺序测试 | PATH 优先 / 私有目录回退 / 都没有；yt-dlp `ffmpeg_location`；`doctor` 标明来源；四条命令（import、裸链接、convert、retry）缺工具时不触发 setup / 登录 / 建任务，退出码 13，`--json` 带 `TOOL_MISSING`；三种系统、两种语言的补救文案 | ✓ |
| 全量 | `uv run pytest -q`；`uv run ruff check .` | 见提交时的数字（860+ 通过、13 跳过；ruff 干净） |

事故记录：第一版沙盒测试没有屏蔽 `install.sh` 里写死的 `/opt/homebrew/bin/brew`，在本机上真的执行了 `brew install ffmpeg`（ffmpeg 本来已由 Homebrew 装好，Cellar 与 bin 没有任何变化；进程已确认退出）。已加测试专用环境变量 `BILI2NB_BREW_PATHS`，沙盒默认把它指向不存在的路径，所有沙盒运行不再可能碰到真实 Homebrew。

未验证：**没有在"没有 Homebrew 的全新 Mac"上完整跑过一次真实安装**；x86_64 版只核对了校验和、签名、架构，没有运行（本机没有 Rosetta）；macOS 12 以下的行为只是按 `minos` 推断；没有在需要代理的网络下实测下载；Intel 构建发布者声明 2027-01 起不再更新。

## `bili2nb prepare`：只生成上传文件夹，手动拖进 NotebookLM（2026-11-12）

新命令 `bili2nb prepare <URL或BV> [--part SPEC] [--frames] [--audio-only] [--output] [--source-limit N] [--max-file-mb N] [--merge-sources] [--json]`，**不需要登录 Google**：先本地转换（与 `convert` 共用缓存），再用 `import` 同一个规划器（`plan_uploads`）排布文件，写入**一个**平铺文件夹 `<输出目录>/<BV号>-upload/`（与 `<BV号>/` 同级，所以 `clean`、批次清单和之后的 `import` 都不会把它当成分 P 目录）。文件名形如 `P008 标题.m4a`、`P001-P013 标题.pdf`（编号补零、按播放顺序排序、去掉 Windows 保留字符、标题截 40 字）；文件是硬链接（失败则复制）或直接写出的合并文件，不是符号链接；文件夹里隐藏的 `.bili2nb-upload.json` 记录"哪些是它生成的"，重跑只删这些，从不删未知文件，同名的外来文件不会被覆盖（新文件改名为 `… (2)`）。`--source-limit` 默认 50，可高于或低于 50，小于 1 报错；`--max-file-mb` 默认 190（规划器原值），超过 200 或不为正报错；单个文件本身就超过上限且无法再拆时，在写文件夹之前报 `UPLOAD_PLAN_INFEASIBLE`。`--merge-sources` 直接复用规划器的"尽量少的文件"模式，已包含。输出最后两行是文件夹的绝对路径和 `Path.as_uri()` 链接；仅在终端（TTY）下才给链接加 OSC 8 超链接，管道和 `--json` 永不输出转义码。

已验证：

| 项目 | 做法 | 结果 |
|---|---|---|
| 单元测试 | `tests/unit/test_prepare.py`（35 个，离线，用假的下载/转换；合并用假的 `merge_audio`/`merge_pdfs`）：规划（放得下按 P、超过则对齐分组且不超限、限额高于/低于 50、`--max-file-mb` 逼出更多组、`--merge-sources`、不可行报错且不建文件夹）；文件夹（名字唯一有序、Windows 安全、无符号链接、删一个文件不伤缓存、重跑只删自己的旧文件并保留外来文件、不覆盖同名外来文件、不干扰 `<BV>/`）；输出（最后两行是路径和 URL、含空格和中文的路径、非 TTY 无转义码、OSC 8 仅 TTY、`--json` 字段、英文模式无汉字）；无登录（把 `notebooklm` 与 `bili2nb.notebook` 设为导入即报错、没有登录状态、`_make_store` 等一碰就失败，`prepare` 仍成功且没有数据库文件；另有子进程检查 `bili2nb.prepare`/`bili2nb.cli` 导入后这两个模块都不在 `sys.modules`）；缺 ffmpeg 先报 `TOOL_MISSING`（退出码 13，含 `--json`） | ✓ |
| 全量 | `uv run pytest -q`；`uv run ruff check .` | 见提交时的数字（895+ 通过、13 跳过；ruff 干净） |
| 真实检查 1 | 本机、`BILI2NB_HOME` 指向临时目录、`--output` 在临时目录：`bili2nb prepare BV1VV4y1V7Pz`（单 P，6 分 21 秒） | exit 0；2 个文件（`P001 ….m4a` 5.8 MB、`P001 ….pdf` 2.3 MB），摘要和最后两行路径/`file://` 链接符合预期 |
| 真实检查 2 | `bili2nb prepare BV1z3NY66EY1 --part 8-10 --source-limit 4 --json`（多 P，3 个分 P） | 策略 `merged`，4 个文件：`P008-P009 ….m4a/.pdf`（合并）与 `P010 ….m4a/.pdf`；合并音频 `ffprobe` 时长 838.208 s = 428.672 + 409.536 s（P008 + P009），`ffmpeg -f null` 完整解码通过；`P010` 文件为硬链接（链接数 2） |
| 真实检查 3 | 同一视频、同一输出目录，换成默认限额重跑（`--part 8-10`，不带 `--source-limit`） | 缓存命中不重新下载；文件夹里 4 个旧文件被换成 6 个按 P 的文件，旧合并文件已删除；输出文件夹已在检查后删除 |

未验证：**没有把文件真正拖进 NotebookLM**，所以"这些文件名、大小和数量在 NotebookLM 里是否都被接受、合并后的音频/PDF 在 NotebookLM 里的效果"都没有验证；没有碰 Google 账号、没有读 `~/.notebooklm`。没有在 Windows / Linux 上运行（文件名安全性只用单元测试检查）；OSC 8 超链接只测了字符串，没有在真实终端里点击验证；`--source-limit` 高于账号真实额度时 NotebookLM 会拒绝多出来的文件，这一点取决于用户填的数字。已知取舍：文件夹里的文件与缓存是硬链接，用其他程序**原地改写**文件内容会同时改掉缓存里的那份（删除、重命名、移动不受影响）。

## `bili2nb --version` 与构建标记：看清装的到底是哪一版（2026-11-13）

背景：`pyproject.toml` 的版本一直是 `0.1.0`，用户在 Windows 上没法分辨装的是旧包还是新包。新增 `bili2nb --version`（短写 `-V`，`bili2notebooklm` 同样）和 `doctor` 里的一行（文本与 `--json` 都有，条目名 `bili2nb`，JSON 里多一个 `build` 对象），格式 `bili2nb 0.1.0 (e52238f, 2026-11-13)`；构建有未提交改动时提交号后加 `-dirty`；查不到时 `bili2nb 0.1.0 (未知构建)` / `(unknown build)`。版本号本身**没有**改。

**实现与取值顺序**（代码在 `src/bili2nb/buildinfo.py`）：版本号来自 `importlib.metadata`（`bili2nb.__version__` 也改为读它，不再有第二个写死的数字）。构建信息依次取：① 包内的 `_build_info.json`（`scripts/make_release.sh` 打包时写入，内容 `{"commit","date","dirty"}`）；② 没有标记且这个文件正好位于 bili2nb 的 git 源码目录里时，问 git（`rev-parse --short HEAD`、`show -s --format=%cs`、`status --porcelain`，各 3 秒超时，git 不存在或失败只当作没有）；③ 都没有就是未知构建。第 ② 步要求 git 顶层目录下的 `src/bili2nb/buildinfo.py` 就是当前这个文件，所以装在别人仓库里的虚拟环境不会误报那个仓库的提交。标记**只写进 zip 里的那份拷贝**，工作区里没有这个文件（`.gitignore` 忽略 `/src/bili2nb/_build_info.json`），重新打包后 `git status` 为干净；`pyproject.toml` 的 wheel `artifacts` 让它进入 wheel（见下，没有这一行时 wheel 里是 0 份）。`doctor` 里这一行永远是 `[ OK ]`，未知构建不算警告（直接从 GitHub 归档装的默认路径就没有标记）。

已验证（macOS arm64，本机；提交 `e52238f` 的代码）：

| 项目 | 做法 | 结果 |
|---|---|---|
| 单元测试 | 新增 `tests/unit/test_version.py`（25 个，离线）：输出格式与退出码、`--version`/`-V` 不走 `import` 也不创建任何文件、无 ffmpeg 也能用、标记/git/都没有三条分支（猴子补丁，另有一个在本检出里真问 git 的用例）、坏标记被忽略、别人仓库的 git 不采用、版本号来自元数据且等于 `pyproject.toml`、裸链接与 `--json --keep-files BV…` 仍走 import、子命令不受影响、`doctor` 文本与 JSON 都有这一行、中文与英文 | 通过 |
| 全量 | `uv run pytest -q`；`uv run ruff check .` | `923 passed, 13 skipped`；`All checks passed!`（之前是 895 通过） |
| 打包 | `sh scripts/make_release.sh --out <临时目录>` 之后用 Python `zipfile` 读三个平台包里的 `bili2nb-src.zip` | 三个包（macos / linux / windows）里都有 `bili2nb-src/src/bili2nb/_build_info.json`，内容均为 `{"commit": "e52238f", "date": "2026-11-13", "dirty": false}`；打完 `git status --short` 为空；三个 `README.txt` 的提示行也写着 `e52238f` |
| 进 wheel | 解开 macos 包里的 `bili2nb-src.zip`，`uv build --wheel` | wheel 里有 `bili2nb/_build_info.json` 和 `bili2nb/buildinfo.py`；把 `artifacts` 那一行删掉再构建：`_build_info.json` 为 0 份（.gitignore 会把它挡在 wheel 外），所以这一行是必须的 |
| 临时安装 | `UV_TOOL_DIR`、`UV_TOOL_BIN_DIR`、`HOME` 都指向临时目录；`uv tool install --offline --force --python 3.12 --overrides overrides.txt <macos 包里的 bili2nb-src.zip>`（与安装器同样的方式）；PATH 里没有 ffmpeg；从非检出目录运行 | `bili2nb --version`、`bili2notebooklm --version`、`bili2nb -V` 均输出 `bili2nb 0.1.0 (e52238f, 2026-11-13)`，退出码 0，临时 HOME 里没有新增任何文件；`BILI2NB_LANG=en bili2nb doctor --json` 里 `{'name': 'bili2nb', 'status': 'ok', 'detail': 'bili2nb 0.1.0 (e52238f, 2026-11-13)', …, 'build': {…, 'source': 'stamp'}}`；中文 `doctor` 第二行 `[ OK ] bili2nb            bili2nb 0.1.0 (e52238f, 2026-11-13)`；临时把已安装包里的 `_build_info.json` 挪走：`bili2nb 0.1.0 (未知构建)` / `bili2nb 0.1.0 (unknown build)`，放回后恢复；测完删除临时目录 |
| 检出 | 在仓库里运行（`.venv` 可编辑安装，无标记） | `bili2nb --version` → `bili2nb 0.1.0 (0122d74-dirty, 2026-11-12)`（当时代码未提交所以带 `-dirty`，走的是 git 分支） |

说明：`make_release.sh` 的 `dirty` 只表示"打包时工作区里已跟踪的文件有未提交改动"；zip 内容永远是 HEAD（`git archive`），那些改动并不在包里——这样标记能提醒"这次是在不干净的工作区里打的包"，但不代表包里混进了未提交内容。本记录写在提交 `e52238f` 之后；`release/` 在最后一个提交之后用同一个脚本重新生成，所以其中标记的提交号是最后那个提交，不是 `e52238f`。

**未验证**：没有在真实的 Windows 或 Linux 上安装或运行 `--version`（Windows 上 `uv` 对 zip 源码包的处理、`CREATE_NO_WINDOW` 标志下 git 回退都只靠代码阅读和 macOS 的等价路径）；没有用 PowerShell 的 `install.ps1` 装过这个包；没有对着发布包 zip 在真实用户机器上做"解压 → 双击安装 → `bili2nb --version`"整条流程（只用 `uv tool install` 装了同一份 zip 到临时目录）；没有联网、没有访问 Google / NotebookLM。

## 上传失败加固：保护清理路径、开头清扫残留、保留真实原因、任务日志、退避调整（2026-11-14）

背景：用户在 Windows 上做的真实 120 分 P 导入（任务 `20261112-135706-910a`，计划 240 个来源）在 171/240 处因 NETWORK_ERROR/RequestError 失败。代码审阅确认三个缺陷，本次修复。**以下全部只做了单元测试（假的 SDK 对象），没有对真实 NotebookLM 验证，也没有在 Windows 上验证。** 没有改动 `_fresh_connections` / `fresh=` / 每次调用新建客户端 / 分块上传的连接处理（这些等 Windows 网络诊断结果出来再说）。

| 项 | 改动 | 单元测试 |
|---|---|---|
| 1 保护 reconcile | `NotebookAdapter.upload_file` 网络错误分支：`_reconcile`、`sources.list` 出错都只记日志不抛出；仍按所有权证据（SDK 异常带的 `source_id`、本次调用新出现且名字匹配的卡住来源、reconcile 看到的卡住匹配）删除；删不掉的进入 `_pending_orphans`（`drain_orphans()`，导入器写入任务记录）；连云端都查不了时 `source_id` 证据也进 `_pending_orphans`，错误码仍是可重试的 NETWORK_ERROR（detail 带 `orphan_pending=`），原始错误不被清理失败掩盖 | `test_reconcile_failure_still_deletes…`、`test_listing_fails_everywhere…`、`test_delete_failure_after_reconcile_failure…` |
| 2 开头清扫 | `importer_multi._m_upload` 在清理已记录 orphans 之后调用与收尾相同的 `sweep_stuck_stubs`（标题恰好是本任务某个上传文件名、状态 PREPARING/ERROR、id 不在任务已记录的来源里；READY/PROCESSING 与其他一律不碰）；文件名集合抽成 `_upload_file_names`，收尾与开头共用；尽力而为，失败不影响运行，删除个数写入任务日志。单 P 导入器**未加**：它的上传文件名是通用的 `audio.m4a`/`keyframes.pdf`，不满足"文件名属于本任务"的证据规则，用户自己的同名文件可能被误删 | `test_start_of_upload_sweeps…`、`test_sweep_failure_at_start_never_fails_the_run`，原收尾清扫用例仍通过 |
| 3 保留原因 | `map_sdk_error` 与上传分支的 NETWORK_ERROR `error_detail` = 异常类 + 简短消息 + `__cause__` 链（如 `curl: (56)`），经 `joblog.sanitize`：去掉 Cookie/认证头/Bearer/令牌键值、URL 只留主机、总长 ≤300；`status` 文本与 `--json` 都显示 `error_detail` | `test_sanitize_…`、`test_describe_exc_…`、`test_map_sdk_error_network_detail_…`、`test_failed_job_stores_cause…` |
| 4 任务日志 | 新增 `src/bili2nb/joblog.py`；`<工作目录>/logs/<job_id>.log`（与任务库同一目录；`/logs/` 与 `*.log` 已被 .gitignore）追加带时间戳的行：运行开始/结束/失败、各阶段进度行、每次上传尝试失败及原因、重试及等待秒数、清理/清扫结果；同样脱敏；写失败不会影响任务。`status` 打印日志路径，失败的 `extra.log_path` 也带路径 | `test_joblog_…`、`test_start_of_upload_sweeps…` |
| 5 退避 | `retry.py`：最多 8 次尝试（1 次 + 7 次重试），基数 2 s，指数、封顶 30 s、最多 +20% 抖动（`jitter` 可注入；单元测试里固定为 0）→ 等待 2、4、8、16、30、30、30 s；`RETRYABLE` 未变；README/DEV_LOG/V1.2_DESIGN 的旧数字已改 | `test_backoff_schedule_…`、`test_with_backoff_reports_events…`，原有上限/等待用例按新数字更新 |

未验证：真实 NotebookLM 上是否消除了 171/240 那类失败（只是保证清理不再被中途异常跳过、残留不再跨重试累积、原因不再丢失）；Windows 上的日志路径与编码；8 次/30 s 封顶对真实网络是否足够。


## `convert` 以可直接上传的文件夹收尾：核心是转换，自动上传可选（2026-11-15）

背景：嵌套缓存 `<输出>/<BV>/P113_<标题>/{audio.m4a, keyframes.pdf, manifest.json}` 对手动上传很不友好（120 个子目录、240 个文件全叫 `audio.m4a` / `keyframes.pdf`）。产品定位调整为：`convert` 是核心，输出要能直接拖进 NotebookLM、腾讯 ima 或任何知识库；`import` 自动上传是可选项；`prepare` 用于合并以满足来源数量上限。**嵌套缓存布局、任务库结构、上传与重试逻辑都没有改动。**

改动：
- 新模块 `src/bili2nb/uploadfolder.py`：从 `prepare` 里抽出平铺文件夹的写入（命名、硬链接或复制、暂存目录、所有权清单 `.bili2nb-upload.json`、只删自己的文件、绝不动未知文件），`prepare` 与 `convert` 共用同一份代码、同一个文件夹 `<输出>/<BV号>-upload/`。清单新增 `mode` 和每个文件的 `parts`（旧清单仍可读）。
- `convert` 默认在最后生成**不合并**的逐 P 文件夹（`P113 分P标题.m4a`、有 PDF 才有 `P113 分P标题.pdf`，编号宽度规则与 `prepare` 相同：至少 3 位）。**累计**：扫描缓存里该 BV 当前转换成功的全部分 P（再叠加本次结果），所以 `--part 1-50` 后接 `--part 51-120` 得到全部 120 个。里面若是 `prepare` 合并出的一套，只替换清单里记录的自己的文件；之后运行 `prepare` 又换回它规划的那套。生成出错只给警告，`convert` 仍退出 0，嵌套输出完好。`--no-upload-folder` 跳过。
- 输出：文本模式最后几行是"N 个文件，合计 X"、文件夹路径、`file://` 链接（TTY 下 OSC 8，管道不带转义码）；`--json` 新增 `upload_dir`、`upload_dir_url`、`upload_total_bytes`、`upload_files`（失败或跳过时为 null/空，失败另有 `upload_dir_error`），原有字段未动。
- `import` / 裸链接：本地转换完成后、任何上传之前，尽力而为地生成同一个文件夹，日志里提一次路径；上传失败时错误提示（文本与 `--json` 的 `upload_dir` / `manual_upload_hint`）和 `status`（`upload_dir`、`upload_dir_url`、一行提示）说明可以从该文件夹手动上传。上传行为、暂存的 `P02_audio.m4a` 文件名、任务库结构、重试逻辑未改。
- `clean`（以及导入成功后的自动清理，二者共用 `cleanup_job_files`）：**改动前** `clean` 完全不碰 `<BV>-upload`（它与 `<BV>/` 同级、不在清理范围内），清掉分 P 目录后文件夹会留着指向已不存在的缓存。**现在**：清掉某个 BV 的分 P 目录后，只删除 `<BV>-upload` 里**清单记录的、且 parts 全部属于被清掉分 P 的**文件（`<BV>/` 整个被清空时即清单里的全部）；未知文件、清单没记录的文件一律不动；清单没有 `parts` 信息的旧版本在"还有别的分 P 留下"时不动；文件夹里还有别的东西就保留文件夹，否则连同清单一起删；符号链接形式的文件夹或越出输出根目录的路径一律跳过；dry-run（`clean` 不加 `--yes`）不删任何文件。结果里多了 `upload_files_removed`。硬链接保证删哪一边都不会损坏另一边。
- 文档与帮助：`README.md`、`README.en.md`、`scripts/make_release.sh` 里生成的各平台 `说明.txt` / `README.txt`、顶层 `--help` 与 `convert` / `import` / `prepare` 的帮助都按"convert 核心、import 可选、prepare 用于合并"重写，全部走 `t("中文","English")`。

已验证：

| 项目 | 做法 | 结果 |
|---|---|---|
| 单元测试 | 新增 `tests/unit/test_upload_folder.py`（33 个，离线；假下载器/转换器会留下带完整 `manifest.json` 的真实缓存）：命名与顺序（补零、`P009` < `P010` < `P113`）、单 P 视频、Windows 不安全字符（`/\:*?"<>\|`、末尾点和空格）、硬链接（同 inode）与硬链接失败回退复制、删任一侧不伤另一侧、两次部分运行累计、缓存里损坏的分 P 不列出、仅音频、PDF 缺失的分 P、convert 替换 prepare 合并的一套并被 prepare 换回、`prepare` 与 `convert` 逐 P 命名一致、未知用户文件（含同名文件、符号链接、伪造的清单指向目录外）绝不删除或覆盖、构建失败不让 convert 失败（退出 0、警告、无半成品文件夹、上一次的内容保留）、`--no-upload-folder`、文本最后三行是计数/路径/URL（含空格和中文的路径）、`--json` 字段、英文无汉字、`clean` 各种情形（整批清空、部分清除、合并文件跨越保留的分 P、符号链接文件夹、与导入的自动清理联动、保留其它分 P 和用户文件）、`import` 在上传前建好文件夹并在日志里只提一次路径、上传失败的错误与 `status` 带文件夹提示、文件夹出错不让导入失败、模块不导入 `notebooklm` / `bili2nb.notebook` | 33 通过 |
| 全量 | `uv run pytest -q`；`uv run ruff check .` | `969 passed, 13 skipped`（之前 936 通过）；`All checks passed!` |
| 真实运行 1（单 P，无登录） | 本机，`BILI2NB_HOME` 与 `--output` 都在临时目录：`bili2nb convert BV1VV4y1V7Pz --output <临时>` | exit 0；`BV1VV4y1V7Pz-upload/` 里 2 个文件（`P001 Excel新函数IMAGE()…%.m4a` 6052382 字节、`….pdf` 2365614 字节）；与缓存里的 `audio.m4a`（inode 51882020）、`keyframes.pdf`（inode 51882042）inode 相同、链接数 2；最后三行是"2 个文件，合计 8.0 MB…"、绝对路径、`file://` 链接 |
| 真实运行 2（多 P，累计） | `bili2nb convert BV1z3NY66EY1 --part 8-9 --output <临时>`，再 `--part 10` | 第一次文件夹 4 个文件；第二次 6 个：`P008/P009/P010 ….m4a` 与 `….pdf`，每个都与对应缓存文件 inode 相同（链接数 2）；缓存里 `P008_…`、`P009_…`、`P010_…` 三个子目录原样保留；两次的最后几行都是计数、路径、`file://` 链接；测完已删除临时目录 |

未验证：**没有在 Windows / Linux 上运行**（文件名安全性、硬链接回退只靠单元测试和 macOS 的等价路径）；**没有把文件夹真正拖进 NotebookLM 或腾讯 ima**，所以这些文件名/数量/大小是否被它们接受、逐 P 文件数超过来源上限时（120 个分 P = 240 个文件）账号层面的限制，都没有验证（超过上限用 `prepare`）；`import` 的新增建文件夹步骤和失败提示只用假的 NotebookLM 对象测过，**没有对真实 NotebookLM 运行 `import` / `retry` / `auth`**，没有碰 Google 账号，没有读 `~/.notebooklm`；OSC 8 链接只测了字符串，没有在真实终端里点击；硬链接的已知取舍同 `prepare`：用其他程序**原地改写**文件内容会同时改掉缓存里的那份（删除、重命名、移动不受影响）。本记录写在提交之后用 `scripts/make_release.sh` 重新生成 `release/` 之前，其中的构建标记提交号是最后那个提交。


## Windows 实测后的三处小修：隐藏清单、中文 `--help`、`clean --dry-run`（2026-11-15）

背景：构建 `1bbba39` 在真实 Windows 11 PC（PowerShell 5.1、zh-CN）上安装并测试，功能全部通过，但发现三处毛边。只修这三处，不改任何默认行为。

改动：
- **清单在 Windows 上隐藏**：`src/bili2nb/uploadfolder.py` 新增 `set_hidden(path, hidden, *, api=None)`（仅标准库 `ctypes` 调 `kernel32.Get/SetFileAttributesW`，只改 `FILE_ATTRIBUTE_HIDDEN` 位，其它属性位保留；非 Windows、取不到 API、任何失败都只返回 `False`，从不抛错、不让运行失败）。清单每次运行都会重写，而 Windows 上对已有隐藏文件 `open(..., "w")` 会 `PermissionError`，所以写入路径是：先写临时文件 → 先清掉旧清单的隐藏位 → `os.replace` → 重新隐藏；旧版本生成、没有隐藏位的文件夹，下次运行也会被隐藏。`clean` 读取、局部重写、删除清单都走同一条路径。macOS / Linux 行为不变（仍只是文件名以点开头）。README 一行说明：拖文件时选音频和 PDF 即可，`.bili2nb-upload.json` 不用上传（没有加进 `convert` 的结尾摘要和安装说明，免得每次运行多一行）。
- **`--help` 中英文完整**：每个命令（含 `auth`）都有显式的 `short_help`（Click 默认会把完整说明截到约 45 字符），命令说明、所有选项和参数的 help 都用 `t("中文", "English")` 写成双语（此前 `setup`、`doctor`、`auth`、`status`、`retry`、`jobs`、`clean` 的说明与大部分选项 help 只有英文）。中文里长句没有空格，Rich 在表格单元格里把它当成一个超长"词"并用 "…" 截断（`convert` 的摘要、`--no-upload-folder` 的 help 就是这样）；现在中文模式下让 Typer 的帮助文本 `overflow="fold"`（`cli._fold_long_cjk_help`，只包一层 `typer.rich_utils._make_rich_text`，失败时静默不生效，只是换行不那么好看）。仍是英文的只有 Typer / Click 自己生成的文字：`Usage:`、`Options` / `Arguments` / `Commands` 面板标题、`--install-completion` / `--show-completion` / `--help` 的说明、`[default: …]`、`[required]`。
- **`clean --dry-run`**：新增显式"只预览"开关，行为与默认完全相同（`--json` 输出逐字节一致，`dry_run: true`）。与 `--yes` 同用时**拒绝**：退出码 2（Click 的用法错误），双语提示"两者不能同时使用；没有删除任何东西"，什么都不删。选择拒绝而不是"让 dry-run 赢"，是因为后者会让输入了 `--yes` 的人以为已经删了。`--help`、`README.md`、`README.en.md` 已同步。

已验证（macOS，本机）：

| 项目 | 做法 | 结果 |
|---|---|---|
| 隐藏属性（假 API） | `test_upload_folder.py` 新增 7 个：`FakeWinAttrs` 假 `Get/SetFileAttributesW`，并让 `os.replace` 在目标带隐藏位时抛 `PermissionError`（模拟 Windows）：`set_hidden` 只改隐藏位、不写 0、失败不抛；`convert`、`prepare` 后清单被隐藏；重跑能重写已隐藏的清单；旧版（可见）清单被补上隐藏位；`clean` 局部重写 / 全部删除 / 删文件夹都可用；API 本身报错时 `convert` 仍成功。去掉"先清隐藏位"这一步再跑，2 个测试按预期失败（确认测试真的抓得到这个陷阱） | 通过 |
| `--help` 走查 | 新增 `tests/unit/test_help_i18n.py`：每种语言各开一个新进程（文案在导入时确定），遍历所有命令（含 `auth login` / `auth check`）：每个都有显式摘要、摘要不以 "…" / "..." 结尾、中文模式摘要与 help 含汉字、英文模式不含；所有选项/参数 help 非空且语言正确（Typer 自己生成的 `--help` / 补全选项除外）；在 `COLUMNS=80` 和 `70` 下渲染每个 `--help`，输出里不能有 "…" | 通过（10 个）；修改前同一份测试 6 个失败 |
| `clean --dry-run` | `test_cleanup.py` 新增 4 个：与默认的 `--json` 和文本输出一致、不删文件也不标记 `files_cleaned`；`--dry-run --yes` 与 `--yes --dry-run` 都退出码 2、不删除；英文模式下提示是英文 | 通过 |
| 真实运行 | `BILI2NB_HOME`、`--output` 在临时目录：`bili2nb convert BV1VV4y1V7Pz --audio-only` 两次（第二次重写清单）；`bili2nb clean --dry-run`、`clean --dry-run --yes`（中英文） | exit 0 / 0；`clean --dry-run` 输出"没有可清理的本地文件。"；组合时 exit 2 且提示清楚 |
| 全量 | `uv run pytest -q`；`uv run ruff check` | `990 passed, 13 skipped`；`All checks passed!` |

`--help` 前后对比（`COLUMNS=80`，节选；完整命令列表见 `bili2nb --help`）：

```
修改前 zh：convert  本地转换（核心功能，无需登录）：每个分 P 的音频 + 关键帧 PDF，…（多行，中间一处被 "…" 截断）
           setup    First-time setup: choose the work directory and log in to Google (once).   ← 中文模式里是英文
           --no-upload-folder  不生成可直接上传的文件 … <BV号>-upload（默认会生…            ← 被截断
修改后 zh：convert  本地转换（无需登录）：音频 + 关键帧 PDF，整理成可直接上传的文件夹。
           setup    首次设置：选择工作目录并登录 Google（只需一次）。
           --no-upload-folder  不生成可直接上传的文件夹 <BV号>-upload（默认会生成）。（折行完整）
修改后 en：convert  Convert locally (no login): audio + keyframe PDF in a ready-to-upload folder.
```

**未验证**：
- **没有在真实 Windows 上验证**：`FILE_ATTRIBUTE_HIDDEN` 是否真的被设上、资源管理器默认是否看不到该文件、"替换已隐藏文件"在真实 NTFS 上的行为（假 API 只模拟了我们已知的规则）、`ctypes` 调 `kernel32` 的签名在 Windows 上是否按预期工作。
- **没有在真实 Windows 控制台**（PowerShell 5.1 / Windows Terminal / cmd）上看 `--help`：中文宽字符折行、字体和代码页下的显示只在 macOS 终端和 Rich 的宽度计算下验证过；窗口窄到 60 列以下时 Typer 自己会截断选项名那一列（如 `--no-upload-folder`），不是帮助文字，没有处理。
- 其它命令的运行时输出（如 `auth login` 结束时的 "Login finished…"、`auth check` 的 "Auth OK…"、`jobs` 的 "(no jobs yet)"）在中文模式下仍是英文，不在这次范围内。

## 大笔记本上的续传：只读请求自带重试、整段只读一次来源列表（2026-11-15）

**背景（真实故障，Windows）**：120 个分 P / 240 个来源的任务停在 171/240，`retry` 9 次仍失败，错误为 `curl: (56) Connection closed abruptly`；某个分 P 的 PDF 8 次尝试都失败，每次约 5 秒，任务日志里没有"connection lost … looking for what landed"，说明断在 `upload_file` 里 `add_file` 之前的 `sources.list`，文件一个字节都没发出。只读探测：`notebooks.list` 12/12 成功；小笔记本 `notebooks.get` 全成功；这个 172 来源的笔记本 `notebooks.get` 2/12、`sources.list` 1/12 成功；复用连接、新建连接、HTTP/2 与 HTTP/1.1 都没差别；响应头 2–3 秒到、正文中途被关；成功一次要 3–10 秒。云端实际 172 个来源全部 READY、无空壳，任务库只记了 171 个（多出的一个是上传成功但回执丢失的 PDF）。原因（用户路由器透明代理，还是 Google 服务端掐断大响应）未查明，不在本次范围。结论：笔记本大了以后，读来源列表这个大响应容易断，而每传一个文件都要先完整读一次，整段上传过不去。

**改动**（`src/bili2nb/notebook/adapter.py`，调用方与命令行用法不变）：
- **只读请求自带重试**：`sources.list`、`notebooks.get_or_none` 是幂等读，新增 `_read`：网络类错误（`NetworkError` / `ServerError` / 超时 / `OSError`）最多 6 次，等待 1、2、4、8、15 秒（+≤20% 抖动）。理由：实测单次成功率约 10%–20%、一次 3–10 秒，6 次约 60%（1−0.85⁶…1−0.9⁶），外面 importer 本来还有 8 次退避包住整步，合起来基本必过；等待短是因为失败本身就要几秒。每次失败（含脱敏后的底层原因）写进任务日志（`read attempt i/6 failed (...)`）。最后一次仍失败则原样抛出，映射为可重试的 `NETWORK_ERROR`，原因保留。认证、限流不在内层重试。`list_sources`、`finalize_sources`、`cleanup_owned`、`_reconcile`（3 次，避免拖长 90 秒窗口）、`notebook_exists` 也都走它。
- **一次运行只完整读一次列表**：适配器按笔记本缓存最近一次读到的来源列表，开头的 `sweep_stuck_stubs` 与第一个 `upload_file` 共用；之后用本进程自己的上传/删除增量维护。`before_ids` 仍是"本次 add_file 之前云端已有"的快照，`taken` 照旧不被复用，同名可用来源照旧复用不重传。
- **不使用缓存的情形（安全优先）**：① 有 `owned` / 待清理孤儿要删时一律重读（删之前必须看到最新状态，READY/PROCESSING 永不删）；② 缓存里有同名、未被占用、但不可用（PREPARING/ERROR）的来源时重读（它可能已变 READY）；③ `add_file` 报网络错误后丢弃缓存，由 `_reconcile` 和随后的核对重读。
- **上传后的"孪生空壳"检查**：原先每传一个文件再读一次列表。现在只做单次尝试；失败一次、或第一次检查没发现孪生就在本次运行里停用（多 P 路径还有结尾的 sweep，按精确文件名兜底）；只要还在发现孪生就继续检查。取舍：不再每个文件都实时清孪生，换来每个文件少一次大响应。
- **开头 `sweep_stuck_stubs`** 读列表也走重试，仍是尽力而为，全部失败只记日志、不影响运行；删除规则不变（精确文件名 + 状态为 PREPARING/ERROR + 不在任务记录里）。
- **"云端已有、任务库没记"**：不需要新逻辑，已有的同名可用来源复用就覆盖（多 P 暂存名如 `P86_keyframes.pdf` 唯一，缓存/重读到的 READY 来源按名字复用，`taken` 里别的分 P 的 id 不会被当成它）；新增单测钉住。
- 单 P 路径（`importer.py`）共用 `upload_file`，只多了读重试；单文件仍按原逻辑做一次孪生检查。

**已验证（macOS，假 SDK 对象，离线）**：新增 `tests/unit/test_read_resilience.py` 10 个：列表前 3 次断开后成功且 3 次失败都写日志；列表一直失败时是 `NETWORK_ERROR`、保留 `curl: (56)`、没上传任何东西；5 个文件只读 ≤2 次列表（而不是 5 次）；孪生检查失败后停用；云端已有未记录来源被复用、被别的分 P 占用的 id 不被复用；只凭名字不删、READY 不删；owned 的卡住来源用重读的最新状态才删（缓存里是旧的 READY 也不会误判）；`sweep` 重试且与上传共用读取；`sweep` 读不到只是跳过；`notebook_exists` 重试。原有 2 个诊断测试按"每次读自带重试"更新了调用序号。全量 `uv run pytest -q`：`1000 passed, 13 skipped`；`uv run ruff check .`：`All checks passed!`。

**未验证**：**没有对真实 NotebookLM 运行**（没有 import / retry / auth）；6 次内层重试在真实 170+ 来源笔记本上能否把整段续传跑完、重试等待是否合适，要等在 Windows 上用户同意后跑真实 retry。若断开是网络层按响应大小掐断，重试也可能一直失败，此时任务仍会保留、可再次 `retry`。


## 登记来源（ADD_SOURCE_FILE）响应读到一半被断开：认得原始 curl 断线、核对后清理、不重复上传（2026-11-15）

**背景（真实故障，Windows，170+ 来源的大笔记本）**：只读重试生效后，`add_file` 仍失败：某个音频 8 次尝试全部失败，每次 30–60 秒，异常是**原始的** `ConnectionError: curl: (56) Connection closed abruptly`，任务日志里没有 "connection lost"，也没有核对记录。

**调查结论（只读，源码级，未抓包）**：
- 路径：`add_file` → `_register_file_source_for_upload`（RPC `ADD_SOURCE_FILE`，内部重试关闭）→ 内核走 `client.stream("POST")`。SDK 的 curl 传输层（`_curl_cffi_transport.py`）只在 `__aenter__`（响应头阶段）把 curl 异常转成 `httpx.RequestError`；**正文流式读取阶段**（`_StreamedResponse.aiter_bytes` → `aiter_content()`）出错时不转换，原始 curl_cffi 异常一路穿出 SDK。SDK 其他位置没有转换它（登记阶段的失败也不经过 `raise_partial_upload_failure`，该函数只给 `start_session` / `upload_finalize` 阶段加 `source_id`，且只转换 `httpx.RequestError`）。
- 类型：`curl_cffi.requests.exceptions.ConnectionError` → `RequestException`（即 `RequestsError`）→ `CurlError` + **内置 `OSError`**；**不是**内置 `ConnectionError` 子类，也不是 httpx / SDK 异常。因此旧的 `net_errors()` 不认它（只有 `_read` 与 `map_sdk_error` 因为兜了 `OSError` 才把它当网络错误）。
- curl_cffi 是已有的传递依赖（`notebooklm-py[impersonate]` 拉入，`uv.lock` 里 0.17.0），适配器此前已在 `_fresh_connections` 里带 `ImportError` 退化地导入它。
- 云端是否会留下空壳：登记 RPC 发出后响应丢失，**可能**已建出 PREPARING 空壳（服务端在 ADD_SOURCE_FILE 时就建来源条目，字节在后续阶段才传），但**没有在真实环境查证**。SDK 公开接口里**没有**"拿已有来源号接着传"的办法（`add_file` 每次都重新登记；续传 URL / `start_resumable_upload` 属私有内部接口），所以不做续传，只做"核对 → 认领可用的 / 清理空壳 → 否则安全重试"。

**改动**（只有 `src/bili2nb/notebook/adapter.py`，命令行用法不变）：
- **A**：`net_errors()` 增加 curl_cffi 的 `ConnectionError`、`Timeout`、`IncompleteRead`、`ChunkedEncodingError`、`ProxyError`（短白名单；`InvalidURL`、`SessionClosed` 等调用方错误、本地 `OSError` 不算网络错误）。curl_cffi 不可导入时自动退化为原元组。所有用 `net_errors()` 的地方同步受益：`upload_file` 的核对/清理/丢缓存/"connection lost" 日志、`map_sdk_error`，以及 **`create_notebook`**（此前原始 curl 断线会被当普通 `NETWORK_ERROR` 由外层自动重试，有重复建本风险，现在会先按标题核对）。
- **B**：登记失败后：丢弃缓存 → 带重试的读取重新读列表 → 与上传前快照对比。本次运行新出现且带本文件名的来源：可用（READY/PROCESSING）就认领、不重传；PREPARING/ERROR 空壳就删除并以可重试的 `NETWORK_ERROR` 返回（详情含 `orphan_deleted`）；删不掉的记入 `orphans`（沿用 `drain_orphans` / `cleanup_owned`）。没有 `source_id` 的失败（登记阶段）只做 ≤20 秒的核对窗口（`REGISTER_RECONCILE_SEC`），因为此时字节还没发出，不可能出现可用来源，不必等满 90 秒；带 `source_id` 的失败仍用原窗口。
- **B（读列表也失败）**：此前会误报"云端未收到该文件"。现在记一条"可能有残留"（`_suspects`：文件名 + 失败前的来源快照），返回 `NETWORK_ERROR`（详情含 `possible_residue=1`）；同一进程里下一次尝试（外层 8 次退避）会强制重读，并删除"状态卡住 + 文件名吻合 + **不在失败前快照里**"的来源。多 P 任务下次运行开头本来就有按精确文件名的 `sweep_stuck_stubs`。
- **删除依据（绝不删无法证明是本次运行建出的）**：只删 PREPARING/ERROR；且必须有证据之一：任务记录的 orphans、SDK 异常附带的 `source_id`、本次调用期间新出现（不在快照里）且文件名吻合；READY/PROCESSING 永不删；快照里原本就有的同名来源（可能是用户自己的）永不删。
- **做不到 / 风险（C）**：① 无法区分"用户在同一时间窗口手动上传的同名文件"：该文件若在快照之后出现且已可用会被认领，若卡在 PREPARING 会被当作空壳删除（窗口为秒级，且笔记本是本工具新建的）。② "可能有残留"只存在于本进程内，不写入任务库；单 P 路径（文件名固定为 `audio.m4a` / `keyframes.pdf`，没有结尾 sweep）若整个进程退出前都读不到列表，空壳会留到被手动清理（只占一个来源配额，不影响内容）；多 P 路径下次运行开头按精确文件名清理。③ 没有"拿已有来源号续传"的公开接口，不续传。

**已验证（macOS，假对象，离线，mock 验证，非真实 NotebookLM）**：新增 `tests/unit/test_register_disconnect.py` 11 个：原始 curl 断线被识别为网络错误（含 `InvalidURL`、本地 `PermissionError` 不算）；curl_cffi 缺失时安全退化；映射为可重试 `NETWORK_ERROR` 且保留 `curl: (56)`；登记失败留下空壳 → 记 "connection lost" 日志并在返回前清理；同进程重试只上传一份；云端其实已有可用来源 → 认领、只调用一次 `add_file`；快照里原有的同名卡住来源 / 无关来源不被删；读列表也失败 → 记下残留，网络恢复后的下一次尝试清掉空壳；快照基线与状态判断仍生效且认领新出现的可用来源；非网络错误（`RuntimeError`）仍是 `UPLOAD_FAILED`、不核对不清理；`create_notebook` 遇原始 curl 断线先核对、不重复建本。全量 `uv run pytest -q`：`1011 passed, 13 skipped`；`uv run ruff check`：`All checks passed!`。

**未验证**：**没有对真实 NotebookLM 运行**（未 import / retry / auth）；"登记阶段断线时云端是否真的留下空壳""正文读到一半被断开的真实频率"均未在真实环境证实。SDK 行为来自对 `.venv` 里 `notebooklm-py==0.8.6` 与 `curl_cffi==0.17.0` 的源码阅读，没有抓包。


## `bili2nb <链接>` 改为"先转换，合并和上传都可选"；合并结果放进 `<BV号>-upload/merged`（2026-11-16）

**背景（用户真实反馈）**：一个 185 个分 P 的视频，`<BV号>-upload` 里有 370 个文件，超过 NotebookLM 每个笔记本 300 个来源的上限，没法全拖进去；合并好的前 70 集只在 `<BV号>/_merged` 里，不好找；自动上传在多 P 视频上反复断线，手动拖进网页又快又稳。用户明确要求登录和上传必须是可选项，输入带 BV 号的命令后应直接开始转换。**这是用户 2026-11-16 确认的变更**（此前的规矩是 `bili2nb <链接>` 等同于 `import`、不改），`docs/PRD.md`、`docs/ACCEPTANCE.md` 已同步标注。

**做了什么**
- `bili2nb <链接或BV号>`（内部命令 `run`，`--help` 里可见）：① 检查 ffmpeg 后直接转换，**不预检登录、不触发首次设置的登录提问、不导入任何登录相关模块**；② 终端里且分 P 多于 1 个时先显示当前文件数，问是否合并（可跳过；合并时可填最多多少个来源，默认 300，和单文件最多多少 MB，默认 190；文件数不超过上限时说明"无需合并"，仍可坚持合并）；③ 终端里问是否自动上传（默认不上传，跳过时只打印 `<BV号>-upload` 路径和可点击地址）；选了上传才做登录预检/引导，复用已转换的缓存走既有上传流程；分 P 多于 1 个时先警告"建议手动上传"，再确认一次（默认否）。
- 预设参数：`--merge/--no-merge`、`--source-limit`、`--max-file-mb`（给了后两者之一即视为合并）、`--upload/--no-upload`；已给的选择不再询问。非终端 / 管道 / `--json`：只转换，除非参数明确要求，绝不等待输入；`--json` 含 `upload_dir`、`upload_dir_url`、`merged`、`merged_dir`、`merged_file_count`、`merged_files`、`uploaded`（上传后是 import 的任务对象加这些字段）。
- 文件夹布局：根目录永远是全部所选分 P 的单集文件（原样，不删不改名）；`merged/` **只放被合并过的文件**（185 个分 P、上限 300 → 前 70 个分 P 两两合并，`merged/` 里是 35 个音频 + 35 个 PDF）；合并后打印指引（先传 `merged/` 里的 70 个，再从根目录 P071 开始传 230 个，合计 300）。重新合并先清掉旧的 `merged/` 内容；`merged/` 里的文件记在隐藏清单（键 `merged`）里，`bili2nb clean` 与导入后的自动清理都认得它，用户自己放进去的文件不动。
- `import`：保留为"明确要自动上传"，不问合并/上传；本地转换挪到登录检查之前；多 P 时在终端里确认一次（默认否），非交互只打印警告并继续。`convert` 行为不变。`prepare`：合并结果改放 `merged/`，根目录保留全部单集文件，摘要和帮助同步更新。
- `scripts/ci_smoke.py`：原来用"未登录的 `import`/裸命令必须在下载前报 AUTH_REQUIRED"做离线冒烟，现在这两条要先转换（会真实下载），改为离线的 `auth check --json`（期望 20）和 `run --help`。
- 未改 `adapter.py` 与任何上传/重试逻辑；`notebooklm-py` 仍是 0.8.6，未改 `.venv`、未加依赖。

**取舍**
- 自动上传复用的是已转换的缓存（不重复转换）；上传阶段仍由既有导入流程按**账号真实来源上限**自己规划、自己合并（放在 `<BV号>/_merged`），**不使用** `merged/` 里的文件——否则要改上传逻辑。所以 `merged/` 是给手动上传用的。
- 合并问题只在"所选分 P 多于 1 个"时问（文件数 ≥ 2 但只有 1 个分 P 时没东西可合并）。
- 合并的"来源上限"默认 300（付费账号）；`prepare` 沿用原来的默认 50。文件数本来就不超过所填上限、用户仍坚持合并时，按"尽量少的文件"合并；超过上限时只合并到刚好放得下（与 `prepare`/`import` 同一个规划器）。
- `--source-limit` 在默认流程里同时是合并上限，若同时选了自动上传，也原样传给导入流程（只会更严）；不写则不传。
- 选了自动上传后如果在多 P 警告处拒绝：当作不上传，转换结果保留，打印文件夹路径，退出码 0。
- 交互提问里数字填错会重新问；合并规划不可行（例如上限太小）则报 `UPLOAD_PLAN_INFEASIBLE` 并退出，已转换的根目录文件仍在。

**测试证据（macOS，离线，假下载器/假转换器/假合并/假 Importer）**
- 新增 `tests/unit/test_default_flow.py` 33 个，覆盖：不带子命令时不触发登录预检/首次设置、也不导入 `bili2nb.notebook*`/`notebooklm`；提问各分支（跳过合并、合并、跳过上传、选择上传、多 P 警告被拒绝、单 P 无警告、填错数字重问）；参数预设不提问；非交互只转换；`--json` 字段；`merged/` 只含被合并文件、根目录不变、重新合并不留旧文件（用户文件保留）、无需合并时清掉旧 `merged/`；185 个分 P、上限 300 的例子（`merged/` 70 个 = 35 + 35，根目录 370 个，指引含 P071 / 70 / 230 / 300）；非前缀情形的指引；`import` 的登录检查在转换之后（调用顺序）、`AUTH_REQUIRED` 出现在转换完成之后；`prepare` 的新布局；`clean` 认得 `merged/`；帮助里出现 `run` 且无省略号。
- 改动的既有测试：`test_prepare.py`（新布局）、`test_upload_folder.py`（合并集不再替换根目录）、`test_ux.py` / `test_version.py` / `test_part_selection.py` / `test_merge_sources.py` / `test_source_limit.py`（裸命令要导入需写 `--upload`）；`tests/unit/conftest.py` 新增自动夹具，让 `import` 的本地转换阶段在使用假 Importer 的测试里默认不联网（标记 `real_convert_phase` 可开启真实阶段）。
- `uv run pytest`：**1044 通过、13 跳过**（基线 1011 通过、13 跳过）；`uv run ruff check .` 通过。
- **真实本地验证（macOS，只下载 B 站公开视频，不登录 Google）**：用一个真实的单 P 公开视频执行裸命令 `bili2nb BV1VV4y1V7Pz --output <临时目录>`（非终端、隔离的 `BILI2NB_HOME` 与不存在的 `NOTEBOOKLM_HOME`）：退出码 0，生成 `<BV号>-upload/`（1 个音频 + 1 个 18 页 PDF，序号补零），打印路径和 `file://` 链接，没有任何登录提问，也没有创建 `NOTEBOOKLM_HOME` 目录。

**未验证 / 没做**
- **没有对真实 NotebookLM 运行**：未登录、未 import、未 retry；选了自动上传后的真实登录引导与上传，只用假 Importer 验证了调用顺序与参数，不是真实验证。
- 交互提问只在测试里通过 `CliRunner` + 假 TTY 覆盖，没有在真实终端手动跑过多 P 视频的合并流程；真实多 P（含 185 个分 P）的合并耗时、`merged/` 文件的真实音频/PDF 合并未在本次重跑（合并函数在测试里是假的；真实合并代码沿用既有 `prepare`，其真实 ffmpeg 合并另有既有测试）。
- 只在 macOS 上跑过；Windows / Linux 上的新流程（含隐藏清单、`merged/` 子文件夹）仅靠既有的 GitHub Actions 通用测试，本次未在这两个平台实测。


## 重试前必须先确认云端没有上次的残留：补上 `9bba80f` 之后仍会重复上传的 4 处缺口（2026-11-16）

**事件（真实，Windows，185 个分 P）**：自动上传后 NotebookLM 里同一个文件出现了两份。只读诊断：当时装的旧版 `net_errors()` 不含 curl_cffi 的原始 `ConnectionError`，`upload_file` 没接住 → 没清来源列表缓存、没核对云端 → 外层按 `NETWORK_ERROR` 退避重试 → 下一次直接用旧缓存、看不到上次已建出的来源，再 `add_file` 一次。`9bba80f` 修了主路径；本次补它之后仍可能重复的 4 处（逐条对照代码核实，全部属实，细节如下）。

**根因归纳**："哪些失败会被重试"（`map_sdk_error` 把任何 `OSError` 也映射成可重试的 `NETWORK_ERROR`）与"哪些失败会触发核对"（一份手写的异常名单）是两套判定，可以分叉；而且核对的结论只存在内存里。

**缺口 1：异常名单不完整（属实）**：curl_cffi 的 `HTTPError`、`SSLError`、`DNSError`、`InterfaceError`、`RequestException` 等不在 `_CURL_NET_NAMES`，却因是 `OSError` 被重试，走旧的盲目重传路径。
- 改：新增 `adapter.needs_cloud_check(exc)` = `map_sdk_error(exc).code in retry.RETRYABLE`——与外层 `with_backoff` 用同一个来源。`upload_file` 的 `except` 改为 `except Exception` + 这个判定，`_reconcile` 也用它。凡是会被重试的登记失败，必先"丢缓存 → 核对 / 记可疑"；登录失效（`AUTH_REQUIRED`）、本地文件缺失、`RuntimeError` 等非重试错误不进入（仍原样抛出，并撤销"登记中"记录）。名单本身不动（`create_notebook` 仍用它）。
- 测试：`test_reconcile_decision_equals_retry_decision` 对 curl_cffi 全部异常类 + SDK 异常 + 常见 `OSError` 逐个断言"会重试 ⇔ 会核对并清理"，两个集合不会再分叉。

**缺口 2："可能有残留"只在内存（属实）**
- 改：任务库新增 `suspects` 列（`_migrate` 里 `ALTER TABLE ... ADD COLUMN`，旧库自动补；记录是 `{"names": [...], "baseline": [失败前就存在的来源号]}`，不含密钥）。适配器新增 `export_suspects` / `restore_suspects` / `suspect_hook`；导入器 `_arm_duplicate_guard`（单 P `_stage_upload` 与多 P `_m_upload` 共用，`retry` 也走 `_execute`，所以同一套）在上传前把任务库里的记录交给适配器，适配器每次变化都经 hook 写回任务库。处理完（读到新鲜列表并认领 / 清理）才清除。
- 额外：**在 `add_file` 之前**就写入"登记进行中"记录，成功拿到答复才清掉。进程被杀 / Ctrl+C / 断电发生在登记中途时，下一次 `retry` 也知道要先核对（此前这种情形完全没有记录）。
- 同一文件的多条记录合并（基线取交集），避免 185 个分 P、反复断线时任务库膨胀。
- 测试：新进程恢复后先读云端、清掉残留、只上传一次，并清掉记录；被杀（`BaseException`）后下次运行仍会核对；任务库持久化 + 旧库迁移；导入器端到端（失败 → 记录写入任务库 → `retry` 前交还给适配器 → 成功后清空）。

**缺口 3：只处理卡住的残留（属实，且旧的认领没有"优先自己留下的"）**
- 改：上次丢了响应的登记其实可能已是 PROCESSING/READY。现在读到新鲜列表后：先删能证明是自己留下的 PREPARING/ERROR（原规则不变）；再认领可用的同名来源，**优先"不在失败前快照里"的**，`taken`（任务已分配给其他项目）永不认领、永不删；若同名可用来源不止一个，只认领一个、**一个也不删**，日志写明请到 NotebookLM 检查。认领不了、又判定不了时（读不到列表）停下，见缺口 4。
- 测试：跨进程认领 PROCESSING 的来源且不再调用 `add_file`；`taken` 的来源既不认领也不删；多个可用副本不删、日志提示。

**缺口 4：核对窗口偏短、依赖列表可读（属实）**
- 改：① 核心不变量落实为代码：存在未结清的登记记录时，读不到新鲜来源列表就**不发起新登记**，直接以 `NETWORK_ERROR`（详情含 `possible_residue=1`，日志写 "cloud may already hold this file … not registering it again"，用户可见文字中英双语）停下；外层 8 次退避里每次都先读后传，读不成功就一次登记都不做，不把重试预算耗在盲传上。② `_reconcile` 现在在窗口内对读取失败继续重试（此前一次失败就整体放弃），窗口 `REGISTER_RECONCILE_SEC` 20 → 30 秒；窗口内一次都没读成功才视为"读不到"。③ 读到了但暂时看不到自己的来源（列表可能滞后）时记录保留，下一次尝试登记前再新鲜读一次。④ 正常情况不多读：整段只读一次列表（`01b7856` 的优化）保持，测试钉住 6 个文件 = 2 次列表读取（1 次快照 + 1 次孪生检查），与改动前一致。
- 测试：读不到云端时 `with_backoff` 的 8 次尝试里 `add_file` 只调用 1 次；窗口内瞬时读失败仍认领；干净运行的读取次数。

**端到端式假客户端**：`test_many_disconnects_never_leave_more_than_one_same_name_source`（8 个随机种子）：云端每次登记必定建出一个来源，70% 概率丢响应（7 种异常随机），50% 概率读列表失败，中途多次"换新进程"（只靠持久化记录接力）；每次尝试后断言云端同名来源 ≤ 1，最终恰好等于被返回的来源号。

**验证（macOS，离线，假对象，mock 验证，不是真实 NotebookLM）**：新增 `tests/unit/test_dup_guard.py` 50 个（旧代码上 45 个失败，新代码全部通过）。全量 `uv run pytest`：**1094 通过、13 跳过**（基线 1044 通过、13 跳过）；`uv run ruff check`：`All checks passed!`。未改 `.venv`，`notebooklm-py` 仍为 0.8.6，没有新依赖。

**未在真实 NotebookLM 上验证**：未登录、未 import / retry / 删除任何云端内容；"丢响应后来源到底是否建出、状态是什么、列表滞后多久"均来自 2026-11-15 的事故日志与 SDK 源码阅读，不是在真实环境复现的。

**仍可能重复 / 剩余风险**
1. **"上传前快照里已有的同名可用来源会被认领"这条旧规则保留**（用于任务记录丢失后的续传；多 P 的文件名与标题是任务内唯一的，单 P 为 `audio.m4a` / `keyframes.pdf`）。如果用户在同一个笔记本里手动传了同名且已可用的文件，会被当成上次的结果认领而不再上传——这是"少传"而非"重复"。
2. **与用户同时手动上传同名文件的竞争窗口**：快照之后出现、同名、卡在 PREPARING/ERROR 的来源会被当作本次留下的空壳删除；同名且已可用的会被认领。窗口是秒级，且笔记本由本工具新建。
3. **列表滞后超过核对窗口**：服务端迟到才出现的登记来源，若在下一次尝试的新鲜读取之后才出现、而新登记已发出，就可能出现两份（其中卡住的那份会在之后被删，可用的那份不会被删，只会在日志里提示）。
4. 同名可用副本一旦已存在（例如竞争造成），工具只提示、**绝不删除** READY/PROCESSING 的来源，需用户手动处理。
5. 没有"拿已有来源号续传"的公开 SDK 接口，所以丢响应只能认领 / 清理后重登记。

## Agent-Ready 收尾（2026-12-09，macOS，离线 + 本机真实 CLI 进程；**不是真实 NotebookLM 验收**）

**结果：PASS（离线范围内），另有 2 项既有失败如实记录。**

- `uv run pytest`：**1125 通过、12 跳过、2 失败**；`uv run ruff check src tests`：`All checks passed!`。
- 2 项失败**在改动前的基线上同样失败**（已用 `git stash` 对照）：
  1. `test_installers.py::test_shellcheck_clean`：本机 shellcheck 对 `install.sh` 报告问题，与本次改动无关，未处理。
  2. `test_public_docs.py::test_no_personal_absolute_paths`：命中被 `.git/info/exclude` 排除的本地目录 `local-workspace/`（个人笔记，不入库、不会进 CI），非仓库内容。
- 本次引入又修掉的回归：`test_audio_pipeline` 失败 JSON 期望（新增 `exit_code`/`retryable`）、`test_windows_safety`（`locking.py` 里 `os.open` 被文本 IO 检查误报，改为别名）、`test_public_docs`（README 退出码表补 29、31）。
- 新增 `tests/unit/test_agent_ready.py`（32 项）：锁（互斥、`--wait`、超时、跨进程、持有者被 SIGKILL 后释放）、五个写命令的 BUSY JSON、`retry` 取锁、失败 JSON 字段、SIGTERM/SIGHUP 与恢复、`artifacts`（字段、只读、不完整分 P、`merged/`、31）、中断附加文件清单、`verify`（ok / 缺失 / ERROR / 处理中 / 多 P / 无笔记本 / 未知任务）。
- 真实 CLI 进程（`BILI2NB_HOME`、`BILI2NB_LOCK_DIR` 指向临时目录）：`artifacts BV… --json` 空目录 → 退出码 31；另一 Python 进程持有该视频锁时 `convert --json` → 退出码 29，`--wait 1` 超时 → 29，JSON 含 `lock_holder`。

**未验证（BLOCKED / 未做）**：真实 NotebookLM 上的 `verify`；Windows 文件锁与 Ctrl-Break；真实 Linux VPS；`SIGKILL` 后工作目录残留；Browser Skill 上传整条流程；本轮未做真实 Bilibili 下载或 Google 操作。

## PR #2 合并前修复 + 自动上传改为可选组件（2026-12-09，macOS，离线 + 本机真实 CLI 进程；**不是真实 NotebookLM 验收**）

**结果：本机离线范围内 PASS；GitHub Actions 的结果以推送后的实际运行为准（本条写成时尚未取得，见下方"CI"）。**

**先如实更正一处错误**：此前我曾说仓库没有 CI。实际 `.github/workflows/ci.yml` 一直存在，PR #2 的第 30 次运行有 **5 个 `test` 作业失败**。本轮已读取失败日志并逐项修复（根因：帮助文本里混入 ANSI 转义；`install.sh` 在 dash 下对特殊内建 `:` 重定向失败直接退出；字体缺失；shellcheck / 反引号；Linux 上的 pwsh 路径；Windows 上的 `SIGHUP`、cp1252 编码与 `None` 文本）。

### 本机验证（真实运行，数字来自实际输出）
- `uv run pytest`（完整环境，含上传组件）：**1159 通过、12 跳过、0 失败**（101 s）。
- `GITHUB_ACTIONS=true NO_COLOR=1 uv run pytest`（模拟 CI 的强制彩色/环境变量）：**1159 通过、12 跳过、0 失败**（104 s）。
- 12 个跳过**全部**是"本机没装 pwsh"（`test_installers.py` 的 PowerShell 用例：1+1+1+9），没有任何为掩盖缺陷而加的跳过；本轮对测试只增不减，没有放宽既有断言。
- **核心专用环境**（独立虚拟环境，**确认未安装 notebooklm-py 与 playwright**，`find_spec` 均为 `None`）：`pytest tests/unit/test_optional_upload.py tests/unit/test_ci_smoke.py` → **21 通过、3 跳过**（3 个跳过是只有带上传组件才能跑的完整模式用例，已在完整环境跑过）。同环境下真实 CLI：`doctor` 不检查登录且 `upload-components` 项为 ok；`auth check` → 退出码 **32**；`setup --json` 不交互、`login=skipped`；`artifacts … --json` 空目录 → 31；`verify no-such-job --json` → 30；`scripts/ci_smoke.py --core-only` 通过。
- `uv run ruff check src tests scripts`：`All checks passed!`；`actionlint .github/workflows/ci.yml`：无输出（干净）；`shellcheck -s sh install.sh`：干净（上轮报告里"本机 shellcheck 对 install.sh 报告问题"的既有失败已修复）。`scripts/make_release.sh` 有一条 info 级 SC2015，该文件本轮未改动，测试与 CI 也不检查它，未处理。
- `uv tool install` 的本地源写法 `<绝对路径>[upload]` 经 `uv pip install --dry-run` 确认可被解析（离线下仅因拉不到 playwright 而无法完成解析，不是写法错误）。

### 本轮修复的产品缺陷（均带回归测试）
`verify` 对单 P 只上传了音频却报成功（现在单 P 任务期望"音频 + PDF"）；`artifacts` 累计产物与所选分 P 不一致（新增 `--part`，URL 中的 `?p=` 同样生效）；`clean --yes` 并发不安全（逐视频取锁并持锁后复查）；`av` / `BV` 锁标识不统一（统一规范化为 BV）；`setup --json` 仍可能交互（`--json` 下绝不提问）；AGENT_GUIDE 中 `run` 自动上传示例缺 `--upload`。

### 定位调整（自动上传改为可选）
默认安装只含转换 / 合并 / 产物管理依赖；`notebooklm-py`（固定 0.8.6）与 Playwright 移到 `[upload]` extra，SDK 懒导入（AST 测试禁止顶层导入）；新增退出码 **32** `UPLOAD_COMPONENT_MISSING`（`retryable=false`，带 `install_hint`）；安装脚本新增 `--with-upload` / `-WithUpload` / `BILI2NB_WITH_UPLOAD=1`。现有上传能力与测试全部保留，但不再作为核心验收目标。

### CI
`ci.yml` 调整：`test` / `chromium-launch` / `negative-control` 使用 `--extra upload`；新增 `core-only` 作业（Ubuntu 3.11、Windows 3.12：不带 extra，先断言上传模块不可导入，再跑核心测试与 `ci_smoke.py --core-only`）；`install-as-tool` 与 README 安装块覆盖核心与 `[upload]` 两种。**推送后的实际运行结果见 PR #2 的 Checks，本条不预先声称全绿。**

### 未验证（BLOCKED / 未做）
- **本机没有 pwsh**：`install.ps1` 的解析与逻辑测试在本机全部跳过，只能依赖 GitHub Actions 的 Linux/Windows 作业验证；`install.ps1` 的 `-WithUpload` 改动本机只做了 ASCII 检查与人工审阅。
- 真实 Windows 上的文件锁、Ctrl-Break、`install.ps1` 实际安装；真实 Linux VPS；`SIGKILL` 后工作目录残留。
- 真实 NotebookLM 上的上传、`verify`；Browser Skill 的整条上传流程。本轮**没有**做真实 Bilibili 下载，**没有**任何 Google / NotebookLM 操作；所有"上传"相关结论来自 SDK 模拟测试，**不能冒充真实验收**。

### 推送后 CI 的第一次结果：3 个 Windows 作业失败，已修复（2026-12-09，提交 `26469bd` 之后）
`26469bd` 推送后，GitHub Actions 在 Linux / macOS 上全部通过，**Windows 的 `test`（py3.11、py3.12）与 `core-only`（py3.12）失败**；两个 `test` 作业的失败集合完全相同（7 个失败 + 10 个错误），`core-only` 只有其中 1 个。逐项根因与修复：

1. **锁持有者信息在 Windows 上读出来是空串**（3 个测试）：`msvcrt.locking` 是强制锁，锁在文件第 0 字节，持有者的 `pid=… command=…` 也写在这个区间，别的进程读不了。→ 把 Windows 的锁区间移到文件末尾之外（`_WIN_LOCK_OFFSET = 1 << 20`，`msvcrt.locking` 允许越过 EOF），诊断内容不再被锁住；POSIX 的 `flock` 不受影响。
2. **测试原地覆盖 Windows 上带隐藏属性的清单文件 → PermissionError**（2 个测试）：产品代码写清单本来就是"临时文件 + `os.replace`"，只有测试自己用了 `write_text`。→ 测试改用同样的原子替换。
3. **`scripts/ci_smoke.py` 在 Windows 上拆分带引号的 `--cmd`**（1 个测试，`core-only` 作业也是它）：非 POSIX 的 `shlex` 会保留引号，路径变成 `"C:\…\python.exe"`（带字面引号），[WinError 2]。→ 新增 `split_command`，Windows 下剥掉一对外层引号，并加了不依赖平台的单元测试。
4. **`install.sh` 行尾**（1 个测试）：Windows runner 默认 `core.autocrlf=true`，检出后变成 CRLF。→ 新增 `.gitattributes`（`*.sh`、`*.command`、`install.ps1` 固定 LF）；索引里这些文件本来就是 LF，不产生内容改动。
5. **`test_help_i18n` 的 fixture 在 Windows 上编码失败**（10 个错误）：子进程用 `-I`（会忽略 `PYTHONUTF8`）且输出 `ensure_ascii=False`，在 cp1252 下装不下中文和 rich 的方框字符。→ 输出改为纯 ASCII 的 JSON，读回后内容完全一致。

本机复测：`uv run pytest` **1160 通过、12 跳过**（全部是本机无 pwsh；比上一次多的 1 个是新增的 `split_command` 测试）；核心专用环境 22 通过、3 跳过；`ruff`、`actionlint` 干净。**这 5 项修复在 Windows 上的实际效果本机无法复现，以推送后 GitHub Actions 的 Windows 作业为准。**
