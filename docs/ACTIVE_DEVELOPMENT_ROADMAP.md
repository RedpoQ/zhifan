# ACTIVE DEVELOPMENT ROADMAP

## 使用规则

本路线图只锁定当前阶段顺序，不改变 `PRODUCT_CHARTER.md`、`PRD.md`、`CURRENT_PRODUCT_SCOPE.md`、`DECISIONS.md` 或 `TEST_GATE.md` 的 canonical 职责。每一阶段遵守 `DEVELOPMENT_LOOP.md` 的 risk-based review 与 `TEST_GATE.md`；schema、persistence 和 shared semantic contract 仍要求 Fresh Independent Reviewer。阶段状态不等于 shipped capability。

阶段顺序不可因便利功能、技术探索或未审查修复而跳跃。除当前阶段外，后续阶段都不是已完成能力或交付承诺。

## 阶段

| 阶段 | 名称 | 状态 | 目标 |
| --- | --- | --- | --- |
| Slice 0A | Evidence history | COMPLETE | 保留历史 Evidence、Instrument Snapshot 与 revision identity。 |
| Slice 0B | Observation semantics | COMPLETE | 分离 performance、skip、self-report 与 unknown。 |
| P2 | Attempt ordering | COMPLETE | 同秒 AnswerAttempt 以持久化写入顺序确定 latest。 |
| Slice 1A | Goal + Objective model | CURRENT | 稳定身份、sealed versions、exact membership 与 bounded historical grounding。 |
| Slice 1B | Instrument binding | NEXT | 显式 Question → ObjectiveVersion；本 Slice 不实施。 |
| Slice 2 | Evidence Interpretation | LATER | 另行定义解释合同与验收。 |
| Slice 3A | Decision / Action trace | LATER | 另行定义决策与行动记录。 |
| Slice 3B | Deterministic Policy | LATER | 另行定义确定性 Policy。 |
| 后续 | v0.2-alpha stabilization | LATER | 在已审查能力上进行稳定化。 |

## 当前授权边界

Slice 1A 只建立 Goal → GoalVersion → exact ObjectiveVersion set，以及 Objective → ObjectiveVersion → exact historical LearningUnit/content revision。sealed 只表示版本集合完整并冻结；grounding freshness 是资料元数据，不是学习者能力状态。

不实现 Question/Attempt binding、mastery/confidence/priority、Supported/Contested、Policy、Verification 或 Goal/Objective 前端。旧 Question 与 Attempt 保持 unbound；本 Slice 不宣称已经成为 Current shipped capability。

## Previous / superseded context

旧路线图的 D0 Desktop Surface Truthfulness、D1 LearningUnit Readable V1、D2 No-Key Basic Mode V1 已不再定义当前开发顺序；此对齐不声明它们已完成。历史 E2 closeout 与 Agent 治理背景保留在 Git history。

## Future 与 Non-Goal

Future 工作必须另行定义目标、范围和验收证据；不得借路线图默认进入实施。当前 Non-Goal 仍包括通用 RAG Chat、向量数据库作为当前必需能力、完整知识图谱或通用 Wiki 编辑器、云端多人协作、团队知识库、账号同步、通用 Agent 平台，以及未经单独授权的复杂调度或资料处理扩展。
