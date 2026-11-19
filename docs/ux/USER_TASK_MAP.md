# 用户任务地图（六场景）

更新时间：2026-11-12 · 静态核对基线：分支 `feat/ux-arch-20261113` @ `463d9bd2`
（基于 `main@0269d5e1`）

> **本文是什么**：以用户任务为单位，记录「触发 → 入口 → 动作 → 反馈 → 完成判定 → 失败恢复」
> 以及**当前代码是否支持**，每条判断附 `文件:行号`。
> **本文不是什么**：不改领域模型、不提后端重构建议、不替代 canonical sources。
> 产品行为以 [PRD](../PRD.md) / [UX_BASELINE](../UX_BASELINE.md) 为准，实现所有权与事务以
> [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) 为准，接口以 FastAPI 路由与
> service 为准（[API_CONTRACT](../API_CONTRACT.md) 自述「非当前完整 API Source of Truth」，
> 见 `docs/API_CONTRACT.md:3-6`）。
>
> **证据边界**：以下全部为**静态源码阅读**（`git grep -n` / 直接读文件）。本轮没有构建、
> 没有运行应用、没有真实模型调用，因此「已实现」只表示**代码路径存在且可达**，
> 不表示运行验收通过（[TEST_GATE](../TEST_GATE.md) 的状态分离要求）。
> 无法用静态阅读确认的项标 `UNVERIFIED`。
>
> **缺失的输入**：任务要求的 `.logs/AUDIT_UX_20261112.md` 在本 worktree 中不存在
> （`.logs/` 只有 `TASK_WORKER_A1.md`），但代码注释仍引用它
> （`frontend/src/components/layout/AppShell.tsx:61`、`frontend/src/components/layout/AgentDock.tsx:61`）。
> 本文的缺陷清单因此是**独立重建**的，不以上一轮审计为前提。

## 0. 状态图例与全局事实

| 标记 | 含义 |
| --- | --- |
| **已实现** | UI 入口 + 客户端 + 后端接口三段都能在源码里串起来 |
| **部分** | 能力存在但入口缺失/只挂在旧路径/字段不完整/语义被夸大 |
| **缺失** | 没有任何代码路径可达 |
| **UNVERIFIED** | 需要运行或外部环境才能确认 |

全局事实（六场景共用，后面不重复举证）：

1. 一级导航已冻结为四项，且与 PRD/UX_BASELINE 一致：
   `frontend/src/lib/routes.ts:89-95`（概览 `/`、笔记 `/notes`、目标 `/goals`、复习 `/review`），
   设置是独立低频入口 `frontend/src/lib/routes.ts:97`。
2. 路由注册：`frontend/src/routes/index.tsx:41-72`。旧路由全部仍可达
   （`/analysis`、`/read(ing)`、`/recall`、`/history`、`/study`、`/weakness`、`/upload`）。
3. 中央工作区 `/learning` 由外壳常驻挂载（`frontend/src/components/layout/AppShell.tsx:39-45`
   注释与 `WorkspaceArea`），页面元素本身是空组件（`frontend/src/pages/LearningPage.tsx:1-10`）。
   **关键事实**：生产代码里唯一调用 `workspaceStore.openTab` 的是笔记页
   （`frontend/src/pages/NotesPage.tsx:75`），因此**工作区当前实际只能打开笔记**；
   `reading` / `review` / `openui` 三类内容视图虽已注册
   （`frontend/src/components/workspace-host/registry.ts:120-134`），但没有任何页面打开它们。
4. 数据只经 `src/lib/api.ts` 与 `src/lib/clients/**`（`api.ts` 走 `getTransport()`：
   `frontend/src/lib/api.ts:74`、`frontend/src/lib/transport.ts`），符合 NAV/架构约束。
5. 无 Key / 无 runtime 时，本地能力不阻断：资料、笔记、回忆、复习会话与旧复习队列都不读
   LLM 配置（`backend/app/api/recall.py:1` 注释；`docs/CURRENT_PRODUCT_SCOPE.md` §2.2）。

---

## A. 首次学习：导入资料 → 阅读 → 记录理解 → 存笔记（不得强制先建目标）

### A.1 触发处境

用户手上有一份 PDF/DOCX/Markdown/PPTX，想直接开始读并把自己的理解留下来。没有任何目标、
没有配置模型、也没有笔记。

### A.2 入口

| 入口 | 证据 |
| --- | --- |
| 概览「导入资料」按钮 | `frontend/src/pages/OverviewPage.tsx:221-227` |
| 资料中心 `/upload` | `frontend/src/routes/index.tsx:48`、`frontend/src/pages/UploadPage.tsx:54` |
| 概览「资料中心」链接 | `frontend/src/pages/OverviewPage.tsx:271` |

`/upload` 不在四项一级导航里（`frontend/src/lib/routes.ts:89-95`）。PRD §5 允许
「资料路径用于兼容」，但当前从导航到资料中心只有概览里那一个入口。

### A.3 动作序列

| # | 用户动作 | 调用 | 系统反馈 | 证据 |
| --- | --- | --- | --- | --- |
| A1 | 选择文件上传 | `POST /api/documents/upload` | 上传中不显示伪造百分比；返回解析状态 | `frontend/src/lib/api.ts:184-215`、`frontend/src/components/workspace/UploadCard.tsx:183`、`frontend/src/pages/UploadPage.tsx:163` |
| A2 | 等解析 | 轮询资料状态 | `已解析 / 解析中 / 解析失败 / 状态未知` | `frontend/src/pages/UploadPage.tsx:24-26` |
| A3 | 打开学习单元 | 跳 `/analysis/:documentId`，并写「当前资料」指针 | 学习单元列表（要点/补充提示，标注为规则预览） | `frontend/src/pages/UploadPage.tsx:40-46`、`frontend/src/pages/AnalysisPage.tsx:881-906` |
| A4 | 阅读完整正文 | `GET /api/documents/{id}/learning-units/{unitId}/reading` | 正文 + 来源面板 + 不可定位提示 | `frontend/src/pages/AnalysisPage.tsx:721`、`frontend/src/pages/ReadingPage.tsx:14-36`、`frontend/src/lib/api.ts:87` |
| A5 | 记录理解（主动回忆） | `POST .../recall`，提交后 `POST /api/recall/questions/{id}/answer` | **保存成功后才显示冻结参考**；自评是主观记录 | `frontend/src/pages/AnalysisPage.tsx:724`、`frontend/src/pages/RecallPage.tsx:62-80`、`frontend/src/pages/RecallPage.tsx:117` |
| A6 | 存笔记 | `POST /api/notes` | 新建「未命名笔记」并打开到工作区 | `frontend/src/pages/NotesPage.tsx:130-137`、`frontend/src/lib/clients/notes.ts:292` |

### A.4 系统反馈

- 上传/解析：状态来自后端，不合成进度条（`frontend/src/pages/UploadPage.tsx:163`）。
- 阅读：失败与「不可定位」分别显示（`frontend/src/components/reading/ReadingErrorAlert.tsx`、
  `ReadingUnlocatableAlert.tsx`）。
- 回忆：提交前不显示参考，提交后显示「冻结参考 + 四枚举自评」
  （`frontend/src/pages/RecallPage.tsx:117`、`frontend/src/components/study/LearningRecordView.tsx`）。

### A.5 完成的判定（用户凭什么知道做完了）

- 资料：列表里状态是「已解析」，且能进入学习单元
  （`frontend/src/pages/UploadPage.tsx:24-26`、`frontend/src/pages/AnalysisPage.tsx:513-527`）。
- 阅读：正文与来源可见（`frontend/src/pages/ReadingPage.tsx:14-36`）。
- 回忆：出现「已保存记录与自主核对」，含原始回答与冻结参考（`RecallPage.tsx:105`）。
- 笔记：保存后状态行显示 `已保存为 revision N`（`frontend/src/components/notes/NoteView.tsx:377-380`）。

### A.6 失败与恢复

| 失败 | 当前行为 | 证据 |
| --- | --- | --- |
| 不支持的格式 / 过大 / 无文本 | 明确文案，不产生资料 | `frontend/src/lib/api.ts:178-183` |
| 解析失败 | `issue` 状态卡 + 重试 | `frontend/src/pages/UploadPage.tsx:24-26`、`UploadCard.tsx` |
| 回忆提交失败 | 保留回答与提交标识，**不展示参考**，可重试 | `frontend/src/pages/RecallPage.tsx:101` |
| 笔记保存冲突 | 保留本地草稿 + 显示服务端 revision，由用户选择「读取最新版本 / 放弃草稿」 | `frontend/src/components/notes/NoteView.tsx:344-360` |

### A.7 依赖的后端能力

上传与解析 `backend/app/api/documents.py:67`、学习单元 `backend/app/api/learning_units.py:45`、
阅读 `backend/app/api/documents.py:394`、回忆与历史 `backend/app/api/recall.py:39-80`、
笔记 `backend/app/api/notes.py:156-229`。

### A.8 当前实现状态

| 步骤 | 判定 | 证据与缺口 |
| --- | --- | --- |
| A1–A3 导入/解析/单元 | **已实现** | 见 A.3；未验证真实解析质量（`docs/CURRENT_PRODUCT_SCOPE.md` §4） |
| A4 阅读 | **已实现** | `ReadingPage` + reading API；PDF/PPTX 页级定位边界见 `CURRENT_PRODUCT_SCOPE.md` §4 |
| A5 记录理解 | **部分** | 只在**旧回忆路径**（`/recall/:documentId/:unitId`）可达：入口是学习单元详情里的「直接主动回忆」（`AnalysisPage.tsx:724`）。新的复习会话（`/review`）**没有参考可看**（见 C）。 |
| A6 存笔记 | **部分** | 能建、能编辑正文；但**标题不可编辑**（`NoteView.tsx:249-251` 只渲染 `<p>`，保存只发 `bodyMarkdown`：`NoteView.tsx:203-207`），所以笔记会一直是「未命名笔记」；**无删除入口**（`deleteNote` 客户端存在 `clients/notes.ts:321`，无调用方）。 |
| 「不得强制先建目标」 | **已实现** | 四个入口都不读目标即可用：`NotesPage` 只把 `listGoals` 用于筛选（`NotesPage.tsx:106-122`），失败时明确降级（`NotesPage.tsx:302-311`） |

### A.9 A 的缺口

1. **阅读/回忆到笔记没有任何衔接**：`notes` 表没有资料/单元外键
   （`backend/app/storage/migrations/m0003_notes.py:42-75`），`note_links` 只连笔记
   （`backend/app/storage/migrations/m0010_note_links.py:49-60`）。用户无法说「这篇笔记来自这页资料」。
2. **笔记标题与删除不可达**（见 A.8）。
3. 资料中心不在四项导航内，首次用户只能从概览进入（可接受，但要在 IA 里写明，见
   [INFORMATION_ARCHITECTURE](INFORMATION_ARCHITECTURE.md) §1）。

---

## B. 长期学习：建目标 → 写完成条件 → 关联资料与笔记 → 记录活动 → 用真实证据看进展

### B.1 触发处境

用户有一个数周级的目标（考试 / 作品 / 开放学习），需要方向、完成条件和「我到底有没有进展」
的可核对依据。

### B.2 入口

`/goals`（列表）与 `/goals/:goalId`（详情深链），同一个页面组件：
`frontend/src/routes/index.tsx:42-44`、`frontend/src/lib/routes.ts:48-54`、`goals.ts:131-166`
（`goalDetailPath` / `goalIdFromPath`）。目标身份只来自 URL（`GoalsPage.tsx:135-142`）。

### B.3 动作序列

| # | 用户动作 | 调用 | 系统反馈 | 证据 |
| --- | --- | --- | --- | --- |
| B1 | 新建目标（名称/简称/类型/截止/周预算/完成标准） | `POST /api/goals`（幂等：请求 id 作为 goalId） | 成功后跳到该目标详情深链 | `frontend/src/pages/GoalsPage.tsx:568-644`、`frontend/src/lib/clients/goals.ts:350`、`backend/app/api/goals.py:213` |
| B2 | 写完成条件 | 同上（创建时一个字段） | 详情卡「完成条件」；留空就说「尚未设置完成标准」 | `GoalsPage.tsx:762-777` |
| B3 | 关联资料与笔记 | **无入口** | — | 见 B.8 |
| B4 | 记录活动 | 「记录软件外学习」自报：`POST /api/external-learning-reports` | 保存为 `user_report / 未验证`，解析预览 | `GoalsPage.tsx:1016-1023`、`frontend/src/components/goals/ExternalLearningForm.tsx:13-62`、`backend/app/api/activities.py:141` |
| B5 | 看进展 | `GET /api/goals/{id}/progress` | **四类分开、不合成百分比**：活动、任务、自报、证据结论 | `GoalsPage.tsx:778-791`、`frontend/src/components/goals/ProgressPanel.tsx:10-23`、`backend/app/api/goals.py:249`、`backend/app/services/goal_progress_service.py:282-311` |
| B6 | 计划与任务 | `POST /goals/{id}/plans` → `.../accept` → `POST /goals/{id}/plan-tasks/{taskId}` | 建议稿先保存，采纳后才成为当前版本；完成任务不改目标状态 | `GoalsPage.tsx:945-990`、`backend/app/services/goal_intent_service.py:1194-1330` |
| B7 | 生命周期 | `POST /goals/{id}/lifecycle` | 事件流追加；公告用响应体状态 | `GoalsPage.tsx:449-465`、`backend/app/services/goal_intent_service.py:852-926` |

### B.4 系统反馈

- 进度只复述计数：`ProgressPanel.tsx:10-23` 明确「没有总数、没有环、没有百分比」；
  载荷 `combinedPercentage` 恒为 `null`（`goal_progress_service.py:306`）。
- 证据结论按 ObjectiveVersion 分别给出 supported / contested / coverage；没有密封版本时
  `not_established`，并写明「不等于能力为零」（`goal_progress_service.py:221-281`）。
- 下一步行动只从真实状态推导（生命周期、意图版本、完成标准、任务状态）：
  `GoalsPage.tsx:107-142`。

### B.5 完成的判定

- 创建：目标出现在列表且 URL 是 `/goals/<id>`（`GoalsPage.tsx:357-361`）。
- 完成条件被确认：完成条件卡显示确认状态与时间（`CompletionConfirmationNotice`，
  `GoalsPage.tsx:772-776`；后端 `backend/app/services/goal_intent_service.py:942-975`）。
- 目标结束：生命周期显示「目标已完成 / 已归档」并由公告确认（`GoalsPage.tsx:556-563`）。

### B.6 失败与恢复

| 失败 | 当前行为 | 证据 |
| --- | --- | --- |
| 详情读不到 | 留在页面报错 + 「返回目标列表」，**不自动跳到别的目标** | `GoalsPage.tsx:686-706` |
| 列表读失败 | 「这不代表没有目标」 | `GoalsPage.tsx:657-661` |
| 完成条件版本冲突（409） | 显示「已被更新，请刷新」，并真的重读 | `GoalsPage.tsx:421-432` |
| 幂等冲突 | 作废该提交意图，重新生成请求 id | `GoalsPage.tsx:65-72`、`GoalsPage.tsx:291-303` |
| 进度投影读不到 | 说「进度还没有读回来：这里不填 0」 | `GoalsPage.tsx:82-105` |

### B.7 依赖的后端能力

目标与计划 `backend/app/services/goal_intent_service.py`、进度投影
`backend/app/services/goal_progress_service.py`、活动与自报
`backend/app/services/activity_service.py:251-555`、外部报告解析
`backend/app/services/external_learning_service.py:217-355`。

### B.8 当前实现状态

| 步骤 | 判定 | 证据与缺口 |
| --- | --- | --- |
| B1 建目标 | **已实现** | 名称+类型即可创建，其余可选（`GoalsPage.tsx:600-640`） |
| B2 完成条件 | **部分** | 只能创建时写；**之后不能编辑**：客户端有 `updateGoalIntent`
（`frontend/src/lib/clients/goals.ts:354-360`），但**全仓库无调用方**（`git grep updateGoalIntent frontend/src` 只命中定义）。改名/改截止/改完成标准都需要它。 |
| B3 关联资料与笔记 | **缺失（对用户不可达）** | ①笔记↔目标有完整后端 + 客户端 + 组件：`backend/app/services/note_service.py:918-953`、`frontend/src/lib/clients/notes.ts:423`、`frontend/src/components/notes/NoteOrganizer.tsx:2-12`，但 **`NoteOrganizer` 没有被任何页面/视图挂载**（`git grep NoteOrganizer frontend/src` 只有自身与测试）。②资料↔目标只有内部 `objective_learning_unit_bindings`（`backend/app/storage/schema.sql:284-295`），**无公共 API/UI**（`docs/CURRENT_PRODUCT_SCOPE.md` §2.3 INTERNAL-ONLY）。③`activity_resources` 允许 `note/document`（`backend/app/services/activity_service.py:60`），但没有任何前端 client 调用 `/api/activities`。 |
| B4 记录活动 | **部分** | 只有「外部自报」一条写路径（`ExternalLearningForm`），没有「开始/结束一次学习活动」的 UI；`backend/app/api/activities.py:92-158` 无前端 client（`frontend/src/lib/clients/` 无 activities 模块）。 |
| B5 真实证据看进展 | **部分** | 投影是真的、四类分开、无伪百分比（B.4）。但证据结论要求**密封 GoalVersion**（`goal_progress_service.py:222-233`），而 UI 无法创建/密封 Objective（目标页只建 capability/phase/plan），所以真实使用中这一格几乎恒为 `not_established`。 |
| B7 生命周期 | **已实现** | 允许转换在后端冻结：`goal_intent_service.py:104-109`（active→paused/completed/archived；completed→archived；archived 终态） |

### B.9 B 的缺口

1. 目标意图（名称/截止/预算/完成标准）创建后不可改 → 与 PRD P0-04「创建与修改目标」不符。
2. 笔记↔目标关系已建好但**无 UI**；资料↔笔记/资料↔目标没有产品级关系。
3. 「活动」在产品里只有自报入口，`learning_activities`/`observations` 无 UI。
4. 「证据结论」在无 Objective 的情况下永远是 `not_established`；这是**能力缺口**，不是文案问题。

---

## C. 知识复习：从笔记/内容建复习任务 → 先独立回忆 → 再看答案 → 提交反馈 → 依据已核验规则安排下次

### C.1 触发处境

用户想复习某个具体内容（一个学习单元、一篇笔记、一个概念），并希望「下次什么时候再来」有依据。

### C.2 入口

| 入口 | 现状 | 证据 |
| --- | --- | --- |
| 学习单元「为这个单元开始复习」 | 真实存在，创建 `review_session` 并写入第一道回忆题 | `frontend/src/pages/AnalysisPage.tsx:745-838` |
| `/review` | 待处理队列 + 作答区 + 已结束会话回看 | `frontend/src/routes/index.tsx:47`、`frontend/src/pages/ReviewPage.tsx:302-420` |
| 旧复习队列 `/weakness` | **不是只读**：队列可开始复习，然后进旧工作台 `/study` 作答/验证；状态由 `review_task_service` 判定 | `ReviewPage.tsx:651-659`、`frontend/src/pages/WeaknessPage.tsx:44-110`（`startReviewTask` 在 `:102`） |

### C.3 动作序列

| # | 用户动作 | 调用 | 系统反馈 | 证据 |
| --- | --- | --- | --- | --- |
| C1 | 在单元上开一次复习 | `POST /api/review-sessions` + `POST .../prompts`（幂等键含本地日期） | 跳到 `/review`；失败时说明「会话已创建但题目没写入」 | `AnalysisPage.tsx:775-812`、`frontend/src/lib/clients/review.ts:427-470`、`backend/app/api/review_sessions.py:140-193` |
| C2 | 开始这回复习 | `POST .../activate`（带 `expectedRevision`） | 只有 `active` 能作答 | `ReviewPage.tsx:488-497`、`ReviewPage.tsx:221-235`、`backend/app/services/review_session_service.py:582-616` |
| C3 | 独立回忆并作答 | `POST .../responses`（内容幂等键 + 可选自评） | 落库为 `review_responses`，来源 `user_report` | `ReviewWorkspace.tsx:258-320`、`backend/app/services/review_session_service.py:796` |
| C4 | 取分级提示 | `POST .../hints` | 本机按会话事实生成 1..N 层提示，不含答案；最多 3 层 | `ReviewWorkspace.tsx:322-370`、`ReviewWorkspace.tsx:100-104` |
| C5 | 提交反馈/核对结论 | `POST .../responses/{id}/feedback` | 反馈是独立记录，模型判定与用户自报分开 | `ReviewWorkspace.tsx:372-420`、`backend/app/services/review_session_service.py:884` |
| C6 | 安排下次复习 | `POST .../schedules`（明天/3 天/7 天后） | 写入 `review_schedules`，并显示后端给出的「算法依据」 | `ReviewWorkspace.tsx:422-448`、`ReviewWorkspace.tsx:631-664`、`backend/app/services/review_session_service.py:1176-1221` |
| C7 | 结束/放弃 | `POST .../close` | 文案固定「只表示活动结束，不代表已经掌握」 | `ReviewPage.tsx:252-300`、`frontend/src/lib/clients/review.ts:245`、`backend/app/services/review_session_service.py:617-666` |

### C.4 系统反馈

- 会话状态四值：`prepared / active / completed / abandoned`
  （`frontend/src/lib/clients/review.ts:29`），转换由后端独占（C.8）。
- `mastery` 与 `capabilityConclusion` 恒为 `null`，前端不补
  （`clients/review.ts:142`、`clients/review.ts:162`、`ReviewWorkspace.tsx:5-10`）。
- 无题目时不造示例题（`ReviewWorkspace.tsx:385-405`）。

### C.5 完成的判定

- 一次复习「做完」= 会话结束并移到「已结束的复习」，可只读回看题目/作答/自评
  （`ReviewPage.tsx:556-620`）。
- **不提供**「已经掌握」的完成判定（有意为之，`ReviewWorkspace.tsx:5-10`）。

### C.6 失败与恢复

| 失败 | 当前行为 | 证据 |
| --- | --- | --- |
| `prepared` 会话直接提交 | 前端禁用输入 + 说明先开始；后端 409 也会翻成可读文案 | `ReviewWorkspace.tsx:255-268`、`review_session_service.py:796-830` |
| 状态被别处改（revision 冲突） | 显式错误，不乐观改状态 | `review_session_service.py:606-610`、`ReviewPage.tsx:522-527` |
| 排期读不到 | 明确「这里不会显示任何下次复习日期」 | `ReviewPage.tsx:362-371` |
| 模型未配置 | 只有模型相关动作禁用，作答照常 | `ReviewPage.tsx:320-336` |
| 重复点击 | single-flight + 幂等键 → `already_applied` | `ReviewWorkspace.tsx:13-16`、`ReviewPage.tsx:96-98` |

### C.7 依赖的后端能力

`backend/app/services/review_session_service.py`（会话/题目/提示/作答/反馈/排期）、
`backend/app/services/review_task_service.py`（旧 ReviewTask 状态机，仍独立存在）、
`backend/app/api/review_sessions.py:140-337`。

### C.8 当前实现状态

| 步骤 | 判定 | 证据与缺口 |
| --- | --- | --- |
| C1 创建复习 | **部分** | 只有 `resource_section`（学习单元）一个入口。后端 `validate_scope` 支持
`note / concept / resource_section / capability / phase`（`review_session_service.py:169-220`、
`221-296`），但**没有「从笔记/概念/能力/阶段创建复习」的 UI**；`createReviewSession` 只在
`AnalysisPage.tsx:778` 一处被调用。 |
| C2 先独立回忆 | **部分** | 题干在作答前就完整显示（`ReviewWorkspace.tsx:457-473`）；「独立」只靠流程约定，
没有「先写再看参考」的强制阶段。回忆题正文由本地文案按单元标题生成
（`AnalysisPage.tsx:765` → `unitReviewPromptBody`），不是从笔记内容反查。 |
| C3 再看答案 | **缺失（当前领域模型里没有答案）** | 复习会话只有 prompt/hint/response/feedback 四类事实
（`backend/app/storage/migrations/m0006_review_sessions.py:76-217`、`m0009_review_feedback.py:52-70`），
**没有任何标准答案/参考字段**。「冻结参考」只存在于旧回忆路径
（`frontend/src/pages/RecallPage.tsx:117`、`/api/recall/.../answer` 响应）。 |
| C4 提交反馈 | **部分** | 自评（3 值）与核对结论（verdict+body）都能写；但都标 `user_report`，
没有接通模型判定（`ReviewWorkspace.tsx:548-550` 明说「模型判定与你的补充分开显示」，
但模型一侧没有生成路径）。 |
| C5 已核验规则安排下次 | **部分** | 间隔由用户在 1/3/7 天里选（`ReviewWorkspace.tsx:100-104`），后端只记录
`scheduled` 与理由（`review_session_service.py:1118-1162` 生成 `reasons`）。没有自适应算法；
PRD §7 也把自动排期列为候选。 |
| 旧 ReviewTask 兼容 | **已实现**（但入口在旧路径） | 四值状态与重开规则独立保留在 `review_task_service.py:101-120`、`490-560`；
`/review` 不读写它（`ReviewPage.tsx:651-659`），写路径是 `/weakness` → `/study`（`WeaknessPage.tsx:102`） |

### C.9 C 的缺口

1. **无法从笔记创建复习**（后端支持 `note` scope，无 UI）。
2. **没有「答案」**：brief 假设的「再看答案」在本领域模型里不存在。见 §F 冲突点 1。
3. 复习题不来自笔记内容，只来自单元标题 + 本地文案。
4. `/review` 空态标题写「今天没有到期复习」（`ReviewPage.tsx:373`），但待处理队列来源是
   `listReviewSessions({limit:20})` 的全部 `prepared/active` 会话（`ReviewPage.tsx:131-143`），
   **没有按 `dueAt` 过滤**；排期只用于展示（`ReviewPage.tsx:383-405`）。文案与数据来源不一致
   （详见 [STATE_MATRIX](STATE_MATRIX.md) §3（冲突 C-1））。

---

## D. 恢复工作：关闭后重开 → 找到上次内容/未保存草稿/待解决问题

### D.1 触发处境

用户昨天在读一份资料、写一篇笔记、做一次复习；今天打开应用，希望直接回到原处，
并且知道哪些东西还没做完、哪些已经变了。

### D.2 入口

概览（`/`）是唯一的「今天从哪里继续」页面：`frontend/src/pages/OverviewPage.tsx:182-190`。

### D.3 动作序列与当前事实

| # | 用户期望 | 当前事实 | 判定 | 证据 |
| --- | --- | --- | --- | --- |
| D1 | 记得上次学的资料 | 浏览器会话指针存 `localStorage`，概览拿到服务端资料列表后校验，指针失效就清掉 | **已实现** | `frontend/src/lib/document-session.ts:48-98`、`OverviewPage.tsx:173-179` |
| D2 | 上次打开的标签/分屏 | 工作区状态是模块级内存单例，**明确不持久化** | **缺失** | `frontend/src/lib/workspace/workspace-store.ts:6-9`；`workspace-persistence.ts:67` 只有测试调用（`workspace-persistence.test.ts`），无生产挂载 |
| D3 | 未保存的笔记草稿 | 草稿按资源身份存内存，刷新/重启即丢 | **部分**（同一会话内切页不丢，重启丢） | `frontend/src/lib/workspace/resource-draft-store.ts:1-14`、`NoteView.tsx:17-20` |
| D4 | 未保存的回忆草稿 | 页面明确写「草稿仅保留在本页，切换任务或刷新不会恢复」 | **缺失（且已明示）** | `frontend/src/pages/RecallPage.tsx:117` |
| D5 | 未保存的 Agent 输入 | 面板关闭/切换模块不丢，重启丢；界面标「仅本次工作台会话」 | **部分** | `frontend/src/components/layout/AgentDock.tsx:369` |
| D6 | 「待解决问题」列表 | 没有 unresolved-question 对象/表/页面 | **缺失** | 全仓库无该模型（`git grep -n "未解" frontend/src backend/app` 无实现） |
| D7 | 对象被删 | 笔记：`note_links` 读出 `deleted` 状态并可提示；资料：没有删除接口；当前资料指针失效会清空 | **部分** | `frontend/src/components/notes/NoteLinks.tsx:36-47`、`backend/app/services/note_service.py:494-540`、`OverviewPage.tsx:173-179` |
| D8 | 数据被别人改过 | 笔记保存带 `expectedRevision`，冲突保留草稿；复习/目标都带 revision 或 expected 状态 | **已实现** | `NoteView.tsx:19-21`、`note_service.py:402-493`、`review_session_service.py:582-616`、`goal_intent_service.py:868-874` |
| D9 | 加载失败 | 每页独立错误态 + 重试，不把失败画成空 | **已实现** | `OverviewPage.tsx:110-120`、`OverviewPage.tsx:130-160`、`NotesPage.tsx:331-338`、`ReviewPage.tsx:347-371`、`GoalsPage.tsx:657-661` |
| D10 | 本地服务未起来 | 启动门显示进度/失败原因/重试/诊断与最近日志 | **已实现** | `frontend/src/components/desktop/AppStartupGate.tsx:243-330` |

### D.4 系统反馈

- 概览三件事实分开、每张卡独立加载与失败（`OverviewPage.tsx:24-34`、`139-160`）。
- 「当前资料」指针在列表里找不到时静默清除、回到空状态（`OverviewPage.tsx:173-179`）。

### D.5 完成的判定

用户能在概览里看到「当前资料 / 目标 / 在学资料 / 最近活动」并能一键回到学习地图或工作区
（`OverviewPage.tsx:191-345`）。最近活动明确只来自「资料 + 复习会话」两类，不假装是完整流水
（`OverviewPage.tsx:68-90`、`14-24`）。

### D.6 失败与恢复

见 D.3 的 D7–D10。额外一条：概览的「继续学习」在指针存在但资料列表未回来时**既不猜有也不声称没有**
（`OverviewPage.tsx:212-219`），这是可复用的状态模板。

### D.7 依赖的后端能力

资料列表 `GET /api/documents`（`backend/app/api/documents.py:187`）、复习会话列表
（`backend/app/api/review_sessions.py:152`）、目标列表（`backend/app/api/goals.py:228`）。
工作区快照表存在但未接线：`backend/app/api/workspaces.py:46-56`、
`backend/app/storage/migrations/m0007_workspace_snapshots.py:33`。

### D.8 D 的缺口（影响排序见报告）

1. **工作区标签/分屏/草稿不跨重启**：PRD P0-01 要求「重启后找回未提交草稿」，
   当前只有「当前资料指针 + 单元选择」跨重启（`document-session.ts:135-158`）。
2. **没有「待解决问题」这个对象**，「上次未解问题」无法承载。
3. 概览不展示草稿存在性，用户不知道哪里还有没保存的东西。

---

## E. AI 辅助：选中片段 → 解释/提问/总结/找漏洞；产出区分来源/建议/用户确认成果；Agent 不可用时手动照常

### E.1 触发处境

用户在阅读资料或写笔记时选中一段话，希望 Agent 解释、追问、总结或找漏洞，并希望
「Agent 说的」和「我确认保存的」分开。

### E.2 入口

| 入口 | 现状 | 证据 |
| --- | --- | --- |
| 右侧 Agent 面板（全局） | 存在，一个输入框；就绪判定基于三份事实 | `frontend/src/components/layout/AgentDock.tsx:65-146`、`:239-397` |
| 上下文面板（`@分区` + 选区） | **组件存在但未挂载** | `frontend/src/components/workspace-host/ContextComposer.tsx:1-45`；`git grep ContextComposer frontend/src` 只命中自身与注释 |

### E.3 动作序列与当前事实

| # | 用户期望 | 当前事实 | 判定 | 证据 |
| --- | --- | --- | --- | --- |
| E1 | 选中一段文本 → 让 Agent 解释 | 阅读视图/笔记视图都没有选区上报；`ContextEnvelope` 类型里有 `selection`，但没有生产者 | **缺失** | `frontend/src/lib/workspace/context-envelope.ts:47-57`、`89-96`；`components/workspace-host/adapters/reading/reading-adapter.ts` 无 selection |
| E2 | 提问/总结 | 面板可用时 `POST /api/agent/runs`，只渲染 `text_delta` | **部分**（没有当前上下文，只有自由文本） | `AgentDock.tsx:273-303`、`AgentDock.tsx:329-335`、`frontend/src/lib/clients/agent.ts:283` |
| E3 | 区分来源/建议/已确认成果 | 后端有 `agent_actions` 四态与确认/拒绝接口；前端 client 也有；但面板不渲染任何动作 | **部分（后端已备、UI 缺失）** | `backend/app/storage/migrations/m0004_agent_tables.py:141-163`、`backend/app/api/agent.py:360-386`、`frontend/src/lib/clients/agent.ts:315-326` |
| E4 | 把 Agent 产出保存成成果 | `artifacts` 表 + `GET /api/artifacts/{id}` + `openui` 视图已注册；但没有任何页面打开 `openui` 标签 | **部分** | `backend/app/storage/migrations/m0012_artifacts.py:35-50`、`backend/app/api/artifacts.py:43`、`registry.ts:120-134` |
| E5 | Agent 不可用时手动流程照常 | 面板按 `no_runtime / no_profile / no_credential` 三态给出原因与「本地仍可用」 | **已实现** | `AgentDock.tsx:118-226`、`backend/app/api/agent.py:431-467` |
| E6 | 无 Key 时学习不受影响 | 阅读、笔记、资料解析与基础主动回忆不依赖模型；**检查题需要模型**（规则题生成已删除，见 `docs/decisions/ADR-model-is-required.md`），无模型时给出同一句配置引导 | **已实现** | `frontend/src/pages/RecallPage.tsx`、`frontend/src/components/model/ModelGuidance.tsx`、`backend/app/services/model_access.py`、`backend/app/api/recall.py` |

### E.4 系统反馈

- 未就绪时**不渲染输入框**，只给原因 + 指向设置（`AgentDock.tsx:180-226`）。
- 运行状态、错误、取消都是显式的（`AgentDock.tsx:329-345`、`:304-312`）。
- 一次只跟踪一个 run，运行中禁止二次发送（`AgentDock.tsx:271-302`、`:372-374`）。

### E.5 完成的判定

一次 Agent 交互「完成」= run 进入终态（`completed/failed/cancelled/interrupted`），
面板显示回复文本（`AgentDock.tsx:329-335`、`frontend/src/lib/clients/agent.ts:TERMINAL_RUN_STATES`）。
**当前没有「已保存成果」的完成判定**，因为动作确认与会话产物都不在 UI 上。

### E.6 失败与恢复

| 失败 | 当前行为 | 证据 |
| --- | --- | --- |
| 运行时未装配 | 「这个版本还没有接入 Agent 对话」+ 本地功能照常 | `AgentDock.tsx:65-67`、`:167-172` |
| 模型未配置 | 403/503 的 `reason` 翻成中文，不显示后端英文 | `AgentDock.tsx:108-124` |
| 面板关闭 | 停止轮询、丢弃在途 createRun；**不取消服务端 run**（已注明） | `AgentDock.tsx:243-266` |
| 语言/内容失败 | 面板内 `role="alert"` 显示 | `AgentDock.tsx:342` |

### E.7 依赖的后端能力

`backend/app/api/agent.py:263-497`、`backend/app/services/agent_store_sqlite.py`、
`backend/app/services/artifact_service.py:93-165`。

### E.8 E 的缺口

1. **选区上下文完全缺失**：没有选区捕获、没有上下文面板挂载，Agent 无法知道「这段话」。
2. **建议与确认不可见**：动作（proposed/confirmed）与产物（artifact）都没有 UI 出口，
   用户无法「接受/修改/拒绝」，与 PRD P0-06 不符。
3. Agent 面板不显示「来源」（引用的是哪份资料/哪篇笔记）。

---

## F. 模型配置：Provider / 计费 / 认证 / 协议 / 模型 / Runtime 六者分离；「密钥保存成功」≠「Agent 可用」

### F.1 触发处境

用户要把模型接进来，并且要能判断「我配的这一层，到底是哪一层好了」——
是密钥存了、连通了、还是 Agent 真的能跑。

### F.2 入口

设置 `/settings`（`frontend/src/routes/index.tsx:71`），分区「学习与模型」
（`frontend/src/pages/SettingsPage.tsx:117-127`）→ `DesktopSettingsCard`
（`frontend/src/components/settings/DesktopSettingsCard.tsx`）。

### F.3 六者的当前落点

| 维度 | 当前实现 | 判定 | 证据 |
| --- | --- | --- | --- |
| Provider | 内置 DeepSeek / MiMo 目录，ID 落库 | **已实现** | `backend/app/services/desktop_config_service.py:50-63`、`frontend/src/components/settings/DesktopSettingsCard.tsx:44-46` |
| 认证（Key） | 掩码显示、可清空、保存到独立 secret store；普通配置不存明文 | **已实现** | `DesktopSettingsCard.tsx:92-95`、`:150-158`、`backend/app/services/secret_store.py`、`docs/CURRENT_PRODUCT_SCOPE.md` §2 |
| 协议（base_url） | 可编辑 OpenAI-compatible base URL；可选模型列表来自 provider | **已实现** | `DesktopSettingsCard.tsx:121`、`:157`、`backend/app/models/desktop_config.py:20` |
| 模型 | 可手填/选择，支持远端拉取列表 | **已实现** | `DesktopSettingsCard.tsx:87-96`、`backend/app/models/desktop_config.py:104-108` |
| 计费 / 额度 | 没有账单、额度、用量页；`GET /api/agent/runs/{id}/usage` 存在但无 UI | **缺失（UI）** | `backend/app/api/agent.py:476-495`；`frontend/src/lib/clients/agent.ts:347` 有 client，无调用方 |
| Runtime | `GET /api/agent/capability` 拆成 `runtime_ready / profile_ready / credential_configured` 三事实 | **部分** | 后端 `backend/app/api/agent.py:431-467`；前端只在 **Agent 面板**读（`AgentDock.tsx:118-126`），**设置页不显示** |

### F.4 动作序列

| # | 用户动作 | 调用 | 系统反馈 | 证据 |
| --- | --- | --- | --- | --- |
| F1 | 选服务商 → 填 Key → 存 | `PUT /api/desktop/config` | 状态 `未配置 / 已配置 / 测试通过 / 测试失败` | `DesktopSettingsCard.tsx:24-31`、`:258-310` |
| F2 | 测试连接 | `POST /api/desktop/config/test` | 只说明连通性；失败不改已保存配置 | `DesktopSettingsCard.tsx:258-310`、`backend/app/api/desktop_config.py` |
| F3 | 打开 Agent 看能不能用 | `GET /api/agent/capability` + `GET /api/desktop/config/status` | 三选一原因 + 是否渲染输入框 | `AgentDock.tsx:118-126` |

### F.5 完成的判定

- 配置保存成功：卡片显示「已配置」+ 掩码 Key（`DesktopSettingsCard.tsx:24-31`）。
- 连接成功：显示「测试通过」，**但这不是 Agent 可用**。
- Agent 可用：只有 `runtime_ready && profile_ready && credential_configured` 才出现输入框
  （`AgentDock.tsx:118-126`）。

### F.6 失败与恢复

| 失败 | 当前行为 | 证据 |
| --- | --- | --- |
| Key 保存失败 | 显式错误，不写半配置 | `DesktopSettingsCard.tsx:300-310` |
| 连接测试失败 | 「测试失败」，不影响已保存配置 | 同上 |
| runtime 未装配 | 面板说「这个版本还没有接入 Agent 对话」，设置页不误导 | `AgentDock.tsx:198-205` |
| 设置页读不到 capability | 设置页根本不读 → **没有状态可显示** | `SettingsPage.tsx` 无 `getAgentCapability` 调用 |

### F.7 F 的缺口与冲突

1. **计费/额度缺失**（无数据结构、无 UI、无接口）。PRD §7 没有把它列为 P0，属可接受缺口，
   但 brief 要求「六者分离」，所以要在 IA 里显式标注「当前不提供」而不是放一个空卡。
2. **Runtime 事实不进设置页**：设置页只显示本地服务诊断
   （`SettingsPage.tsx:139-145`、`backend/app/api/agent.py` 的 capability 未被使用），
   于是「密钥保存成功」与「测试通过」在设置页是**最高级别的好消息**，
   而真正的可用性判断在另一个面板里。这不是文案 bug，是**事实分布不一致**。
3. 与 brief 的冲突点见 §G。

---

## G. 与 brief 的冲突点（每条给两个选项）

### G.1 brief C「再看答案」

- **冲突**：brief 假设复习流程里有「答案/参考」可揭示；代码事实是复习会话只有
  prompt/hint/response/feedback，没有任何答案字段
  （`m0006_review_sessions.py:76-217`、`m0009_review_feedback.py:52-70`），
  而「冻结参考」只在旧的 `/recall` 路径上（`RecallPage.tsx:117`）。
- **选项 1（不改领域模型）**：把「再看答案」实现为「看来源原文 + 用户核对说明」，
  即 C5 已有能力；文档与文案不再承诺「标准答案」。
- **选项 2（改领域语义）**：给 `review_session_prompts` 增加 reference/answer 字段，
  并在作答后才允许读取。这属于新增领域语义，需要 ADR 与 `ARCHITECTURE_CONTRACT` 评审，
  且要处理与「不得提前展示答案线索」（`docs/DESIGN.md` §6.3）的边界。

### G.2 brief B「关联资料与笔记」

- **冲突**：笔记没有资料外键（`m0003_notes.py:42-75`），只有笔记↔笔记/目标/文件夹/标签。
- **选项 1**：不新增关系，用 `learning_activities + activity_resources`（已允许 `note`/`document`，
  `activity_service.py:60`）表达「这次学习同时涉及这份资料和这篇笔记」，UI 只展示活动资源。
- **选项 2**：新增 `note_resources` 关系表。这是新领域模型，需 ADR，并明确删除连带规则。

### G.3 brief D「未保存草稿可恢复」

- **冲突**：草稿按设计**不落盘**（`resource-draft-store.ts:1-14`），而 PRD P0-01 要求
  「重启后……未提交草稿」。当前实现与 PRD 有距离，与 brief 直接冲突。
- **选项 1**：把 PRD 的「草稿恢复」降级为「草稿不自动成为正式记录，且离开页面前有提示」
  （需要产品决定，不属本轮）。
- **选项 2**：为笔记草稿增加本地持久化（需要新存储决定与清理/冲突语义，属架构变更）。

### G.4 brief F「六者分离」

- **冲突**：计费维度在代码里不存在（无字段/接口/UI）；Runtime 只在 Agent 面板可见。
- **选项 1**：IA 里把「计费」标为「当前不提供」，Runtime 移到设置页（展示已有只读接口，
  不新增后端能力）。
- **选项 2**：先只在文档里记录缺口，不改界面（本轮默认）。

## H. 六场景共同缺口（按影响排序，详细证据见各节）

1. **选区上下文缺失**（E1）：Agent 无法针对「这段话」工作，P0-02/P0-06 的核心路径断开。
2. **工作区只承载笔记**（§0 事实 3）：阅读/复习/OpenUI 视图已注册但从不打开，
   「中央工作区」名不副实；D2 的标签持久化因此也没有用户可见收益。
3. **草稿不跨重启**（D3/D4）与 PRD P0-01 冲突。
4. **笔记缺来源关系与标题编辑**（A6/B3）：笔记是「孤立文本」，无法回访来源。
5. **目标意图不可编辑、活动无 UI、证据恒为 not_established**（B2/B3/B4/B5）。
6. **复习不能从笔记创建、没有答案揭示**（C1/C3）。
7. **建议/产物不可确认**（E3/E4）：后端能力齐全，UI 无出口。
8. **设置页不显示 runtime/计费**（F.3）：用户无法在配置现场判断「到底能不能用」。
