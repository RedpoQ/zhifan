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
