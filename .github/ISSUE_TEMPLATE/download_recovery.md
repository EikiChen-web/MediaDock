---
name: 下载与恢复
about: HTTP/视频/BT 传输、停止确认及恢复问题
title: '[Recovery] '
labels: ''
assignees: ''
---

附版本、commit、候选 SHA、测试 lane；仅使用授权输入。
不上传原 URL、签名、Cookie、Tracker passkey、下载内容、私人 DB/resume。

- workspace / engine / profile / Queue 额度：
- 分类：传输错误、停止 RPC 超时、stop ACK uncertain、daemon lost、GUI 阻塞：
- 稳定错误码和脱敏提示：
- 同一 task、GID（只给哈希）、attempt、generation 的命令/ACK/超时顺序：
- UI 状态与实际 worker/daemon 状态：
- 工作文件是否保留；writer 名额是否仍保留：
- 暂停/恢复/重试次数和边界；是否产生第二个 writer：
- 同数据库重开结果、真实 expected/actual 输出 SHA：
- 未执行验证及网络限制：

stop uncertain 时不释放可能活动的 writer、不删除 partial、不强杀共享 daemon。
