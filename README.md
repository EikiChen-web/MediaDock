# MediaDock

MediaDock 是面向 Windows 10/11 的现代桌面媒体下载器。它使用 PySide6 + QML 提供中文界面，通过 `QProcess` 调用用户本机的 yt-dlp、FFmpeg/ffprobe 和 Deno。

> 支持 yt-dlp 当前可解析的站点，重点适配 YouTube 和 Bilibili。站点规则变化可能影响可用性。

![MediaDock 主界面](docs/interface.png)

## 功能概览

- 重点适配 YouTube、YouTube Music、Bilibili 与 b23.tv，其他链接进入通用站点策略。
- YouTube 默认走 `http://127.0.0.1:7897` 并读取 Firefox Cookie；代理离线时任务进入“等待网络”。
- Bilibili 默认明确传入 `--proxy ""` 强制直连，默认不读取 Cookie，不受 YouTube 代理关闭影响。
- 通过 yt-dlp 异步分析单视频、播放列表、合集或频道，显示标题、作者、时长、缩略图和最高分辨率。
- YouTube 的 `watch`、`youtu.be` 或 Music 链接即使带有 `list`，也默认只下载当前视频并传入 `--no-playlist`；用户可明确选择整表，RD Mix 会显示大列表警告。
- 支持原始最高、4K/2K/1080p/720p 上限、仅音频和自定义格式。
- 支持 MKV、MP4、WebM、M4A、MP3；默认 MKV，优先合并/remux，不暗中重编码高画质视频。
- 机器可解析进度、播放列表条目、分片、合并阶段、速度、大小和 ETA。
- 队列支持暂停、恢复、取消、重试、清理列表和重启恢复。
- 每个平台使用独立 archive 文件，防止重复下载成功项目。
- 深色/浅色/跟随系统主题、Windows 缩放、系统通知、下载时保持唤醒、折叠日志、日志脱敏和中文错误提示。
- “设置 → 工具与更新”异步显示 yt-dlp、FFmpeg/ffprobe、Deno 的完整路径、版本、安装来源和 WinGet 发布版本。

## 系统要求

- Windows 10 或 Windows 11（x64）
- 项目本地 CPython 3.12 x64（仅开发运行需要，位于 `.runtime\python`）
- 项目本地 yt-dlp、FFmpeg/ffprobe 与 Deno（开发环境位于 `tools`）

第一版 exe 不内置上述媒体工具。普通发行版仍可使用用户配置的绝对路径或搜索 PATH；由 `scripts\dev_shell.ps1` 启动的开发环境会优先使用项目 `tools` 目录。缺失工具、代理端口未监听或下载目录不可写时，应用会显示具体提示，不会崩溃。

## 工具与更新

“设置 → 工具与更新”使用独立后台服务和 `QProcess` 参数数组进行检测。安装来源识别会同时核对当前实际可执行文件（包括 WinGet Links 的真实目标）与精确包 ID：

| 工具 | WinGet 包 ID |
|---|---|
| yt-dlp | `yt-dlp.yt-dlp` |
| FFmpeg / ffprobe | `Gyan.FFmpeg` |
| Deno | `DenoLand.Deno` |

本版自动更新范围有意保持保守：

- 项目本地二进制显示为“项目本地工具”，只检测版本，绝不调用 WinGet。
- 只有确认当前正在使用的程序来自对应 WinGet 包时，“更新”按钮才可用。
- 对 Windows 系统共享工具执行更新前，界面明确提示：“这是 Windows 系统共享工具。升级可能影响其他应用和开发项目。”
- 更新命令固定为 `winget upgrade -e --id <精确包 ID>`，不会使用 `upgrade --all`、`--ignore-security-hash`，也不会静默申请管理员权限。
- standalone、pip 和自定义路径会显示版本与友好说明，但不会被 MediaDock 自动覆盖；请使用其原安装方式更新。
- 更新后立即重新运行版本命令；FFmpeg 还会同时验证 `ffmpeg`、`ffprobe` 及二者目录一致性。
- 分析、下载、合并或进程仍在停止时禁止更新媒体组件；MediaDock 不会终止用户自行启动的同名进程。
- WinGet 的“找不到可用的升级”属于正常的“已是最新”，不是更新失败。

启动检查默认开启，自动安装默认关闭。工具检查和更新日志均异步显示并经过 Cookie、Authorization、代理凭据、令牌及签名媒体 URL 脱敏。

可在隔离开发 shell 中检查实际解析路径和版本：

```powershell
.\scripts\dev_shell.ps1
Get-Command python, yt-dlp, ffmpeg, ffprobe, deno | Select-Object Name, Source
python --version
yt-dlp --version
ffmpeg -version
ffprobe -version
deno --version
```

## 安装开发环境

开发环境不会使用 WindowsApps、系统 Python、Codex Runtime 或其他项目的 Python。经 SHA-256 验证的 CPython 3.12 x64 standalone runtime 先解压到 `.runtime\python`；当前精确来源和校验值记录在 `tools\manifest.json`。

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install.ps1
```

安装脚本只接受 `.runtime\python\python.exe` 作为 bootstrap。若旧 `.venv` 存在且 `.venv.pre-reinstall` 不存在，脚本先安全重命名旧环境，再创建新 `.venv`；它始终通过 `.venv\Scripts\python.exe -m pip` 安装 PySide6、pytest、Nuitka 和 editable MediaDock。脚本不会删除旧环境。

## 开发运行

```powershell
.\scripts\dev_shell.ps1
.\scripts\run_dev.ps1
```

`dev_shell.ps1` 仅修改当前 PowerShell 进程及其子进程；关闭该 shell 后所有变量和 PATH 前缀自动消失。它会打印每个数据/缓存变量以及 Python、yt-dlp、FFmpeg/ffprobe、Deno 的实际绝对解析路径。

也可以在已进入隔离 shell 后直接运行：

```powershell
.\.venv\Scripts\python.exe -m mediadock
```

隔离开发环境首次启动默认值：

| 设置 | 默认值 |
|---|---|
| 下载目录 | `.data\downloads` |
| YouTube 代理 | `http://127.0.0.1:7897` |
| YouTube Cookie | Firefox |
| Bilibili 路由 | 强制直连 |
| 画质 / 容器 | 原始最高 / MKV |
| 请求间隔 | 8–15 秒（另有 `--sleep-requests 2`） |
| 同时下载任务 | 1 |
| Archive 去重 | 启用 |

普通发行版不设置 `MEDIADOCK_DATA_DIR`，因此仍保留原有 `%LOCALAPPDATA%\MediaDock` 数据路径和 `G:\YouTube` 首次下载目录行为。

## 网络路由

### YouTube

默认使用本地代理 `http://127.0.0.1:7897`。程序只测试所配置代理端口能否连接，不会为后台代理检测访问未知第三方服务。代理不可用时：

- YouTube 分析不会进入长时间超时；
- YouTube 下载任务显示“等待网络”；
- Bilibili 与其他可直连任务仍会继续调度；
- 用户可对单次 YouTube 任务勾选“强制直连”。

设置页提供显式的“YouTube 连通性测试”，只有用户点击后才调用 yt-dlp 访问测试视频。

### Bilibili

Bilibili 下载和分析默认使用 `--proxy ""` 绕过环境代理。关闭“Bilibili 强制直连”后恢复 yt-dlp 自动网络策略；普通公开内容默认不读取 Cookie，大会员、登录内容或更高画质可在“设置 → Cookie”中为 Bilibili 单独启用 Firefox、Edge、Chrome 或 cookies.txt。

### 通用站点

默认是自动路由。用户可为本次任务选择直连或代理，MediaDock 会把该域名的选择保存在站点规则/设置中。通用支持范围取决于当前安装的 yt-dlp。

## Cookie 使用与 Chrome 限制

推荐 YouTube 使用 Firefox：

1. 在 Firefox 中正常登录目标站点。
2. 完全保存并关闭敏感页面。
3. 在 MediaDock 的 Cookie 设置中选择 Firefox。
4. yt-dlp 会在本机读取浏览器 Cookie；MediaDock 不复制或上传 Cookie 内容。

Windows Chrome 可能因为 App-Bound Encryption 导致 yt-dlp 无法通过 DPAPI 解密。如果出现 `Failed to decrypt with DPAPI`，界面会显示：

> 当前 Chrome Cookie 无法由 yt-dlp 解密，请改用 Firefox 或手动导入 cookies.txt。

若出现 `Unable to copy Chrome cookie database`，请完全退出 Chrome 后重试。Cookie 文件请保存在用户私有目录，不要放入项目仓库；`cookies*.txt` 已被 `.gitignore` 忽略。

## 数据和安全

- 设置：`%LOCALAPPDATA%\MediaDock\settings.json`
- 任务数据库：`%LOCALAPPDATA%\MediaDock\mediadock.db`
- Archive：`%LOCALAPPDATA%\MediaDock\archives\archive_<site>.txt`
- 缩略图缓存：`%LOCALAPPDATA%\MediaDock\cache\thumbnails`

隔离开发 shell 将上述运行状态改到项目内：

| 状态 | 开发路径 |
|---|---|
| 设置 | `.data\settings.json` |
| 任务数据库 | `.data\mediadock.db` |
| Archive | `.data\archives` |
| 缩略图缓存 | `.data\cache\thumbnails` |
| 下载 | `.data\downloads` |
| pip / pycache / Nuitka / pytest / TEMP | `.cache` 对应子目录 |

安全边界：

- QML 不生成 yt-dlp 参数。
- 所有进程以 program + 参数数组启动，不使用 `shell=True`。
- 自定义参数安全分词后独立保存，并拒绝命令执行、批处理/外部配置、额外 URL，以及覆盖代理、Cookie、输出、archive 和机器进度协议的冲突选项。
- 日志会脱敏 Cookie、Authorization、签名参数和完整 googlevideo 媒体地址。
- 缩略图由 Qt 网络层异步加载，10 秒超时、64 MB 磁盘缓存，失败显示占位图。
- 取消默认保留 `.part`；删除队列项不会删除已下载文件。

## 测试

```powershell
.\scripts\dev_shell.ps1
.\.venv\Scripts\python.exe -m pytest -q
```

测试不下载大型视频。QProcess 集成测试使用本地假 yt-dlp，覆盖单视频、播放列表、分析、下载、进度与最终路径；工具更新测试使用 mock QProcess，不会真实更新系统工具。

界面离屏冒烟：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m mediadock --smoke-test
```

## 打包 Windows exe

默认生成单文件 exe：

```powershell
.\scripts\build.ps1
```

生成目录版（调试打包问题更方便）：

```powershell
.\scripts\build.ps1 -Standalone
```

单文件输出路径：`dist\isolated\MediaDock.exe`；`-Standalone` 输出路径：`dist\isolated\main.dist\MediaDock.exe`。打包脚本只使用项目 `.venv`，并把 Nuitka 与 TEMP 缓存写入 `.cache`。它直接读取已跟踪的 ICO，不在正常构建中重写源码资源。打包结果包含 QML、主题、图标和应用资源，但不包含 yt-dlp、FFmpeg 或 Deno。

清理中间文件（默认保留 exe）：

```powershell
.\scripts\clean.ps1
```

连同 `dist` 一起清理：

```powershell
.\scripts\clean.ps1 -IncludeExecutable
```

## 常见错误

| 现象 | MediaDock 提示 / 处理 |
|---|---|
| HTTP 429 / Too Many Requests | 当前出口 IP 被站点限流，请暂停或更换实际出口 IP |
| Sign in to confirm you're not a bot | 检查 Cookie 与代理出口是否一致 |
| Failed to decrypt with DPAPI | 改用 Firefox 或 Cookie 文件 |
| Chrome Cookie 数据库被占用 | 完全退出 Chrome 后重试 |
| googlevideo Read timed out | 检查代理节点到 Google 视频 CDN 的连接 |
| 127.0.0.1 Connection refused | 启动代理或修正端口；YouTube 任务会等待网络 |
| ffmpeg not found | 安装 FFmpeg 或在高级设置中指定位置 |
| No video formats found | 检查账号、地区、Cookie 或站点限制 |
| Video unavailable | 视频可能已删除、私有或地区不可用 |
| Premieres in | 视频尚未开始播放 |

主界面只显示简洁中文解释，折叠日志保留经脱敏的诊断详情。

## 项目结构

```text
src/mediadock/
├─ core/       # 下载/分析命令、QProcess、进度、错误、网络与工具更新策略
├─ models/     # 稳定枚举、设置、任务与工具状态模型
├─ sites/      # YouTube / Bilibili / Generic 适配器
├─ services/   # SQLite、设置、队列、下载协调、诊断、工具更新、日志与缓存
├─ ui/         # QML 后端和 TaskListModel
├─ qml/        # 主界面、组件和主题
└─ resources/  # 图标与国际化结构
tests/         # 核心、持久化、QProcess 与 QML 测试
scripts/       # 安装、运行、打包、清理脚本
```

当前英文翻译目录和稳定持久化枚举已经预留；第一版用户界面默认中文。

## 已知限制

- 站点规则、登录风控和可用格式会随网站与 yt-dlp 版本变化。
- YouTube 的可用性取决于实际代理出口质量；本地端口可连接不代表媒体 CDN 一定畅通。
- Chrome Cookie 解密受浏览器和 Windows 安全机制限制，Firefox/cookies.txt 更可靠。
- 暂停是终止进程后依靠 `.part` 续传，不是对进程做系统级冻结；少数站点不支持断点续传。
- 第一版依赖系统媒体工具，不提供自动安装器或便携工具包；仅对已确认由 WinGet 管理的工具执行一键更新。
- standalone、pip 与自定义路径本版只检测，不自动更新或切换 yt-dlp 发布通道。
- TikTok 当前使用站点级 `--referer https://www.tiktok.com/` 兼容参数；后续项目本地 yt-dlp 版本更新后可移除。
