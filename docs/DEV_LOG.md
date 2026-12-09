# 开发日志

按时间记录开发过程中做了什么、遇到什么问题、如何解决。严格的验收数据与证据在 [TEST_REPORT.md](TEST_REPORT.md)，环境与 SDK 事实在 [ENVIRONMENT.md](ENVIRONMENT.md)，V1.1 加固细节在 [V1.1_HARDENING.md](V1.1_HARDENING.md)。

## 项目目标

输入一个 B 站视频链接（或 BV 号），工具自动提取**音频**和**关键画面 PDF**，新建一个 NotebookLM 笔记本并上传这两个来源，等待 READY 后输出笔记本链接。转录与总结全部由 NotebookLM 完成，本地不运行 Whisper、OCR 或任何大模型。

## 阶段总览

| 阶段 | 内容 | 状态 |
|---|---|---|
| Gate 0 | 环境检查、项目骨架 | 通过 |
| Gate 1 | NotebookLM 登录、真实建本与双来源上传 | 通过 |
| Gate 2 | `convert`：本地生成音频 + 关键帧 PDF | 通过 |
| Gate 3 | `import`：从链接到 NotebookLM 全自动 | 通过 |
| Gate 4 | 稳定性、选图质量、文档、跨平台 | 通过 |
| Gate 5 | 最终验收（V1.1 起：CLI 自动导入 + 两来源 READY + 网页版可问答） | 通过（网页问答由使用者在 2026-11 验证） |
| V1.1 | 公开发布前工程加固 | 见 V1.1_HARDENING.md |

---

## 2026-11-08

### Gate 0：环境与骨架
- 开发机为 Apple Silicon Mac。系统 Python 版本过新（3.15），项目用 uv 管理独立的 Python 3.12；依赖锁定在 `uv.lock`。
- 建立 `.gitignore`：凭证、Cookie、媒体、PDF、任务库等不进入版本库。过程中发现一个反例：未加锚点的 `media/` 规则会误挡源码目录 `src/bili2nb/media/`，改为只匹配根目录运行时目录。
- 所有与 NotebookLM SDK（`notebooklm-py` 0.8.6，**非官方**）打交道的代码集中在 `notebook/adapter.py`，SDK 失效时只需改这一处。

### Gate 1：连接 NotebookLM
- 登录由使用者在浏览器中自行完成，工具不接触密码与 Cookie；登录状态由 SDK 保存在用户主目录的 `.notebooklm` 下，不在项目目录内。
- 真实上传暴露的现象：**服务端已收下文件，但 HTTP 回执丢失**，SDK 报 `NetworkError`；PDF 则在注册后卡在 PREPARING。教训：报错后不能立即重传，必须先核对云端；由此形成"先核对、再决定是否重传"的上传逻辑，并加了回归测试。
- 改用 SDK 的 `curl_cffi` 传输（浏览器级 TLS 指纹）后上传恢复正常；该传输在 SDK 中标注为试验性质，已记入风险。

### Gate 2：`convert`
- 音频：yt-dlp 只取 m4a/AAC 音频流，AAC/MP3 原样保留，不重新压缩；超过 NotebookLM 单文件 200 MB 上限才转码，绝不截断。
- 选帧：OpenCV 低分辨率缩略图做"稳定幻灯片"检测，过滤全黑与重复帧；检测页数过少时补充定时取帧并给出 warning；PySceneDetect 仅用于 `--frames scene`。
- PDF：ReportLab 生成，封面含标题/时长/原链接，每页一张截图并带可点击的时间戳与书签。
- 发现并修复：视频短于 15 秒时定时取帧得到 0 帧；B 站对不存在的视频/分 P 报错不清晰（改为先用公开接口预检）；分 P 标题重复与 CID 缺失。

### Gate 3：`import` 与重复建本
- 任务库（SQLite）按阶段打检查点：`created → converted → notebook_created → uploaded → ready → done`；幂等键为（视频 BV+CID、账号、模式）；对限流/网络错误做有上限的指数退避（V1.2 起最多 8 次，见 retry.py）。
- 真实导入暴露**重复建本**：SDK 的自动重试重发了非幂等的"创建笔记本"。修复：创建时关闭 SDK 内部重试，并在连接中断后先核对再决定（先写失败测试再修）。
- 修复后一度仍偶发重复建本，后在 Gate 4 找到更底层原因（见下）。

## 2026-11-09

### Gate 4：可靠性、选图质量、跨平台
- 三类真实样本（屏幕教程 6 分钟、口播 20 分钟、PPT 讲座 38 分钟）完成 benchmark；PPT 样本人工建立参照清单后，召回 14/14，重复页 0（修复烧录字幕导致的误判前：重复率 24%）。
- **大文件上传**：单请求上传在部分网络下约 8 秒被断开，但服务端往往已收下。改为 2 MB 分块的断点续传（`chunked_upload.py`），每块失败先 `query` 服务端偏移再续传，每块最多 4 次。
- **重复建本的真正原因**：libcurl 在"被复用的长连接无响应断开"时会**静默重发 POST**；Google 常常处理完请求才断开，于是创建被执行两次（上传时每次多出一个卡住的"孪生"来源也是同一原因）。用本地探针复现（服务端收到 2 次 POST，强制新连接后为 1 次）并修复。
- 其他修复：PDF 封面中文字体未嵌入导致 NotebookLM 预览乱码 → 嵌入 TrueType 字体子集；`opencv-python` 与 `opencv-python-headless` 同装冲突 → 用 uv override 去掉前者。

### Gate 5 与体验改进
- 取消手机端 NotebookLM 作为必验项；最终标准为：CLI 自动完成导入、两来源 READY、网页版可正常问答。
- 增加 yt-dlp 式用法：`bili2nb <链接或BV号>` 直接导入；首次使用引导设置工作目录与 Google 登录；各系统有默认工作目录且可修改。
- 增加 `bili2nb doctor`（环境自检）、Windows/Linux 适配（嵌入字体候选、默认登录浏览器、UTF-8 文本 IO）。
- 增加 GitHub Actions（macOS / Windows / Linux），实际抓到并修复多个平台相关的测试基础设施问题（见 TEST_REPORT）。
- 仓库公开，MIT 许可证。

### 经验小结
- 对非幂等操作（创建笔记本、注册来源）：**先核对云端状态，再决定是否重试**；禁止盲目重试。
- 客户端报错 ≠ 操作失败：服务端可能已处理完成，只是回执丢失。
- 只验证"文字可提取"不足以发现字体未嵌入问题；视觉验证要在目标应用里看。
- 每个真实线上缺陷都先写失败测试再修复，防止回归。

## V1.1：公开发布前加固（2026-11-09）
- 公开文档整理：重写 DEV_LOG、整理 TEST_REPORT 的"当前状态/历史记录"、清理个人信息与真实笔记本 ID；新增 SECURITY.md 与凭证说明；扩充 `.gitignore` 并加测试。
- SDK 保护：固定 notebooklm-py 0.8.6，新增兼容守卫（不兼容时在任何云端写入前安全失败）、缩小连接控制的作用范围、孤儿来源清理改为"需归属证据"（不再仅凭同名）。
- CI 加固：Python 3.11 + 3.12 矩阵、最小权限、固定 Action 提交号、精确退出码与 JSON 纯净检查、负向对照任务。
- CI 抓到一个真实问题（Windows 上裸 `python` 解析到系统 Python），先写失败测试再修复；并用临时分支故意注入错误期望，确认 CI 会按预期变红，随后删除该分支。
- 详见 [V1.1_HARDENING.md](V1.1_HARDENING.md)。

## V1.2：跨平台登录与多 P 批量导入（2026-11-09 起）
- 设计先行：[V1.2_DESIGN.md](V1.2_DESIGN.md)（核实了 SDK 0.8.6 的登录选项、`get_account_limits`、cookies extra）。
- 登录：三平台默认 Chromium，并由本工具接管一次性下载（可见进度、30 分钟超时、可操作的失败提示）。本机验证中发现：Node 版 `playwright install` 在本机网络下反复在 0% 断开，而 curl 能下同一文件——正好验证了"下载失败要有明确重试/回退指引"这一设计点。macOS 27 上捆绑 Chromium 可正常启动（有窗口与无头）。
- 多 P：一次 view-API 调用取全部分 P；逐 P 转换（`<BV>/P01_标题/`，以 CID 为缓存身份）；先转换、规划、必要时合并，再创建**一个**笔记本；上传计划冻结后逐来源检查点。单 P 沿用 V1.1 已验证的路径，只有多 P 走新引擎。
- 经验：规划类逻辑做成纯函数先写测试（来源额度、合并分组），比在导入流程里边写边试可靠得多。

## V1.2.1：`--part` 范围/列表（2026-11-10）
- 起因：真实验证想用一个 132 个分 P（约 21 小时）的合集，但 `--part` 只能选 1 个。先写测试（解析、键、子集导入、`convert`、JSON 纯净，共 71 项），再实现 `bili2nb/selection.py` 与 `plan_parts(selection=)`。单个数字/`?p=N` 的行为与键保持不变；子集用 `BV_P8-27` 形式的稳定键。详见 [V1.2_DESIGN.md](V1.2_DESIGN.md) §13 第 7 条。

## V1.2.1 真实验证：20 个分 P（2026-11-10）
- 用 `--part 8-27` 从 132 个分 P 的合集里取连续 20 集（约 2.9 小时）真实导入：1 个笔记本、40 个来源全部 READY，云端标题 40/40 一致，重跑复用。总耗时 36 分钟，其中上传 27 分钟（逐来源串行上传是瓶颈；3 次瞬时网络错误由“先核对再重试”自愈，未产生重复来源）。
- 网页问答：用户在 NotebookLM 里问了 4 类问题（来源可打开、语音内容、画面信息点、跨分 P），反馈“可以答对”（概括反馈，未逐题记录引用了哪些来源）。V-2 整体标 PASS。
- 经验：这次没有暴露新缺陷；但“上传占 75% 时间”说明未来若要提速，应优先考虑并行上传（尚未做，需单独评估 NotebookLM 的并发限制）。

## V1.2 真实验证 V-2（2026-11-10）
- 第一次真实多 P 导入就抓到 Mock 测不出的严重缺陷：任务报 `completed`/4 个来源，云端实际只有 2 个。根因是“多 P 文件同名 + 标题重命名不可靠 + 按文件名复用”。先写失败测试（真实 `NotebookAdapter` 加仿线上行为的假 SDK 客户端）再修；同时补了三道防线：拒绝重复来源 ID、READY 后核对云端、复用已完成任务前核对云端。
- 追加加固：每个分 P 用唯一文件名上传（同目录硬链接，上传后删除），从根上消除“按文件名认来源”。成本低、与 `taken` 保护互补。
- 复验又遇到 NotebookLM 把几乎无语音的音频处理为 ERROR；工具如实失败并给出 retry。经验：Mock 的 adapter 若自带实现，会绕过真实 adapter 的逻辑，关键路径的测试要用真实 adapter + 假 SDK；挑真实验证用的视频必须有大量语音。
- 详见 [TEST_REPORT.md](TEST_REPORT.md) “V-2 真实多 P 导入记录”。

## V1.2.2：`--merge-sources`（2026-11-10）
- 起因：V-2 第三次上传 40 个来源用了 27 分钟。先做离线分析（[V1.2_MERGE_SOURCES.md](V1.2_MERGE_SOURCES.md)）：每个来源约 6–8 个与大小无关的请求，合并把 ≈280 个降到 ≈14，数据块请求 ≈100 → ≈82；但历史数据点（每来源平均大小几乎相同）**无法把固定开销与字节吞吐分开**，所以提速幅度只能给区间（预期 0%–85%），需要真实试验。
- 实现：先写 20 项失败测试，再加 `planner.plan_uploads(merge=)`、`Importer.run(merge_sources=)`、`import --merge-sources`；`merge_requested` 记入计划（冻结）与 `--json`；任务键不变。569 项测试全绿。

## V1.2.3：最小合并 + `--source-limit`（2026-11-10）
- 起因：`--merge-sources` 的真实试验显示，本机到 Google 的网络会在传输中途断开，一个 122 MB 的合并音频连续失败 4 次、22 分钟没传完；小文件断一次损失很小。产品所有者决定：默认逐 P；超限时只合并到刚好不超限；测试时把账号当成“50 来源的免费用户”，即 25 组、每组同时有音频和 PDF。
- 过程：先按“PDF 优先、音频逐 P”做了第一版并提交（`aa15e13`），随后按新要求整体替换为**对齐的均衡分组**：把分 P 切成 g 个大小相差 ≤ 1 的连续组，每组音频、PDF 各 1 个来源且边界一致，g 取使来源总数 ≤ 上限的最大值；组内合并文件超 190 MiB 则对半拆（音频与 PDF 一起）；无 PDF 的分 P 不进 PDF 来源；最少来源数仍超限则建本之前以退出码 27 失败。计划新增 `merge_mode`（`minimal` / `fewest`）、`merge_group_count`、`merge_group_sizes`；`--merge-sources` 不变。
- 新增 `import --source-limit N`（N ≥ 2）：有效上限 = `min(账号上限, N)`，只更严；`limit_origin` 记为 `override`；非法值在任何网络调用之前报 `INVALID_URL`；已有同一选择的任务时沿用原计划并提示；不改变任务键。
- 旧测试：`test_planner` 中三条断言“超限就并成最少”的测试按新语义重写；`test_multi_import::test_over_quota_merges_but_still_creates_one_notebook` 改为对齐分组（上限 4、3 个分 P → `P01+P02` 与 `P03` 各有音频和 PDF，共 4 个来源）并新增上限 2（一组）的端到端用例；其余见 `tests/unit/test_source_limit.py`。613 项离线测试全绿。

## V1.2.4：导入后精确清理 + `bili2nb clean`（2026-11-10）
- 起因：产品所有者要求"所有成功上传的内容不要继续保留在本地，整个任务结束并确认笔记本已添加全部来源后再清理"。旧实现 `rmtree(job.output_dir)` 在多 P 任务里会删掉整个 `<BV>/`，包括用户用 `convert` 生成、本次没选中的分 P；清理也不以云端核对为前提；失败 / 被取代任务的遗留文件无处清理。
- 做法（TDD，新增 `tests/unit/test_cleanup.py` 26 项，全部离线、仅用 `tmp_path`）：新增 `bili2nb/cleanup.py`（精确范围、输出根内校验、符号链接跳过、失败只警告、批次清单重建）；`Importer._cleanup` 改为"仅当本次云端核对通过才清"——多 P 用 `_m_finalize` 的成功标记，单 P 新增只读 `list_sources` 核对；任务 JSON 新增 `cleanup`，普通输出一行说明释放空间；新增 `clean`（dry-run 默认、`--yes`、`--json`、可点名 job id）。
- 旧测试：仅 `test_import_jobs.FakeNotebookLM.list_sources` 由恒返回 `[]` 改为返回真实存在的来源；其余不变。离线测试 639 项全绿，ruff 干净。
- 未做：真实导入后的清理未在真实 NotebookLM 上观察；`clean` 不联网核对云端（核对未通过的任务只在点名 job id 时才删）。

## V1.2.5：V-4 真实验证（132 个分 P，上限 50）与残留空壳修复（2026-11-10）
- 真实运行 `bili2nb BV1z3NY66EY1 --source-limit 50`：约 2 小时 10 分，50 个来源全部 READY，成功后自动清理 2.6 GB（缓存此前已被上次清理删除，所以 132 个分 P 全部重下）。
- 读回云端发现 51 个来源：1 个 PREPARING 空壳由一次被中断的上传留下，重试时因缺少所有权证据没有被清除，程序自己的核对也没有发现。
- 修复（TDD）：收尾核对后新增 `sweep_stuck_stubs`，仅删除"卡住 + 不在任务记录里 + 标题等于本任务上传过的文件名"的来源。离线测试 642 项全绿。真实笔记本里已存在的空壳经用户同意后已删除，云端读回 50 个来源全部 READY。
- 用户网页验证：11 题均通过、质量可接受（概括反馈，未逐题记录引用来源）；确认 50 个来源、音频与 PDF 成对且边界对齐。V-4 = PASS。
- 未做（仅建议）：并行上传、上传续传跨重试、大视频确认提示。

## 一键安装脚本（2026-11-12，本地分支 `feat/installers`，未推送）
- 新增 `install.sh`（macOS/Linux，x86_64/arm64）与 `install.ps1`（Windows），详见 [INSTALLER.md](INSTALLER.md)：识别平台 → 缺则装 uv（官方安装器）→ 缺则装 ffmpeg/字体（先确认）→ `uv tool install` → PATH → `bili2nb doctor`。支持 `--yes`、`--dry-run`、`--no-system-packages`、`--ref`、`--source`、`--python`、`--uninstall`；退出码区分不支持平台(10)/缺权限(11)/网络(12)/安装失败(13)/doctor 失败(14)。
- 可行性核对：`uv pip compile --python-platform … --only-binary :all:`，5 个平台 × py3.11–3.13 可解析；Windows arm64 因 `opencv-python-headless` 无 win_arm64 wheel 不可解析，脚本默认拒绝，另给实验性 `-AllowX64Emulation`（未验证）。
- `overrides.txt` 仍然需要（实测不带它会同时装上 `opencv-python` 与 `-headless`）；脚本内置同一行，测试保证一致。
- 顺带：Linux PDF 中文字体候选路径新增 Fedora/Arch/openSUSE 的 `wqy-microhei.ttc`（`pdf.py`），让非 Debian 发行版装字体后 `doctor` 的 pdf-font 检查能通过。
- 测试：`tests/unit/test_installers.py`（PATH 垫片沙盒，离线）；macOS arm64 隔离沙盒真实安装/重跑/卸载通过；Rosetta 不可用，x86_64 未验证；本机无 `shellcheck`/`pwsh`，对应检查跳过。
- 范围调整（监工转述用户要求）：**不要 CI**，已删除 `installers.yml`；改为"保守 + 本地测试包"：计划整份需确认（无终端必须 `--yes`），失败时列出已改动项与回滚办法；新增默认关闭、只允许私有地址的 `--insecure-source` / `-InsecureSource`；新增 `scripts/serve_installer_test.sh`（`git archive` HEAD + 局域网 http 服务）与 `docs/INSTALLER_TEST_WINDOWS.md` / `INSTALLER_TEST_MACOS.md`；`install.ps1` 针对 PowerShell 5.1/7、winget 缺失、ffmpeg 装完后 PATH、UTF-8 输出做了加固（均未真实运行）。Linux 只写不测。

## V1.2.6：登录改用系统浏览器 + 失败不覆盖旧登录（2026-11-12，本地分支 `fix/login-system-browser`，未推送）
- 起因：用户真实首次登录：Playwright Chromium 下载失败，改用 Chrome 后窗口"闪退"，SDK 仍保存了缺 `__Secure-1PSIDTS` 的 Cookie，**覆盖了原先可用的 `storage_state.json`**，预检 `AUTH_REQUIRED`。用户明确反对"下载浏览器内核"。
- 决策（覆盖 V1.2 设计里"默认 Chromium"）：默认登录浏览器 = 自动检测到的系统浏览器（macOS/Linux：chrome → msedge；Windows：msedge → chrome；本地路径检测，与 Playwright channel 解析的位置一致，不联网）。检测不到时：交互终端提示安装或明确同意后才下载 Chromium（默认回答 N），非交互直接报错；`--browser chromium` 仍可显式使用（保留 30 分钟超时与失败分类）。`doctor` 的 `login-browser` 改为报告检测结果（仅没有系统浏览器时 WARN）。
- 保护旧登录：`run_login` 登录前备份 `storage_state.json`，之后校验 SDK 的必需 Cookie（`SID`、`__Secure-1PSIDTS`，名称+非空）；不齐全 / 退出码非 0 / Ctrl-C → 恢复备份（首次登录则删除不完整文件），提示"原有登录状态保持不变"。崩溃遗留的备份下次启动时自动恢复。不打印、不记录 Cookie 值。
- 闪退根因（源码推断，未实测）与"复用默认浏览器"评估见 [LOGIN_EVALUATION.md](LOGIN_EVALUATION.md)：SDK 在见到 `SID` 的瞬间抓取并**自己关闭窗口**，此时 `__Secure-1PSIDTS` 常还没下发，且它设计上仍会写盘。
- 测试：重写 `tests/unit/test_login.py`（27 项，全部离线）。未做：真实登录验证；Windows/Linux 检测路径的真机验证。

## V1.2.8：每次登录用全新的隔离 profile（2026-11-12，本地分支 `fix/login-system-browser`，未推送）
- 起因（真机验证，用户确认）：V1.2.7 的"候选 + 联网补全 3 次 + 同 profile 再捕获"在真机上**全部无效**——有次级绑定时也补不出 `__Secure-1PSIDTS`，再捕获仍是同样的 cookie 名。用户把旧 `browser_profile` 改名挪开、让 SDK 用全新空 profile 登录后，**一次成功**，无 PSIDTS 警告，识别出账号。
- 更正：V1.2.7 记录的"真机只有 5 个 cookie、缺次级绑定"是误读——日志里的 `Found cookies` 列表被 `...` 截断；用户第一次失败写下的文件有 **26 个 cookie，含 `OSID`、`SAPISID`、`LSID`**，只缺 `__Secure-1PSIDTS`。
- 根因（见 [LOGIN_EVALUATION.md](LOGIN_EVALUATION.md) §2）：旧持久化 profile 里已有上次的 Google 会话，SDK 一看到 `SID` 就抓取并关窗，Google 尚未补发 PSIDTS；全新 profile 迫使用户走完整登录，Google 补发全套。
- 实现：`ProfileSwap`——登录前把 `browser_profile` 改名为 `browser_profile.bili2nb-old`（不删），成功校验后删除；失败/关窗/Ctrl-C 恢复旧目录并沿用 `StorageGuard` 恢复 `storage_state.json`；崩溃遗留的 `.bili2nb-old`：当前 profile 不存在或磁盘上无完整登录则恢复，否则删除。只动这两个名字，必须是真实目录（非符号链接）且解析后直接位于 profile 目录内；用户手改的 `browser_profile.old` 等绝不触碰。**删除**了无效的补全与再捕获逻辑（保留 PSIDTS 校验与 `StorageGuard`）。
- 测试：`test_login.py` 41 项（新 profile 成功后删旧、失败/关窗/Ctrl-C 恢复、崩溃遗留三种情形、不碰非我们命名的目录、符号链接与路径逃逸拒绝、输出无 cookie 值），全套离线。
- 未真实验证：按此代码路径的完整登录（真机验证的是手动改名后的登录）；Windows/Linux。

## Agent-Ready 收尾（2026-12-09，本地分支 `fix/login-system-browser`，基线 `6ac8e6a`，未推送）
- 审查结论：转换、幂等、断点续传、错误码、`--json` 已具备；缺口是 ① 同一视频没有跨进程互斥（两个调度同时跑会互相写缓存/任务库）；② SIGTERM/SIGHUP 不走中断路径（`systemd stop`、SSH 断线直接死）；③ 失败 JSON 没有 `exit_code`/`retryable`，Agent 要自己查表；④ 上传慢/失败后没有"只读列出完整路径"的接口，Agent 要猜缓存目录；⑤ 没有只读的云端核对；⑥ 中断分支没带手动上传文件清单。
- 新增（只做必要的，不碰既有流程）：
  - `locking.py`：每个视频一把 OS 文件锁（flock / msvcrt），`--wait SECONDS` 排队；`convert`/`prepare`/`run`/`import`/`retry` 取锁，退出码 29 `BUSY`（可重试），JSON 含持有者 `pid/command`。`retry` 按任务的视频取锁。
  - `cli.py`：SIGTERM/SIGHUP/SIGBREAK 映射为 `KeyboardInterrupt`（命令结束后恢复处理器），复用既有 INTERRUPTED(130)；失败 JSON 增加 `exit_code`、`retryable`（`errors.RETRYABLE_BY_AGENT`）；新命令 `artifacts`（离线只读，退出码 31 `NO_ARTIFACTS`）与 `verify`（只读一次来源列表，22/23/21/30）。
  - `importer.py`：中断/失败附加 `upload_files`（逐 P 文件的绝对路径）。
  - 文档：`docs/AGENT_GUIDE.md`；README 中英的退出码表与"给 Agent 使用"。
- 取舍（未做）：不加 `--notebook` 形式的核对（无任务记录时无法判断期望来源，易误报）；不内置浏览器自动化；不做 MCP/GUI/Web；不做 VPS 部署；不处理 `SIGKILL` 后工作目录残留（锁自动释放，半成品下次运行按既有逻辑重做）。
- 测试：新增 `tests/unit/test_agent_ready.py`（32 项）；改 `test_audio_pipeline` 里一处失败 JSON 的期望（新增两个字段）；`conftest` 增加隔离锁目录的 autouse 夹具。
- 真实 CLI 进程验证（macOS）：空目录 `artifacts` → 31；另一进程持锁时 `convert` → 29，`--wait 1` 超时 → 29。
- 未验证：真实 NotebookLM 上的 `verify`、Windows 锁、真实 Linux VPS、`SIGKILL` 残留、Browser Skill 上传整条流程。

## PR #2 合并前修复 + 自动上传改为可选组件（2026-12-09，分支 `fix/login-system-browser`，推送到 PR #2；**不合并 main**）
- **先纠正我之前的一个错误判断**：我曾说仓库没有 CI；实际 `.github/workflows/ci.yml` 一直存在，PR #2 的第 30 次运行有 5 个 `test` 作业失败。已读取日志并逐项修复：帮助文本里混入 ANSI 转义（typer 在 CI 里强制彩色，`conftest` 加了纯文本宽帮助夹具）、`install.sh` 里 dash 对特殊内建 `:` 重定向失败会直接退出、shellcheck 与反引号、PDF 字体测试依赖宿主机字体、PowerShell 内核检查在 Linux 上误跑、Windows 无 `SIGHUP`、cp1252 默认解码与 `None` 文本头。
- 产品缺陷（均带回归测试）：`verify` 对单 P 只传了音频的任务误报成功 → 单 P 任务期望「音频 + PDF」；`artifacts` 累计产物与所选分 P 不一致 → 新增 `--part`（URL 里的 `?p=` 同样生效），`parts`/`upload_files`/`merged_files` 随选择变化；`clean --yes` 并发安全 → 逐视频取锁并在持锁后复查任务状态；`av`/`BV` 锁标识 → 统一成规范 BV（`canonical_video_id`）；`setup --json` 仍可能交互 → 永远不提问；`AGENT_GUIDE` 的 `run` 自动上传示例补 `--upload`。
- **定位调整**：默认安装只含转换/合并/产物管理依赖；notebooklm-py（固定 0.8.6）与 Playwright 移到 `[upload]` extra；SDK 只在需要时懒导入（`upload_support.py`，AST 测试禁止顶层导入）；新增退出码 32 `UPLOAD_COMPONENT_MISSING`；`doctor` / `setup` 在没有上传组件时不检查/不问登录；安装脚本新增 `--with-upload` / `-WithUpload`；`uv.lock` 与许可证清单同步。
- **CI**：`test` / `chromium-launch` / `negative-control` 用 `uv sync --extra upload`；新增 `core-only` 作业（Ubuntu 3.11、Windows 3.12：不带 extra、先断言上传模块不可导入、再跑核心测试与 `ci_smoke.py --core-only`）；`tool install` 与 README 安装块覆盖核心与 `[upload]`。
- 取舍：保留所有现有上传能力与测试，只改"默认装不装"；没有新增无关功能；没有跳过、放宽任何已有测试（唯一的测试环境差异：本机私有目录 `local-workspace/`（git 排除）加入文档路径检查的 `SKIP_DIRS`，它从不进入 CI）。

