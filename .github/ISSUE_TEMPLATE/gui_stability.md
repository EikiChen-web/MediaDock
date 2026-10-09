---
name: GUI 稳定性
about: 卡顿、未响应、重入及模型刷新问题
title: '[GUI] '
labels: ''
assignees: ''
---

附版本、commit、GUI/Host SHA、Windows/主题/缩放及测试 lane。
只提供脱敏信息，禁止真实下载链接、Cookie、passkey、私人数据库。

- 任务数量、三个 Queue 的额度、Tracker 行数、文件数：
- 传输是否实际增长；使用的自有 fixture：
- 从打开任务设置到滚动/选择/切换 tab/workspace 的操作顺序：
- 重复点击、任务切换、迟到 ACK 的时序：
- 主线程 callback、event-loop 探测的 p50/p95/p99/max 及测量方法：
- model reset/rowsChanged/signal 次数、CPU/内存/线程数：
- 卡死时的脱敏阻塞栈、锁等待、进程身份：
- 正常关闭是否成功；是否需要清理自有 Job；剩余进程数量：
- 复现次数、对照组及失败收据：

空页面 smoke 或外部驱动 PASS 不等于完整产品路径 PASS。
