# ACTIVE DEVELOPMENT ROADMAP

## 使用规则

本路线图只锁定当前阶段顺序，不改变 `PRODUCT_CHARTER.md`、`PRD.md`、`CURRENT_PRODUCT_SCOPE.md`、`DECISIONS.md` 或 `TEST_GATE.md` 的 canonical 职责。每一阶段必须遵守 `DEVELOPMENT_LOOP.md`：单一目标、授权 worktree、真实验证、Draft PR、Fresh Reviewer、最新 Head all-zero PASS、Head 锁定与用户批准后的普通 merge commit。

阶段顺序不可因便利功能、技术探索或未审查修复而跳跃。除当前阶段外，后续阶段都不是已完成能力或交付承诺。

## 阶段

| 阶段 | 名称 | 状态 | 目标 |
| --- | --- | --- | --- |
| Phase 0 | E2 closeout | 已完成 | 完成复习后再次验证的收尾与独立审查闭环。 |
| Phase 1 | Agent goal loop | 已完成 | 正式落库并执行 Agent 开发治理循环。 |
| Phase 2 | D0 Desktop Surface Truthfulness | 当前阶段 | 审计 Desktop 可见表面是否与真实产品状态一致，并只在后续独立最小切片中处理已确认问题。 |
| Phase 3 | D1 LearningUnit Readable V1 | 后续 | 让学习单元成为可读、可理解且可追溯的学习入口。 |
| Phase 4 | D2 No-Key Basic Mode V1 | 后续 | 让无 Key 的基础模式具备清晰、可用的产品路径。 |
| Phase 5 | v0.2-alpha Stabilization | 后续 | 在已完成阶段基础上进行范围内稳定化。 |
| 最后 | 用户手动测试 | 等待前置阶段完成 | 由用户在真实使用环境中验证产品流程。 |

## 当前授权边界

Phase 2 当前目标是 D0 Desktop Surface Truthfulness。当前阶段只表示可以进入 D0 的审计和后续独立最小切片；本次 baseline sync 本身不实施 D0，也不表示 D0 能力已经进入 Current。

D0 必须使用单一目标、授权 worktree 与分支、Draft PR、Fresh Reviewer、最新 Head all-zero PASS，以及用户批准后的普通 merge commit。D0 不会自动进入 D1、D2、Stabilization、用户手动测试或版本发布。

## Future 与 Non-Goal

Future 工作必须另行定义目标、范围和验收证据；不得借路线图默认进入实施。当前 Non-Goal 仍包括通用 RAG Chat、向量数据库作为当前必需能力、完整知识图谱或通用 Wiki 编辑器、云端多人协作、团队知识库、账号同步、通用 Agent 平台，以及未经单独授权的复杂调度或资料处理扩展。
