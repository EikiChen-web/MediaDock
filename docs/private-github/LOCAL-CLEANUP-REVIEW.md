# 首次 GitHub 上传前本地清理审查

基线：36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b。产品 0.3.0-beta2 / IPC 3。
**BLOCKED_PENDING_OWNER_APPROVAL**。完整开发历史保留为 **OWNER_APPROVED**；
不采用 orphan、squash、rebase 或历史重写。这个批准不包括其他隐私例外或上传。
本文件接续原 INITIAL-PUBLISH-REVIEW.md；原第一阶段收据保持不变。

## 清理范围

已补齐 .gitignore：installer-build、Host 二进制、旧 build/venv、压缩产物、真实
torrent/resume/aria2 residue、诊断 dump 与额外密钥文件。packaging/rc8-bottest
采用 8 文件 allowlist，其余会话驱动继续留本机，不删除。忽略不会撤回已跟踪历史。

README/tools README 更新三 Queue、独立 BT Host、HTTP stop uncertain 与单 writer、
数据根与同入口重开、当前 bundled 解析和更新来源。docs/windows-source-build.md
提供已核对入口、固定输入和 clean-checkout/bootstrap/compiler/notice 的限制；未构建。
Issue/PR 保持脱敏与证据 lane；手动 CI 为 contents read、无 secrets/上传、SHA 固定
Actions，云 CI NOT_EXECUTED。Bot 最小权限仍为单仓库只读源码/按需 Issue 写，
后续 fixer 写分支/PR 要单独授权；Contents write 不能独立禁止 tag/Release。

## 拟提交文件

准确 29 路径见 proposed-files.txt：3 个根/工具说明及忽略规则、6 个 GitHub 模板/CI、
7 个构建/私有协作说明与清单、4 个审计/保护工具、1 个扫描测试、8 个安装器源码。
清单不包含编译器、EXE/DLL/ZIP、缓存、用户 DB/任务/日志/原种子或新下载内容。
不自动提交 commit；本地明确路径暂存只用于审核，不表示隐私例外通过。

## 保护和验证收据

本轮独立新根 .cache/github-cleanup-20261009a，保存原 HEAD/index/refs/tags/reflog
原始记录，以及 dist、.data、BT UX 证据、fixtures、原 packaging 与真实用户
LOCALAPPDATA/MediaDock* 根的全部文件哈希。普通用户宿主与真实根精确绑定；
读取错误或链接 fail closed，没有按名称漏排用户目录。
首次记录 58,207 文件、60,873,233,251 字节。最终只读比对和 source/staged 扫描收据
在同根记录，不能用第一阶段旧结果代替本轮结果。

本轮适用检查包括扫描/分类边界 pytest、选定 CI 源码测试、tracked+8安装器源码
PowerShell AST、workflow run blocks、diff/新文件白字符和独立只读审查。
实际本地选定回归 **110 PASS / 2.25 s**；扫描分类测试 **7 PASS**。
workflow JSON/3 个 PowerShell run block、11 个 PowerShell 文件语法与
29 个清单路径的 Python AST/UTF-8/行末白字符通过。云 CI 未执行。
初次默认沙箱的严格路径解析因 WinError 5 拒绝；未生成 source audit 输出。
改用普通用户宿主后完成 worktree 扫描，失败不当作安全扫描 PASS。
worktree 复扫：46 commit、781 blob、11,399,451 未压缩字节，最大 blob 270,398。
135 个历史命中：26 个固定假数据/脱敏样例，49 个固定保留地址但值来源待确认，
38 个未知，21 个路径披露，1 个私钥；包含 2 个新补扫的 quoted credential。
29 个拟提交文件首次扫描合计 122,895 字节、最大 10,505 字节；只有扫描测试中的
4 个构造哨兵/标记命中，没有声称这些标记代表新增真实凭据。文档后续增补会改变
拟提交字节数，以最终 staged-source-audit.json 为准，禁止沿用初扫 SHA。
完整 packaged GUI、full pytest、构建、实际云 CI、本次公网测试 NOT_EXECUTED；
本轮没有产品代码变更，不声称 RC8 完整真实任务验收通过。

## 逐项敏感信息审核

所有命中在 worktree-source-audit.json / staged-source-audit.json 中按对象、路径、
字节偏移、行号、规则、片段指纹逐项列出，不输出 raw URL/认证值或代码行。
分类是用途证据，不是自动批准：

- 固定假数据/脱敏样例：明确 test 函数中的固定字面量及有限占位标记；不按 tests
  目录整体放行，也不能将相同弱口令在生产代码中视作假数据。
- 固定 Loopback/保留域 URL：地址有测试属性，opaque 认证值的来源仍待确认。
- 无法证明来源的值、路径披露：UNKNOWN / 待人工确认，保留原历史。
- 私钥：OWNER_EXCEPTION_REQUIRED，所有 exception_approved 均为 false。
- 增补了带引号配置 key 的 credential 扫描；启发式不是无秘密证明，不覆盖全部
  token 格式、压缩/嵌入内容或 OCR，不做外部凭据有效性探测。

### 测试私钥

tests/fixtures/aria2-http/test-only-key.txt：blob edaa282c6090ab112525b6631f1f291ad5457fac，
SHA256 bcc06271645032fe8e84b5ed0be88a9c2c84c26d189b4120dcad8cfa0301acb2。
首次引入 commit 9e5befbc5ee9caf3360ebdad403dc252d440ab87（2026-10-05）；原字节未改。
test_aria2_http.py 的证书拒绝测试加载它；http_file_fixture.py 绑定 127.0.0.1。
离线 SSLContext 成功加载证书/密钥，证明配对，不创建 socket 或服务。
测试证书 CN 为 localhost，有效时间 2026-10-04 至 2036-10-01；没有 localhost DNS SAN。
证书日期不是私钥自身失效机制；已在 Git 的私钥必须视作公开测试材料，永不用于
生产服务。源码/所选历史中的标记和引用检查提供生产用途证据范围，不证明外部
从未使用。保留现有 fixture 证据；所有者批准精确测试例外前不能上传。
具体引用扫描只在历史 tests/test_aria2_http.py、tests/test_file_download_product.py
及 docs/aria2-http-phase1a-validation.md 中命中（含旧版本重复），未发现 src/生产
使用引用；唯一私钥标记 blob 是该 fixture。没有测试其外部用途或撤销任何凭据。

### 作者身份与截图

commit/tag 中 author/committer/tagger 会跟随完整历史披露；仅将指纹和数量写进
可分享报告。真实身份明细在本机 worktree-owner-identity-private.json 和
staged-owner-identity-private.json，不纳入 Git。请所有者查看后确认姓名/email
对私有仓库协作者和获权 Agent/provider 的披露；未来改 noreply 不改变既有历史。

docs/interface.png 原字节/历史版本保留：旧版空队列截图，显示本地 G 盘下载目录，
未见私人任务、URL 或凭据。可选择批准既有历史披露；或另行授权替换当前展示图，
但旧图仍在历史中，替换不是历史隐私清洗。不在本轮自行替换或批准截图。
图片 SHA256：9c40acf266b7ec2e6ec4ed95a7bd2de6ffd5e5acc205dbaf8f9049a064bb00b1。

完整历史保留已批准。若任何既有身份/fixture/截图披露被拒绝，当前上传保持阻断，
须所有者另行决定；不能偷偷转成干净快照或改写历史。确认真实泄露时另行授权
凭据撤销/轮换，不能将改未来文件等同于撤回过去秘密。

## 精确 ref 提案（尚未上传）

源 ref 与目标 ref 同名；先建议 feature/bt-download-ux 为初始默认。
下面是当前 OID。工作区整理不在这些 commit 中；若后续授权提交清理改动，必须
重新冻结该分支的新 tip 和对应内容，再交最终上传审核。

| ref | 当前对象 OID | annotated tag 对应 commit |
|---|---|---|
| refs/heads/master | 0078f7a29ad80905f69fb2686c9545507ee02a7e | — |
| refs/heads/feature/aria2-http | aec29a2c6dea86135ffac156f185209cd65c576e | — |
| refs/heads/feature/libtorrent-bt | ece3ab0b0a57d09c66d084e109a761f3c6384e66 | — |
| refs/heads/feature/bt-download-ux | 36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b | — |
| refs/tags/v0.1.0-beta1 | 127a93572b8aa8395cfbb0cbc06d2d7614d8d7f8 | ba6f4232728f93852fe1effb72edf7a3a7893c5a |
| refs/tags/v0.1.0-beta2 | 0a8dac7e788df62dc4884b4d7ca46ddb94c2ba7b | 6500951536cfa76d2e308d913243fa482ee50147 |
| refs/tags/v0.1.0-beta3 | 0469d22aedcb0cb0a176385f7255737c43fd36be | 0078f7a29ad80905f69fb2686c9545507ee02a7e |
| refs/tags/v0.2.0-beta1 | 6f65ce5694cda5405335038c53d126809d8f9166 | aec29a2c6dea86135ffac156f185209cd65c576e |
| refs/tags/v0.3.0-beta1 | 8435e5d3ff20ba16a936eb404c855f3db2cfed49 | ece3ab0b0a57d09c66d084e109a761f3c6384e66 |

单独排除并原样保留以下本地 tree refs；不可镜像上传：

- refs/codex/turn-diffs/captures/1791546179028/3fb13ece-f5c0-4dee-a564-232d8bb54d14/base
- refs/codex/turn-diffs/checkpoints/211a67f5b1eb491907be118b3c78508f/e8b3e86cda0bf254d0a2c72765f246ef/1791544708423/47ac7d10-96b7-44c4-9a01-725301bfbdf5
- refs/codex/turn-diffs/checkpoints/751f1b6ba294acf39848e9fd9c290578/aa9bf0d812471cb599cea40bfb12b5ca/1791139262305/a4c8bea7-b061-4c29-9f0a-6b1ed2c9b2dc
- refs/codex/turn-diffs/checkpoints/a7eafc600fcd20b648571b68426f05ff/2e042ed7d3dfd256a6b1407482c5c817/1791315601978/fc997941-f7df-43f3-82a2-36f87244518f
- refs/codex/turn-diffs/checkpoints/cfdc163387fba37c7afe7b267bcd39a4/f11107cfe2c7c04fb4186d54a30fe003/1791286685164/427888c4-a987-4dbc-81fb-2aa1b372b92e

机器 OID 清单在本轮 source audit 中。reflogs、不可达大对象、.git 目录、sealed
资产/RC1–RC8候选、用户数据、原始本机证据均不上传。tag 只是提案，不创建或推送。

## 后续 owner 决策

测试私钥精确例外；每项认证样例及未知来源；作者身份与截图披露；仓库所有者/
名称/Private、精确 ref 集合及默认分支；Agent 接口/data policy 与单仓库权限；
源码许可/第三方限制说明；清理 commit 与之后首次上传/手动云 CI 的单独授权。

**STOP — BLOCKED_PENDING_OWNER_APPROVAL。历史保留已批准，其他例外未批准。**
