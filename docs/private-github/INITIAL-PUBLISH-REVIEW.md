# MediaDock 首次私有 GitHub 上传前检查

日期：2026-10-09。基线：`36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b`。
范围：只读本地审计，另准备未提交的协作模板与方案。未登录 GitHub、创建仓库、配置远程、上传、提交、改写历史、打 tag、archive、发布或重建候选。未操作真实用户任务或修改系统网络。

**结论：BLOCKED_PENDING_PREPUBLISH_REVIEW。** 当前忽略规则有缺口，历史命中与隐私例外仍待确认；不能宣称所有上传门禁通过。本报告及草案不是上传授权。

## Git 状态及历史范围

- HEAD 与产品基线一致；当前分支 `feature/bt-download-ux`。无远程配置。
- 295 个已跟踪文件，46 个可达 commit，4 个本地分支，5 个 annotated tag。
- 分支：`master`、`feature/aria2-http`、`feature/libtorrent-bt`、`feature/bt-download-ux`。没有创建或切换分支。
- tag：`v0.1.0-beta1`、`v0.1.0-beta2`、`v0.1.0-beta3`、`v0.2.0-beta1`、`v0.3.0-beta1`，保持原对象。
- 另有 5 个 `refs/codex/turn-diffs/*` 本地 tree 引用，含工具/编译器快照。这些不是源码协作分支，不能镜像上传所有引用；保持本地原状。
- 只读扫描覆盖 1,504 个已存储对象的类型/大小，实际扫描全部 1,031 个 blob/commit/tag 对象原始内容，共 521,747,347 字节；包括全部可达历史、reflog 可达及不可达对象。
- refs、HEAD、index、reflogs 的审计前后身份一致；已跟踪文件无 diff。本轮新增未跟踪模板、文档、审计工具及测试；原有未跟踪 `packaging/`、`tools/installer-build/` 未自动纳入 Git。

对象扫描是七类规则的启发式检查，**不是无秘密证明**：不解压归档、不对二进制/图片做 OCR、不向外验证凭据；未知 token 格式、路径型 passkey、未命中的高熵值仍有漏检可能。上传前应再次审查明确的暂存清单，而不是依赖目录名或一次扫描。

## 敏感信息结果与历史风险

| 命中类别 | 源码分支/tag 历史 | 当前已跟踪及包装源码 | 判定 |
|---|---:|---:|---|
| URL 认证/签名查询 | 76 | 42 | 集中在测试与验证脚本；保留逐项用途/脱敏审查，不能按 tests 目录整体放行 |
| URL 内嵌认证 | 35 | 12 | 代理/URL 安全测试样例；不能据此证明全部无真实账号 |
| Windows 用户路径 | 21 | 5 | 测试路径；另有一个不可达对象命中，仅本地保存 |
| 私钥标记 | 1 | 1 | 同一个测试私钥，须批准精确例外 |
| 已知发行方 token、规则匹配的凭据赋值、Netscape Cookie 记录 | 0 | 0 | 未命中这些规则；不是“没有任何 API Key/Token/Cookie” |

共 194 个对象/工作树命中，包含历史版本与当前文件重复，不是 194 个独立秘密。脱敏上下文只输出路径、对象、行号、固定分类和指纹，不输出原始 URL、认证值、代码行或私钥内容。

测试私钥为 `tests/fixtures/aria2-http/test-only-key.txt`：

- blob：`edaa282c6090ab112525b6631f1f291ad5457fac`。
- 文件 SHA256：`bcc06271645032fe8e84b5ed0be88a9c2c84c26d189b4120dcad8cfa0301acb2`。
- `tests/test_aria2_http.py:453` 的 TLS 拒绝测试加载它及不受信任证书；`tests/http_file_fixture.py:90` 的服务器绑定 `127.0.0.1`。这是具体测试用途证据，不是生产密钥许可。所有者仍须确认未被用于其他服务，并明确批准该精确 fixture 的发布例外。

提交作者身份会随 commit 上传：扫描记录一个唯一作者/提交者身份指纹，未在报告输出姓名/email；所有者需要确认隐私。`docs/interface.png` 是空队列的旧版截图，显示一个本地目录路径；无可见私人任务或凭据，但截图披露仍需确认。源历史只有这一版截图与产品图标；没有据此宣称所有本地证据截图可上传。

在已跟踪路径清单中未发现真实数据库、下载内容、torrent、产品 EXE/ZIP；这仅是路径和原始内容规则结果。不得上传用户原种子、DB/settings/resume、完整日志或下载文件。若后续确认真实凭据，应另行授权撤销/轮换与历史处置；本轮没有删除或改写历史。

## 文件纳入边界

推荐源码结构：`src/`、`tests/`、`scripts/`、`docs/`、`tools/manifest.json`、依赖描述、`LICENSE`、根构建说明及 `.github/`。测试私钥和披露信息以明确例外为前提。

`packaging/rc8-bottest/` 只提议纳入以下必要源码/配置/说明，保持本轮原始字节：

`installer.iss`、`Launch-MediaDock.ps1`、`LauncherJob.cs`、`build_installer.py`、`collect_licenses.py`、`provision_inno.py`、`README-BOT-TEST.md`、`LICENSE-AUDIT.md`。

以下会话验证驱动暂不纳入：`validate_installer.py`、`read_components.ps1`、`program_acl.ps1`、`diagnose_uninstall.py`、`finalize_delivery.py`。它们绑定本地测试根与收据，后续参数化/审查后才能成为共享工具。不要直接暂存整个 packaging 目录。

应排除整个 `tools/installer-build/`（编译器、语言包、样例、帮助文件、缓存），所有 runtime/venv、build/dist、候选/安装器、测试缓存与证据根、用户下载/数据库/凭据。**排除不是删除。**

当前 `.gitignore` 已覆盖常规运行数据、媒体工具 EXE/DLL、数据库、媒体和缓存。但未覆盖整个 installer-build 目录与 `dist.pre-reinstall-*`：其中非二进制文件可被误暂存。`gitignore-additions.txt` 提供补丁草案；本轮未应用，也未假装该检查已经通过。

## 大文件与仓库体积

- 普通分支/tag 可达源码：781 个唯一 blob，未压缩合计 11,399,451 字节；最大 270,398 字节（图标），无超过 50 MiB 的 blob。不是实际网络 pack 大小。
- 本地 Git pack/loose 及遗留临时对象明显更大，不等于首次选定分支上传大小。
- 两个最大存储 blob 分别为 408,203,297 和 77,549,267 字节，均不被任何当前 ref 或 reflog 引用；普通选定分支上传不会携带它们。未清理这些对象。
- `refs/codex/*` 工具快照不是协作内容。不能上传 `.git` 目录、裸镜像或盲目全部 refs。
- GitHub 对单文件超过 100 MiB 的普通 Git 上传设阻断，详见 [官方说明](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github)。当前源码历史没有此阻断；以后产品二进制应走另行授权的分发渠道。

## 文档与协作草案

- 根 README 与 `tools/README.md` 仍有视频单工作区/旧包装描述；需补当前三 Queue、HTTP/BT Host、网络边界、数据根、停止确认与恢复说明。
- 源码 MIT LICENSE 存在。bundled 组件有各自条款；原包装 LICENSE-AUDIT 的源码提供/重链接/内嵌 notice 等未证实义务继续为 UNPROVEN。源码仓库许可不自动覆盖二进制分发。
- 构建入口与固定工具清单存在，但开发依赖范围、编译器锁、原候选/notice 输入、干净机器 bootstrap 尚未形成独立可复现链路。没有运行构建或重新安装依赖。
- 已准备 Bug、GUI 稳定性、下载/恢复、Agent 测试四个 Issue 模板及 PR 模板，要求精确身份、授权范围、脱敏收据和区分测试 lane。
- Windows CI 草案只允许手动触发、read-only token、无 secrets/产物上传；官方 Actions 用完整 SHA。选定源码回归和 PowerShell 语法检查，不等于 full pytest/native/packaged GUI 验收。
- 最小 Bot 策略及推荐 main/独立 agent 分支/人工 PR 合并在 `collaboration-plan.md`。未创建权限或凭据；Grok Dot 接口、供应商数据政策和私有仓库保护能力待确认。

## 实际验证

| 检查 | 本轮结果 |
|---|---|
| 历史扫描/脱敏工具 Python AST | PASS |
| 扫描器及脱敏边界测试 | 4 PASS（包含 1 MiB Cookie 边界及凭据哨兵） |
| 本地 CI 选定源码回归，独立新测试目录 | 107 PASS，1.83 s |
| 首次默认临时目录试跑 | 43 PASS / 63 fixture 初始化 ERROR；保留失败，不算产品回归或云 CI 通过 |
| workflow JSON / 内含 PowerShell 语法 | PASS，3 个 run block |
| 已跟踪 PowerShell 语法 | PASS，10 个文件；仅语法，不执行它们 |
| `git diff --check` | PASS；只涵盖 tracked diff，新草案另行检查 |
| 新增文件 UTF-8 / 行末白字符 | PASS，13 个文件 |
| 独立只读代码与安全审查 | PASS，无新增阻断；确认上传状态仍为 BLOCKED |
| 原 RC8 protection baseline | 499 资产、37,743 历史证据 MATCH；仅声明该 baseline 覆盖范围 |
| RC8 b 候选 GUI/Host/manifest/inventory | 四项 SHA 与冻结包装脚本 FIXED 绑定一致；未运行候选 |
| GitHub 云 CI / 新仓库创建 / 上传 | NOT_EXECUTED |
| full pytest / packaged GUI / 构建 | NOT_EXECUTED，本轮未变更产品 |

RC8 b 四项绑定：GUI `8bed1c7f6e91cf7bc9064acc45c02788d19c4c67e3826cbc44b7e082e70de80f`；Host `72a1b6e945725050938ab6881e7901783a2f0e0c80afa0e779c9ca4a9f669461`；manifest `975ec4cd05833d9f4a6a7f32a752d8f22938b5fbf9205233e87b0f3b25c0b5c9`；inventory `009cce5528a81961a35c980f1168104bf3fab4cfc7d059a7f1217701bb6e8617`。

本地审计证据在 `.cache/github-initial-review-20261009/`，不提议上传原始 JSON。
`history-audit.json` SHA256：`4d0daea3d614b42b5a90a198e3030c2f6f8bac3e325329612849a84c6fe9d861`。
`redacted-context.json` SHA256：`cca8368531e00ee45227a9d37114c78d15e118e082594725e8cf53da4e483231`。

## 上传前人工决策及后续门禁

1. 确认仓库所有者/名称/Private、默认分支、首次精确 ref 集合；不使用全部引用镜像。
2. 确认作者身份、历史样例认证值、精确测试私钥例外、截图/本地路径及第三方参与方披露。
3. 审批并应用忽略规则、文档修正及明确文件清单；重新扫描暂存内容/历史，确认无工具、数据或新敏感信息。
4. 确认 source/third-party 许可说明、可复现构建缺口；不能把旧产品 PASS 或源码 CI 当成分发许可/完整构建 PASS。
5. 确认 Bot 的单仓库权限、数据政策、人工合并和受控发布工具；Contents write 本身也能授权 tag/Release，权限表不能单独禁止它们。
6. 另行授权创建远程/首次上传及 hosted CI pilot；本阶段没有获得该授权。

**STOP。当前不输出 READY_FOR_PRIVATE_GITHUB_INITIAL_PUBLISH_REVIEW：忽略规则、历史/隐私例外与文档门禁尚未全部通过。**
