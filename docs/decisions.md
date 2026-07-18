# MediaDock 关键实现决策

## 阶段 1：环境与骨架

- 保留现有 Git 仓库，不重新初始化。
- 使用工作区隔离的 `.venv`；运行时仍支持用户手动指定系统工具路径。
- yt-dlp、FFmpeg/ffprobe、Deno 不打进第一版 exe，避免无意义地膨胀安装包。

## 阶段 2：站点与命令

- URL 只用于站点分类和传给 yt-dlp；不自行抓取或解析页面。
- `CommandBuilder` 返回 program 与参数数组，QML 不参与命令生成。
- Bilibili 无条件加入 `--proxy` 和空参数；YouTube 默认代理和 Firefox Cookie。
- MP4 只优先选兼容流并 remux，不偷偷转码。

## 阶段 3：进程与队列

- 每个活动任务拥有独立 `QProcess`；默认并发 1，可在设置中调整。
- 暂停通过终止进程并保留 `.part`；恢复重新启动相同任务，交给 yt-dlp 续传。
- 机器进度和前/后处理事件使用固定前缀 JSON；普通日志只用于诊断。
- YouTube 等待代理不会占用并发槽，后续 Bilibili 任务仍可直连运行。

## 阶段 4：持久化

- SQLite 使用 schema migration 与 `PRAGMA user_version`，升级不删除任务。
- JSON 设置使用同目录临时文件加原子替换；未知字段保留。
- 退出时活动任务落为 paused，完成项目由独立 archive 防重复。

## 阶段 5–6：界面与验证

- QML 采用深浅主题、圆角卡片和可滚动分析区；所有后端动作经 Qt Slot。
- 显式加载 Windows 自带 CJK 字体，解决某些 Qt 环境不自动枚举字体的问题。
- 缩略图由 Qt 网络层异步获取，10 秒超时并使用磁盘缓存。
- 测试用本地假 yt-dlp 覆盖单视频、播放列表、分析和下载，不下载真实媒体。
