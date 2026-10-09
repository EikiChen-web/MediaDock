# MediaDock 本地工具边界

Git 纳入 manifest.json、aria2-input.json 和本文。工具 EXE/DLL、Host sidecars、安装器编译器、
缓存及解压后的 vendor 文件留在本机，不提交。候选中的 bundled 工具由冻结清单绑定。

开发布局：yt-dlp/yt-dlp.exe、ffmpeg/{ffmpeg,ffprobe}.exe、deno/deno.exe、
aria2/aria2c.exe。候选另含 bt_host/BtEngineHost.exe、inventory 和全部 runtime/
license sidecars；开发 Host 来源由既有构建/组件入口决定，不能假设项目 tools 下
已有完整 Host。CPython bootstrap 在 .runtime/python，不是系统 Python。

scripts/dev_shell.ps1 只修改当前 shell 和子进程的 PATH/数据缓存变量，不改变
用户或机器环境。它要求项目工具已准备；源码克隆不会携带这些二进制。

媒体工具解析顺序为用户显式绝对路径 → 应用 bundled → 用户本地 → 项目本地 →
系统 PATH；FFmpeg/ffprobe 要求来源与目录配对。aria2 不接受任意用户配置 EXE，
也不回退系统 PATH；BT Host 由完整 inventory 和版本/文件哈希单独验证。

组件更新按来源区分：bundled/user-local 的托管更新与 WinGet 管理的系统组件不同；
project-local/custom 来源不能被误送给 WinGet。冻结身份验证期间不运行更新。
不要从其他项目拷贝工具或把它们加入永久 PATH。

工具来源、固定 SHA 与许可元数据见 manifest；开发/构建前提及尚未补齐的干净机器
步骤见 [Windows 源码构建说明](../docs/windows-source-build.md)。
installer-build 整个目录被忽略，源码配置仅在已审核的 packaging 清单中纳入。
