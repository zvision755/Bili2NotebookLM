# 登录方案评估（V1.2.6 → V1.2.8）

> 范围：`bili2nb setup` / `bili2nb auth login` 用哪个浏览器、登录失败如何不破坏已有登录、闪退的根因。依据是对 notebooklm-py **0.8.6** 源码（`_browser/browser_capture.py`、`_auth/cookie_policy.py`）的阅读，以及用户在真实 Mac 上的验证（§2）。开发会话本身没有做过任何真实 Google 登录。

## 1. 事件（用户在 macOS 上的真实首次登录）

1. Playwright Chromium 下载在该网络下 0% 断开（已知问题）→ 询问改用 Chrome → 回答 Y。
2. 工具打开 SDK 的**独立持久化 profile**（`~/.notebooklm/profiles/default/browser_profile`）里的 Chrome，该 profile 没有任何登录状态。
3. 用户点击登录后浏览器"闪退"；SDK 仍然保存了不完整的 Cookie：`Saved the captured session, but it has no usable __Secure-1PSIDTS`。
4. 预检 NotebookLM 报 `AUTH_REQUIRED (RequiredCookieValidationError)`；**原先可用的 `storage_state.json` 被覆盖**。

## 2. C：SDK 是怎么登录的，"闪退"的真实根因

SDK 登录实现（`run_browser_capture`，0.8.6）：

- `playwright.chromium.launch_persistent_context(user_data_dir=<profile>/browser_profile, channel="chrome"|"msedge", headless=False, args=["--disable-blink-features=AutomationControlled", "--password-store=basic"], ignore_default_args=["--enable-automation"])`：用 Playwright 控制一个**独立 profile** 的系统 Chrome，不是用户日常 profile。
- 判定"登录完成"：页面落在 NotebookLM 主机**并且**该 URL 的 Cookie 里有 `SID`（有意不要求 PSIDTS）。满足就立刻抓取 Cookie，尝试一次内存里的 `__Secure-1PSIDTS` 修复；**修复失败也写盘**（只打 warning），整份替换原 `storage_state.json`；然后 `context.close()`，窗口由 SDK 自己关闭。
- 浏览器在登录途中被关：捕获 `TargetClosed`，提示窗口被关并 exit 1，一般不写盘。

**真机证据与根因（用户在真实 Mac 上验证，只记录现象与 cookie 名，不含任何值或账号）**

- 第一次失败：窗口几秒就自己关闭，`Saved the captured session, but it has no usable __Secure-1PSIDTS`，随后预检 `AUTH_REQUIRED`。日志里的 `Found cookies: [...]` 列表被 `...` 截断，起初被误读成"只有 5 个 cookie"；**实际用户第一次失败写下的文件有 26 个 cookie，包含 `OSID`、`SAPISID`、`LSID`**，只是缺 `__Secure-1PSIDTS`。
- 因此上一版文档中"真机状态缺次级绑定，所以 heal 不会发请求"的推断**是错的**，已更正。
- 我们做过的补救在真机上**全部无效**：有次级绑定时联网补全（`notebooklm auth refresh`）补不出 PSIDTS；用同一个 profile 再捕获一次，仍是同样的 cookie 名。
- 有效的做法：把旧的隔离 profile 改名挪开，让 SDK 用**全新的空 profile** 登录；用户在弹出的窗口里走完整登录，**一次成功**，没有任何 PSIDTS 警告，`Authentication saved` 并识别出账号。
- 结论：旧的持久化 profile 里已经留着上一次的 Google 会话，SDK 打开页面就看到 `SID`，几秒内抓取并关窗，此时 Google 还没补发 `__Secure-1PSIDTS`；全新 profile 迫使用户走完整登录，Google 会补发全套 cookie。（这是对现象的解释，成因细节在 Google 一侧，无法进一步验证。）

**我们这一层的处理（`auth.run_login`，V1.2.8）**

1. 每次登录前先备份 `storage_state.json`；把现有 `browser_profile` **改名**为 `browser_profile.bili2nb-old`（不删除），让 SDK 用全新 profile 登录。
2. 登录后校验必需 Cookie（`SID` 与 `__Secure-1PSIDTS`，取自 SDK 的 `MINIMUM_REQUIRED_COOKIES`；只比对名称与"值非空"，从不打印值）。
3. 通过 → 删除 `.bili2nb-old` 与备份。不通过、退出码非 0（窗口被关/超时）、Ctrl-C → 删除半成品 profile、把旧目录改名恢复、恢复旧 `storage_state.json`，并提示"登录没有完成，原有登录状态保持不变；请重新运行，登录页出现后请完成登录并等待首页完整显示"。
4. 崩溃遗留：下次登录开始时，若发现 `.bili2nb-old`：当前 `browser_profile` 不存在、或磁盘上没有完整登录 → 把它恢复回来；否则（上次其实登录完成了）直接删除。
5. 安全边界：只会改名/删除 `browser_profile` 与 `browser_profile.bili2nb-old` 这两个名字；二者必须是真实目录（不是符号链接）、且解析后直接位于 profile 目录内，否则拒绝并不改动任何东西。用户手动改名留下的 `browser_profile.old` 等其他目录**绝不触碰**（可由用户自行删除）。

**已删除的无效逻辑：** "SDK 保存的状态当候选 → 联网补全 3 次"与"同一 profile 再捕获一次"。依据：真机日志证明两者都补不出 PSIDTS；保留只会多一次联网请求和更长的等待。

## 3. D：直接复用用户已登录的默认浏览器（仅调研，未实现）

| 方案 | 做法 | 风险 / 限制 |
|---|---|---|
| `--browser-cookies`（SDK 内置） | 用 `rookiepy`/`browser-cookie3` 直接读浏览器的 Cookie 库 | 需要额外依赖（当前环境没有，本分支不安装、不加进 `pyproject`）。**隐私面最大**：会读到浏览器里全部 Google Cookie。macOS 首次读取会弹钥匙串授权（"Chrome Safe Storage"）。Chrome 127+ 在 Windows 引入 App-Bound Encryption，第三方进程读到的往往是读不出/不完整的 Cookie。Chrome 运行中数据库可能被锁。 |
| 连接已运行的默认 Chrome（CDP，SDK 的 `--cdp-url`） | 让用户日常 Chrome 打开远程调试端口，SDK 附加上去 | Chrome 136+ 对**默认 user-data-dir 禁用**远程调试端口，必须另用独立 profile，那就等于重新登录；需要用户改启动参数，暴露本地调试端口（任何本机进程可控制浏览器）。 |
| 现方案：系统浏览器 + SDK 独立 profile（推荐） | Playwright 用系统 Chrome/Edge 打开独立 profile，用户在窗口里登录一次 | 需要用户登录一次（之后不再需要）；不读取日常 profile、不读 Cookie 库、无需额外依赖和下载；风险见第 2 节（捕获时机、Google 对自动化的拦截）。 |

**推荐：** 保持"系统浏览器 + 独立 profile + 失败不覆盖旧登录"。**不推荐**实现 `--browser-cookies`：隐私面大、各平台加密/授权问题多、需要新增依赖，而收益只是省一次登录。最终取舍交给用户决定；若用户想要，也应作为显式 opt-in，并另行评估依赖许可与卸载。

## 4. 浏览器扩展方案（接口建议，仅文档，未实现）

设想：用户已在自己的 Chrome 里登录 Google，扩展直接读取所需 cookie 并交给 CLI，登录这一步可以跳过。该方案绕开 §3 里的 Cookie 库解密问题（App-Bound Encryption、钥匙串弹窗），因为读取发生在浏览器内部。

**扩展侧**
- 权限：`cookies`，加上最小的 host 权限（只要 `https://notebooklm.google.com/*` 与 `https://*.google.com/*` 这类 SDK 需要的域；不要 `<all_urls>`）。`chrome.cookies.getAll({domain})` 可读到 HttpOnly cookie。
- 只导出必需集合，不导出全部 Google cookie：至少 `SID`、`__Secure-1PSIDTS`，以及 SDK 的次级绑定（`OSID`，或 `APISID`+`SAPISID`+`LSID`）与 SDK 域名白名单内的相关项。在界面上列出将导出的 cookie **名称**并要求用户点击确认；绝不展示或记录值。
- 输出格式用 Playwright `storage_state` 形态：`{"cookies":[{name, value, domain, path, expires, httpOnly, secure, sameSite}], "origins":[]}`，这与 SDK `auth import-cookies` 接受的格式一致。字段映射：`expirationDate`（秒，浮点）→ `expires`；`sameSite` 的 `no_restriction/lax/strict/unspecified` → `None/Lax/Strict/Lax`；session cookie 用 `-1`。

**把状态交给 CLI 的三个候选**

| 候选 | 做法 | 优点 | 风险 / 代价 |
|---|---|---|---|
| 1. 导出文件 + `bili2nb auth import-state <file>` | 扩展让用户保存一个 JSON，用户再运行命令导入 | 最简单，无常驻组件，不开端口，不需要安装宿主清单 | cookie 会落到下载目录：导入后应**立即删除源文件**（提示并默认删除），文件权限无法在浏览器侧控制；用户多一步手动操作 |
| 2. Native messaging | 扩展 `chrome.runtime.connectNative`，CLI 提供一个宿主程序（读 stdin 的 JSON，写入 `storage_state.json`） | 无网络端口；浏览器保证只有 manifest 里 `allowed_origins` 列出的扩展 ID 能调用 | 每个系统要注册宿主清单（macOS/Linux：`NativeMessagingHosts/*.json`；Windows：注册表键），安装器要处理；Chrome/Edge 路径不同；需要稳定的扩展 ID |
| 3. 仅监听 127.0.0.1 的一次性 token 接收端 | CLI 启动临时 HTTP 服务（只绑 127.0.0.1、随机端口），打印/显示一次性 token；扩展带 token POST | 不需要宿主清单；体验接近"点一下" | 本机其他进程也能连端口：必须一次性 token、短 TTL（如 120 秒）、收到一次即关闭、校验 `Origin: chrome-extension://<id>`、限制请求体大小、不监听 0.0.0.0；token 不能进日志；有端口被占用/防火墙提示的边缘情况 |

**建议：** 先做 1（成本最低、无常驻攻击面），作为所有方案的公共入口；若要"一键"体验再加 2（比 3 的攻击面小）。3 只在无法使用 native messaging 时考虑。三者都落到同一个 CLI 入口 `bili2nb auth import-state`，宿主程序/接收端只是它的另一种输入方式。

**CLI 侧复用点（已有代码，无需新增依赖）**
- 校验：`bili2nb.notebook.auth.missing_cookies(path)` 与 `required_cookies()`（取自 SDK 的 `MINIMUM_REQUIRED_COOKIES`）。导入前对**待导入内容**先校验，不齐就拒绝、不动现有文件。
- 保护：`auth.StorageGuard` 的"备份 → 写入 → 校验 → 失败恢复"。`import-state` 可以直接用它包住写入。
- 写入：优先调用 SDK 现成的 `notebooklm auth import-cookies`（原子写入、600 权限、做域名过滤），再走上面的校验；不要自己手写另一套落盘逻辑。
- 路径：`auth.storage_path()`（与 `doctor` 一致，遵守 `NOTEBOOKLM_PROFILE`）。
- 导入后：`notebooklm auth check --test`（联网探测）确认可用；`__Secure-1PSIDTS` 会轮换，SDK 的 keepalive/恢复路径会在后续命令里处理。

**需要在真实环境里先验证的点**
- 扩展读取到的 `__Secure-1PSIDTS` 是否总是在用户刚登录后就可用；
- 导入后 SDK 的 `auth check --test` 是否通过，是否需要先访问一次 NotebookLM 页面生成 `OSID` 等产品绑定 cookie；
- 扩展在 Edge、Chrome（及 Chrome 的多 profile/多账号）下选哪个账号导出；
- 上架/侧载方式与扩展 ID 的稳定性（影响 native messaging 的 `allowed_origins` 和接收端的 `Origin` 校验）。

## 5. 未真实验证

- **全新 profile 登录流程本身**（V1.2.8：每次登录换新 profile、失败恢复旧 profile）还没有在真机上按这个代码路径跑过；真机验证过的是"手动把旧 profile 改名后登录一次成功"这件事。
- 崩溃遗留恢复、符号链接/路径异常拒绝只有离线测试，没有真机演练。
- 无系统浏览器的干净机器上的提示流程（离线测试覆盖了逻辑，没有真实机器）。
- Windows 检测路径（LOCALAPPDATA / ProgramFiles / ProgramFiles(x86)）和 Linux 的 `/opt/...` 路径与 Playwright 的 channel 解析一致，但未在真实 Windows / Linux 上跑过；Windows 上 Edge 的 profile 行为同样未验证。
