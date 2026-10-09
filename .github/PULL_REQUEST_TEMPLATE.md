关联 Issue：

描述具体触发条件、修改后的行为和影响范围。

- 基线 commit / 改动文件：
- source / source+packaged Host / 完整 packaged GUI 的验证结果分别列出：
- targeted、pytest、PowerShell、输出哈希、正常退出与同 DB 恢复：
- FAIL/SKIP/NOT_EXECUTED 与尚未解决的风险：
- 原始失败收据与脱敏证据哈希：

- [ ] 无未脱敏的私人 URL/Cookie/Token/passkey、私人数据或二进制产物
- [ ] 无依赖/IPC/网络出口的未经说明变更
- [ ] 保持单 writer、stop uncertain 名额和 partial 保留
- [ ] 保持 private/SOCKS/Loopback 边界；全局模板不追溯修改旧任务
- [ ] 历史候选、sealed 资产与证据不变
- [ ] 独立只读 review 已完成；作者未自行批准/合并

本 PR 不授权 tag、archive、Release、真实用户任务启动或系统网络修改。
