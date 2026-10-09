# Windows 源码开发与构建入口

基线：36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b，0.3.0-beta2 / IPC 3。
本文是入口与前提审计，不是干净克隆构建 PASS。本轮未安装依赖或构建。

## 固定输入与准备缺口

Windows x64；项目本地 CPython 3.12.14、PySide6 6.11.1；独立 Host libtorrent 2.1.1。
tools/manifest.json 记录 runtime/媒体工具的版本、来源、大小、SHA 与许可元数据。
requirements-bt-host.txt、docs/libtorrent-native-lock.json 绑定 native wheel/ABI。
这些二进制不进 Git，不能用系统 PATH 上同名文件代替。

尚无统一完成 runtime/native/compiler 下载、校验与部署的干净机器 bootstrap。
requirements-dev 的范围不保证逐字节可复现；既有候选资格绑定过 Nuitka 4.1.3，
不能推出其他 compiler 版本等价。完整开发/编译器锁和 clean-checkout 验证待补齐。

## 现有入口（本轮未执行）

| 文件 | 前提与结果 |
|---|---|
| scripts/install.ps1 | 已准备项目 CPython 3.12 x64及媒体工具；安装 requirements-dev/editable 源码；保留旧 venv，两个环境同时存在时拒绝覆盖 |
| scripts/dev_shell.ps1 | 验证项目工具、设置进程级 .data/.cache/Python/PATH；会准备目录，不是纯只读探测 |
| scripts/run_dev.ps1 | 项目 venv 源码 GUI，开发数据隔离，不接用户数据库 |
| scripts/build.ps1 | Nuitka GUI onefile/standalone，输出 dist/isolated，保留旧输出；仅 GUI/QML/资源，不形成完整工具/Host 候选 |
| scripts/build_bt_host.py | 固定 native extension 路径及 compiler 环境，新 ID/新 .cache/bt2a 输出与 inputs/inventory；不是通用 native bootstrap |
| scripts/build_bt_candidate.py | 正确分支、干净已提交树、RC 基线、工具/native lock、固定 Python/PySide6/Nuitka 与新输出 ID；生成完整候选与收据 |
| scripts/build_http_candidate.py | 既有 HTTP 候选入口，需要其固定输入/新输出根；不默认制作 BT RC8 |

表格不是已验证的手动执行配方。后续构建先审查真实参数、前提、分支和输出根，
在另行授权阶段执行，不覆盖历史候选。PowerShell 只做语法验证，不等于运行验证。

## 安装器源码边界

仅纳入 packaging/rc8-bottest 的 installer.iss、Launch-MediaDock.ps1、LauncherJob.cs、
build_installer.py、collect_licenses.py、provision_inno.py、README-BOT-TEST.md、
LICENSE-AUDIT.md，保持本轮原字节。其入口绑定 RC8 b 候选、38 文件 inventory、
manifest 与本地证据；候选与 license collection 不在 Git。
tools/installer-build 的编译器、语言包与 vendor 样例全部排除；会话诊断驱动留本机。
独立 notice 输入、通用包装参数及第三方 corresponding source/relinking 义务仍待证实。

## 测试和数据

手动 Windows CI：选定源码回归与 PowerShell 语法、只读 token、无 secrets/产物上传。
云 runner 和依赖安装尚未执行。full pytest、native、源码 GUI + packaged Host、完整
packaged GUI、安装器与真实任务证据分开，保留 FAIL/SKIP/NOT_EXECUTED。

后续测试使用自有数据根与新的 pytest basetemp；不复用/删除旧证据，不导入或重启
用户任务。Loopback/HTTP/video fixtures 与管理工具须有资格证据；不能推导全部公网支持。
私有源码协作、构建成功或历史 tag 都不自动批准 Release。
