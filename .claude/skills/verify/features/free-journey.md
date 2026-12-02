# 自由探索旅程（能力目标 → 仪器 → 证据）

从一句提问开始，不导入资料也能走完一次学习回合：写下能力目标、密封成不可变版本、
用一件只考该判据的仪器作答、读回证据账本与 claim profile。全程不创建 Document、
不创建 LearningUnit、不调用模型。#288 P2 的后端端点由 #285/#286 拥有；本文件覆盖
前端接线（能力目标区）与它的真实浏览器驱动。

## Sub-features

- `F-06-thread-entry`：今日学习台自由提问 → 无来源学习线程（`sourceRef: null`）。
- `F-06-objective-seal`：`POST /api/objectives` 密封零素材能力目标；界面显示目标版本、
  `no_material` 与 `not_applicable` 新鲜度。
- `F-06-instrument`：`POST /api/objectives/{id}/instruments` 生成一件真实仪器；
  `POST /api/questions/{id}/answer` 作答（正确答案与错误答案各一次）。
- `F-06-refusal`：判据不可执行时仪器被拒（422 `no_executable_instrument` + 原因），
  界面显示理由码与原因，且没有写入任何题目。
- `F-06-evidence`：`GET /api/objectives/{id}/evidence` 与 `.../claim-profile` 的结论呈现
  （支持 / 反对 / 不可判 / 无仪器）。
- `F-06-restore`：版本 ID 在 URL 的 `objective` 参数里，刷新后回读同一版本与同一账本。
- `F-06-restart`：停掉并重启本次后端（同一隔离数据根）后，新浏览器会话从 `/threads` 重开同一线程，证据账本的 Attempt 集合与 claim profile 与重启前完全一致。

## How to get to it (user POV)

- `/` 今日学习台：在「想学的主题或问题」输入一句问题，点「开始学习」→ `/threads/:id`。
  这条线程没有来源资料（`sourceRef: null`），是资料旅程之外的第二个入口。
- 线程页把「2. 巩固测验」视图的最上方渲染为「能力目标」区：表单（动作 / 目标内容 /
  判据文本）→「密封能力目标」→「生成仪器」→「提交作答」→「证据账本」。
- 资料旅程（导入 → 组织教学 → 开始学习）进入的是同一个线程页与同一个教练面板；
  有来源的线程不渲染这个区，练习仍走既有题包与挑战。

## Driving it with Playwright

入口：

```bash
node frontend/scripts/check-free-journey-browser.mjs
```

脚本自己起后端（临时数据目录 + 临时 `HOME`，无 Provider 凭据）与 Vite，用一次性
Chromium profile 驱动真实页面；Vite 只用后端 CORS 允许的 4173 / 4174，遇到占用就换一个，
不占 8010 / 5173 / 3199。Chromium 依次取 `CHROMIUM_BIN`、PATH 上的常见名字、
已安装的 Playwright 缓存。

步骤与断言：

1. `/` 填 `#today-topic-input` 并点「开始学习」；`GET /api/study-threads/:id` 断言
   `thread.sourceRef === null` 且 `sourceState.status === "none"`。
2. 点工作台视图 `[data-testid="workbench-view-quiz"]`，断言 `thread-objective-section`
   出现在同一路由（`location.pathname` 未变），即没有第二个页面。
3. 填动作 / 目标内容 / 判据文本，点「密封能力目标」；读
   `[data-objective-version-id]`，`GET /api/objectives/:id` 断言 `grounding.sourceMode`
   为 `no_material`、`freshness.overall` 为 `not_applicable`，并断言版本 ID 进了 URL。
4. 点「生成仪器」，先提交判据文本原文（应满足），再提交一句无关文本（不应满足）；
   每一步都以证据账本条数增长为信号。
5. `GET /api/objectives/:id/evidence` 断言 contributions 依次为 `supporting`、`counter`；
   `GET /api/objectives/:id/claim-profile` 断言 `supported` 与 `contested` 都为真、
   `coverageStatus === "observed"`、`coverageReasonCodes` 为空。界面侧断言两条账本行
   （`data-contribution`）与结论（`data-objective-claim-conclusion="both"`）与后端一致。
6. 带 `?tab=challenge&objective=<id>` 重新导航，断言回读同一版本、账本仍是两条、
   Attempt 没有新增（刷新只读）。
7. 点「换一个能力目标」，密封一个两条判据的目标，点「生成仪器」；断言出现
   `[data-testid="objective-instrument-refusal"]`，`data-objective-instrument-code` 为
   `no_executable_instrument`，面板里逐字出现该码与后端原因；`claim-profile` 的
   `coverageReasonCodes` 为 `["no_executable_instrument"]`，界面结论为 `no_instrument`，
   且不出现「未支持」这种泛化说法。
8. 收尾经公开 HTTP 比对增量：`GET /api/documents`（`total`）、逐资料
   `GET /api/documents/:id/learning-units`（单元数；资料为 0 时单元必然为 0，FK 保证）、
   `GET /api/agent/usage/daily`（`measuredCalls + unknownCalls + partialCalls` 即
   `provider_calls` 条数）。断言三者增量为 0，`study_threads` 增量为 1（整条旅程一条线程）。
   不打开数据库文件。
9. 重启恢复：关掉本次浏览器会话，`SIGTERM` 停掉本次后端进程，等端口真正空出来后用同一
   隔离数据根与端口起新进程（`restart.json` 记录前后 PID），再开一个新 Chromium 会话
   （新临时 profile，无 localStorage）。新会话先访问 `/threads`（正常入口）点回原线程，
   断言路由仍为原 `threadId`、标题不变、`study_threads` 与重启前相同；再确认这个列表入口
   不会自己挑一个目标版本（`objectiveVersionFromThreadList`），然后用带
   `?tab=challenge&objective=<id>` 的 URL 回读证据账本：`attemptId` 集合与
   `contribution` 顺序、`claim-profile` 三字段均与重启前一致，界面仍是两条记录与
   `data-objective-claim-conclusion="both"`。结果写 `.logs/free-journey/<run-id>/`。

## Gotchas

- 这不是资料旅程：`documents` / `learning_units` 增量为 0 是预期事实，不是「导入失败」。
- 支持 / 反对不是界面算的：结论只来自 `claim-profile`，账本行只来自 `evidence`；
  改文案可以，改判定不行（判据语义归 #286）。
- `no_executable_instrument` 必须逐字出现。写成「未支持」或留空白等于把后端的明确
  拒绝说成含糊失败。
- 作答条件是不可编辑的应用交付条件（`appDeliverySourceExposure` /
  `appDeliveryAssistance`），界面只显示键名；可执行性由后端判定，界面不预先筛选。
- 无来源线程只有一个练习入口：能力目标区。按单元的巩固题包（`ThreadPracticePackPane`）
  不再渲染，改为一行「题包需要资料」的说明，因为题包在该线程永远生成不出来（#303）。
  驱动脚本断言这条说明在场、题包区域与「巩固练习」标题都不在场。
- 无 Provider 时这条旅程照常可用（全程不调用模型）；教练讲解的可用性另见
  [`coach-workbench.md`](./coach-workbench.md)。
- 本地库是单写库（不是 WAL）：驱动在读请求与写请求重叠的瞬间会短暂失败，
  脚本对 5xx 做有限重试，4xx 立即失败（否则会掩盖取错的版本 ID）。
- 目标版本的唯一身份是 URL 的 `objective` 参数（`StudyThreadPage` 有意不存 localStorage 副本），
  所以从线程列表重开时能力目标区不会自己挑一个版本（实测 `objectiveVersionFromThreadList: null`）。
  重启恢复因此分两步核对：列表重开证明线程身份与「没有新增线程」，带 `objective=` 的 URL
  证明已保存的作答仍可读。没有「线程 → 目标版本」的读路径是已知边界，不是本旅程的失败。
- 重启恢复只证明进程重启：数据根、`HOME`、端口和 Vite 都没换，也没有真实跨日。

## 状态

- 前端接线：`IMPLEMENTED`（`frontend/src/components/study-thread/ThreadObjectiveSection.tsx`
  + `frontend/src/lib/clients/objectives.ts`，由 `frontend/src/pages/StudyThreadPage.tsx` 渲染）。
- 真实浏览器驱动：`VERIFIED`（候选 SHA 与证据目录以 PR 为准：上列步骤 8/8 通过，
  `documents +0 / learning_units +0 / provider_calls +0 / study_threads +1`）。
- 后端进程重启恢复：`VERIFIED`（步骤 9；结果、重启前后 PID 与计数在
  `.logs/free-journey/<run-id>/result.json`、`restart.json`、`restart-before.json`，
  线程与两个 `attemptId` 前后一致，`objectiveVersionFromThreadList` 为 `null`）。
- 真实跨日：`NOT RUN`。
- 真实模型路径：`NOT RUN`（本旅程不需要模型，也没有付费调用）。
