# MediaDock

MediaDock 是面向 Windows 10/11 x64 的桌面下载器，使用 PySide6 / QML。
当前产品基线为 **0.3.0-beta2 RC8**，BT IPC 为 **3**。视频、普通 HTTP 文件和
BT / 磁力分别使用独立工作区与持久化 Queue，可在各自额度内同时运行。

这是开发源码仓库。候选程序、工具二进制、安装包、数据库、下载内容和原始测试
证据不随源码上传。历史 commit/tag 保留；首次私有仓库上传仍须通过隐私例外审批。

## 三个工作区

| 工作区 | 执行组件 | 行为 |
|---|---|---|
| 视频 | yt-dlp、FFmpeg / ffprobe、Deno | 分析视频/播放列表，选择画质、容器和条目；站点与登录能力取决于工具和实际出口 |
| 普通文件 | 应用管理的 aria2、HTTP 来源与恢复服务 | 校验来源、目标与续传条件，保留 partial；不把停止超时当成停止成功 |
| BT / 磁力 | 独立 BtEngineHost.exe、固定 libtorrent | 先读取 metadata/file tree，再确认文件、目录与创建；预览不开始内容下载 |

每个 Queue 单独调度、暂停、恢复和保留运行名额；工作区切换不会重建运行中的任务。
下载过程、停止确认、工具更新和退出使用既有异步/安全停止链路。

BT Host 与 GUI 解释器隔离。托管 Host 包必须通过 inventory、完整文件集、版本和
SHA256 校验；缺失或不兼容时报告组件错误，HTTP / 视频仍可使用。仅复制 Host EXE
不能组成有效组件。

## 网络与隐私

- 首次 BT 默认 Loopback，公网模式须在 Settings 明确选择并确认。
- Direct 只使用已开放协议；DHT 由用户明确启用，使用受控 bootstrap，torrent
  内嵌 nodes 不作为实际 bootstrap 注入。
- SOCKS5 是 TCP-only；禁用 DHT、PEX、UDP Tracker，不允许代理失败直连回退。
  代理认证、SOCKS UDP、IPv6/uTP 和 web seeds 不在本版支持范围内。
- Loopback 不访问外部 Tracker/peers；private torrent 保持授权 Tracker 与公共
  DHT/PEX/LSD 隔离。未知 Magnet 的额外公共来源遵守逐任务声明/确认边界。
- 原始 torrent、info dictionary、infohash 与 Tracker tiers 保留；不可用 Tracker
  的 runtime 视图不代表所有 Tracker 可用或保证能发现 peers。
- 全局 Tracker 模板只在新任务创建时取快照；刷新来源不追溯修改旧任务。
- 视频与 HTTP 网络策略分别配置。顶栏 HTTP 代理状态不代表 BT 当前出口。
  Cookie/代理认证信息仅留本机；不要放入 Issue、PR、仓库或原始诊断附件。

NETWORK_FIELD_VALIDATION=PARTIAL。源码测试、Loopback fixture 和完整 packaged GUI
验证是不同证据；不据此声称所有公网能力或 RC8 用户真实任务验收通过。

## HTTP 停止和恢复

传输失败、RPC 超时、daemon 生命周期异常与 stop ACK uncertain 分开处理。
“停止状态尚未确认”表示可能仍有活动 writer：工作文件、attempt 与 Queue 名额
继续保留，后台按同一 GID/generation 查询收敛；确认停止后才允许安全恢复或重试。
若仍不确定，保留任务并显示原因，不创建第二个 writer，不清空 partial，不强杀
共享 aria2。恢复还取决于 URL 有效期、HTTP Range 和来源内容是否兼容。

## 数据隔离与重开

产品支持进程环境变量 MEDIADOCK_DATA_DIR；未设置时使用
%LOCALAPPDATA%\MediaDock。设置、mediadock.db、cache、archive 等留在该数据根，
下载内容与 BT resume/partial 使用任务选定目录。

测试使用独立数据根，正常关闭后通过**同一启动入口**重开；不删除数据来测试
持久化，不启动用户历史任务。scripts/dev_shell.ps1 为开发进程设置项目内 .data
和 .cache，仅影响当前进程及子进程。

已有 RC8 BOT TEST 安装器的 START/快捷方式使用固定独立数据根；安装版和便携版
各自隔离。直接运行 EXE 绕过该启动器，使用产品普通默认根。
详见 [冻结安装器说明](packaging/rc8-bottest/README-BOT-TEST.md)。
本轮只整理源码，不重新安装、运行或重建候选。

## 源码开发与构建入口

详见 [Windows 源码构建说明](docs/windows-source-build.md)：

- tools/manifest.json：本地 CPython / 媒体工具的固定来源、版本、SHA 和许可元数据。
- scripts/install.ps1：开发环境 bootstrap，依赖已准备的项目 runtime；不自动
  提供完整干净机器安装链路，不是产品安装器。
- scripts/run_dev.ps1、scripts/dev_shell.ps1：开发 GUI 与进程级数据隔离。
- scripts/build.ps1：GUI Nuitka 入口；GUI-only 输出不等于完整工具/Host 候选。
- scripts/build_bt_host.py、scripts/build_bt_candidate.py：独立 Host 和候选构建，
  需要固定 native ABI、工具、分支/基线与新输出根。
- packaging/rc8-bottest：明确审查纳入的安装器源码与配置；仍绑定冻结输入，
  不是从干净克隆即可执行的通用打包流水线。

当前 PySide6 固定为 6.11.1，Host libtorrent 固定为 2.1.1；本轮没有升级依赖。
开发依赖范围、编译器与独立 notice 输入仍未形成完整可复现锁。
不得把既有候选 PASS 扩大成干净 checkout 构建或云 CI PASS。

## 工具解析与更新

媒体组件优先按用户显式路径、应用 bundled、用户本地、项目本地、系统 PATH 解析；
FFmpeg / ffprobe 必须来自同一来源目录。aria2 只接受应用管理的来源，不接受任意
用户 EXE 或系统 PATH fallback。BT Host 另走完整 sidecar 校验。

组件管理区分 bundled/user-local/project-local/WinGet 等来源，采用对应更新服务。
更新受分析、传输与停止确认 gate 约束；冻结候选测试期间不要更新组件。
启动更新元数据检查不等于自动安装，也不等于网络下载任务已授权。
详情见 [本地工具布局](tools/README.md)。

## 测试与协作

.github 提供四类 Issue 模板、PR 模板和只允许手动触发的 Windows 源码 CI。
CI 的 read-only token、不保存 checkout 凭据、无 secrets/产物上传策略见
[协作方案](docs/private-github/collaboration-plan.md)。云端 CI 尚未执行。

源码 pytest、PowerShell 语法、native 集成、完整 packaged GUI 压力门禁分开报告；
如实记录 FAIL/SKIP/NOT_EXECUTED。部分集成测试需要已校验的本地工具和自有
Loopback/HTTP/video fixture，不能用空 QML 页面替代真实 GUI 压力证据。

## 源码结构与许可

src/mediadock 包含 core、models、services、sites、ui、QML 和资源；tests 为源码/
集成验证；scripts 为开发与资格验证入口；tools 只纳入说明和固定元数据；packaging
只纳入明确审查过的源码。build/dist、编译器、用户数据与日志被忽略。

源码采用 [MIT LICENSE](LICENSE)。第三方组件另有条款；安装器
[LICENSE-AUDIT](packaging/rc8-bottest/LICENSE-AUDIT.md) 中尚未证实的 corresponding
source/relinking/notice 义务继续为 UNPROVEN。源码协作不授权公开二进制分发。

历史截图 [docs/interface.png](docs/interface.png) 保留原字节，展示旧版空队列界面及
本地目录路径；它不是当前 RC8 UI 的验收截图，其上传披露例外仍待所有者批准。
