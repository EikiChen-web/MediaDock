# Phase 1A aria2 普通文件原型：验证与人工交接

日期：2026-10-05。状态：`READY_FOR_ARIA2_PROTOTYPE_GUI`。

后续验收记录（2026-10-05）：用户在 Phase 1B 授权中确认 Phase 1A GUI 人工验收
**PASS**。以下内容保留 Phase 1A 自动验证交接时的原始状态；已验收源码随后在
Phase 1B 的 Phase 0 精确提交，提交身份记录在 Phase 1B 交付文档。

分支 `feature/aria2-http`；HEAD 仍为
`0078f7a29ad80905f69fb2686c9545507ee02a7e`。
本轮源码和测试未提交，没有构建 MediaDock.exe，没有创建/修改 tag、archive 或 push。

## 架构、接口和身份

架构说明：[aria2-http-phase1a.md](aria2-http-phase1a.md)。

生产调用链为 `AppBackend -> TaskQueue -> DownloadEngineRouter`。
无新引擎字段的旧任务委托原 `DownloadCoordinator`；显式 `aria2_http`
任务委托 `Aria2Engine`；未知引擎明确失败。原视频命令、下载器、进度解析和
archive 流程没有重写。实际合同包含 `start_task`、`prepare_stop`、`stop_task`、
按 Task 判断的 `is_running`、`has_active_processes`、`set_queue` 和 `close`。

`raw_options.file_transfer` schema 1 保存稳定 Task ID 对应的 GID、attempt、
session、执行/展示 URL、路径、连接数、代理快照、validators 和完成摘要。
没有数据库 migration。DB 恢复任务后默认暂停；继续沿用原 GID，attempt 增加，
旧 attempt/session 的事件不能更新当前任务。Qt 所属线程完成 Queue/DB/model 更新。
Queue 唯一分配并发槽，注册 paused GID 后再次检查调度 gate 才 unpause；
确认 GID 停止后才释放槽。含糊的 addUri 回包按已持久化 GID 查询，不盲目再次提交。

## 官方工具输入

- 固定版本：aria2 **1.37.0 Windows x64**，实际 `--version` 已验证。
- [官方 release](https://github.com/aria2/aria2/releases/tag/release-1.37.0)。
- [原始资产](https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-win-64bit-build1.zip)：
  `aria2-1.37.0-win-64bit-build1.zip`，**2,475,379 bytes**。
- ZIP SHA256：`67d015301eef0b612191212d564c5bb0a14b5b9c4796b76454276a4d28d9b288`。
- `tools/aria2/aria2c.exe`：**5,649,408 bytes**；SHA256：
  `be2099c214f63a3cb4954b09a0becd6e2e34660b886d4c898d260febfe9d70c2`。
- [tools/aria2-input.json](../tools/aria2-input.json) 保存来源、完整版本输出、功能和 notices 清单。
  COPYING、LICENSE.OpenSSL、README.mingw 等上游文件保留在工具目录。
- 验证边界：官方 GitHub HTTPS 来源、release metadata 和资产大小；上游 asset digest
  为 null。本地 SHA256 证明本次获取及复制身份，**不是官方签名或官方预期 hash 验证**。
- 工具文件位于忽略目录，不进入已封版 R4。原有 yt-dlp、FFmpeg、ffprobe、Deno
  及 `tools/manifest.json` 未修改。

## 自动验证结果

| Gate | 本轮结果 | 证据 |
| --- | --- | --- |
| 最终完整 pytest | **527 passed, 1 skipped，183.64 s** | `.cache/a2-full-b1.xml`：528 cases，0 failure，0 error |
| 新增 HTTP/engine/router 测试 | **50 passed**，包含真实 aria2 | 最终完整报告 `tests.test_aria2_http` |
| 新增生产 wiring、gate、Light/Dark UI | **5 passed** | 最终完整报告 `tests.test_aria2_ui` |
| 正向官方公网 HTTPS | **1 passed，6.72 s**，单独 opt-in 执行 | `.cache/aria2-https-20261005-a1`；见下方文件摘要 |
| 原有 Beta3 测试 | **472 passed** | 最终完整报告中的其余既有测试 |
| PowerShell | **20 passed** | 本轮 `tests/test_dev_shell.ps1` 执行输出；临时根 `.cache/aria2-powershell-20261005-a1` |
| QML Light/Dark | **既有 6 + 新增 2 passed** | 最终完整报告，新增文件表单/详情两种主题 |
| direct offscreen | **2 passed** | 完整回归中的应用 smoke + 下述原型源码入口 smoke |
| Python AST / 定向独立 review | **PASS** | 新增引擎、生命周期、传输策略、测试和启动/工具脚本定向检查 |
| git diff --check | **PASS** | 最终交接检查 |

完整回归唯一默认 skip 是 opt-in 的公网 HTTPS 用例，并非未完成其正向验证。
最终完整命令：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q --basetemp=.cache/a2-full-b1 --junitxml=.cache/a2-full-b1.xml
```

已执行的源码入口 smoke（exit 0）：

```powershell
.\.venv\Scripts\python.exe -B scripts/aria2_prototype.py --demo --smoke-test --workspace .cache/aria2-launch-20261005-a2
```

### 保留的前次失败记录

没有将权限或 runner 失败算作产品 PASS：

1. sandbox 内首次创建 `tools/aria2` 和测试证书目录分别遇到 WinError 5。
   后续经相同已审查操作在普通用户上下文完成；没有更改 ACL、sandbox 或系统环境。
2. 首次完整 pytest 的嵌套 basetemp 父目录未创建，出现 WinError 3：
   **248 passed、1 skipped、279 errors**。保留报告
   `.cache/aria2-full-20261005-a1/results.xml`，该次不是全量 PASS。
3. 改用独立平级 basetemp 后，全量得到 **526 passed、1 skipped、1 failed**。
   `.cache/aria2-full-20261005-a2.xml` 唯一失败为既有
   `test_staged_release_is_directly_recognized_as_bundled` 的 fixture 目录 rename
   WinError 5；所有新增 55 个用例均通过。产品 staging 和该旧测试文件未修改。
   只读检查显示目录由当前用户拥有并有完整控制，清理后无残留，同轮另一个 staging
   用例通过。该失败用例改用新的短临时根独立复验 **1 passed**
   （`.cache/a2-stage-20261005-b1.xml`）。最初拒绝访问的具体原因仍未确定。
4. 随后在冻结源码上以新的短临时根执行最终全量，得到上表 **527 passed、1 skipped**。
   没有通过修改权限、系统环境或绕过断言取得该结果。

定向真实 aria2 测试最初发现的同会话恢复和暂停影响另一任务问题已修复；
修复经定向测试、独立 review 及最终全量覆盖。以上历史失败不替代最终结果。

## 真实文件和恢复证据

本机 fixture 生成 **12,582,912 bytes（12 MiB）**，SHA256：

`8b54debaa89f78212f6afb00c7ebb2780f3604c4caa8c97c395576a50d5d6a6a`

以下最终文件已重新逐个计算 SHA256，均与 fixture 一致：

| 场景 | 相对项目目录的最终文件 |
| --- | --- |
| Range 分段 | `.cache/a2-full-b1/test_real_transfer_range_bin_0/output/result.bin` |
| 暂停后继续 A | `.cache/a2-full-b1/test_real_pause_resume_and_oth0/output/a.bin` |
| A 暂停期间继续 B | `.cache/a2-full-b1/test_real_pause_resume_and_oth0/output/b.bin` |
| 正常退出 / DB 恢复 | `.cache/a2-full-b1/test_db_normal_restart_paused0/output/result.bin` |
| 强制终止父进程后恢复 | `.cache/a2-full-b1/test_forced_parent_exit_recove0/output/result.bin` |

Range 测试断言实际非零分段起点至少 1 MiB、并行请求峰值至少 2。
暂停测试在停止确认后比较部分文件长度和摘要不变，另一任务继续增长。
正常重启断言只有一个恢复任务、默认暂停、无预启动进程、同一 GID 和 attempt +1。
异常退出只强制终止本轮测试父进程；确认其 aria2 子进程结束，再恢复同一 GID 并完成。
测试同时覆盖 QObject 销毁时等待 UI checkpoint 的 worker 退出。交接前进程检查
没有发现遗留 `aria2c.exe`。异常退出保护结论针对 Job Object 与
`--stop-with-process` 的组合，未单独归因于某一种机制。

忽略 Range、未知长度和允许重定向亦完成摘要断言。HTTP 403/404/500、中途断线、
禁用协议重定向、资源变更、控制文件缺失/损坏、无法续传、错误预期摘要与最终目标
竞争均不会误报完成。批量任务的活动数量不超过 Queue 上限；真实 addUri 已接受但
回包丢失时没有重复新增；缺少/错误 RPC secret 被拒绝。

正向 HTTPS 使用固定官方版本的 [COPYING](https://raw.githubusercontent.com/aria2/aria2/release-1.37.0/COPYING)，
**18,092 bytes**，实际结果：

`8177f97513213526df2cf6184d8ff986c675afb514d4e68a404010521b880643`

文件位于 `.cache/aria2-https-20261005-a1/test_official_pinned_https0/output/official-copying.txt`。
TLS 负向使用项目测试专用自签名证书，明确失败；未安装证书、未禁用验证。

## Beta3 回归和历史保护

最终完整回归覆盖 Queue 25、Coordinator 4、CommandBuilder 50、Playlist Inspector 11、
下载记录 47、Playlist records UI 27，以及 updater、task details、模型、导出和旧任务恢复。
既有 472 项均 PASS；未进行真实媒体下载或真实工具更新。

以下封版身份本轮重新核对一致：

| 对象 | SHA / target |
| --- | --- |
| beta3 tag 对象 / target | `0469d22aedcb0cb0a176385f7255737c43fd36be` / `0078f7a29ad80905f69fb2686c9545507ee02a7e` |
| beta1 tag 对象 / target | `127a93572b8aa8395cfbb0cbc06d2d7614d8d7f8` / `ba6f4232728f93852fe1effb72edf7a3a7893c5a` |
| beta2 tag 对象 / target | `0a8dac7e788df62dc4884b4d7ca46ddb94c2ba7b` / `6500951536cfa76d2e308d913243fa482ee50147` |
| R4 MediaDock.exe SHA256 | `51ef67876464489cdf8a66b04dfc8efb581ac2519678930f94c1c309b8561255` |
| R4 manifest SHA256 | `7260f887a63b2be98dc30cbce2f37a79084222643019a47408f3a9007377d95f` |
| beta1 archive SHA256 | `14743c561dccefd4306ea82f7a6437806d6d502248c8aca1c75e7ea7b2b75c96` |
| beta2 archive SHA256 | `5ae5b0796883f472129c9c2b2aa9217b8656f51532770642cbeae4ccd31dbfea` |
| beta3 archive SHA256 | `453239b226cdf1917ee5e05f1de274c616b08922e62df35bc7f4d1092f16bdab` |

## 已知范围和未验证项

- 仅公共 HTTP/HTTPS GET，最多 20 个独立 URL；连接数 1/4/8，默认 4。
  不支持登录认证、Cookie、自定义 headers、BT/magnet/Metalink/FTP/SFTP 或任意网站下载。
- 分段和写文件仍由 aria2 负责。窄 loopback relay 只执行 HTTP/TLS/重定向策略并转发字节。
- 最终原子无覆盖提交依赖同磁盘 hard link；当前原型要求支持硬链接的本地文件系统，
  未承诺 FAT/exFAT 或网络盘。未知既有文件不会覆盖或接管。
- 续传需要有效 part/control 文件、Range 和可靠 validator/预期摘要；不满足时保留部分文件
  并失败，用户可明确选择从头新下载。异常退出可回退到最近保存的 checkpoint。
- 没有可信预期 hash 的普通用户下载仅表示传输完成，不能声称内容真实性已验证。
- 显式配置 HTTP 代理的快照、请求构造和绕过环境变量行为有单元覆盖；
  **本轮未验证实际外部代理服务器的端到端连通性**。直连 HTTP 与公网 HTTPS 已验证。
- 非 ASCII URL 需先正确百分号编码。未提供任意认证或协议参数编辑器。
- 尚待人工 GUI 验收。本轮不是打包发布，不提供新 EXE。

## 原型入口

在普通用户 PowerShell 执行：

```powershell
& 'D:\Codex\MediaDock\.venv\Scripts\python.exe' -B 'D:\Codex\MediaDock\scripts\aria2_prototype.py' --demo
```

该入口已经通过上述 offscreen smoke；真实显示器上的交互留待本次人工验收。
脚本使用项目 `.venv`、项目 `tools/aria2/aria2c.exe`，创建独立
`D:\Codex\MediaDock\.cache\aria2-gui-<id>\`。终端打印实际工作区、Demo URL 和 SHA256。
DB/设置在 `data\`，测试下载在 `downloads\`，子进程临时文件在 `temp\`；
只给子进程设置隔离环境，不改系统或父进程环境。

打开“普通文件下载”，粘贴终端 Demo URL，填写如 `demo.bin`，选择连接数并开始。
文件应保存为所打印目录下的 `downloads\demo.bin`；可验证暂停/继续、进度和文件详情。
退出 GUI 后本机 fixture 会关闭。每次 demo 的临时端口可能变化；旧 demo URL 不保证跨
启动有效。自动化重启恢复测试使用持续运行的独立 fixture，不能将 demo 端口变化误作恢复保证。

**旧 Beta3 EXE 不包含 aria2 原型，请使用本轮源码入口。**

## 最终 git status --short --untracked-files=all

```text
 M .gitignore
 M src/mediadock/core/tool_resolver.py
 M src/mediadock/qml/Main.qml
 M src/mediadock/qml/components/TaskDelegate.qml
 M src/mediadock/qml/components/TaskDetailsDialog.qml
 M src/mediadock/services/download_records.py
 M src/mediadock/services/task_details.py
 M src/mediadock/services/task_queue.py
 M src/mediadock/ui/backend.py
 M src/mediadock/ui/task_model.py
?? docs/aria2-http-phase1a-validation.md
?? docs/aria2-http-phase1a.md
?? scripts/aria2_prototype.py
?? scripts/fetch_aria2.py
?? src/mediadock/core/file_transfer.py
?? src/mediadock/qml/components/FileDownloadDialog.qml
?? src/mediadock/services/aria2_engine.py
?? src/mediadock/services/aria2_process.py
?? src/mediadock/services/download_engine_router.py
?? src/mediadock/services/http_file_source.py
?? src/mediadock/services/owned_process_job.py
?? tests/aria2_crash_child.py
?? tests/fixtures/aria2-http/test-only-key.txt
?? tests/fixtures/aria2-http/untrusted-cert.txt
?? tests/http_file_fixture.py
?? tests/test_aria2_http.py
?? tests/test_aria2_https_live.py
?? tests/test_aria2_ui.py
?? tools/aria2-input.json
```

`tools/aria2` 二进制及 `.cache` 工作区保持忽略。没有新增测试结果、日志、数据库、
下载文件或旧发布包进入待提交文件列表。停止于源码原型人工验收，不 commit/build/tag/archive/push。
