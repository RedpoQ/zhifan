# 学习历史与学习证据

## Drive entry

- `entry_wsl`: `bash desktop/scripts/verify-windows.sh acceptance`
- `entry_windows`: `pwsh -NoProfile -File desktop/scripts/verify-windows.ps1 -Journey acceptance`
- `verify_case`: `desktop/scripts/verify-windows.ps1#acceptance-note-create-edit-readback`

用户回看已保存答案、冻结参考、自检与薄弱点，并在目标进度中区分活动、任务、自报和证据结论。

## Sub-features

- `F-05-history-list`：`/history/:documentId` 列出真实学习记录。
- `F-05-history-detail`：`/history/:documentId/:attemptId` 展示原答案、冻结参考、revision/instrument 身份与自检历史。
- `F-05-self-check`：保存/回看主观自主核对，不冒充系统评分。
- `F-05-weakness`：`/weakness` 与详情页只读查看未掌握点、原因和来源。
- `F-05-review-evidence`：复习页 Review Evidence 展示提示、回答、反馈与来源。
- `F-05-goal-progress`：目标进度分列活动完成、任务完成、自报和证据结论。
- `F-05-workspace-preview`：工作区复习 tab 只读预览，不支持提交。

## How to get to it (user POV)

- 资料卡片点击「学习历史」。
- 历史列表选择一条记录，或使用带 attemptId 的深链。
- 导航/旧链接进入「未掌握点」列表并选择详情。
- 复习页查看「Review Evidence」。
- `/goals/:goalId` 查看「学习进度（四类分开）」。
- `/learning` 的复习 tab 查看只读记录。

## Driving it with Playwright

Preconditions:

- F-04 已保存至少一条 recall、challenge 或 review response。
- 目标证据场景需要真实 goal、sealed goal version 与 bound ObjectiveVersion；不得手工拼证据行。
- 没有记录时先验证明确空状态，不把空状态写成历史功能通过。

- **历史列表。** 访问 `/history/:documentId`，记录资料 ID 与记录数。选择已知 attempt，等待 `/history/:documentId/:attemptId`。
- **原答案与参考。** 核对原答案、冻结参考、来源位置、revision 和 instrument 身份与提交时一致。保存列表、详情和动作日志。
- **自主核对。** 选择合成自评并保存，刷新后重读自检历史；页面应显示「主观记录，非系统评分」。
- **再次回忆。** 点击「再次主动回忆」，核对进入同一绑定单元的新 recall 流程，不把旧记录当作新答案。
- **薄弱点。** 从真实错误/提示依赖记录进入 weakness 列表或详情，核对原因、review 状态和来源摘录；旧任务不得显示可推进动作。
- **Review Evidence。** 在 `/review` 打开已有会话，逐项核对 prompt、hint、response、feedback、teaching segment 和下次检查建议。
- **目标证据。** 打开 `/goals/:goalId`，分别记录四类面板。严格证据需要密封版本；断言显示有界支持/反例/覆盖，不出现合并掌握度百分比。
- **第二读取。** 用公开 history/goal progress API 或只读 DB 重读同一事实，确认 UI 没有把自报当证据。

## Gotchas

- 自主核对是学习者主观记录，不是系统评分、掌握证明或 weakness 自动消除。
- 历史详情依赖冻结快照；当前资料 reprocess 后仍应能回看旧 reference/revision。
- 工作区复习 tab 明确只读，不能在那里提交或安排下次检查。
- 目标进度四类必须分开；活动/任务完成、自报、证据结论不能合成一个百分比。
- 独立 evidence ledger/claim profile 浏览器路由当前未注册；只有目标进度消费投影服务。
- 本文件所有场景尚未实跑，状态为 `NOT RUN`。F-01 的空数据库不能作为这些功能的验收证据。
