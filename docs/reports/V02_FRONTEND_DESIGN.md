# V02_FRONTEND_DESIGN.md — 知返 v0.2-alpha 前端字段、页面与布局审查

| 项目 | 审查说明 |
| --- | --- |
| 主线基线 | `origin/main@ebc55b6c394b1c8d517de8de2170b46b793a9e0b`；本工作树 HEAD 与本地 origin/main 均为该提交 |
| 旧基线 | `6717e73a497862ef41e3e9eb84d8cd4e55efeac8`，仅用于识别后续实现变化 |
| 远端核对边界 | 本轮实时 fetch/ls-remote 核对结果由主 Agent 提供；本审查独立核对了本地提交图、引用与源码，未重新执行远端核对 |
| 候选边界 | `fix/phase4c-prompt-contract@b443274223192e5349cb745616262cdb8807533b` 仅为未进入本基线的候选上下文，不计入主线实现 |
| 方法 | 只读静态审查全部前端生产页面、组件、路由、API 客户端、类型与样式；对相关后端路由、响应模型、Service 和查询实现交叉核对 |
| 产品范围 | 已批准的 v0.2-alpha Materials-first：资料 → 阅读 → 基础回忆 / AI 任务 → 参考反馈 → 自主核对 → 历史 / 基础复习 |
| 操作边界 | 未修改文件，未提交、推送或合并，未处理 PR #55，未安装工具，未启动更多子代理，未调用业务 AI 或付费模型 |
| 测试状态 | **NOT RUN** |
| 验收声明 | 本报告不构成工程门禁、真实业务验收、Windows E2E、发布准入或产品决策通过声明 |

**事实**指当前提交源码和注册调用链可以直接核对的内容；**静态推断**指由代码组合推导的风险；**待复现**指需要后续实际运行确认的用户表现；**设计建议**均为供产品确认的方案，不是最终产品决策。

用户提供的 Phase 4C“11/12 候选准入、整体未正式验收通过”属于**用户输入**。本基线相关文档与源码检索未找到足以独立核对该结果的完整记录，本报告不将其写成本轮验证结论，也不声称任何 PR 的最新状态。

## 1. 依据与范围判断

已完整阅读本工作树：

- `AGENTS.md`
- `docs/PRODUCT_CHARTER.md`
- `docs/PRD.md`
- `docs/CURRENT_PRODUCT_SCOPE.md`
- `docs/LEARNING_MODEL_V1.md`
- `docs/TEST_GATE.md`
- `docs/GIT_WORKFLOW.md`
- `docs/ACTIVE_DEVELOPMENT_ROADMAP.md`

领域相关合同与历史材料包括：

- `docs/READING_API_CONTRACT.md`
- `docs/NO_KEY_RECALL_CONTRACT.md`
- `docs/AI_LEARNING_TASK_CONTRACT.md`
- `docs/OBSERVATION_CONTRACT.md`
- `docs/API_CONTRACT.md`
- `docs/FRONTEND_SPEC.md`
- `docs/FRONTEND_ACCEPTANCE.md`
- `docs/product/PRODUCT_FACT_AUDIT.md`
- `docs/reports/PHASE_3B_READING_REPORT.md`
- `docs/PHASE_3C_REVIEW_REPORT.md`
- `docs/reports/PHASE_3D_AI_TASKS_REPORT.md`
- 资料中心、学习地图、工作台及复习队列的既有 `DESIGN.md`

### 1.1 本次设计应遵守的合同

**事实：**

`docs/PRD.md:23` 将可靠解析、完整阅读、学习单元、无 Key 回忆、自主核对、AI 任务、评价边界、基础历史与状态反馈列为 P0。独立完整历史中心、自由 AI 问答和高级语义组织为 P1。

`docs/PRD.md:39` 明确将完整 Goal / Objective / Evidence / Policy / Action Session 用户集成及 Goal-first / Today-first 延期。

`docs/PRD.md:48` 的最低流程要求从资料进入，两条任务路径均保存回答后再展示本次参考；历史与复习保留原任务、Snapshot 和 revision。

`docs/LEARNING_MODEL_V1.md:65` 的语义边界为：

> Activity ≠ Evidence ≠ Verified Progress。

因此，阅读、跳过、保存回答、自评“符合参考”和复习动作完成，都不能被前端自动转译为掌握、失败、正式验证或长期稳定。

### 1.2 当前主线与旧文档的差异

**事实：**

本地提交图显示，旧基线之后已进入主线的实现包括：

| 切片 | 主线合并提交 | 当前前端表面 |
| --- | --- | --- |
| 3A 来源保真与追溯 | `5a65d5e` | 为阅读与来源绑定提供基础 |
| 3B revision 范围阅读 | `242eb1b` | `ReadingPage`、阅读 API、来源导航 |
| 3C 无 Key 学习循环 | `63bd828` | `RecallPage`、`LearningRecordView`、资料历史与手动复习 |
| 3D AI 学习任务 | `ebc55b6` | 显式 AI 生成入口、冻结参考反馈、共享核对与历史 |

`docs/CURRENT_PRODUCT_SCOPE.md:5`、`:18` 仍将 3D、3C 写为未提交候选；`:71`、`:80`、`:81` 的旧表仍将完整阅读、历史与自评保存列为未形成正式入口。`docs/ACTIVE_DEVELOPMENT_ROADMAP.md:9` 也保留候选阶段描述。

这些文字不能覆盖本基线已经存在的路由与源码实现；反过来，源码已合并也不能替代真实验收证据。

**设计建议：**

后续文档同步应保留历史审计身份，同时另列当前基线的实现与验证状态。不能直接把旧候选报告中的历史检查结果移植为本版本验收结果。

## 2. 实际全部页面与路由清单

路由事实依据：`frontend/src/routes/index.tsx:17`，函数 `createAppRoutes()`。

### 2.1 当前注册路由

| 路由 | 页面 / 组件 | 当前角色 | v0.2-alpha 建议角色 |
| --- | --- | --- | --- |
| `/` | `UploadPage` | Web 资料中心；Desktop 进入应用后的首页 | 正式主入口 |
| `/analysis/:documentId` | `AnalysisPage` | 资料学习单元列表与详情 | 正式资料上下文入口 |
| `/read/:documentId/:unitId` | `ReadingPage` | revision 范围正文与来源 | 正式阅读主路径 |
| `/recall/:documentId/:unitId` | `RecallPage` | 基础来源绑定回忆 | 正式无 Key 主路径 |
| 同上，`?mode=ai` | `RecallPage` / `RecallSession` | 显式生成或复用 AI 任务 | 正式 AI 主路径 |
| `/history/:documentId` | `LearningHistoryPage` | 资料内历史列表 | 正式 P0 历史入口 |
| `/history/:documentId/:attemptId` | `LearningHistoryPage` / `LearningRecordView` | 单次回答、参考、自评与复习入口 | 正式记录详情 |
| `/study/:documentId` | `StudyWorkbenchPage` | 旧训练与旧复习执行；另有新路径链接 | 当前可达；建议明确兼容身份 |
| `/weakness/document/:documentId` | `WeaknessPage` | Weakness 支撑的旧复习任务队列 | 当前正式可达的基础复习表面 |
| `/weakness/detail/:id` | `WeaknessDetailPage` | 旧薄弱点与复习状态详情 | 资料上下文辅助入口 |
| `/settings` | `SettingsPage` | 本机模型配置与能力说明 | 正式设置入口 |
| `/analysis` | `AnalysisPage` | 从 session 恢复资料的兜底入口 | 保留兼容 / 辅助 |
| `/study` | `StudyWorkbenchPage` | 从 session 恢复资料和单元 | 保留兼容 / 辅助 |
| `/weakness` | `WeaknessPage` | 从 session 恢复资料 | 保留兼容 / 辅助 |
| `*` | `Navigate` | 重定向 `/` | 未知路由兜底 |

**事实：**

`/study/:documentId?reviewTaskId=...` 在同一工作台内进入旧回看、再次回答或已保存结果。`WeaknessPage` 还会附加 `mode=validation`，但工作台实际根据任务持久化状态选择视图，而非单凭该参数判定任务状态。

新手动复习使用：

```text
/recall/:documentId/:unitId?questionId=...&reviewTaskId=...
```

这是同一 `RecallPage` 的复习模式，不是独立页面路由。

### 2.2 Desktop 辅助入口

**事实：**

Tauri 模式下外层 `*` 路由渲染 `DesktopPage`，再由 `useRoutes(createAppRoutes(...))` 使用相同业务路由树。依据：

- `frontend/src/routes/index.tsx:42`，`router`
- `frontend/src/pages/DesktopPage.tsx:80`，`DesktopPage`
- `frontend/src/pages/DesktopPage.tsx:98`，共享路由调用

Desktop 初次根入口先显示启动器；服务就绪后可自动进入资料中心。“准备知返”和“AI 配置”是启动器内部视图，不拥有独立 URL。业务页可通过回调返回启动器。

`DesktopPage.tsx:99` 还允许非根业务地址直接显示业务路由。本报告不将这一静态分支等同于原生启动已实测。

### 2.3 保留文件，但未注册为页面的旧实现

| 文件 | 当前内容 | 可达性判断 |
| --- | --- | --- |
| `frontend/src/pages/WorkspaceProcessingPage.tsx:50` | 上传、处理摘要、资料自由问答及来源栏 | 未注册，非当前正式页面 |
| `frontend/src/pages/WorkspaceQAPage.tsx:3` | 重定向 `/workspace/processing` | 组件未挂载 |
| `frontend/src/pages/WorkspaceQuizPage.tsx:3` | 同上 | 组件未挂载 |
| `frontend/src/pages/WrongQuestionsPage.tsx:3` | 同上 | 组件未挂载 |
| `frontend/src/pages/WrongReviewPage.tsx:3` | 同上 | 组件未挂载 |

**事实：**

旧文档中的 `/workspace/processing`、`/workspace/qa`、`/workspace/quiz`、`/wrong-questions`、`/wrong-questions/:id` 当前没有专用路由，访问会落入未知路由兜底并返回 `/`。不能称这些旧页面仍为正式可达兼容页。

`docs/FRONTEND_ACCEPTANCE.md` 的旧路由清单是历史静态骨架记录，不是当前路由事实。

### 2.4 当前不存在的正式页面

**事实：**

当前路由没有今天页、Goal 管理页、Objective 管理页、Policy 推荐页、完整 Action Session 页、跨资料历史中心、全资料完成页或正式自由问答页。

**设计建议：**

今天页只保留为未来讨论；不加入本次 P0 导航。内部 Goal / Policy 服务的存在不构成新增正式入口的理由。

## 3. 逐页面字段、数据来源与可执行操作

下列 API 路径均以 `/api` 为前缀。

### 3.1 资料中心 — `UploadPage`

证据：

- `frontend/src/pages/UploadPage.tsx:79`，`UploadPage`
- `frontend/src/components/workspace/UploadCard.tsx:40`，`UploadCard`
- `backend/app/api/documents.py:88`，`upload_document`
- `backend/app/api/documents.py:201`，`list_all_documents`

| 当前字段 / 信息 | 来源 | 当前操作 |
| --- | --- | --- |
| 文件选择、文件名、上传状态、错误 | 浏览器 File 与组件局部状态 | 点击选择、拖放单文件 |
| 格式与大小限制 | 前端校验；后端再校验 | 支持 PDF、MD/Markdown、PPTX、DOCX；10MB |
| 资料标题、文件名、状态、创建时间 | `GET /documents` | 展示最近资料 |
| 页数、chunk 数 | 同上 | 展示元信息 |
| 本次上传资料 ID、标题、页数、chunk 数、状态 | `POST /documents/upload` | 上传完成后保存在 session |
| processing 资料状态 | `GET /documents/{id}` | 每两秒轮询，最多十五轮 |
| 学习单元是否存在 | `GET /documents/{id}/learning-units` | “开始学习”选择首个单元或进入地图 |
| 上传流程和能力限制说明 | 静态文案 | 无数据操作 |

当前“查看学习地图”进入 `/analysis/:id`；“开始学习”进入 `/study/:id`，不是直接进入新阅读路径。依据 `UploadPage.tsx:202`，`openStudy()`。

**静态推断：**

- `UploadPage.tsx:294` 只渲染 `recentEntries.slice(0, 6)`，没有查看全部入口。较早资料虽然 API 已返回，但无法从该列表继续访问。
- `UploadPage.tsx:241` 为本次上传行合成 `createdAt: new Date().toISOString()`，替换该资料的列表行；这是本次视图时间，不是后端持久化创建时间。
- `UploadPage.tsx:47` 对所有格式统一写“页”，不能准确表达 PPTX 幻灯片与 DOCX/Markdown 逻辑位置。
- 对持久化非 ready 行，`:418` 的操作区统一写“解析中”，与 `mapDocumentStatus()` 可能显示的“解析失败”不一致。

**设计建议：**

资料行字段顺序为：**标题 → 文件名/格式 → 实际解析状态 → 位置计数与导入时间 → 主操作**。chunk 数降为次级技术信息；“打开资料 / 选择单元”比直接进入旧训练更适合作为 alpha 默认动作。

上传区在空库时突出；已有资料时适度收缩，给可再次进入的资料列表更多空间。

### 3.2 学习地图 / 资料单元页 — `AnalysisPage`

证据：

- `frontend/src/pages/AnalysisPage.tsx:273`，`AnalysisPage`
- `frontend/src/pages/AnalysisPage.tsx:164`，`buildDisplayUnits`
- `frontend/src/pages/AnalysisPage.tsx:735`，`DetailPanel`
- `backend/app/api/documents.py:424`，`LearningUnitItem`

| 当前字段 / 信息 | 来源 | 当前操作 |
| --- | --- | --- |
| 资料标题、文件名、状态 | `GET /documents/{id}` | 保存当前资料 session |
| 单元 ID、标题、摘要、要点、难点、来源、status | `GET /documents/{id}/learning-units` | 选择单元 |
| 单元生成数量与内容 | 单元为空时自动 `POST /documents/{id}/generate-learning-units` | 进入页时可能写入生成结果 |
| 薄弱点与 reviewStatus | `GET /documents/{id}/weakness-items` | 派生待复习数量 |
| 展示标题、一行摘要、来源文本 | 原字段经前端清理、截取、格式化 | 扫读列表 |
| 总单元数、有效要点数、待复习点数 | 前端派生 | 只展示 |
| 原文片段 | 单元 `sourceRefs[].excerpt`，再截取 | 查看预览 |
| 重处理结果、数量、提示、错误 | `POST /documents/{id}/reprocess` | 确认后重新解析 |
| 完整阅读入口 | 单元 documentId / id | 进入 `/read/...` |
| 工作台入口 | 单元身份 | 进入 `/study/...` |

**事实：**

- 页面为空时会自动创建学习单元，地图不是纯只读入口。
- 当前没有真实章节树、先修关系、掌握率或 Policy 推荐路径。
- `getDisplayTitle()` 会从原标题、要点、摘要、引用选取并截短展示名；这不是后端正式改名。
- 右侧详情只在 `min-[1440px]` 显示；完整阅读链接位于该详情底部。依据 `AnalysisPage.tsx:749`、`:834`。

**设计建议：**

将此页组织为资料内的“学习单元”入口，保留已有路线式列表即可，不必增加知识图谱。

推荐字段顺序：

1. 资料标题、文件名/格式、真实解析状态。
2. 单元标题、编号、可区别的来源位置。
3. 标为“规则整理”的摘要、要点与难点。
4. **阅读完整正文**主操作。
5. 基础主动回忆、AI 学习任务。
6. 资料历史、旧复习队列。
7. 重处理放入资料操作区。

窄屏应提供内联详情或抽屉，不能只隐藏右栏。每个单元行都应能进入阅读。

### 3.3 阅读页 — `ReadingPage`

证据：

- `frontend/src/pages/ReadingPage.tsx:17`，`ReadingPage`
- `frontend/src/lib/api.ts:87`，`getLearningUnitReading`
- `backend/app/api/documents.py:397`，`LearningUnitReadingResponse`
- `backend/app/services/document_reading.py:51`，`read_learning_unit`

| 当前字段 / 信息 | 来源 |
| --- | --- |
| 资料与单元身份、内容 revision | 阅读 API |
| exact revision 资料标题、单元标题 | 阅读 API |
| `RESOLVED / PAGE_SCOPE / UNLOCATABLE` | 阅读 API |
| 来源限制 | `limitations[]` |
| 完整持久化有效正文 | `blocks[].text` |
| 段落/章节、关联 chunk ID | `blocks[].section / chunkIds` |
| 逻辑、PDF 页、PPTX 幻灯片位置 | `locationType / number` |
| DOCX / Markdown 原始引用与位置 | `blocks[].sources[].quote / locator` |
| 指定引用定位 | URL `?chunkId=...` |

当前操作包括返回地图、返回同单元工作台、进入基础回忆、进入 AI 任务、打开资料历史，以及滚动到对应 chunk 锚点。

**事实：**

- 正文通过 React 文本和 `<pre>` 展示，保留换行和制表符，不执行资料 HTML。
- PDF/PPTX 展示所覆盖的完整页/幻灯片，是单元文本的范围上集，可能包含相邻单元内容。
- `UNLOCATABLE` 不展示正文，明确说明无法可靠定位。
- 非所属 chunk ID 显示告警，不进行模糊定位。
- 当前没有阅读完成写入、书签、批注、阅读进度或原文件版面阅读器。

**设计建议：**

推荐层级为：**单元标题 → 资料与版本 → 来源精度/限制 → 正文 → 来源详情 → 开始任务**。

正文区以阅读为中心；来源栏折叠或放在宽屏侧栏。普通中文段落可用系统正文字体，代码与原始结构保留等宽。现有 API 没有明确的正文 block 类型，不建议凭文本猜测代码并声称准确语义渲染；保守方案是保留原文显示方式并改善字号、行宽与留白。

`UNLOCATABLE` 时任务入口应解释为何不可创建；历史入口仍可访问已经冻结的记录。

### 3.4 基础回忆 / AI 任务页 — `RecallPage`

证据：

- `frontend/src/pages/RecallPage.tsx:8`，`RecallSession`
- `frontend/src/pages/RecallPage.tsx:80`，`RecallPage`
- `frontend/src/lib/api.ts:102`、`:111`、`:597`
- `backend/app/api/recall.py:39`、`:54`、`:80`

| 当前字段 / 信息 | 来源 | 当前操作 |
| --- | --- | --- |
| doc/unit/question/review 身份 | 路由与查询参数 | 恢复指定任务 |
| 题干、text 交互、revision、Snapshot、generationPath | 创建或读取 safe delivery | 展示题干 |
| Provider、模型及生成 provenance | frozen safe delivery | 部分展示 |
| AI 任务列表、generated/reused、拒绝数量 | `POST .../ai-tasks` | 生成/复用、选择任务 |
| 回答草稿 | 组件内存 | 文本输入 |
| 提交 action、幂等 key | 组件内存与请求 | 提交回答 / 明确跳过 |
| 保存后的学习记录 | `POST /recall/questions/{id}/answer` | 展示冻结参考并自主核对 |
| 已提交复习的 Attempt | `GET /recall/reviews/{id}` 后读取记录 | 只读恢复结果 |

**事实：**

- 基础路径需要显式点击“开始主动回忆”。
- AI 路径需要显式点击“生成 AI 学习任务”，最多交付三个任务。
- 未提交时不展示本次参考答案、解释和引用正文。
- 有任务后标题根据持久化 `generationPath` 判断 AI / 基础身份，不单凭 `mode=ai`。
- 提交失败时保留原请求和 key，输入锁定，提供“重试原提交”。
- 新任务系统结果为 unknown；后端不会调用旧文本评分器。依据 `backend/app/services/answer_service.py:171`、`:280`。
- 草稿、任务切换状态和提交 key 没有跨刷新恢复。

**设计建议：**

将“无需 AI 的基础回忆”与“AI 学习任务”放在同一单元上下文内，清晰选择；不把配置 Key 作为阅读或基础学习前置步骤。

答题前字段顺序：

1. 单元与资料上下文。
2. 任务来源：基础回忆 / AI 生成 / 原任务再次回答。
3. AI 新生成或历史复用状态。
4. 当前任务编号与题干。
5. 回答输入。
6. 主操作“保存回答”，辅助“明确跳过”。
7. 版本、Snapshot、生成版本等详情折叠。

AI 多任务应区分“当前任务”“本次已保存”“尚未提交”；不能因为题目切换就推断学习完成。当前“继续任务”仍会列出其他已答题，适宜补充已保存状态和显式再次作答文案。

### 3.5 自主核对 / 记录详情 — `LearningRecordView`

该组件嵌入任务提交后和历史详情，是当前学习闭环的共同核心。

证据：`frontend/src/components/study/LearningRecordView.tsx:19`。

| 当前字段 / 信息 | 后端来源 |
| --- | --- |
| 原任务、questionId、attemptId、doc/unit 身份 | 学习记录详情 |
| 原始回答、answerPayload、提交时间、activity | 持久化 Attempt / ObservationContext |
| 当时系统结果、评分器身份/版本、评分限制 | `systemEvaluation` |
| 内容 revision、Instrument Snapshot | 冻结任务与记录身份 |
| AI / 基础 / 历史生成路径 | Snapshot generation |
| Provider、模型、地址、生成时间、批次身份 | 冻结 provenance |
| AI 冻结参考答案、解释、引用 | Snapshot |
| 冻结完整阅读、来源精度和限制 | `referenceReading` |
| 当前用户自评、核对时间、所有修订 | 追加式自评记录 |
| reviewTaskId、sourceAttemptId | 复习关联 |
| 来源不完整等限制 | 历史读取投影 |

可执行操作：

- 四档选择：符合参考、部分符合、不符合、无法确定。
- `POST .../self-check` 保存或追加修订。
- 打开原 revision 阅读。
- 对新基础/AI 任务显式 `POST .../review`，再次回答原任务。
- 查看复习原记录、资料历史、继续学习。

**事实：**

组件已区分系统评价与用户自评；明确自评不表示掌握或系统认证。原始回答、冻结参考和每次自评修订均可查看。

旧记录来源不足时展示限制，不使用当前资料补齐。

**设计建议：**

推荐使用三个明确区域：

| 区域 | 推荐顺序 |
| --- | --- |
| 本次记录 | 保存/跳过状态 → 原任务 → 原始回答 → 提交时间 |
| 参考与评价 | 当时系统评价及方法 → AI 参考答案/解释 → 引用与完整冻结正文 |
| 用户核对 | 四档自评 → 保存状态/时间 → 修订记录 → 继续学习/再次复习 |

长冻结正文宜支持折叠并保留完整展开能力，防止自评操作被大量正文推到页面末尾。高级身份字段放在“记录与来源详情”中，不能删掉其访问能力。

**静态推断 / 待复现：**

`LearningRecordView.tsx:30` 的自评保存失败后保留 `saveKey`，但用户仍可更改选项；若首次写入实际成功而响应丢失，再用同一 key 保存另一选项，后端会返回冲突。建议区分“重试原核对”与“追加新修订”，冻结不确定请求的内容。该网络序列本轮未运行。

### 3.6 资料历史 — `LearningHistoryPage`

证据：

- `frontend/src/pages/LearningHistoryPage.tsx:8`，`History`
- `backend/app/services/recall_service.py:169`，`list_history`
- `backend/app/services/recall_service.py:117`，`_detail`

| 当前字段 / 信息 | 来源 |
| --- | --- |
| Attempt、Question、LU、revision 身份 | `GET /documents/{id}/history` |
| 提交时间、activity、生成路径 | 同上 |
| 最新自评 | 同上 |
| 是否复习再次回答 | reviewTaskId |
| 全部详情 | `GET /documents/{id}/history/{attemptId}` |

当前列表显示提交时间、初次/普通或复习标签、AI/基础/旧任务身份、revision、跳过/回答状态与自评。详情复用 `LearningRecordView`。

**事实：**

- 是资料内历史，符合 P0 最低入口，不是 P1 跨资料历史中心。
- 历史后端使用只读连接，按时间及持久化插入顺序排列。
- 列表加载该资料全部保存 Attempt，没有分页、过滤、搜索。
- 列表不显示任务题干或单元标题，技术 ID 和原始时间占比偏高。
- 历史详情虽支持只读读取，但用户明确点击保存自评或复习时会写入；不能把整个详情页称为没有可写操作。

**设计建议：**

列表字段顺序为：**任务/单元 → 基础/AI/旧任务 → 回答/跳过/复习身份 → 提交时间 → 用户核对状态 → 历史版本标记 → 查看记录**。

题干和评价可由现有详情接口取得；无需立即要求新历史中心 API。大历史量下按需加载或分页属于规模优化，不能让优化拖延全部已保存记录的可访问性。

### 3.7 旧学习工作台 — `StudyWorkbenchPage`

证据：

- `frontend/src/pages/StudyWorkbenchPage.tsx:132`，`StudyWorkbenchPage`
- `frontend/src/pages/StudyWorkbenchPage.tsx:344`，`loadQuestions`
- `frontend/src/pages/StudyWorkbenchPage.tsx:466`，`handleSubmitAnswer`

| 当前字段 / 信息 | 来源 / 派生 |
| --- | --- |
| 资料 metadata | `GET /documents/{id}` |
| 单元列表与摘要等 | `GET learning-units`；空时自动生成 |
| 单元选择 | router state 与 localStorage |
| 题干、type、text 交互、difficulty | 普通 Question API |
| 题目列表 | `GET .../questions`；空时自动 `POST .../generate-questions` |
| 本轮题号、完成百分比 | Question 列表与 `practice/next.answeredCount` 派生 |
| 回答 | 局部草稿，普通客户端提交前 trim |
| 正确/部分/错误/unknown、遗漏点、解释、来源 | `POST /questions/{id}/answer` |
| 新 Weakness 详情 | `GET /weakness-items/{id}` |
| 重处理失效状态 | API 错误码 |
| 阅读、基础回忆、AI、历史链接 | 当前 doc/unit |

可执行操作包括切换单元、提交、跳过、重答、下一题、完成本轮、查看原文、进入新任务与历史路径。

**事实：**

- 旧训练入口仍会自动生成任务。
- 所有实际答题交互都是文本；题型标签不证明选择题交互可用。
- 本轮完成百分比是持久化交互数量的投影，包括 skip，不是掌握率。
- “完成本轮”返回地图，没有全资料完成页。
- `handleQueueWeakness()` 只修改局部 `weaknessQueued`，没有调用队列写入 API。依据 `StudyWorkbenchPage.tsx:611`。
- 该页面没有新路径的完整冻结参考与四档核对表单，需要进入资料历史查看。

**重要静态推断：**

普通 Question 列表按单元读取全部任务，没有按新旧生成路径隔离。依据 `backend/app/api/documents.py:767`、`backend/app/storage/repositories.py:299`。

因此，旧工作台可能消费已经创建的新基础或 AI 任务；后端仍会按任务身份弃判，但旧 delivery 未返回 generationPath/provenance，工作台无法完整表达其生成身份。不能简单宣称 `/study` 永远只展示旧规则题。

**设计建议：**

在产品确认前保留兼容入口；alpha 默认资料路径优先进入新阅读与显式任务路径。旧工作台应说明“兼容训练 / 当时规则评价”，弱化“新增未掌握点”的能力真值语气。

“加入复习队列”不应以局部布尔值展示持久化成功。可改为“查看对应复习任务”，或准确说明已保存的复习信号；是否改为显式创建，需要单独确认行为合同。

### 3.8 旧复习执行视图

均位于 `StudyWorkbenchPage.tsx`：

| 视图 | 字段与来源 | 操作 / 边界 |
| --- | --- | --- |
| `ReviewLearningUnitView`，`:1337` | 原任务原因、当前单元摘要、要点、难点、来源、task.status | 完成本次回看；只记录活动 |
| `ReviewValidationView`，`:1452` | 精确原 Question 的 safe delivery；文本输入 | 提交再次回答，使用内容绑定幂等 key |
| `ValidationResultCard`，`:1643` | 本次结果、taskStatus、replayed/historical、解释、来源 | 返回队列 |
| `PersistedValidationResult`，`:1686` | 持久化最近结果、时间、反馈 | 查看旧结果 |
| `StaleValidationReplay`，`:1621` | 当前任务状态与历史重放情况 | 不用旧响应覆盖新轮次 |

**事实：**

这些视图仍使用旧 Weakness 支撑任务合同；新手动回忆复习通过 `RecallPage` 执行。旧验证 UI 没有 skip 按钮，虽然后端 Observation 合同已有 skip 能力。

**设计建议：**

对用户可改称“再次回答 / 本轮检查”，同时明确它不等于 Formal Verification。若旧入口继续作为 alpha 正式复习路径，应补充显式跳过并保留 unknown 语义；不能把读取原题后的重复回答宣传为新题迁移验证。

### 3.9 复习队列 — `WeaknessPage`

证据：`frontend/src/pages/WeaknessPage.tsx:36`。

| 当前字段 / 信息 | 来源 |
| --- | --- |
| 资料标题与 metadata | `GET /documents/{id}` |
| 任务、Weakness、Question、sourceAttempt 身份 | `GET /documents/{id}/review-tasks` |
| 单元标题、题干、concept、missingPoint、errorReason | 同上 |
| actionType、status | 同上 |
| 来源片段 | 同上 |
| 开始、完成、再次回答时间及计数/结果 | 同上 |

操作：

- pending：`POST /review-tasks/{id}/start` 后进入工作台。
- in_progress：继续回看。
- awaiting_validation：进入原题再次回答。
- validated：当前主按钮禁用。
- 选择任务、查看 Weakness 详情、返回地图、失败重试。

**事实：**

该队列不是全部复习任务列表。

后端旧查询通过 `JOIN weakness_items` 排除无 Weakness 的新手动复习；依据 `backend/app/storage/repositories.py:508`。新手动复习通过历史和指定 review ID 访问。

旧队列 GET 会为当前 Weakness 懒创建任务；依据 `backend/app/services/review_task_service.py:189`。不能复用它作为只读历史查询。

**设计建议：**

当前应说明“旧训练产生的复习任务”，并增加资料历史入口供用户主动再次回忆。不得在空队列中暗示用户没有可复习记录或已经掌握。

若要统一手动与旧任务列表，需要另定查询与显示合同；不能仅放宽 TypeScript 的 weaknessItemId 类型后把两套任务混入同一状态机。

### 3.10 薄弱点详情 — `WeaknessDetailPage`

证据：`frontend/src/pages/WeaknessDetailPage.tsx:10`。

字段来自 `GET /weakness-items/{id}`，再读取该资料旧 ReviewTask 列表匹配任务。当前显示 concept、missingPoint、errorReason、review 状态和引用 excerpt。

操作主要是返回对应资料队列，没有直接阅读或再次回答主操作。

**静态推断：**

`WeaknessDetailPage.tsx:164` 固定显示“第 X 页”，会把 PPTX 或逻辑来源当页码。新阅读器已有准确格式，应复用而非要求后端重新创造物理页信息。

**设计建议：**

字段顺序为：**原任务/复习信号 → 当时遗漏与评价方法限制 → 当前行动状态 → 来源 → 返回队列 / 阅读原单元**。用“当时记录的复习信号”减少永久能力标签。

### 3.11 设置页 — `SettingsPage` / `DesktopSettingsCard`

证据：

- `frontend/src/pages/SettingsPage.tsx:11`
- `frontend/src/components/settings/DesktopSettingsCard.tsx:62`
- `frontend/src/lib/desktop-api.ts:136`
- `backend/app/api/desktop_config.py:22`

| 当前字段 / 信息 | 来源 / 操作 |
| --- | --- |
| Provider、默认地址/模型、模型列表能力 | `GET /desktop/providers` |
| 已保存 Provider、地址、模型、enabled | `GET /desktop/config` |
| has_api_key、掩码 Key、连接结果 | 脱敏公开配置 |
| 新 Key、显示/隐藏、清除已保存 Key | 表单；保存后生效 |
| 请求地址、模型 | 表单编辑 |
| 远端或内置模型列表 | `POST /desktop/models/fetch` |
| 保存配置 | `PUT /desktop/config` |
| 测试连接、applied | `POST /desktop/config/test-connection` |
| 应用版本 | 构建常量 |
| 当前能力 | 静态数组 |

**事实：**

- 当前已是真实配置表单，不能沿用旧 `FRONTEND_SPEC`“只做说明”的口径。
- 后端 desktop 配置路由已注册，前端 SettingsPage 在 Web 路由也会调用；不能仅凭客户端文件注释断言 Web 必然不可用。
- AI enabled 在表单中由是否有 Key 推导，缺少独立开关；后端字段已存在。
- “测试连接”实际复用模型列表请求。依据 `backend/app/services/desktop_config_service.py:388`。不证明选定模型可生成合格任务。
- 当前能力数组仍只写单文本 PDF、旧检查题与未掌握点，没有同步四格式及新学习循环。

**设计建议：**

设置页顺序为：**本地基础学习说明 → AI 是否启用 → Provider → Key → 地址 → 模型 → 保存 → 连接检查 → 版本与实际能力**。

连接检查标签宜明确为“服务连接检查”，并说明未验证任务质量。高级地址、协议解释等保持可访问但降低默认密度。

### 3.12 Desktop / Launcher

证据：

- `frontend/src/pages/DesktopPage.tsx:10`，`DesktopLauncherShell`
- `frontend/src/components/desktop/LauncherPanel.tsx:46`，`LauncherPanel`
- `frontend/src/lib/desktop-api.ts:208`

| 当前字段 / 信息 | 来源 |
| --- | --- |
| starting/running/stopped/error/stopping | IPC 状态与局部操作状态 |
| running、healthy、port、控制关系 | Tauri 后端状态 |
| AI configured/state/provider/model | 配置状态 API |
| 最近错误、运行命令、cwd、日志 | 诊断数据 |
| UI 操作日志 | 局部记录 |

操作包括进入应用、启动重试、停止本地服务、配置 AI、展开高级诊断。

**事实：**

自动进入以服务运行和健康检查为条件，没有把 Key 设置为必需条件。依据 `LauncherPanel.tsx:148`、`:253`。

**设计建议：**

默认层级为：**本地服务是否就绪 → 进入资料中心 → AI 可选配置 → 高级诊断**。启动器副标题“AI 学习训练系统”建议同步为“本地主动学习工作台”，避免重新把 AI 配置置于产品身份中心。

诊断继续放在折叠区；报告与共享截图不应直接复制私人运行字段。

## 4. 推荐布局与信息层级

本节全部为**设计建议**。

| 页面 | 推荐布局 | 第一层信息 | 第二层信息 | 折叠 / 辅助信息 |
| --- | --- | --- | --- | --- |
| 资料中心 | 主列表 + 紧凑导入区 | 真实资料、解析状态、打开入口 | 文件名/格式、位置计数、导入时间 | 格式限制与处理说明 |
| 单元页 | 单元列表 + 可响应详情 | 单元标题、位置、阅读入口 | 规则摘要、要点、基础/AI 入口 | 难点、旧复习信号、重处理 |
| 阅读 | 正文主栏 + 来源侧栏/折叠区 | 单元正文与精度限制 | 资料/版本、开始任务 | 原始引用、技术身份 |
| 任务 | 单栏专注布局 | 来源身份、题干、回答 | 保存/跳过、生成状态 | Snapshot、生成版本 |
| 核对 | 回答与参考分区 | 已保存事实、原回答、参考 | 系统未评价、用户四档核对 | 完整冻结正文、修订与 provenance |
| 历史 | 可扫读列表 + 详情 | 任务、时间、回答/跳过、自评 | 基础/AI/旧任务、复习关系 | revision/Snapshot |
| 旧复习队列 | 列表 + 任务详情 | 实际状态、复习内容、执行动作 | 当时原因、单元与来源 | 最近轮次与计数 |
| 设置 | 单栏表单，高级信息折叠 | AI 可选、配置状态、保存 | Provider/Key/模型 | 请求地址、协议、诊断 |
| Launcher | 紧凑状态页 | 本地服务、进入资料中心 | 可选 AI 配置 | 高级诊断 |

推荐学习路径：

```text
资料中心
→ 资料学习单元
→ 阅读完整正文
→ 选择基础回忆 / AI 学习任务
→ 保存回答或明确跳过
→ 冻结参考与自主核对
→ 资料历史 / 原任务再次复习 / 继续学习
```

不需要为这条路径新增 Today、Goal 或 Policy 页面。

## 5. 主导航与上下文导航

### 5.1 当前导航事实

- Sidebar 固定为资料中心、学习地图、学习工作台、复习队列、设置。
- `Sidebar` 在小于 md 时隐藏，没有替代移动导航。
- `TopNav` 对阅读、回忆、历史只返回“知返”；工作台隐藏 TopNav。
- 新页没有对应 Sidebar active 状态。
- 全局资料识别只覆盖 `/analysis/`、`/study/`、`/weakness/document/`。

证据：

- `frontend/src/components/layout/Sidebar.tsx:18`、`:60`、`:88`
- `frontend/src/components/layout/TopNav.tsx:9`、`:20`
- `frontend/src/lib/use-current-document-id.ts:5`

**静态推断 / 待复现：**

从保存有资料 A 的 session 直接进入资料 B 的阅读、回忆或历史地址时，页内链接使用 B，但侧栏可能继续使用 A。新页面本身没有同步全局资料 session，且全局 helper 未识别这些 URL。

### 5.2 推荐导航

**设计建议：**

主导航优先突出“资料中心”，保留设置。地图、阅读、学习、历史、复习尽量在当前资料内提供上下文导航；既有侧栏可以渐进调整，不要求本次整体重写。

建议资料上下文导航为：

```text
资料中心 / 当前资料 / 当前单元
单元列表 · 阅读 · 基础回忆 · AI 任务 · 学习记录 · 复习
```

其中“学习记录”指本资料最低历史入口，不是新增 P1 独立历史中心。

资料与单元身份应优先来自 URL，其次才是 session。统一解析 helper，覆盖 read/recall/history；不要在多个组件中复制前缀表。

窄屏至少提供资料中心、当前资料、历史与设置的可访问菜单。阅读顶部导航使用换行或紧凑菜单，避免多个长链接挤在单行。

## 6. 状态设计：现状与建议

| 状态 | 当前实现事实 | 建议表达与动作 |
| --- | --- | --- |
| 无资料 | 资料中心有空状态 | “导入第一份资料”；同时说明基础学习无需 Key |
| 上传中 | 上传组件禁用操作，显示忙碌状态 | 使用不确定进度，不显示虚构百分比 |
| 解析中 | 本次资料支持轮询 | 明确等待结果；达到轮询上限后提供刷新，而非永久旋转 |
| 解析失败 | 上传错误可见；部分持久化行文案不一致 | 显示实际失败，重新上传或查看限制 |
| 无单元 | 地图/工作台会尝试生成 | 分清加载与正在创建；空结果给出原因与重试 |
| 规则摘要 | 单元摘要、要点、难点可见 | 标为规则整理，不能冒充完整正文或语义理解 |
| 正文加载 | ReadingPage 显示加载文案 | 保留资料上下文；成功后聚焦单元标题 |
| 正文失败 | ReadingPage 显示错误 | 增加显式重试和返回资料 |
| `RESOLVED` | 有正文和原引用位置 | “来源已定位”；不等于学习验证 |
| `PAGE_SCOPE` | 显示页/幻灯片上集及限制 | 保留范围与抽取限制，不能称精确字符引用 |
| `UNLOCATABLE` | 无正文、明确拒绝可靠定位 | 禁止宣称阅读成功；可访问已冻结历史 |
| 无 Key | 基础路径独立；AI 请求失败后提示 | 基础路径继续可用；AI 区提供设置与基础入口 |
| AI 生成中 | 显式忙碌按钮 | 显示正在请求，不承诺剩余时间或语义质量 |
| AI 新生成 | 显示保存及结构/来源校验 | 与人工语义准入分开 |
| AI 历史复用 | 已有明确 reused 文案 | 保留当时身份，不按当前配置重新命名 |
| 部分候选拒绝 | API 有 rejectedCount，页面未显示 | 可显示已保存数量及拒绝数量，不要求暴露未经准入内容 |
| 无有效候选 | 后端返回明确错误，无规则 fallback | “未保存 AI 任务”；提供基础路径 |
| Provider 失败/超时 | 页面显示后端 message | 重试必须显式；不能假称回退成功 |
| 提交失败 | 新路径保留原 payload/key | 未确认保存前不揭示本次参考 |
| 明确跳过 | 新路径保存 skip，记录页明确不表示错误 | 中性活动状态，不用错误或掌握色 |
| unknown | 新路径显示未评价 | 与错误分开；说明系统没有可靠评价 |
| 自评未保存 | 四档选择与保存按钮 | 选择状态不等于已保存 |
| 自评保存失败 | 错误显示，key 保留 | 区分原请求重试与新修订 |
| 自评已保存 | 来自返回 record | 显示保存时间与历史修订 |
| 无历史 | 资料历史有空状态 | 引导阅读/回忆；不能写“已掌握” |
| 旧 revision | 历史与冻结任务保留原身份 | 标“历史版本”；不以当前内容替换 |
| 旧来源不完整 | 记录页有明确限制 | 原始事实可看，来源能力保守表达 |
| 手动再次复习 | 原 Question/Snapshot，新 Attempt | “原任务再次回答”，不称新题验证 |
| 旧队列 validated | 本轮验证通过并说明非永久掌握 | 不映射 Formal Verification / Stable |
| 配置已保存 | 脱敏配置与状态 | 与连接检查、任务质量分别表示 |
| 连接检查通过 | `/models` 检查结果 | 不宣称 AI 任务质量或选定模型生成能力通过 |
| 服务未就绪 | Launcher 有状态与重试 | 基础模式也需要本地服务，不需要 Key |

**静态推断 / 待复现：**

设置模型列表请求的前端默认超时为三秒，连接测试为八秒；后端远端模型列表请求超时为十秒。依据 `frontend/src/lib/desktop-api.ts:99`、`:195` 与 `backend/app/services/desktop_config_service.py:335`。慢网络下可能出现前端已报失败、后端仍在完成请求的情况，后续应核对超时和完成状态表达。

## 7. 可复用 React 组件与样式

### 7.1 当前可直接复用的生产组件

| 文件 / 组件 | 适用范围 | 复用注意 |
| --- | --- | --- |
| `frontend/src/components/layout/AppShell.tsx` / `AppShell` | 应用外壳 | 需统一页边距、专注布局与窄屏导航 |
| `frontend/src/components/layout/Sidebar.tsx` / `Sidebar` | 主导航 | 补全新路由上下文与 active 状态 |
| `frontend/src/components/layout/TopNav.tsx` / `TopNav` | 顶部标题/返回启动器 | 补阅读、回忆、历史标签 |
| `frontend/src/components/workspace/UploadCard.tsx` / `UploadCard` | 单文件导入 | 已有拖放、键盘、大小/格式与失败处理 |
| `frontend/src/components/study/LearningRecordView.tsx` / `LearningRecordView` | 提交后核对、历史详情 | 保留系统/自评分离与不可变来源 |
| `frontend/src/components/source/SourceCard.tsx` / `SourceCard` | 原始引用与位置 | 新路径通过 locationLabel/hideOpen 避免伪页码和无效按钮 |
| `frontend/src/components/source/SourcePanel.tsx` / `SourcePanel` | 阅读来源侧栏 | children 插槽可复用；默认空态仍偏自由问答 |
| `frontend/src/components/ui/button.tsx` / `Button` | 操作控件 | 支持 asChild 链接 |
| `frontend/src/components/ui/button-variants.ts` / `buttonVariants` | 按钮外观 | 当前只有主/次变体 |
| `frontend/src/components/settings/DesktopSettingsCard.tsx` | 设置页与启动器配置 | 真实配置表单，保留脱敏与请求身份校验 |
| `frontend/src/components/desktop/LauncherPanel.tsx` | Desktop 启动器 | 不可用 mock 服务状态替代 IPC 事实 |

### 7.2 可提取的现有局部实现

**设计建议：**

以下是提取建议文件名，不是已存在能力：

| 建议文件 | 可复用来源 | 目的 |
| --- | --- | --- |
| `components/layout/DocumentContextNav.tsx` | 阅读、回忆、历史各自导航 | 统一 doc/unit 上下文 |
| `components/study/ReadingBlocks.tsx` | `ReadingPage` 与 `LearningRecordView` 正文块 | 统一换行、缩进、位置和完整展开 |
| `components/source/SourceLocationLabel.tsx` | 两处重复 `sourceLabel()` 与 utils | 统一逻辑/PDF/幻灯片标签 |
| `components/study/SystemEvaluationView.tsx` | 当前结果与旧评价显示 | 统一 unknown、scorer、历史限制 |
| `components/study/SelfCheckForm.tsx` | `LearningRecordView` 四档表单 | 请求重试、修订与保存状态 |
| `components/study/GenerationInfo.tsx` | Recall 与记录 provenance | 新生成、复用、旧路径身份 |
| `components/ui/StatePanel.tsx` | 页面多种空/忙碌/失败实现 | 统一状态与可执行恢复动作 |
| `lib/document-route-context.ts` | Sidebar 与当前资料 helper | URL 优先的单一资料解析 |
| `lib/source-location.ts` | 阅读与记录位置格式化 | 类型化来源展示 |

### 7.3 保留但不宜直接作为正式学习组件复用的实现

**事实：**

以下组件主要属于未挂载的旧静态/mock 表面：

- `quiz/QuizCard.tsx`、`OptionCard.tsx`
- `workspace/AnswerCard.tsx`、`QuestionInput.tsx`
- `wrong-questions/AnswerFeedbackCard.tsx`、`ReviewSuggestionCard.tsx`
- `settings/DeepSeekSettingsCard.tsx`
- `settings/RetrievalModeCard.tsx`
- `settings/AdvancedRetrievalSettings.tsx`
- `settings/DocumentSettingsCard.tsx`

其中多个按钮没有业务 handler；`QuestionInput` 为只读空值，旧配置卡也不保存真实配置。不能因为样式完整就称功能已经可用。

`workspace/QuestionAnswerCard.tsx` 确有真实 ask API 调用，但当前仅被未注册的 `WorkspaceProcessingPage` 使用，正式自由问答仍不在主路径。

`SourceCard` 的默认“在阅读器中打开”按钮没有导航 handler。新阅读与记录路径使用 `hideOpen`；若以后复用默认动作，须先补真实目的地。

## 8. 颜色、间距、字体、卡片与阅读区域统一建议

### 8.1 当前 token 事实

唯一全局样式文件为 `frontend/src/styles/globals.css`。同时存在 Tailwind `@theme` 与 `:root` 两套同义颜色定义，还保留 legacy token。

| 用途 | 当前 token | 值 |
| --- | --- | --- |
| 应用背景 | `--app-bg` | `#F6F8FC` |
| 主面板 | `--panel-bg` | `#FFFFFF` |
| 基础 surface | `--surface` | `#f9f9ff` |
| 低层容器 | `--surface-container-low` | `#f1f3ff` |
| 强调容器 | `--surface-container` | `#e9edff` |
| 主色 | `--primary` | `#002899` |
| 主按钮 hover | `--on-primary-fixed-variant` | `#0034bf` |
| 正文 | `--on-surface` | `#141b2b` |
| 次正文 | `--on-surface-variant` | `#444655` |
| 次级信息 | `--secondary` | `#585e6c` |
| 常规边框 | `--border-default` / `--border` | `#D8E0EE` |
| 弱边框 | `--border-soft` | `#E5EAF3` |
| 强边框 | `--border-strong` | `#c4c5d7` |
| 成功 | `--success-bg / --success-text` | `#DCFCE7 / #166534` |
| 信息 | `--info-bg / --info-text` | `#DBEAFE / #1D4ED8` |
| 复习 | `--review-bg / --review-text` | `#FFEDD5 / #C2410C` |
| 警示 | `--warning-bg / --warning-text` | `#FEF3C7 / #B45309` |
| 错误 | `--error-bg / --error-text` | `#ffdad6 / #93000a` |
| 另一套品牌蓝 | `--brand-blue` | `#0F3CC9` |

证据：`globals.css:20`、`:85`。

当前实际页面混用 `#0037b0`、`#1d4ed8`、Slate/Gray 色、28/32px 圆角与多种 shadow。旧设计资产也使用不同配色与字体，不能逐页照搬形成第三套系统。

### 8.2 统一建议

以下全部为**设计建议**：

| 项目 | 推荐规则 |
| --- | --- |
| 主色 | 优先沿用当前 `--primary`，避免为新页再引入蓝色 |
| 背景 | 页面 app-bg，内容 panel-bg，辅助说明 surface-container-low |
| 文本 | 正文 on-surface，辅助 on-surface-variant/secondary |
| 状态 | 保存成功用 success；unknown/skip 用中性或 info；来源限制用 warning；实际请求失败用 error |
| 字体 | 沿用系统中文字体栈，不要求安装外部字体 |
| 页面标题 | 24–28px，600/700 |
| 区域标题 | 18–20px，600 |
| 正文 | 阅读 16px 左右、1.7–1.8 行高；普通表单 14–16px |
| 元信息 | 12–13px；重要结果避免 10px 小字 |
| 等宽字体 | 代码、原始回答、技术身份；普通解释不必全等宽 |
| 间距 | 4px 基础尺度；同组 8/12px，卡片 16/24px，页面区域 24/32px |
| 圆角 | 输入/按钮约 12px，主要卡片约 16px，状态标签用 pill |
| 阴影 | 常规卡片以边框为主；浮层/抽屉使用轻阴影 |
| 焦点 | 链接、按钮、输入统一可见 focus-visible，不能只靠 hover |

`globals.css:138` 的实际字体栈以 PingFang SC、Microsoft YaHei、Noto Sans CJK SC、Segoe UI 和系统字体为主。没有必要根据历史设计文件宣称 Inter、Hanken Grotesk 等已经加载。

### 8.3 阅读区域

**事实：**

- AppShell 对非地图/复习页已有外层 padding。
- 新阅读、任务、历史页又各自使用 `p-6`，形成双层留白。
- 阅读使用 `max-w-6xl`，任务与历史使用 `max-w-5xl`。
- Sidebar 为 240px，TopNav 为 64px。
- 旧工作台自行使用负边距、sticky header 和固定 footer。

**设计建议：**

明确外壳负责页面边距，内容组件负责内部卡片 padding，减少双重容器。

宽屏正文建议约 720–840px，来源侧栏约 320–352px；窄屏单栏，来源可折叠。长代码可横向滚动或切换换行，但必须保留原始缩进和完整内容，不能为适应卡片而截断正文。

地图详情应在窄屏转换为可打开的内联区/抽屉。小窗口无法进入阅读属于路径可达性问题，优先于装饰调整。

## 9. 后端字段缺口分类

不能把 TypeScript 没有声明的字段直接认定为后端没有。

### 9.1 API 已存在；前端调用、类型或展示需完善

| 需求 | 后端证据 | 当前前端情况 | 分类 |
| --- | --- | --- | --- |
| 完整 revision 正文 | `backend/app/api/documents.py:397`；`document_reading.py:51` | 已调用 | 已实现，非 API 缺失 |
| 原始回答、Snapshot、revision、时间、参考 | `recall_service.py:117`，`_detail` | 记录详情已展示 | 已实现，主要为层级优化 |
| 四档自评与追加修订 | `backend/app/api/recall.py:70`；`recall_service.py:222` | 已调用 | 已实现 |
| 全资料保存 Attempt 访问 | `recall_service.py:169` | 已调用；列表信息较少 | 已实现，非历史 API 缺失 |
| 精确 Observation kind | `_detail` 返回 `observationKind`，`:148` | `LearningRecord` 类型未声明 | 类型/展示缺口 |
| 历史评价详情 | `_detail.systemEvaluation.evaluation`，`:151` | 类型只声明部分 evaluation 字段 | 类型缺口；展示需按安全语义筛选 |
| AI responseModelId | `ai_learning_service.py:170` | GenerationProvenance 未声明 | 类型缺口，不是模型版本字段缺失 |
| Prompt/生成器版本、延迟、usage、cost | `ai_learning_service.py:168` | 类型已有，多数未展示 | 展示缺口；null 不得伪造 |
| AI 拒绝数量 | `ai_learning_service.py:214` | 客户端有 rejectedCount，页面忽略 | 展示缺口 |
| 来源完整 locator/range 数据 | ReadingBlock.sources 为 dict；reader 保留 resolver sources | TS 只声明部分 locator | 类型/使用缺口 |
| AI enabled | DesktopConfig 和 ConfigStatus 已有 | 表单根据 Key 推导，无独立开关 | 前端操作缺口 |
| 资料真实创建时间 | `GET /documents`，`documents.py:186` | 本次上传行被本地时间替换 | 前端使用错误 |
| 旧复习 skip action | Observation 合同与后端请求能力 | 旧验证 UI 无按钮 | 前端调用缺口 |
| 资料自由 ask | `documents.py:301` | 客户端与组件存在，正式路由未挂载 | 已存在，产品为 P1 |

原始评价详情可能包含不适合直接向用户全部输出的内部内容。补类型不等于无筛选展示整个 JSON。

### 9.2 只需前端派生或组合

| 信息 | 可用来源 | 约束 |
| --- | --- | --- |
| 单元数量、有效要点数量 | LU 列表 | 不能叫掌握率 |
| 基础/AI/旧任务标签 | generationPath | 不由当前 Key 推断 |
| 初次/普通或复习再次回答 | reviewTaskId | 不推断新颖性 |
| 已跳过 | activity / observationKind | 不表示错误 |
| 待自主核对 | selfAssessment 是否为空 | 不表示未掌握 |
| 本资料最新保存时间 | 历史提交时间 | 叫“最近保存回答”，不叫最近学习全部活动 |
| 单元是否有保存记录 | history.learningUnitId | 只能叫“有记录”，不能叫完成 |
| PDF/幻灯片/逻辑来源标签 | fileName、locationType、locator | 缺证据时保持未知 |
| 当前任务序号 | 当前 batch 列表 | 序号不是长期进度 |
| 短标题、摘要预览 | 原字段 | 可缩略，但应能查看完整内容 |
| 历史列表任务摘要 | 现有单次详情接口 | 当前无需新建跨资料中心 |
| 跨新旧页面资料导航 | URL 与 session | URL 优先 |

### 9.3 当前公开响应或查询确有缺口

| 缺口 | 核对证据 | 对本次范围的判断 |
| --- | --- | --- |
| 资料详情/列表未返回 current contentRevisionId | `documents.py:186`、`:241` 的实际模型及构造 | 若要资料层直接显示版本，需补响应；底层 revision 与阅读/历史字段已存在 |
| LU 列表未返回自身 revision | `documents.py:424`，`LearningUnitItem` | 显示前可通过 reading 获得；批量列表直接展示需补响应 |
| 资料层没有结构化解析质量/限制字段 | 同上及 UploadResponse | 不能宣称“已解析”就是保真验收；阅读限制已有，资料级摘要需另定字段 |
| 普通 Question safe delivery 缺 generationPath/provenance/Snapshot/revision | `documents.py:690`、`:732` | 若旧工作台继续统一展示新旧任务身份，需扩展该表面或调整入口；不能从题型/ID 猜测 |
| 历史 summary 没有 stem、unitTitle、systemEvaluation、selfCheckedAt | `recall_service.py:177` 的投影 keys | 详情均可访问；属于列表效率/信息密度缺口，非 P0 历史保存缺失 |
| 无全部手动复习列表、未提交手动复习发现入口 | 旧查询 INNER JOIN Weakness；新 API 只有按 ID 读取 | 若批准统一复习列表/恢复入口，需新查询合同 |
| 无正式阅读完成/阅读进度字段 | reader GET 与前端无写入 | 本次不必新增；不能虚构完成率 |
| 无完整 Goal/Policy 公共用户 API/页面 | 当前业务路由注册 | DEFER，不纳入 P0 补字段 |
| 无通用开放回答 AI 评分 | 新任务系统 unknown | 合同边界，不是本次需要补齐的评分缺陷 |

分页、全文历史检索、跨资料统计以及 Today/Policy 聚合数据不应列为 alpha 必需 API。

## 10. 重点发现与影响

以下优先级是**建议实施顺序**，不是产品验收裁决。

| 编号 | 结论性质 | 发现与证据 | 影响 | 建议 |
| --- | --- | --- | --- | --- |
| B-01 | 事实 + 静态推断 | 资料中心开始学习仍进工作台并可能自动生成旧任务；`UploadPage.tsx:202`、`StudyWorkbenchPage.tsx:344` | 默认入口未清晰指向批准的新学习循环 | 优先明确阅读及基础/AI 路径 |
| B-02 | 事实 + 静态推断 | 地图阅读入口只在 1440px 起显示；`AnalysisPage.tsx:749`、`:834` | 小窗口可达性风险 | 单元行直接提供阅读入口 |
| B-03 | 静态推断 / 待复现 | 新路由未进入全局资料识别；`use-current-document-id.ts:5` | 深链资料与侧栏可能不一致 | 统一 URL 上下文 |
| B-04 | 事实 | 列表最多展示六项且无全部入口；`UploadPage.tsx:294` | 较早资料难以回访 | 用已返回数据增加展开/全部列表 |
| B-05 | 事实 | “加入复习队列”只改局部状态；`StudyWorkbenchPage.tsx:611` | 操作成功文案缺少持久化对应 | 改成真实查看/创建动作 |
| B-06 | 事实 | 地图“已解析”固定；`AnalysisPage.tsx:510` | 可能误表述实际资料状态 | 根据后端 status 显示 |
| B-07 | 事实 | 上传说明宣称自动生成单元与基础题；`UploadPage.tsx:441` | 与显式/访问触发生成不一致 | 重写为实际处理与选择任务步骤 |
| B-08 | 事实 | 重处理提示称所有旧题/任务不可执行；`AnalysisPage.tsx:416` | 忽略新冻结任务可再次回答边界 | 区分旧训练与来源绑定历史复习 |
| B-09 | 事实 | 多处统一页码；`UploadPage.tsx:47`、`WeaknessDetailPage.tsx:164`、`WeaknessPage.tsx:282` | PPTX/逻辑位置表达不准确 | 复用格式与位置标签 |
| B-10 | 事实 + 静态推断 | 普通列表可能混入新任务，delivery 无生成身份；`documents.py:767` | 工作台无法完整解释任务来源 | 正式路径隔离优先；保留统一入口需合同补充 |
| B-11 | 事实 | 新手动复习不进入旧队列；`repositories.py:508` | “暂无任务”不能覆盖全部复习能力 | 解释队列范围并链接资料历史 |
| B-12 | 静态推断 / 待复现 | 自评失败后可用同 key 改选项；`LearningRecordView.tsx:30` | 不确定网络结果下会冲突 | 分开原请求重试与追加修订 |
| B-13 | 事实 | TopNav 新页泛称“知返”，窄屏 Sidebar 无替代；`TopNav.tsx:9`、`Sidebar.tsx:88` | 定位与导航一致性不足 | 补页名、上下文与窄屏菜单 |
| B-14 | 事实 | Settings 能力说明仍为单 PDF；`SettingsPage.tsx:4` | 已实现能力被旧文案遮蔽 | 同步四格式与新学习循环 |
| B-15 | 静态推断 / 待复现 | 前后端模型请求超时不一致 | 慢请求状态可能不一致 | 后续运行核对与超时协调 |

本报告没有给这些静态发现填写运行测试结果。

## 11. 推荐实施优先级

### 11.1 第一批：完成批准 P0 的入口与事实表达

**设计建议：**

1. 明确资料中心 → 单元 → 阅读 → 基础/AI 任务的正式默认路径。
2. 修复窄屏地图阅读入口与新路由资料上下文。
3. 让全部已有资料可回访，增加资料历史的显式入口。
4. 修正虚构队列成功、固定已解析、统一页码、自动生成说明和重处理过度概括。
5. 保留新旧任务生成身份，确保 unknown/skip/自评不变成能力结论。
6. 完善提交与核对的不确定结果重试表达。

这批主要复用现有 API；普通 Question 统一身份显示涉及的 API 改动应单独评审，本报告不授权修改。

### 11.2 第二批：核对与阅读的连续性

**设计建议：**

- 优化冻结参考、自评与历史详情的字段顺序。
- 增加正文失败重试，减少技术 ID 的默认视觉权重。
- 为 AI batch 显示本次各任务保存状态。
- 统一来源标签、时间格式、系统评价和生成身份组件。
- 更新 Settings/Launcher 产品文案，增加独立 AI enabled 控件。

### 11.3 第三批：非阻塞优化

**设计建议：**

- 统一颜色、圆角、间距和字体层级。
- 大历史量下分页或按需加载。
- 统一手动复习和旧任务的发现入口，前提是产品批准相关合同。
- 再讨论高级组织、自由 AI 问答与独立历史管理。

### 11.4 明确不进入本次 P0

- Today-first 首页。
- 完整 Goal / Objective / Policy 用户管理。
- Formal Verification / Stable / Transfer Verified 仪表盘。
- 通用开放回答 AI 自动评分。
- 跨资料自动学习调度、复杂掌握率、知识图谱、同步与通用 Agent 平台。

## 12. 产品待确认项与后续验证边界

### 12.1 产品待确认项

以下问题不重开已经批准的 Materials-first 范围，只确认界面实现方式：

| 待确认项 | 建议方向 | 需要确认的取舍 |
| --- | --- | --- |
| “开始学习”的默认目的地 | 单元/阅读入口 | 是否保留直接旧训练为次操作 |
| 旧工作台角色 | 明确兼容入口 | 是否继续作为一级导航 |
| 地图名称 | 保留学习地图或改为资料单元 | 不暗示智能 Policy 路线 |
| 历史入口位置 | 资料/阅读/任务上下文内 | 无需新增跨资料一级历史中心 |
| 手动复习发现 | 先由资料历史进入 | 是否另批统一复习列表查询 |
| 自评保存后的主动作 | 继续学习 | 是否保留再次复习为同级动作 |
| AI 部分候选拒绝 | 展示保存数量及拒绝数量 | 不展示未准入候选 |
| AI enabled | 独立开关 | 是否允许保留 Key 但关闭远程 AI |
| 长冻结正文 | 可折叠，完整可展开 | 默认展开程度 |
| 草稿恢复 | 明示当前不跨刷新恢复 | 是否另批本地草稿功能 |
| 新旧任务身份 | 新正式路径清晰分离 | 统一旧 workbench 时是否批准 API 补字段 |

今天页与完整 Goal/Policy 不列为这些待确认项的默认选择，也不作为本次交付前置条件。

### 12.2 本轮验证状态

| 检查类别 | 本轮状态 | 原因 |
| --- | --- | --- |
| 前端测试 | **NOT RUN** | 用户要求只读审查 |
| 前端 lint / build | **NOT RUN** | 未执行应用验证 |
| 后端测试 / 集成回归 | **NOT RUN** | 未运行后端或测试数据流程 |
| 浏览器交互与响应式检查 | **NOT RUN** | 未启动应用 |
| Rust / Tauri / 打包 | **NOT RUN** | 未执行原生或构建验证 |
| Windows E2E | **NOT RUN** | 本轮不进行业务验收 |
| 真实 Provider / Model 与固定 12 任务人工核验 | **NOT RUN** | 未调用业务 AI；用户提供结果仅作候选上下文 |

后续若批准实现，应按 `docs/TEST_GATE.md` 执行前端 tests/lint/build；涉及共享 API、持久化或完整学习流时同时执行适用后端与集成门禁。真实模型质量、无 Key 业务流程及 Windows E2E 仍须绑定精确候选分别验证。

本工作树在子审查结束时未出现文件修改。本报告提供当前基线的页面事实、字段映射和设计建议，供主 Agent 保存、整合与后续产品确认。
