# 自由探索旅程（能力目标 → 仪器 → 证据）

## Drive entry

- `entry_wsl`: `bash desktop/scripts/verify-windows.sh business`
- `entry_windows`: `pwsh -NoProfile -File desktop/scripts/verify-windows.ps1 -Journey business`
- `verify_case`: `desktop/scripts/verify-windows.ps1#free-thread-created`

从一句提问开始，不导入资料也能走完一次学习回合：写下能力目标、密封成不可变版本、
用一件只考该判据的仪器作答、读回证据账本与 claim profile。全程不创建 Document、
不创建 LearningUnit、不调用模型。#288 P2 的后端端点由 #285/#286 拥有；本文件覆盖
前端接线（能力目标区）、线程与目标版本的绑定（#153）与它的真实浏览器驱动。

## Sub-features

- `F-06-thread-entry`：今日学习台自由提问 → 无来源学习线程（`sourceRef: null`）。
- `F-06-objective-seal`：`POST /api/study-threads/{id}/objectives` 密封零素材能力目标
  并把这条线程绑定到它；界面显示目标版本、`no_material` 与 `not_applicable` 新鲜度。
- `F-06-instrument`：`POST /api/objectives/{id}/instruments` 生成一件真实仪器；
  `POST /api/questions/{id}/answer` 作答（正确答案与错误答案各一次）。
- `F-06-refusal`：判据不可执行时仪器被拒（422 `no_executable_instrument` + 原因），
  界面显示理由码与原因，且没有写入任何题目。
- `F-06-evidence`：`GET /api/objectives/{id}/evidence` 与 `.../claim-profile` 的结论呈现
  （支持 / 反对 / 不可判 / 无仪器）。
- `F-06-resume`：正常入口续学。`bundle.thread.objectiveVersionId` 是这条线程上次密封的
  版本；从 `/threads` 点回该线程、切到「2. 巩固测验」就回到那个版本与它的账本，URL 里
  不需要 `objective` 参数。
- `F-06-deeplink`：版本 ID 在 URL 的 `objective` 参数里时优先于线程绑定，刷新后回读同一
  版本与同一账本；同一线程更早的版本只能靠这个链接打开。
- `F-06-restart`：停掉并重启本次后端（同一隔离数据根）后，新浏览器会话从 `/threads`
  重开同一线程，正常入口回到同一版本，证据账本的 Attempt 集合与 claim profile 与重启前
  完全一致。

## How to get to it (user POV)

- `/` 今日学习台：在「想学的主题或问题」输入一句问题，点「开始学习」→ `/threads/:id`。
  这条线程没有来源资料（`sourceRef: null`），是资料旅程之外的第二个入口。
- 线程页把「2. 巩固测验」视图的最上方渲染为「能力目标」区：表单（动作 / 目标内容 /
  判据文本）→「密封能力目标」→「生成仪器」→「提交作答」→「证据账本」。
- 资料旅程（导入 → 组织教学 → 开始学习）进入的是同一个线程页与同一个教练面板；
  有来源的线程不渲染这个区，练习仍走既有题包与挑战。

## 线程记住哪个版本

- 绑定保存在服务端：`study_threads.objective_version_id`（m0153，外键指向
  `objective_versions`），归学习线程域；目标定义、题目、Attempt 与证据仍归学习语义层。
- 密封走 `POST /api/study-threads/{id}/objectives`：版本、绑定与命令回执在**同一个事务**
  里提交，所以不会出现「已密封但没有任何线程指向它」的中间态。重试同一个幂等键重放已
  提交的版本，不产生第二份。
- 默认值是「这条线程上次明确密封的版本」，不是全局最新版本，不按标题猜，也不存
  localStorage。「换一个能力目标」只清当前这一屏的选择：线程绑定不动，刷新后仍回到它，
  新的密封才会改写绑定。
- 旧记录（本步骤之前的线程，或无法证明归属的目标）读回 `objectiveVersionId: null`，
  界面仍是空白密封表单；那些目标只能按自己的 URL 打开。不做归属回填。
- 有来源资料的线程在这条入口返回 `409 THREAD_HAS_SOURCE`（判定与 `bundle.sourceState`
  同一个函数），不写入任何版本或回执：资料旅程不经过这里。

## Driving it with Playwright

入口：

```bash
node frontend/scripts/check-free-journey-browser.mjs
```

脚本自己起后端（临时数据目录 + 临时 `HOME`，无 Provider 凭据）与 Vite，用一次性
Chromium profile 驱动真实页面；Vite 只用后端 CORS 允许的 4173 / 5174，遇到占用就换一个，
不占 8010 / 5173 / 3199。Chromium 依次取 `CHROMIUM_BIN`、PATH 上的常见名字、
已安装的 Playwright 缓存。

步骤与断言（先走拒绝，再密封可执行的目标：线程最后密封的就是唯一有作答的版本）：

1. `/` 填 `#today-topic-input` 并点「开始学习」；`GET /api/study-threads/:id` 断言
   `thread.sourceRef === null`、`sourceState.status === "none"`、`thread.objectiveVersionId === null`。
2. 点工作台视图 `[data-testid="workbench-view-quiz"]`，断言 `thread-objective-section`
   出现在同一路由（`location.pathname` 未变），即没有第二个页面。
3. 填动作 / 目标内容 / 两条判据文本，点「密封能力目标」；读
   `[data-objective-version-id]`，`GET /api/objectives/:id` 断言 `grounding.sourceMode`
   为 `no_material`、`freshness.overall` 为 `not_applicable`，并断言版本 ID 进了 URL。
4. 点「生成仪器」；断言出现 `[data-testid="objective-instrument-refusal"]`，
   `data-objective-instrument-code` 为 `no_executable_instrument`，面板里逐字出现该码与
   后端原因；`claim-profile` 的 `coverageReasonCodes` 为 `["no_executable_instrument"]`，
   界面结论为 `no_instrument`，账本为 0 条，且不出现「未支持」这种泛化说法。
5. 点「换一个能力目标」（表单保留上一版的判据行，脚本像用户一样删掉多出来的那条），
   密封一个只考一条判据的目标，点「生成仪器」，再提交判据原文（应满足）和一句无关文本
   （不应满足）；每一步都以证据账本条数增长为信号。
6. `GET /api/objectives/:id/evidence` 断言 contributions 依次为 `supporting`、`counter`；
   `GET /api/objectives/:id/claim-profile` 断言 `supported` 与 `contested` 都为真、
   `coverageStatus === "observed"`、`coverageReasonCodes` 为空。界面侧断言两条账本行
   （`data-contribution`）与结论（`data-objective-claim-conclusion="both"`）与后端一致。
7. 带 `?tab=challenge&objective=<id>` 重新导航，断言回读同一版本、账本仍是两条、
   Attempt 没有新增（刷新只读）。
8. 收尾经公开 HTTP 比对增量：`GET /api/documents`（`total`）、逐资料
   `GET /api/documents/:id/learning-units`（单元数；资料为 0 时单元必然为 0，FK 保证）、
   `GET /api/agent/usage/daily`（`measuredCalls + unknownCalls + partialCalls` 即
   `provider_calls` 条数）。断言三者增量为 0，`study_threads` 增量为 1（整条旅程一条线程）。
   不打开数据库文件。
9. 重启恢复：关掉本次浏览器会话，`SIGTERM` 停掉本次后端进程，等端口真正空出来后用同一
   隔离数据根与端口起新进程（`restart.json` 记录前后 PID），再开一个新 Chromium 会话
   （新临时 profile，无 localStorage）。新会话先访问 `/threads`（正常入口）点回原线程，
   断言 `location.search` 没有 `objective=`、路由仍为原 `threadId`、标题不变、
   `study_threads` 与重启前相同；再点「2. 巩固测验」，断言
   `[data-objective-version-id]` 就是重启前那个有作答的版本（`objectiveVersionFromThreadList`），
   账本的 `data-attempt-id` 集合与 `data-contribution` 顺序、`claim-profile` 三字段均与
   重启前一致，界面仍是两条记录与 `data-objective-claim-conclusion="both"`。最后用带
   `?tab=challenge&objective=<旧版本>` 的 URL 断言同一线程更早的版本仍可打开（0 条记录、
   `no_instrument`）。结果写 `.logs/free-journey/<run-id>/`。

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
- 版本身份有两个来源，优先级固定：URL 的 `objective` 参数 > 线程保存的
  `objectiveVersionId`。正常入口（只有 `/threads` 点击）不带参数，所以它证明的是服务端
  绑定；驱动脚本因此也断言 `location.search` 里没有 `objective=`。
- 「换一个能力目标」不清线程绑定，只清这一屏；表单也不清空上一版的判据行，脚本要显式
  删掉多出来的那条（用户也会这么做）。
- 有来源资料的线程在这条入口返回 `409 THREAD_HAS_SOURCE`；不要用 `POST /api/objectives`
  绕过它去绑定，那样绑定不会发生。
- 重启恢复只证明进程重启：数据根、`HOME`、端口和 Vite 都没换，也没有真实跨日。

## 状态

- 前端接线：`IMPLEMENTED`（`frontend/src/components/study-thread/ThreadObjectiveSection.tsx`
  + `frontend/src/lib/clients/objectives.ts`，由 `frontend/src/pages/StudyThreadPage.tsx` 渲染）。
- 线程与目标版本的绑定：`IMPLEMENTED`（m0153、`backend/app/services/study_thread_objective.py`、
  `POST /api/study-threads/{id}/objectives`）。
- 真实浏览器驱动：`VERIFIED`（候选 SHA 与证据目录以 PR 为准：上列步骤 9/9 通过，
  `documents +0 / learning_units +0 / provider_calls +0 / study_threads +1`）。
- 后端进程重启恢复：`VERIFIED`（步骤 9；结果、重启前后 PID 与计数在
  `.logs/free-journey/<run-id>/result.json`、`restart.json`、`restart-before.json`；
  `objectiveVersionFromThreadList` 与重启前那个有作答的版本一致，`resumedWithoutObjectiveParam`
  为 `true`，两个 `attemptId` 前后一致）。
- 真实跨日：`NOT RUN`。
- 真实模型路径：`NOT RUN`（本旅程不需要模型，也没有付费调用）。
