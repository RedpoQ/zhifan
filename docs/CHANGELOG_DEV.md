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
