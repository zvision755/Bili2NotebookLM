# 登录方案评估（V1.2.6）

> 范围：`bili2nb setup` / `bili2nb auth login` 用哪个浏览器、登录失败如何不破坏已有登录。依据是对 notebooklm-py **0.8.6** 源码（`_browser/browser_capture.py`、`_auth/cookie_policy.py`）的阅读；**没有做任何真实 Google 登录**，所以"根因"是源码推断，不是实测结论。

## 1. 事件（用户在 macOS 上的真实首次登录）

1. Playwright Chromium 下载在该网络下 0% 断开（已知问题）→ 询问改用 Chrome → 回答 Y。
2. 工具打开 SDK 的**独立持久化 profile**（`~/.notebooklm/profiles/default/browser_profile`）里的 Chrome，该 profile 没有任何登录状态。
3. 用户点击登录后浏览器"闪退"；SDK 仍然保存了不完整的 Cookie：`Saved the captured session, but it has no usable __Secure-1PSIDTS`。
4. 预检 NotebookLM 报 `AUTH_REQUIRED (RequiredCookieValidationError)`；**原先可用的 `storage_state.json` 被覆盖**。

## 2. C：SDK 是怎么登录的，"闪退"最可能是什么

SDK 登录实现（`run_browser_capture`）：

- `playwright.chromium.launch_persistent_context(user_data_dir=<profile>/browser_profile, channel="chrome"|"msedge", headless=False, args=["--disable-blink-features=AutomationControlled", "--password-store=basic"], ignore_default_args=["--enable-automation"])`。即：用 Playwright 控制一个**独立 profile** 的系统 Chrome，隐藏自动化标志，不是用户日常的 profile。
- 判定"登录完成"的条件只有：页面落在 NotebookLM 主机 **并且** 该 URL 的 Cookie 里有 `SID`（有意不要求 PSIDTS，注释里写的是"Passive login navigations can withhold PSIDTS despite SID"）。
- 一旦满足就立刻抓取 Cookie、过滤、尝试一次内存里的 `__Secure-1PSIDTS` 修复（`heal_captured_state`，需联网 RotateCookies）。**修复失败也照样写盘**（只打 warning）——这是设计：之后由磁盘恢复路径重试。写盘用 `replace_captured_profile`，**整份替换**原文件。
- 抓取结束后 `finally: context.close()`，**窗口由 SDK 自己关闭**。
- 浏览器在登录途中被用户/系统关掉：SDK 捕获 `TargetClosed`，打印 "browser window was closed during login" 并 exit 1，此时一般不写盘。

**结论（推断，未实测）：**

1. 用户看到的"闪退"最可能是**SDK 在检测到 `SID` 的那一刻自己抓取并关闭窗口**，不是 Chrome 崩溃。Google 登录流程里 `SID` 先于 `__Secure-1PSIDTS` 出现，于是抓到的是**不完整**的 Cookie——与日志（有 SID、没有 1PSIDTS）吻合。
2. 次要候选：Chrome 登录过程中弹出的"登录到 Chrome / 同步"等界面、Google 对自动化浏览器的拦截，也可能让窗口异常关闭；因为没有真实复现，无法排除。
3. 与"已打开的 Chrome 冲突"关系不大：SDK 用的是独立的 `user_data_dir`，不会和日常 Chrome 抢同一个 profile；只有上一次异常退出留下的同 profile 锁才会导致启动失败（SDK 有启动失败分类提示）。

**我们这一层能修的（已做）：**

- 不改 SDK，在它外面加保护：登录前备份 `storage_state.json`；子进程结束后检查必需 Cookie（`SID` 与 `__Secure-1PSIDTS`，取自 SDK 的 `MINIMUM_REQUIRED_COOKIES`，导入失败时用同一字面值兜底；**只比较 Cookie 名与"值非空"，从不打印或记录值**）；不齐全、退出码非 0、Ctrl-C 都**恢复备份**（首次登录则删除不完整文件），并明确提示"登录没有完成，原有登录状态保持不变"以及重试方法（先退出所有 Chrome / Edge 窗口、登录后等 NotebookLM 首页完整显示）。崩溃遗留的备份在下次登录开始时自动恢复。
- 不再默认下载 Chromium，避免用户遇到"下载失败 → 回退"的链路。

**修不了的（如实记录）：**

- SDK "SID 一出现就抓取并关窗"的时机在 SDK 内部，我们不改。若 Google 在该时刻尚未下发 `__Secure-1PSIDTS`，这次登录就会被判为未完成。此时 profile 里已保留 Google 会话，**重试通常会更快完成**（推测，需要用户在真实机器上验证）。
- 是否存在 Google 对自动化 Chrome 的额外拦截，需要真实登录才能确认。

### 2.1 SDK 的 `__Secure-1PSIDTS` 补全（heal）到底怎么触发（0.8.6 源码，真机失败后补充）

真机日志：`Found cookies: OTZ, SID, __Secure-1PSID, __Secure-3PSID, HSID`（仅 5 个），SDK 说"下一条命令会从磁盘重试补全"。源码结论：

- heal 不是浏览器行为，而是**一次** `POST https://accounts.google.com/RotateCookies`（`_recover_psidts_inline`），用已保存的 cookie 去换 `__Secure-1PSIDTS`。登录当时先在内存里试一次（`recover_psidts_in_memory`），失败仍写盘；之后任何会取 token 的命令（`notebooklm auth refresh` → `fetch_tokens` → `load_with_recovery`）会再试一次磁盘版。
- 前提（全部满足才会发请求）：存在 `SID`；没有可路由的 PSIDTS；**次级绑定齐全：`OSID`，或 `APISID`+`SAPISID`**；跨进程锁与节流可用。不需要先访问 NotebookLM 页面，但需要联网访问 accounts.google.com。
- **真机那 5 个 cookie 既没有 `OSID` 也没有 `APISID/SAPISID`**，所以 heal 在发请求之前就会放弃——"之后靠 heal 补"对这份状态**不会成功**，再多重试也没用。次级绑定 cookie 要等浏览器在登录流程后段/应用主机上才会下发，而 SDK 在刚看到 `SID` 时就抓取，之后只做两次 `goto(wait_until="commit")` 就导出，没有再等。
- 所以 SDK 的"重试 heal"只适用于"有绑定、缺 PSIDTS"的状态。

我们这层的处理（`auth.run_login`）：SDK 保存的状态只算候选；①有绑定缺 PSIDTS → 联网执行 `notebooklm auth refresh --quiet`（最多 3 次、间隔 5 秒、总时长 ≤ 60 秒，输出被丢弃，只打印"正在补全登录凭据…"）；②没有绑定 → 不做无意义的 heal，改为用**同一个浏览器 profile 再跑一次 SDK 登录**（最多 1 次；持久化 profile 里保留着 Google 会话，SDK 对"已登录的 profile"有专门的快速路径，且第一次捕获之后浏览器又访问过应用主机，能下发的 cookie 更多——这是**推断，未实测**）；③仍不齐全才恢复旧登录。浏览器被关闭/超时（退出码非 0）不重试。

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

- 在真实 macOS / Windows 上用系统 Chrome / Edge 完成一次完整登录（需要用户手动做）。
- 上述"SDK 自己关窗导致闪退"的推断。
- 无系统浏览器的干净机器上的提示流程（离线测试覆盖了逻辑，没有真实机器）。
- Windows 检测路径（LOCALAPPDATA / ProgramFiles / ProgramFiles(x86)）和 Linux 的 `/opt/...` 路径与 Playwright 的 channel 解析一致，但未在真实 Windows / Linux 上跑过。
