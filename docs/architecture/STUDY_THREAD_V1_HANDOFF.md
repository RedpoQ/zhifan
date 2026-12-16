# 学习线程 V1 技术交接

2026-11-18 · Pi（`t9x`）与 Antigravity（`t9h`）在 Herdr 对齐。本文供 6.2sol 派发和联调。接口为首版实现约定，字段示例尚待实现验证。

## 首版要跑通的场景

第一天准备实验报告汇报。用户打开报告，写一段讲稿，请教练点评，在提示后自己修正因果表述，并确认下次要练什么。第二天重启应用，同一课题恢复讲稿、报告位置和昨天的原话与依据。用户主动点「拿图 3 再讲一次」，在作品区提交独立解释。用这条路径同时验收前端工作室、SQLite 落盘和跨天续接。

```mermaid
flowchart LR
    A[保存讲稿修订] --> B[预览 Agent 将看到的内容]
    B --> C[确认发送并获得点评]
    C --> D[保存学习经过与下次动作]
    D --> E[重启后只读恢复]
    E --> F[用户启动复查并提交]
    F --> G[保存答案和提示记录]
    G --> H[按题目标准判定]
    G --> I[按需请求模型点评]
```

## 数据所有权与事务

| 数据 | 所有者和写入路径 | 线程记录什么 |
| --- | --- | --- |
| 课题、断点、下一步、对象关联 | 新 `study_thread_service` 与 repository | `threadId`、`title`、`problemStatement`、`revision`、`updatedAt`、`checkpointSummary`、`nextAction`，以及 `sourceRef`、`noteId`、`conversationId` |
| 讲稿及其历史 | `note_service` | 当前作品通过 `noteId` 读最新版本。历史记录指向 `noteId + noteRevision`，可附当时的引文 |
| 原文与定位 | `document_reading` 和来源校验入口 | `documentId`、`learningUnitId`、可选 `chunkId`、`contentRevisionId`。回看历史时展示当时的引文。原文改版时显式标记定位失效 |
| 学习经过 | 线程 checkpoint 按条追加 | 用户确认的原话、证据引文、有版本的来源、关联的服务端作答记录、时间。纠正新增一条关联记录，保留先前版本 |
| 对话、模型点评 | Agent 对话/消息入口，复查点评可走 `review_session_service.record_feedback` | 绑定对话 ID。模型点评带来源，用引用回看 |
| 复查题面、提示、作答、日期 | `review_session_service` | 线程关联 `reviewSessionId`，题面由 `promptId` 标识。`dueAt` 从已有排期投影，由用户经原入口确认 |

用新的前向 SQLite 迁移。编号由 6.2sol 按合并时的迁移账本分配。保留现有迁移校验和。线程和 checkpoint 记录及复习会话关联可独立建表或在同一迁移中添加必要外键。校验跨对象归属，比如 `chunkId` 属于所选资料版本，`noteRevision` 属于线程作品，`promptId` 属于线程的复查会话。排序按 `updatedAt` 再按稳定 ID，最近经过按条数限制。

创建返回稳定的线程、作品和对话 ID，三者的初始绑定须在同一 SQLite 事务提交。可以通过 Note 和 Conversation 所有者提供可组合的事务内入口，沿用既有校验。提交需要同时落作答、更新线程和追加经过时，由线程命令持有事务并通过现有所有者执行。提示读取与作答也在同一事务，以确定提交之前的提示状态。模型请求在事务外运行。用户明确确认追加「两行笔记」时，若一条命令同时写 checkpoint 和笔记修订，两者一并提交。

### 线程起点的三种来源（`sourceRef` 联合）

`study_thread_scope` 是 `sourceRef` 形状的唯一所有者。判别靠**字段是否存在**，不加新的 kind 字段，因此本次改动之前写入的行读回来逐字节不变：

| 起点 | 形状 | 冻结与校验 | `sourceState` |
| --- | --- | --- | --- |
| 资料区间 | `{documentId, learningUnitId}`，可选 `chunkId`、`contentRevisionId` | 校验文档与单元归属、chunk 属于该单元，缺失 revision 时补记实际解析到的版本 | `ready` / `missing` / `unlocatable` |
| 会话上下文 | `{conversationId}` | 只校验 `conversations` 行存在；没有版本可冻，行消失返回 `404 RESOURCE_NOT_FOUND`（「教练对话不存在或已删除」） | `none` + `detail: conversation_context` |
| 无来源 | `null` | 纯目标，没有资料也没有上下文 | `none` |

- 同一次创建只能有一种起点：`conversationId` 与任何资料字段同时出现、传空值、带未知字段，都返回 `422 INVALID_SOURCE_REF`。
- `sourceState` 只描述**资料**绑定。会话上下文没有原文可读，因此不伪装成 `ready`（会让阅读面板去找不存在的文档），也不是失败状态。会话是否仍存在由 Agent 所有者回答。
- 以会话上下文创建时，线程绑定**那段既有对话**（`study_threads.conversation_id` 不新建），消息仍只存在 Agent 存储里。`PATCH` 重新指定 `sourceRef` 只改冻结的指针，不移动线程的对话绑定。
- 线程只由显式学习动作创建：`list`、`get`、`practice-questions`、`practice-pack` 与资料读取全部走只读连接，不产生 `study_threads` 行。同一 `idempotencyKey` 重放返回原回执；同键换起点返回 `409 IDEMPOTENCY_CONFLICT`。
- **一个资料单元只有一条普通打开的线程**（#389）。这个裁决在服务端：`POST /open-unit` 在它本会创建线程的同一个写事务（`BEGIN IMMEDIATE`）里先看该单元已有哪些线程，只有绑定仍读作 `ready` 的那条会被复用，所以两个客户端同时打开一个单元时，第二个在锁后看到第一个的行而不再生出第二套。`idempotencyKey` 只是重试键，**不是**正确性的来源，前端每次调用重新生成也不影响复用。
- 复用按绑定判定，不按调用方意图：资料重处理让旧指针变成 `unlocatable` 后，旧线程不再被复用，新的普通打开带当前版本另起一条线程——旧版本不会被无声接到新版本上。同一 `sourceRef` 的**显式** `POST /` 仍是新线程（新键即新线程），自由探索（`sourceRef: null`）与会话上下文也各走自己的入口。

命令使用 `idempotencyKey`，要求版本的命令另带 `expectedThreadRevision` 或 `expectedNoteRevision`。按规范化的负载做幂等指纹。超时重试先查原命令回执，再检查修订与会话状态，以便重放已提交的回执。同键换负载返回 `IDEMPOTENCY_CONFLICT`。每个线程同一时刻保留一道待作答题。并发请求只接受同一挑战的首份正式提交，再练一次使用新题面。基础实现可按 `reviewSessionId + promptId` 唯一定位挑战，直接读取 Review 题面。

## HTTP 与桌面 IPC 共用的前端契约

接口走现有 FastAPI router 和前端统一 `getTransport()`。下表中的路由以 `/api/study-threads` 为前缀，Note、Review 和 Agent 的已有接口照常使用。

| 方法与相对路径 | 主要输入 | 输出和行为 |
| --- | --- | --- |
| `GET /` | 分页游标 | 线程摘要 `id`、`title`、`problemStatement`、`checkpointSummary`、`nextAction`、`revision`、`updatedAt`、可空 `schedule` |
| `POST /` | `idempotencyKey`、`problemStatement`、可选 `title`、`sourceRef`、`noteId` | `status` 和 `bundle`。支持只输入一句话开启 |
| `POST /open-unit` | `idempotencyKey`、`problemStatement`、可选 `title`、`sourceRef`（必须是指名一个单元的 `documentId` + `learningUnitId`） | `status` 为 `applied` / `reused` / `already_applied` 加 `bundle`。普通「开始学习」走这条：该单元已有绑定仍为 `ready` 的线程就复用，否则在同一事务里新建线程、作品与对话。创建 201，其余 200 |
| `GET /{threadId}` | 线程 ID | `bundle`。纯读，可在无模型环境恢复 |
| `GET /{threadId}/source-recovery` | 线程 ID | 只读：旧引用在保留修订中的出处（不可读时说明原因）与当前修订已组织单元的候选段落；不自动重绑 |
| `PATCH /{threadId}` | `idempotencyKey`、`expectedThreadRevision` 和修改字段 | 更新课题、作品关联、资料定位或断点。回传线程及版本。排期写入走 Review |
| `POST /{threadId}/checkpoints` | 幂等键、线程版本、`entryKind`、`learnerQuote`、可选 `source`、`evidenceQuote`、`checkpointSummary`、`nextAction`。追加笔记时另带显式确认和 `expectedNoteRevision` | 追加一条学习经过，回传该条、线程修订及发生变化的 Note。接受用户确认的学习记录、待解问题、订正记录，能力判定由服务端计算 |
| `POST /{threadId}/questions` | 幂等键、线程版本、`question` | 搁置一条临时疑问：追加 `open_question` 检查点并快照当前断点/下一步，线程主线字段保持不变，不创建 Goal。回传检查点、线程与 `continuityState`。已有未返回的搁置疑问时返回 `409 ACTIVE_QUESTION_EXISTS` |
| `POST /{threadId}/return` | 幂等键、线程版本、可选 `nextAction` | 从搁置疑问返回主线：追加 `next_action` 检查点；没有下一步且未显式提供时返回 `422 NEXT_ACTION_REQUIRED`；没有搁置疑问时返回 `409 NO_ACTIVE_QUESTION`。搁置疑问只在返回主线后才从 `activeQuestion` 消失 |
| `POST /{threadId}/wrap-up` | 幂等键、线程版本、必填 `nextAction`、可选 `checkpointSummary` | 收尾：追加 `next_action` 检查点并更新线程下一步；总结可跳过（`summarySkipped: true`，保留旧断点，`checkpointSummary` 省略、`null`、空串或纯空白同义）；线程保持可重开继续，其他检查点写入与收尾都不隐藏仍未返回的搁置疑问 |
| `POST /{threadId}/objectives` | 幂等键、`actionText`、`contentText`、`criterion`，可选 `condition`（`sources` 必须为空） | 密封一个零素材能力目标版本并记住它：版本、线程的 `objectiveVersionId` 与命令回执在同一个事务里写入，回传 `status` 和 `objectiveVersion`。带资料的目标仍走 `POST /api/objectives`；资料线程在这条入口返回 `409 THREAD_HAS_SOURCE` |
| `POST /{threadId}/challenges` | 幂等键、线程版本、`mode`，手动模式提供 `promptBody` | 用户启动后创建或复用 Review 会话及正式题面。回传 `reviewSessionId`、`promptId`、`promptBody`、可选 `targetSource`、`state` 和线程版本。新情境可由模型生成候选，手动模式可直接开始 |
| `POST /{threadId}/challenges/{promptId}/submit` | 幂等键、`answerText`，基于作品提交时附 `noteRevision` | 返回已保存的作答引用、提示使用事实及其来源、正式判定和更新后的 checkpoint。可选模型点评独立记录，点评失败时仍回传已保存作答 |

`bundle` 包含 `thread`、`artifactNoteState`、`sourceState`、最近的 `checkpoints`、`activeChallenge`、`continuityState`（主线断点/下一步与当前搁置疑问投影）和 `schedule`。`thread.objectiveVersionId` 是这条线程上次密封的能力目标版本（指针，定义仍在 `objective_versions`，题目与作答在 `questions`/`answer_attempts` 里通过题目关联该版本），旧线程为 `null`：不猜归属，旧版本只能按 URL 打开。`artifactNoteState` 可为 `ready`、`missing` 或 `deleted`。`sourceState` 可为 `none`、`ready`、`missing` 或 `unlocatable`。绑定资源可用时带当前对象，失效时仍能读学习经过。`schedule` 为 `null` 或 `{scheduleId, dueAt, state}`。`activeChallenge` 由已存在的 Review 题面和会话状态投影。只有线程不存在时，恢复接口返回 `404 RESOURCE_NOT_FOUND`。

沿用 API 现有的结构化错误。旧修订返回 `409 REVISION_CONFLICT` 和当前版本。预览过期返回 `409 STALE_CONTEXT`。同一对话的运行冲突沿用 `CONVERSATION_BUSY`。模型未配置、生成失败和点评失败由发起动作处理。生成失败时，可用手动题面继续。答案保存后，点评可单独重试，重试挂到原作答记录。

## 提示、判定和下一步怎么算

| 服务端事实 | 返回给学习者 |
| --- | --- |
| 用户确认的引文或断点 | 用户记录，可恢复与回看 |
| 先记录了对应题目的提示，再提交 | 展示本次借助提示。无提示用于描述本次演练中已记录的提示范围 |
| 自由试讲缺少冻结的判定标准 | `result: unknown`、`source: not_judged`、`reason: no_frozen_rubric`。保留原作答，可附标明来源的模型点评 |
| 有适用的题目、标准和正式判定 | 复用现有作答所有者生成结果和证据。符合该题标准且记录为无提示时，展示「这道题独立通过」 |

线程挑战可以绑定**本线程来源学习单元**内已有的 `Question`。绑定只接受题目 id：选项集与正确 key 都从题目行派生，客户端提交的选项、正确答案或判定值不会被采用。模型出题（`mode: model`）不产生正式标准，只能保存题面与作答。绑定后冻结当时的选项集与交互方式（不含正确 key）到挑战行；题目之后被编辑或替换时，提交会返回 `not_judged` 与 `practice_binding_does_not_match_question`，不会用新选项集去解释旧展示。

续学按已保存的作品位置和用户确认的 `nextAction` 恢复。首版的到期提示只取 `review_schedules`，复查日期由用户确认。模型建议可以形成候选下一步，用户采纳后才写入线程。前端通过既有 `recordReviewHint` 成功记录提示，再展示提示内容。提交时按 `reviewSessionId + promptId` 读取这次题目的提示。若并行修 OpenUI，正式计分前校验实际提交组件、选项和已保存题目的一致性。无绑定卡的可信题干与选项文字可供教练点评，正式结果仍为未判定。讲稿试点可直接用 Review 的文字题面和作答。

## Agent 与工作室接线

- Antigravity 用 `threadId` 挂载新工作室，复用阅读、笔记和复查组件。左栏呈现最近线程。工作室显示原文或教练流，以及作品与就地演练。既有布局快照继续由原 Workspace store 管理。
- Agent 会话按照线程绑定的 `conversationId` 恢复。切换线程时中止旧订阅并丢弃旧请求的迟到结果。只提交本线程选定的 ID 和预览 stamp，现有 Agent 入口负责对话与 run 的归属校验。
- 「请看草稿」「按草稿出题」「追加笔记」先串行等待 Note 保存，拿到新修订后才执行。保存冲突时保留编辑文本并让用户处理。上下文预览展示将发出的有界片段，stamp 覆盖实际发送的作品修订、资料版本和经过内容。只有用户发送后才调用 Provider。

## 6.2sol 可直接使用的派发边界

| 执行者 | 交付 | 所有权接口 |
| --- | --- | --- |
| Pi `t9y`（SQLite） | 前向迁移、约束、索引、repository、空库与旧库升级测试 | SQLite 模式和原语 |
| Pi `t9z`（线程服务） | 线程服务、HTTP API、Note/Conversation 初建与断点回执、复用 Review 的挑战与提交 | 线程服务负责整个命令事务。前端根据相同 JSON fixture 接线 |
| Pi `t100`（Agent 上下文） | `studyThreadId` 上下文预览、run stamp 和对话归属 | 所见即所发。提示、模型评语与正式判定分开 |
| Antigravity | 客户端、课题列表、工作室、作品保存、恢复和错误状态 | 用同一份 `StudyThreadBundle` fixture 先联调，再切真实 HTTP 和桌面 IPC |
| 6.2sol | 定版 JSON fixture、串起迁移与集成、验收 | 先确定迁移编号和共享文件归属。安排隔离工作树，保护当前前后端未提交改动 |

三个 Pi 会话均由 Magpie 选择 `workbuddy/deepseek-v4.1-flash`。后端实现位于 `feat/study-thread-v1` 的隔离 worktree。

## 已实装的联调入口

- SQLite 注册版本 `0020_study_threads`，模块 `backend/app/storage/migrations/m0020_study_threads.py`。
- 路由 `backend/app/api/study_threads.py`。新建首次返回 201，已落盘请求的重放返回 200。`GET /api/study-threads/{threadId}` 直接返回 `StudyThreadBundle`。[IPC 实际响应样例](study-thread-bundle.example.json)包含修订 2 的讲稿、经过记录和待提交题面。
- `POST /api/study-threads` 的 `sourceRef` 接受资料区间、`{conversationId}` 或 `null`（见上节「线程起点的三种来源」）。会话上下文创建成功时 `bundle.thread.conversationId` 就是传入的那段对话。
- `POST /api/study-threads/{threadId}/checkpoints` 使用 `sourceRef`。确认追加讲稿时传入 `note: {confirmed, expectedRevision, appendMarkdown}`。
- `POST /api/study-threads/{threadId}/challenges` 接受 `mode: manual` 或 `mode: model`。提交路径用返回的 `challenge.promptId`。通过返回的 `reviewSessionId` 记录提示和排期。可选 `practiceQuestionId` 绑定本线程来源单元内已有题目（`mode` 必须为 `manual`，不得同时传 `promptBody`）；响应里的 `challenge.practiceChoice` 只含 `interactionMode` 与 `options`，不含正确 key。
- `GET /api/study-threads/{threadId}/practice-questions` 只读列出本线程来源单元的可绑定题目（`questionId`、`stem`、`interactionMode`、`options`、`judgeable`）；无来源或不当前时返回空列表与 `reason`，不写库。
- `POST /api/study-threads/{threadId}/challenges/{promptId}/submit` 返回 `submission.response`、`submission.hintUsed` 和 `submission.formalJudgement`。自由文本返回 `not_judged`。绑定题目的作答可传 `selectedOptionKeys`（必须是该题声明过的 key），由 Answer 所有者按冻结选项集判定；Attempt、提示事实与正式判定在同一事务写入，失败整笔回滚。正式判定持久化在挑战行（迁移 `0022_study_thread_bound_challenge`），`submit` 回执、`GET …/challenges/{promptId}` 与 `bundle.latestSubmission` 读取同一份判定。独立 `POST /api/study-threads/{threadId}/challenges/{promptId}/feedback` 为同一条已保存作答生成可选点评。
- **一份作答快照**：`submission` 由同一个投影生成，`POST …/submit` 回执、`GET /api/study-threads/{threadId}/challenges/{promptId}`（无作答返回 404）与 `bundle.latestSubmission` 三者字段相同（`challengeId`、`promptBody`、`interaction`、`challengeState`、`submittedAt`、`response`、`answerText`、`responseId`、`hintUsed`、`hints`、`formalJudgement`、`feedbacks`）。`hintUsed` 取作答行上记录的「作答前提示」事实，不是「现在有哪些提示」。点评只随它对应的 `responseId` 返回；点评失败不回写作答。前端的校验区、OpenUI 卡片与 HTML 导出都读这一份快照（`StudyThreadPage` 刷新后用 `bundle.latestSubmission` 恢复）。
- 迁移 `0021_study_thread_challenge_sequence` 前向补齐 `study_thread_challenges.sequence`：同一秒内创建的两道题也有真实先后（`created_at` 只到秒，旧实现退化成随机 UUID 排序，`latestSubmission` 可能读到旧作答）。`0020` 保持字节不变，已跑过 0020 的试点库在下次启动时按 `(created_at, id)` 稳定初建顺序回填。
- 前端入口：`/threads` 列表 + `/threads/:threadId` 三栏工作室；左栏「正在做的事」来自 `GET /api/study-threads`，中栏是原文/草稿/检验/图解四个舞台，右栏复用全局 AgentDock 作为就地教练（`studyThreadId` 绑定 `conversationId` 与预览 stamp）。
- `GET /api/agent/learning-context?studyThreadId=...` 返回预览与 stamp。发起 `POST /api/agent/runs` 时将完整 stamp 放入 `context`，使用线程绑定的对话。

## 验收

1. 用临时库从现有版本升级，再用同一启动入口开一个无资料线程。确认只建出一组绑定对象，相同创建或提交请求重复发只生效一次。
2. 走首日汇报。记录引文、版本、提示和用户确认的下一步。关闭前后端，再用同一临时库重启。禁用模型后仍能恢复讲稿、原文定位、历史快照。资料改版或删除时可回看历史。
3. 第二天手动开启一题，续接未完成挑战，提交新图的解释。无标准时显示「已记录，未自动判定」。用有确定标准的测试题另检验提示后答对与无提示答对的区别。模型点评失败时再次读取仍有原作答。
4. 模拟两个窗口并发修改和防抖保存。旧修订得到 409 且文本可找回。换线程时旧响应不会出现在新线程。检查 API 只读、静态架构门禁和 HTTP、IPC 返回一致。

实现后按 `docs/TEST_GATE.md` 跑对应的定向 pytest、架构门禁、前端 Vitest 和 lint/build。测试结果由实际执行者记录。
