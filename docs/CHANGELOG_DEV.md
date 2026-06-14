# 开发日志

## 2026-06-11

### TASK 034

- 完成阶段同步型文档更新
- 将 `README.md`、`docs/PRD.md`、`docs/DEV_PLAN.md`、`docs/DESIGN.md`、`docs/FRONTEND_SPEC.md`、`docs/DECISIONS.md`、`docs/CHANGELOG_DEV.md` 改写为“当前真实状态”口径
- 更新 `AGENTS.md`，明确当前 v0.1-alpha 范围、禁止扩展项、测试命令、review 规则与“不闭门造车”原则
- 新增 `docs/REFERENCE_STACK.md`
- 新增 `docs/HANDOFF.md`
- 新增 `docs/REVIEW_GUIDE.md`
- 新增 `docs/TEST_GATE.md`
- 文档统一明确：当前真实能力为单个文本型 PDF → chunks → LearningUnit → Question → AnswerAttempt → WeaknessItem
- 文档统一明确：`source_refs` 当前包含 `chunkId` / `page` / `excerpt`
- 文档统一明确：document metadata API 已补齐，前端可通过 URL `documentId` 恢复资料上下文
- 文档统一明确：LearningUnit / Question / AnswerJudge 当前仍是规则法，不是 LLM
- 文档统一明确：DeepSeek、OCR、TXT、Markdown、多文档、复杂解析、向量检索不在当前版本范围
- 文档统一明确下一阶段优先级：
  - P1 学习工作台重构为训练流程
  - P2 DeepSeek 接入与规则法 fallback
  - P3 Provider / ReviewScheduler 抽象与后续候选评估
- 本次仅修改文档
- 未修改 `backend/app`
- 未修改 `frontend/src`
- 未修改数据库 schema
- 未新增依赖
- 未提交 commit

### TASK 035

- 新增和整理 agent 文档治理机制
- 更新 `AGENTS.md`，明确其作为通用 agent 工作规则来源
- 更新 `AGENTS.md`，要求开始工作前确认 `D:\zhifan`、执行 `Get-Location` 与 `git status`
- 更新 `AGENTS.md`，要求每次修改标注 `executor`、`scope`、验证命令与结果，并在修改后更新 `docs/AI_WORKLOG.md`
- 更新 `CLAUDE.md`，明确 Claude Code 的最小阅读顺序与 `AI_WORKLOG` 记录要求
- 新增 `docs/AI_WORKLOG.md`，作为 `codex` / `claude` / `mimo` / `human` 共用的变更审计日志
- 更新 `docs/HANDOFF.md`，补齐当前真实路径、P1 方向、学习地图、复习队列、`LearningUnit` 拆分与范围边界
- 本次仅修改文档
- 未修改 `frontend`
- 未修改 `backend`
- 未修改 `tests`
- 未提交 commit

### TASK 036

- 完成 P1 前端基础整理：先修 document context 稳定性，再统一导航命名
- `Sidebar` 导航改为：
  - 资料中心
  - 学习地图
  - 学习工作台
  - 复习队列
  - 设置
- `TopNav` 导航同步改为学习地图 / 学习工作台 / 复习队列 / 设置
- `AnalysisPage` 文案定位从“资料分析”调整为“学习地图”
- `WeaknessPage` 文案定位从“未掌握点”调整为“复习队列”
- `StudyWorkbenchPage` 修复：
  - `documentId` 变化时清空旧 `activeUnitId`
  - 重新绑定当前资料的首个可用 `LearningUnit`
  - 避免跨资料复用旧题目 / 旧单元
- `WeaknessPage` 修复：
  - 不再把 `documentId` 固定在初始化 state
  - 跟随 URL 或本地兜底上下文重新拉取文档与复习数据
- `WeaknessDetailPage` 修复：
  - 读取详情后把 `documentId` 写回当前资料上下文兜底
  - 返回入口统一回到复习队列
- 保留现有技术路由：
  - `/analysis/:documentId`
  - `/study/:documentId`
  - `/weakness/document/:documentId`
  - `/weakness/detail/:id`
- 本轮未改：
  - `StudyWorkbenchPage` 主结构
  - 多题型渲染
  - LLM / DeepSeek
  - schema
  - 复杂复习算法

### TASK 037

- 完成 P1 主动学习流产品决策文档同步
- 更新 `docs/PRD.md`：
  - 新增训练层级（Document → LearningUnit → Question → AnswerAttempt → WeaknessItem）
  - 新增题型边界（P1 短答 / 回忆题，后续多题型目标）
  - 新增 StudyWorkbenchPage 定位说明
  - 新增最后一题"完成本轮"逻辑
  - 新增复习队列生成逻辑
  - 新增学习记录 P1 隐藏说明
  - 更新成功标准（加入训练流程与最后一题验收）
- 更新 `docs/FRONTEND_SPEC.md`：
  - 重写 StudyWorkbenchPage 节：三种状态（答题前 / 提交后 / 最后一题提交后）
  - 新增按钮状态规则
  - 新增当前单元入口说明（"查看全部单元"vs"返回学习地图"）
  - 新增 QuestionRenderer 预留说明
  - 新增学习记录 P1 隐藏说明
- 更新 `docs/DESIGN.md`：
  - 新增训练状态视觉区分（三种状态）
  - 新增"不要 dashboard 化"约束
  - 新增"不要提前展示答案线索"约束
  - 新增 StudyWorkbenchPage 单元入口与返回学习地图职责分离
- 更新 `docs/DEV_PLAN.md`：
  - 重写 P1 任务拆解（StudyWorkbenchPage 主动学习流落地）
  - 明确不做项：LLM、多题型后端、schema、OCR、学习记录
- 更新 `docs/DECISIONS.md`：
  - 追加 6 条决策：训练层级与进度文案、最后一题完成本轮、学习记录 P1 隐藏、题型目标与真实链路分离、StudyWorkbenchPage 只负责当前训练
- 本次仅修改文档
- 未修改 `backend/app`
- 未修改 `frontend/src`
- 未修改数据库 schema
- 未新增依赖
- 未提交 commit

## 2026-06-11 — StudyWorkbenchPage P1 design assets

- Added Stitch design reference assets for the P1 StudyWorkbenchPage active learning flow.
- Stored three page states:
  - answering state
  - feedback state before final question
  - feedback state at final question
- Assets are documentation references only and must not be copied directly into production frontend code.

### TASK 038

- 实现 `frontend/src/pages/StudyWorkbenchPage.tsx` 的 P1 主动学习流
- 页面状态重构为真实训练流：
  - `loading`
  - `answering`
  - `submitted_not_final`
  - `submitted_final`
  - `completed`
- 绑定真实前端 API：
  - `getDocumentById`
  - `getLearningUnits`
  - `generateLearningUnits`
  - `getQuestions`
  - `generateQuestions`
  - `submitAnswer`
  - `getWeaknessDetail`
- 单元与题目行为调整：
  - 当前单元优先绑定当前 `documentId`
  - 单元无数据时自动尝试生成学习单元
  - 当前单元无题目时自动尝试生成检查题
  - 按当前单元题目列表推进本轮进度，不再只显示第一题
- 答题前状态：
  - 显示当前学习单元、本轮进度、题目、回答输入框、提交答案按钮
  - 未输入答案时主按钮禁用并给出提示
  - 不展示反馈、原文依据、未掌握点、下一题
- 提交后非最后一题状态：
  - 显示只读”你的回答”
  - 显示系统反馈
  - 显示 `source_refs` 的 `page / chunkId / excerpt`
  - 显示新增未掌握点或明确空状态
  - 主按钮为”下一题”
- 提交后最后一题状态：
  - 主按钮切换为”完成本轮”
  - 同时提供”返回学习地图””查看复习队列”入口
  - 点击”完成本轮”后回到 `/analysis/:documentId`
- 补齐边界与失败状态：
  - 没有学习单元
  - 没有题目
  - 学习单元加载失败
  - 题目加载失败
  - 提交失败
  - `source_refs` 为空
  - `weakness item` 为空或详情加载失败
- 本轮未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 DeepSeek / LLM / OCR / 向量搜索 / RAG / 多文档 / FSRS
  - 未新增学习记录页面

### TASK 039

- 完成 PRD 与学习流程文档同步（docs-only）
- 更新 `docs/PRD.md`：
  - 更新产品主流程：资料中心 → 学习地图 → 学习工作台 → 复习队列
  - 新增页面职责边界（资料中心、学习地图、学习工作台、复习队列、设置）
  - 新增资料中心职责说明
  - 新增学习地图职责说明（单元导学、重难点、易错点、原文范围）
  - 新增 StudyWorkbenchPage 聚焦与不展示内容说明
  - 新增未掌握点与复习队列生成条件
  - 新增单元完成逻辑（继续下一单元、查看未掌握点、返回学习地图）
  - 新增全资料完成逻辑（学习完成页、有无未掌握点的不同引导）
  - 更新页面定义（资料中心、学习地图、学习工作台、复习队列）
  - 更新下一阶段优先级任务顺序
  - 更新成功标准（加入页面职责边界、学习地图承载导学、全资料完成页）
- 更新 `docs/FRONTEND_SPEC.md`：
  - 更新路由说明（资料中心、学习地图、学习工作台、复习队列）
  - 更新页面要求（资料中心、学习地图、StudyWorkbenchPage）
  - 新增单元完成逻辑与全资料完成逻辑
  - 更新题型规划（四类题型目标，P1 真实链路以短答 / 回忆题为主）
  - 更新下一阶段前端任务顺序
- 更新 `docs/DESIGN.md`：
  - 更新页面结构（资料中心、学习地图、学习工作台、复习队列）
  - 新增页面视觉原则（资料中心不像后台、学习地图承载导学、学习工作台专注答题）
  - 新增页面职责层级
  - 更新 StudyWorkbenchPage 聚焦与不展示内容说明
- 更新 `docs/DEV_PLAN.md`：
  - 更新下一阶段优先级任务顺序（先修正 StudyWorkbenchPage → 完善学习地图 → 单元完成页 → 全资料完成页 → 多题型和 LLM）
  - 更新 P1 拆解任务（加入学习地图导学、单元完成页、全资料完成页、页面职责边界）
- 更新 `docs/DECISIONS.md`：
  - 追加决策：学习流程分为四个明确页面
  - 追加决策：单元导学属于学习地图，不属于学习工作台
  - 追加决策：最后单元完成后进入全资料完成页，不自动进入复习队列
  - 追加决策：四类题型是目标规划，P1 真实链路仍以短答 / 回忆题为主
- 本次仅修改文档
- 未修改 `backend/app`
- 未修改 `frontend/src`
- 未修改数据库 schema
- 未新增依赖
- 未提交 commit

### TASK 040

- 收紧 `StudyWorkbenchPage` 页面职责，移除学习地图风格的大块导学内容
- 重写 `frontend/src/pages/StudyWorkbenchPage.tsx` 的信息层级：
  - 顶部仅保留资料标题、PDF 标识、当前阶段、当前单元入口、本轮进度、返回学习地图
  - 中间只保留当前训练主卡片（题目、回答区、提示、跳过）
  - 右侧答题前只显示作答规则，提交后切换为反馈 / 原文依据 / 新增未掌握点
  - 底部固定本轮进度与主操作（提交答案 / 下一题 / 完成本轮）
- 明确 answering 状态不再展示：
  - 核心要点
  - 难点提醒
  - 完整单元导学说明
  - 系统反馈
  - source refs
  - 新增未掌握点
- 保留真实训练链路：
  - `getDocumentById`
  - `getLearningUnits`
  - `generateLearningUnits`
  - `getQuestions`
  - `generateQuestions`
  - `submitAnswer`
  - `getWeaknessDetail`
- 补充答题前辅助操作：
  - `查看提示`
  - `我不会，跳过本题`
- 保留并继续处理边界状态：
  - loading
  - error
  - no units
  - no questions
  - submit failed
  - source refs 为空
  - weakness 为空
- 本次未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 DeepSeek / LLM / OCR / 向量搜索 / RAG / 多文档 / FSRS
  - 未新增学习记录页面
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过
  - 使用隔离 headless Chrome 预览本地路由 `http://127.0.0.1:5173/study/doc_2c830f773aae414f94d8c6da434b843b`

### TASK 041

- 依据 Stitch 设计资产重做 `StudyWorkbenchPage` visual alignment pass
- 重点参考：
  - `docs/design-assets/study-workbench/p1-active-learning-flow/01-answering-state/code.html`
  - `docs/design-assets/study-workbench/p1-active-learning-flow/02-feedback-not-final-question/code.html`
  - `docs/design-assets/study-workbench/p1-active-learning-flow/03-feedback-final-question/code.html`
- 对齐并迁移的视觉结构：
  - 固定左侧 Sidebar 骨架
  - 页面级顶部文档栏
  - 中间训练主卡片
  - 右侧作答指南 / 反馈面板
  - 底部训练导航栏
  - 蓝灰色 token、边框、圆角、按钮、阴影与间距风格
- 具体实现调整：
  - `TopNav` 在 `/study/:documentId` 路由不再渲染，避免与页面级顶部文档栏重复
  - `Sidebar` 改为 Stitch 风格的固定全高侧栏
  - `globals.css` 将基础主题 token 从旧版绿色收口到 Stitch 使用的蓝灰体系
  - `StudyWorkbenchPage` 重新按三态组织：
    - answering：题目、输入框、查看提示、跳过、本卡片内提交答案
    - submitted_not_final：只读回答、反馈、依据、未掌握点，底部主按钮为“下一题”
    - submitted_final：只读回答、反馈、依据、未掌握点，底部主按钮为“完成本轮”
- 保留真实链路：
  - `document -> learning unit -> question -> answer attempt -> weakness item`
- 本次未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 LLM / DeepSeek / OCR / 向量搜索 / RAG / 多文档 / FSRS
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过
  - 使用隔离 headless Chrome 预览本地路由 `http://127.0.0.1:5173/study/doc_2c830f773aae414f94d8c6da434b843b`

### TASK 042

- 实现资料中心 / 上传页真实上传交互，并对齐 Stitch `document-center` 设计资产
- 重点参考：
  - `docs/design-assets/document-center/p1-upload-flow/01-upload-ready-state/code.html`
  - `docs/design-assets/document-center/p1-upload-flow/01-upload-ready-state/screen.png`
- 重写 `frontend/src/pages/UploadPage.tsx`：
  - 资料中心页面改为 Stitch 风格的主内容区 + 右侧说明栏
  - 最近资料改为真实读取 `GET /api/documents`
  - 叠加当前上传中的临时状态卡：`上传中 / 解析中 / 解析失败 / 已解析`
  - 上传成功后不再直接跳走，改为在页内提供“查看学习地图 / 开始学习”入口
  - 点击最近资料按钮会保存当前 `documentId` 并跳转到 `/analysis/:documentId` 或 `/study/:documentId`
- 重写 `frontend/src/components/workspace/UploadCard.tsx`：
  - 点击选择文件后立即上传，不再要求二次点击“上传”
  - 支持拖拽上传
  - `accept` 改为 `application/pdf,.pdf`
  - 增加拖拽高亮、上传中状态、非 PDF / 超限 / 后端失败提示
- 调整壳层：
  - `frontend/src/components/layout/TopNav.tsx` 改为 Stitch 参考中的搜索栏 + 右侧图标结构
  - `frontend/src/components/layout/AppShell.tsx` 在 `/` 路由移除额外圆角包裹层，让资料中心页面结构更接近设计资产
- 本次未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 DeepSeek / LLM / OCR / 向量搜索 / RAG / 多文档 / FSRS
  - 未新增 documents 全量管理页
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过
