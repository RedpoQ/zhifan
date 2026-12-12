# 学习状态持久化

## Drive entry

- `entry_wsl`: `bash desktop/scripts/verify-windows.sh business`
- `entry_windows`: `pwsh -NoProfile -File desktop/scripts/verify-windows.ps1 -Journey business`
- `verify_case`: `desktop/scripts/verify-windows.ps1#restart-keeps-documents-and-thread`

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
- **后端重启恢复。** `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh` 在资料旅程通过后停掉本次后端进程，用同一隔离数据根、HOME 与端口起新进程（`restart.txt` 记录前后 PID，`evidence-path.txt` 记录 `backend_pid_before/after` 与 `data_root`），再跑第二个驱动进程：**新的专用浏览器 profile**（两阶段各自的 `ego-profile-primary.json` / `ego-profile-restart.json` 的 `profileId` 必须不同）从 `/threads` 点回原线程，核对草稿正文与 `artifactNoteState.note.revision` 与重启前相同、`study_threads` 仍为 1；再对同一单元点「开始学习」，仍回到原线程。保存 `11-thread-reopened-after-restart.png`、`12-draft-restored-after-restart.png`、`13-same-thread-after-restart.png`，并保留 `browser-result-restart.json`、`doctor-after-restart.txt`、`health-after-restart.json`。
- **服务端证据。** 从 scratch DB 只读查询该线程 `note_id` 对应最新 `note_revisions.body_markdown`，确认与输入一致；`note_revisions` 数量应随保存增长。
- **线程目标。** 点击「调整任务/下一步」，修改下一步约定，点击「保存目标」；刷新并读取线程 bundle，核对新值。
- **布局持久化。** 在 `/learning` 打开两个内容、向右分屏、切换焦点；等待同步后刷新，核对 pane/tab 结构和服务端 workspace snapshot revision。
- **冲突路径。** 用两个隔离 context 打开同一笔记，A 保存后 B 基于旧 revision 保存。断言 B 显示冲突与「用当前草稿保存为新版本 / 重新载入最新草稿」，不得静默覆盖。
- **学习事实。** 完成 F-04 的一次作答/复习后，从公开历史或只读 DB 重读 Attempt、response、schedule/observation；不得只看提交成功 toast。

## Gotchas

- localStorage 草稿恢复只证明浏览器本地恢复。必须同时核对服务端最新 revision 才能宣称持久化。
- 两阶段共用同一个浏览器 profile 时，重启阶段的草稿可能来自 localStorage，整个恢复不被采信。两阶段必须各自一个新建专用 profile（驱动自动建与删），并把两份 `ego-profile-<phase>.json` 的 id 写成不同值。
- `--profile real` / `VERIFY_PROFILE=real` 的跑法保留给需要登录态的 dogfood，但它不是隔离证据（`browser_profile_isolated=NO`），不能用来支持本功能文件的 `VERIFIED` 结论。
- Recall 回答草稿明确不跨刷新恢复；`/study` 和 `/review` 草稿是组件状态。期待这些草稿跨刷新恢复时标 `PARTIAL`，不是产品 bug 的自动判定。
- Coach 消息在 SQLite，`zhifan.agent-session` 只存 conversation/run/context 标识；不能靠 localStorage 证明对话持久化。
- 工作区中央复习 tab 是只读预览，草稿可能随快照保存，但不能提交。
- 布局/笔记/学习事实有不同 owner 和事务边界，验证一个不等于验证全部。
- 默认端到端只实跑线程草稿刷新、列表重开与后端重启恢复；冲突、布局、Coach 历史和学习事实需补场景，当前为 `NOT RUN`。
- 冷重启只证明进程重启恢复：数据根、`HOME` 和端口都没换，也没有真实跨日。Windows 原生桌面另需平台验收。
- `browser-result-restart.json` 的 `noteRevision` 必须与重启前一致；变大说明恢复路径又写了一次草稿，而不是读回。

## 状态

- 线程草稿刷新与列表重开：`VERIFIED`。
- 后端进程重启恢复（同一数据根、新浏览器会话与新专用 profile）：`VERIFIED`（`11`–`13` 与 `browser-result-restart.json`）。
- 冲突、布局、Coach 历史、学习事实：`NOT RUN`。
- 真实跨日与 Windows 原生桌面：`NOT RUN`。
