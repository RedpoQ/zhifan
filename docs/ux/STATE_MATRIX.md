# 状态矩阵

更新时间：2026-11-12 · 静态核对基线：`feat/ux-arch-20261113` @ `463d9bd2`

> 目的：把「对象 × 状态 × 允许转换 × 触发者 × 唯一所有者」和「界面状态格」写成可核对的表，
> 并列出**不得编造的数据**。
> 纪律：状态与转换以代码为准（DB CHECK 约束 + service）；界面文案与现有实现对不上时**记录冲突**，
> 不改代码、不改领域模型。所有权总则见 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) §4.6.1。

## 1. 对象状态与唯一所有者

### 1.1 资料 document

| 状态 | 允许转换 | 触发者 | 唯一所有者 | 证据 |
| --- | --- | --- | --- | --- |
| `parsed`（解析完成，内容未提交） | `parsed → ready`（CAS，仅当磁盘证据完整） | 系统规则（启动期修复 / 解析完成） | `backend/app/services/document_processor.py:155-220` | `document_processor.py:179`、`:201-202` |
| `ready`（可读、可建单元） | 重处理时内容被替换，状态保持 `ready` | 用户动作（重处理） | `backend/app/services/document_ingestion.py` `replace_document_content` | `backend/app/api/documents.py:425` |
| 解析失败 | **不产生 documents 行**（`document_id=None`），失败只存在于本次上传结果 | 系统规则 | `document_processor.py:300-320` | `_build_failed_result` 返回 `status="failed"` |
| 删除 / 归档 | **不存在** | — | — | `backend/app/api/documents.py` 无 DELETE |

前端必须容忍未知状态值，不得自造：`UploadPage` 的映射是
`ready→已解析 / processing→解析中 / failed→解析失败 / 其它→状态未知（<原值>）`
（`frontend/src/pages/UploadPage.tsx:24-26`）。类型只声明了 `'processing' | 'ready'`
（`frontend/src/lib/api-types.ts:1`），所以「未知」分支是真实会用到的。

### 1.2 笔记 note

| 状态 | 允许转换 | 触发者 | 唯一所有者 | 证据 |
| --- | --- | --- | --- | --- |
| live（`deleted_at IS NULL`），修订 N | 保存 → 修订 N+1（append-only 新行） | 用户动作（保存，带 `expectedRevision`） | `backend/app/services/note_service.py:402-493` | `m0003_notes.py:52-80`；`schema.sql` 触发器 |
| live → soft-deleted | 只写 `deleted_at`，revisions 保留；重复删除 `already_applied` | 用户动作（删除；**当前无 UI**） | `note_service.py:494-540` | 同上 |
| 冲突（`REVISION_CONFLICT`） | 不写库；本地草稿保留，用户选「读取最新版本 / 放弃草稿」 | 系统规则 | `frontend/src/components/notes/NoteView.tsx:212-221`、`:344-360` | 客户端不自动重试写入（`NoteView.tsx:19-21`） |
| 草稿 dirty / saved | dirty → saved（保存成功）/ 冲突 / 失败 | 用户动作 | 客户端：`frontend/src/lib/workspace/resource-draft-store.ts` | 草稿**只在内存**（`:1-14`） |

文件夹与标签的写规则各只有一个入口（`note_service.py:666-886`），"未整理" 是查询
（`folder_id IS NULL`），不建行（`m0008_note_organization.py:9-13`）。

### 1.3 目标 goal（生命周期）

| 状态 | 允许转换 | 触发者 | 唯一所有者 | 证据 |
| --- | --- | --- | --- | --- |
| `unspecified` | 首次写状态时补 `created→active` 事件 | 系统规则 | `backend/app/services/goal_intent_service.py:880-893` | 同上 |
| `active` | → `paused` / `completed` / `archived` | 用户动作 | `goal_intent_service.py:104-109`、`:852-926` | 同文件 |
| `paused` | → `active` / `completed` / `archived` | 用户动作 | 同上 | 同上 |
| `completed` | → `archived`（不可回 active） | 用户动作 | 同上 | 同上 |
| `archived` | 终态 | — | 同上 | 同上 |

补充状态（派生，不改变 lifecycle）：

| 派生状态 | 取值 | 证据 |
| --- | --- | --- |
| 完成条件确认 | `unknown / confirmed / reconfirm_required` | `goal_intent_service.py:118-122`、`:453-499` |
| 计划版本 | `proposal`（`revision_no IS NULL`）→ `accepted` | `goal_intent_service.py:345` |
| 计划任务 | `todo / in_progress / done / skipped / cancelled`，`done/cancelled` 终态 | `goal_intent_service.py:124-131`、`:1328` |

### 1.4 旧复习任务 review_task

| 状态 | 允许转换 | 触发者 | 唯一所有者 | 证据 |
| --- | --- | --- | --- | --- |
| `pending` | → `in_progress`（start） | 用户动作（`/weakness` 队列按钮） | `review_task_service.py:490-516` | `repositories.py:675-689`、`frontend/src/pages/WeaknessPage.tsx:102` |
| `in_progress` | → `awaiting_validation`（complete） | 用户动作（旧工作台 `/study`） | `review_task_service.py:518-543` | `repositories.py:692-706`、`frontend/src/pages/StudyWorkbenchPage.tsx` |
| `awaiting_validation` | → `validated`（验证正确）/ `pending`（错误/部分）；`unknown` 停留原状态 | 用户动作（提交验证） | `backend/app/services/review_validation_service.py:101-108`、`:240-296` | 同文件 |
| `validated` | → `pending`（出现新的失败 Attempt） | 系统规则（Review 域判定，非作答副作用） | `review_task_service.py:101-120` | 同文件 |

作答域**不写** `review_tasks`（`docs/API_CONTRACT.md` §0；`review_task_service.py:123-180`）。

### 1.5 复习会话 review_session

| 状态 | 允许转换 | 触发者 | 唯一所有者 | 证据 |
| --- | --- | --- | --- | --- |
| `prepared` | → `active`（activate） | 用户动作 | `backend/app/services/review_session_service.py:582-616` | DB CHECK：`m0006:76-110` |
| `prepared` | → `abandoned`（close） | 用户动作 | `review_session_service.py:617-666` | 同上 |
| `active` | → `completed` / `abandoned` | 用户动作 | 同上 | 同上 |
| `completed` / `abandoned` | 终态（只读回看） | — | `_require_editable:456-463` | 同上 |
| 内容行（prompt/response） | append-only | 用户动作 | `m0006` 触发器；`review_session_service.py:669-883` | 同文件 |
| 作答（response） | 只有 `active` 会话接受 | 系统规则（后端硬前置） | `review_session_service.py:796-830` | 同文件 |

复习排期 review_schedule：`scheduled / deferred / ignored / reviewed`
（`frontend/src/lib/clients/review.ts:155-169`、`m0006:219-240`），写入入口只有
`review_session_service.py:1176-1275`。

### 1.6 Agent 运行与动作

| 对象 | 状态 | 转换 | 触发者 | 唯一所有者 | 证据 |
| --- | --- | --- | --- | --- | --- |
| run | `queued / running / awaiting_confirmation / completed / failed / cancelled / interrupted` | 由 runtime 与 cancel 推动 | 用户动作（发送/停止） | `frontend/src/lib/clients/agent.ts:20-36`、`backend/app/api/agent.py:263-360` | 轮询在第一个终态停止（`frontend/src/lib/clients/agent-runs.ts:137-138`、`:157-158`） |
| action | `proposed → confirmed / rejected → applied` | 用户确认/拒绝 | 用户动作 | `m0004_agent_tables.py:141-163`、`backend/app/api/agent.py:360-386` | **UI 未渲染**（`AgentDock.tsx` 只渲染 `text_delta`（`:329-335`）） |
| artifact | 单版本（write-once） | 不可更新 | 系统规则（工具产出） | `backend/app/services/artifact_service.py:93-165` | `m0012:8-20` |

## 2. 界面状态格（空 / 加载 / 失败 / 离线 / 未配置 / 关联缺失 / 草稿未保存）

每格：**显示什么 / 可做什么 / 禁止显示什么**。最后两列给出当前实现证据与判定。

### 2.1 空态（确实没有数据）

| 项 | 规则 |
| --- | --- |
| 显示什么 | 一句「为什么空」+ 一个真实入口；数量只在服务端明确返回 0 时说 |
| 可做什么 | 新建/导入/去学习（每屏**只允许一个主按钮**） |
| 禁止显示什么 | 「0%」「已完成」「暂无复习…」这类把空读成结论的话；示例题目/示例笔记 |
| 现有实现 | 概览四张卡各自空态（`OverviewPage.tsx:221-227`、`:241-250`、`:276-279`、`:321-326`）；笔记空态（`NotesPage.tsx:340-346`）；复习空态（`ReviewPage.tsx:373-412`）；会话无题目（`ReviewWorkspace.tsx:383-406`） |
| 判定 | **已实现**（唯一措辞问题见 §3 冲突 C-1） |

### 2.2 加载中

| 项 | 规则 |
| --- | --- |
| 显示什么 | `role="status"` 的「正在读取…」，说明读的是哪一份数据 |
| 可做什么 | 等待；不阻塞其它区块（每卡独立加载） |
| 禁止显示什么 | 0 / 空态 / 上一次的数据冒充本次；伪造进度百分比 |
| 现有实现 | `OverviewPage.tsx:212-219`、`:237`、`:272`、`:302`；`NotesPage.tsx:329`；`ReviewPage.tsx:307-318`、`:532`；上传「没有可验证的进度百分比」（`UploadPage.tsx:163`） |
| 判定 | **已实现** |

### 2.3 失败

| 项 | 规则 |
| --- | --- |
| 显示什么 | `role="alert"` + 「这不代表没有数据」+ 重试 |
| 可做什么 | 重试读取；已保存的本地操作继续可用 |
| 禁止显示什么 | 把失败画成空态；把部分加载画成完整列表 |
| 现有实现 | `OverviewPage.tsx:110-120`、`OverviewPage.tsx:302-312`；`NotesPage.tsx:331-338`、`:364-370`；`ReviewPage.tsx:339-371`；`GoalsPage.tsx:657-661`、`:686-706`；工作区 `MissingResourceView` / `PendingContentView` |
| 判定 | **已实现** |

### 2.4 离线 / Agent 不可用

| 项 | 规则 |
| --- | --- |
| 显示什么 | 三份事实分开：运行时未装配 / 无模型路由 / 缺凭证；或本地服务未就绪 |
| 可做什么 | 本地资料、笔记、回忆、复习、旧队列照常；未就绪时**不渲染可发送输入框** |
| 禁止显示什么 | 把「存了 Key」显示成「可用」；把失败静默成空回复 |
| 现有实现 | `AgentDock.tsx:65-146`（就绪三态）、`:118-126`（判定）、`:180-226`（空态文案）；`AgentDock.tsx:243-266`（关闭即停轮询，不取消服务端 run）；启动失败由启动门负责（`AppStartupGate.tsx:281-330`） |
| 判定 | **已实现**（设置页不显示 runtime，见 §3 冲突 C-2） |

### 2.5 未配置（模型 / 凭证）

| 项 | 规则 |
| --- | --- |
| 显示什么 | 缺哪一层、缺了影响什么、去哪儿配；模型相关动作显式禁用并说明原因 |
| 可做什么 | 一切本地动作；去设置 |
| 禁止显示什么 | 「已就绪」；不解释原因的灰按钮 |
| 现有实现 | 复习页：`review-unconfigured`（`ReviewPage.tsx:320-336`）；笔记页目标筛选失败只降级筛选（`NotesPage.tsx:302-311`）；设置页说明「没有配置模型时资料/笔记/旧队列仍可用」（`SettingsPage.tsx:63-65`） |
| 判定 | **已实现** |

### 2.6 数据关联缺失（对象被删 / revision 变了 / 指向坏了）

| 项 | 规则 |
| --- | --- |
| 显示什么 | 具体是哪一层关系断了（笔记链接 / 资料单元 / 目标版本 / 会话 scope），以及还能做什么 |
| 可做什么 | 重新读取、换目标、返回列表、重建会话；不自动静默替换 |
| 禁止显示什么 | 静默跳到另一个对象；把断链显示成「已解析」；把 0 条说成「没有」 |
| 现有实现 | 链接四态含 `deleted`（`NoteLinks.tsx:36-47`）；复习 scope 校验 `RESOURCE_NOT_FOUND / REVISION_CONFLICT`（`review_session_service.py:221-296`）；目标详情读不到不跳转（`GoalsPage.tsx:687-705`）；当前资料指针失效即清（`OverviewPage.tsx:173-179`）；笔记链接「未解析不创建、不猜」`NoteLinks.tsx:9` |
| 判定 | **部分**（后端与组件都有，但链接/组织面板未挂载；资料无法删除所以"资料被删"只有指针路径） |

### 2.7 草稿未保存

| 项 | 规则 |
| --- | --- |
| 显示什么 | 「有未保存的修改」+ 保存/读取最新版本/放弃；冲突时显示服务端 revision |
| 可做什么 | 保存（带 expectedRevision）、读最新、放弃草稿；离开不自动提交 |
| 禁止显示什么 | 「已保存」而实际有 dirty；自动重试写入；把草稿变成正式 Attempt |
| 现有实现 | `NoteView.tsx:377-390`（状态行）、`:344-360`（冲突与放弃）；`resource-draft-store.ts:1-20`；回忆页明确「草稿仅保留在本页」（`RecallPage.tsx:117`）；Agent 草稿「仅本次工作台会话」（`AgentDock.tsx:369`） |
| 判定 | **部分**（状态真实可信，但**不跨重启**；PRD P0-01 要求恢复未提交草稿，见 §3 C-3） |

## 3. 现有实现与状态的冲突（逐条举证）

| 编号 | 冲突 | 证据 | 影响 |
| --- | --- | --- | --- |
| **C-1** | 复习页空态标题写「**今天没有到期复习**」，但待处理队列来源是**全部** `prepared/active` 会话，不按 `dueAt` 过滤 | 文案 `ReviewPage.tsx:373`；数据 `ReviewPage.tsx:131-143`；排期只展示 `:383-405` | 用户会把「没有会话」理解成「今天不到期」，而实际是「没有任何待处理会话」；该页声称的「到期」没有任何数据支撑 |
| **C-2** | 设置页「测试通过」是**连通性**，页面上没有 runtime 事实；真正的可用性判断在另一个面板 | `DesktopSettingsCard.tsx:24-31`、`:258-310`；`agent.py:431-467`；`SettingsPage.tsx`（无 `getAgentCapability`） | 「测试通过」可能被读成「Agent 可用」，与 F 场景要求相反 |
| **C-3** | 草稿只存内存，PRD P0-01 要求重启后找回未提交草稿 | `resource-draft-store.ts:1-14`、`RecallPage.tsx:117`、`workspace-store.ts:6-9` | 关闭应用即丢草稿与标签；当前没有任何提示告知「会被丢弃」 |
| **C-4** | 复习会话没有「答案」可揭示，但 brief 假设有 | `m0006:122-143`（prompt 无 answer 字段）vs 旧 `schema.sql:94`（questions.answer） | 「再看答案」无法实现；旧路径 `/recall` 的「冻结参考」是另一套对象 |
| **C-5** | 「待复习点」是旧 `weakness_items` 计数，不是新复习会话队列 | `AnalysisPage.tsx:186-194`、`:522-523`；`schema.sql:158` | 同一屏上「待复习点」与新会话队列可能是两个数字，措辞需区分 |
| **C-6** | 学习单元「补充提示」来自关键字启发式（`区别/注意/容易…`，找不到就取中间句） | `backend/app/services/learning_unit_service.py:169-196`、`AnalysisPage.tsx:881-906`（已标注「规则整理的预览」） | 已用「补充提示 + 规则预览」限定，属可接受；若改成「难点/薄弱点」即变成编造 |
| **C-7** | `workflows/workspace` 快照表存在但未接线 | `m0007:33`、`api/workspaces.py:46-56`、`workspace-store.ts:6-9` | 任何「布局会保存」的产品承诺目前都不成立 |

## 4. 不得编造的数据（含现有实现是否已出现）

原则来源：[ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) §5（同一规则只有一个所有者）、
[LEARNING_MODEL_V1](../LEARNING_MODEL_V1.md) §5/§9（不合并维度、不做「三题=已掌握」）、
PRD §7（不以次数当效果）。

| # | 不得编造 | 为什么 | 现有实现 |
| --- | --- | --- | --- |
| 1 | **掌握度百分比 / 掌握率 / 记忆强度** | 没有可信测量与校准；`verification`/`mastery` 后端恒为 `null` | **未出现**。`ProgressPanel.tsx:10-23` 明确「没有总数、没有环、没有百分比」；`clients/review.ts:142`、`:157` 恒 `null`；`goal_progress_service.py:275`、`:306` 恒 `null` |
| 2 | **把阅读次数 / 打开次数 / AI 对话次数当进展** | Activity ≠ Evidence | **未出现**。概览只显示「共 N 份资料」「最近活动」并标注来源（`OverviewPage.tsx:68-90`），不折算成学习效果 |
| 3 | **伪造队列长度 / 到期数量** | 必须来自服务端过滤后的计数 | **部分风险**：复习页摘要显示的是「本次读取上限 20 条」下的计数并注明上限（`ReviewPage.tsx:307-318`），诚实的；但空态标题「今天没有到期复习」把「无会话」说成「无到期」（C-1） |
| 4 | **百分比进度条（上传/解析）** | 后端不提供可分比例的进度 | **未出现**。`UploadPage.tsx:163`、`UploadCard.tsx:183` 明说「没有可验证的进度百分比」 |
| 5 | **目标完成度百分比** | 完成条件与证据不可换算 | **未出现**。`GoalsPage.tsx:77-81` 注释与 `ProgressPanel.tsx:10-23` 都拒绝合成；`combinedPercentage` 恒 `null` |
| 6 | **自报当能力结论** | 自报是 `user_report` | **未出现**。自报百分比只在「自报」格里并带 `user_report / 未验证` 徽标（`ProgressPanel.tsx:66-86`）；复习自评标注「自报，不会变成判定」（`ReviewWorkspace.tsx:515-530`） |
| 7 | **示例题目 / 示例会话** | 会让用户误以为已有内容 | **未出现**。`ReviewWorkspace.tsx:383-406`、`ReviewPage.tsx:377-381` 明确不显示示例题 |
| 8 | **「已掌握 / 已巩固 / 学会了」** | completed ≠ mastery | **未出现**。`clients/review.ts:245` 固定文案「只表示活动结束，不代表已经掌握」；`ReviewPage.tsx:307-310` 同义 |
| 9 | **断链静默替换成同名对象** | 重名/未解析必须保留 | **未出现**。`m0010_note_links.py:5-22` 三态、`NoteLinks.tsx:9`、`:163` |
| 10 | **未知状态翻译成正常状态** | 未知必须显式 | **未出现**。`UploadPage.tsx:24-26` 的「状态未知（原值）」；`GoalsPage.tsx:72-75` 的「状态未知」 |
| 11 | **能力维度 / Objective 存在性** | INTERNAL-ONLY，无公共 API/UI | **未出现**：目标页只显示 `strictModel` 的 `not_established` 说明（`GoalsPage.tsx:804-807`），不伪造 Objective |
| 12 | **「下次复习日期」凭猜** | 必须来自 `review_schedules` | **未出现**。排期缺失时说「尚未安排下次复习」/「后端没有给出具体日期」（`ReviewPage.tsx:449`、`:274-277`） |

## 5. 与 brief 的冲突

1. brief 要求每格给「禁止显示什么」，而当前代码里**唯一**与这条相冲突的是 **C-1**
   （「今天没有到期复习」）：其余格都能举证为诚实。处理选项：
   ① 队列按 `dueAt` 过滤后再用这个标题；② 改标题为「没有待处理的复习会话」。
   两者都不改领域模型，属文案/查询范围决定。
2. brief 要求「离线」格，但产品里没有「离线模式」概念，只有「Agent 不可用」与「本地服务未就绪」
   两种事实（§2.4）。文档按这两种事实写，不新造第三种状态。
3. brief 把「草稿未保存」当纯 UI 状态，但 PRD P0-01 要求跨重启恢复（C-3）——
   这需要产品/存储决定，不在本文范围。
