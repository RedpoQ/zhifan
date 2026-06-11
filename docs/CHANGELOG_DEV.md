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
