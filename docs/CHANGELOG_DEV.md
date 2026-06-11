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
