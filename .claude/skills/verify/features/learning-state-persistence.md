# 学习状态持久化

## Drive entry

- `entry_linux`: `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`
- `verify_case`: `.claude/skills/verify/scripts/lib/journey.mjs#draft-restored-after-restart`

用户保存线程草稿、线程目标/下一步、工作区布局和学习记录后，刷新或重新进入应用，仍能读到同一状态；失败与冲突必须可见。

## Sub-features

- `F-03-thread-draft`：线程作品笔记经 revision 冲突检测自动/立即保存。
- `F-03-thread-meta`：线程标题、核心问题和下一步约定持久化。
- `F-03-thread-preferences`：线程分栏与 pane 权重保存在 localStorage。
- `F-03-current-document`：当前资料/单元指针保存在 localStorage。
- `F-03-workspace-snapshot`：工作区 pane/tab 结构经服务端快照持久化。
- `F-03-coach-history`：Coach 对话消息存 SQLite，localStorage 只存会话标识。
- `F-03-learning-facts`：作答、复习、提示、自评、排期与学习观察持久化。
- `F-03-page-drafts`：Recall、`/study`、`/review` 草稿的跨刷新恢复边界。
- `F-03-restart-recovery`：同一隔离数据根上停掉并重启后端进程后，线程、草稿正文与 revision 从服务端恢复，不新增线程或 revision。

- `F-03-practice-draft-persistence`：练习草稿按工作区/线程/题包隔离持久化选项、简答与 `hintExposed`，刷新恢复且换组前先确认（#943）。`NOT RUN`。
- `F-03-source-version-recovery`：资料换版后回看保留旧段落出处并显式选择新版（#824）。`NOT RUN`。
- `F-03-note-draft-help`：笔记草稿选区按空行步骤解析后只把选中步骤发给既有 Agent 会话；自述尝试作为 `user_report` 存入手动复习会话（#869）。`NOT RUN`。
## How to get to it (user POV)

- 在线程页「我的作品草稿」输入内容，等待「已自动保存」或点击「立即保存」。
- 点击「调整任务/下一步」，修改线程标题、下一步约定或核心问题后保存。
- 在工作区调整分屏、标签和焦点，等待同步状态后刷新。
- 刷新页面、返回 `/threads` 再进入同一线程，或重新打开应用。

## Driving it with Playwright

Preconditions:

- F-01/F-02 已创建线程，已有绑定作品笔记。
- 使用隔离 scratch 数据库，不复制或读取用户学习数据。
- 合成正文包含可唯一识别的「主动回忆」「间隔练习」。

- **编辑草稿。** 在 `getByLabel('坑点笔记正文')` 输入合成正文，记录输入值。等待 `draft-save-status` 为「已自动保存」，保存动作日志和 `07-draft-saved.png`。
- **刷新重读。** 刷新同一 `/threads/:threadId`，断言正文完全相同。保存 `08-draft-restored.png`。
- **第二入口重读。** 访问 `/threads`，点击同名线程链接，再次断言正文。保存 `10-thread-reopened.png`。
- **双章笔记隔离。** 第一章从列表重开后，从学习地图开始第二章，保存不同正文。两章的单元、线程和笔记 ID 必须各自不同。再次读取第一章，正文和版本均应保持不变。保存 `10b-second-chapter-saved.png`。
- **后端重启恢复。** `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh` 在同一数据根重启后端，用新浏览器会话从列表重开第一章，再从学习地图分别开始两章。核对两条线程及其笔记正文、版本和来源，最后只读查询 SQLite 确认两份最新正文。查看 `restart.txt`、`browser-result-restart.json`、`11` 到 `14` 的截图及 `counts.json`。
- **服务端证据。** 从 scratch DB 只读查询该线程 `note_id` 对应最新 `note_revisions.body_markdown`，确认与输入一致；`note_revisions` 数量应随保存增长。
- **线程目标。** 点击「调整任务/下一步」，修改下一步约定，点击「保存目标」；刷新并读取线程 bundle，核对新值。
- **布局持久化。** 在 `/learning` 打开两个内容、向右分屏、切换焦点；等待同步后刷新，核对 pane/tab 结构和服务端 workspace snapshot revision。
- **冲突路径。** 用两个隔离 context 打开同一笔记，A 保存后 B 基于旧 revision 保存。断言 B 显示冲突与「用当前草稿保存为新版本 / 重新载入最新草稿」，不得静默覆盖。
- **学习事实。** 完成 F-04 的一次作答/复习后，从公开历史或只读 DB 重读 Attempt、response、schedule/observation；不得只看提交成功 toast。

## Gotchas

- localStorage 草稿恢复只证明浏览器本地恢复。必须同时核对服务端最新 revision 才能宣称持久化。
- 两阶段共用同一个浏览器 profile 时，重启阶段的草稿可能来自 localStorage，整个恢复不被采信。ego 两阶段的 `ego-profile-<phase>.json` 必须记录不同的 profile ID。Playwright 每个阶段使用新的浏览器上下文，不能作为 ego 专用 profile 证据。
- `--profile real` / `VERIFY_PROFILE=real` 的跑法保留给需要登录态的 dogfood，但它不是隔离证据（`browser_profile_isolated=NO`），不能用来支持本功能文件的 `VERIFIED` 结论。
- Recall 回答草稿明确不跨刷新恢复；`/study` 和 `/review` 草稿是组件状态。期待这些草稿跨刷新恢复时标 `PARTIAL`，不是产品 bug 的自动判定。
- Coach 消息在 SQLite，`zhifan.agent-session` 只存 conversation/run/context 标识；不能靠 localStorage 证明对话持久化。
- 工作区中央复习 tab 是只读预览，草稿可能随快照保存，但不能提交。
- 布局/笔记/学习事实有不同 owner 和事务边界，验证一个不等于验证全部。
- 默认端到端覆盖线程草稿刷新、列表重开、双章笔记隔离与后端重启恢复；冲突、布局、Coach 历史和学习事实需补场景，当前为 `NOT RUN`。
- 冷重启只证明进程重启恢复：数据根、`HOME` 和端口都没换，也没有真实跨日。Windows 原生桌面另需平台验收。
- `browser-result-restart.json` 的 `noteRevision` 必须与重启前一致；变大说明恢复路径又写了一次草稿，而不是读回。

## 状态

- 线程草稿刷新与列表重开：`VERIFIED`。
- 后端进程重启恢复（同一数据根、新浏览器会话与新专用 profile）：`VERIFIED`（`11`–`13` 与 `browser-result-restart.json`）。
- 冲突、布局、Coach 历史、学习事实：`NOT RUN`。
- 真实跨日与 Windows 原生桌面：`NOT RUN`。
