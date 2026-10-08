# ACTIVE DEVELOPMENT ROADMAP

## 使用规则

本路线图只锁定当前阶段顺序，不改变 `PRODUCT_CHARTER.md`、`PRD.md`、`CURRENT_PRODUCT_SCOPE.md`、`DECISIONS.md` 或 `TEST_GATE.md` 的 canonical 职责。每一阶段遵守 `TEST_GATE.md`。阶段状态不等于 shipped capability。

阶段顺序不可因便利功能、技术探索或未审查修复而跳跃。除当前阶段外，后续阶段都不是已完成能力或交付承诺。

## 阶段

| 阶段 | 名称 | 状态 | 目标 |
| --- | --- | --- | --- |
| Slice 0A | Evidence history | COMPLETE | 保留历史 Evidence、Instrument Snapshot 与 revision identity。 |
| Slice 0B | Observation semantics | COMPLETE | 分离 performance、skip、self-report 与 unknown。 |
| P2 | Attempt ordering | COMPLETE | 同秒 AnswerAttempt 以持久化写入顺序确定 latest。 |
| Slice 1A | Goal + Objective model | COMPLETE | 稳定身份、sealed versions、exact membership 与 bounded historical grounding。 |
| Slice 1B | Instrument binding | COMPLETE | 显式 Question → exact ObjectiveVersion；保持历史 Instrument 与 generic 兼容。 |
| Slice 2A | Executable Retrieval / Per-Attempt Interpretation | COMPLETE | derived 只读 Evidence Ledger、eligibility、可观察 delivery 条件和冻结文本 criterion。 |
| Slice 2B | Evidence aggregation | COMPLETE | exact ObjectiveVersion 的只读派生 Warranted Claim Profile；support、contestation 与 bounded coverage。 |
| Slice 3A | Decision / Action trace | COMPLETE | exact 决策依据的不可变快照与 append-only 行动事件；不选择行动。 |
| Slice 3B | Deterministic Policy | COMPLETE | bounded retrieval_access 的纯确定性候选、选择与理由；沿用 3A 记录边界。 |
| 当前阶段 | v0.2-alpha stabilization | CURRENT | 在既有能力上进行稳定化；当前授权为 Slice 4B1。 |
| Slice 4A | Learning Loop Product Projection | COMPLETE | 在既有 basis / Policy 上建立薄只读产品合同，保留 exact versions 与理由。 |
| Slice 4B1 | Action Session Execution | COMPLETE | 通过既有 DecisionTrace / ActionEvents 原子执行一次 Policy v1 行动。 |
| Slice 4B2 | 后续产品工作 | LATER | 未授权；目标、范围和验收须另行决定。 |

## 当前授权边界

Slice 1A 只建立 Goal → GoalVersion → exact ObjectiveVersion set，以及 Objective → ObjectiveVersion → exact historical LearningUnit/content revision。sealed 只表示版本集合完整并冻结；grounding freshness 是资料元数据，不是学习者能力状态。

Slice 1B 的 nullable Question target 在 INSERT 时确定，之后不可修改；bound Instrument payload 与 v2 snapshot 一起原子创建并冻结。binding 仅表示“该 Instrument 被设计来观察此 exact ObjectiveVersion”，不表示 Attempt 已成为有效 Evidence 或 Objective Claim。新 generic snapshot 为 v2/null target；旧 v1 不改，legacy 缺失 snapshot 仍重建 v1，不补 binding。Objective-aware service 以显式版本和 bound LU 为入口，材料限于两者 grounding 的交集；所有 Objective sources 在创建时须 current/ready，写入时重新检查。

已创建 Instrument 的 execution 只服从自己的 Question/LU revision gate；其他 Objective source 后来 stale 不增加 execution gate。review 与 replay 使用原 Question、原 target 和原 snapshot。ObservationContext 不复制 target。

Slice 2A 的 [解释合同](EVIDENCE_INTERPRETATION_CONTRACT.md) 只从 exact sealed ObjectiveVersion、immutable Instrument 与历史 Attempt 派生每次 contribution。新 typed retrieval generation 对齐一个 LU 的完整冻结文本；其他合同或覆盖无法证明时 abstain。app delivery 条件只描述当前 Instrument delivery，不能证明闭卷或独立作答。read path 不补写历史、不读 current chunks、不使用 Goal 或 ReviewTask 状态。保持历史 scorer。

Slice 2B 的 [聚合合同](EVIDENCE_AGGREGATION_CONTRACT.md) 保留 exact-version 历史 contribution，support 与 contestation 可同时存在；只表达一个可执行 whole-contract 维度，无法表示的 coverage 保持 unknown。Slice 2B 无持久化 Claim、schema/API/前端扩展、mastery/confidence/priority、Policy、MES 或 Verification。

Slice 3A 的 [决策与行动记录合同](DECISION_ACTION_TRACE_CONTRACT.md) 只记录调用者提交的候选集合与选中项、exact sealed GoalVersion 全部绑定 ObjectiveVersion 的决策时 Claim Profile 快照，以及 append-only ActionEvent。写事务重新读取 basis 并核对 fingerprint，拒绝过期依据；完成行动不表示学习成功。不实现 Slice 3B Policy、排序、MES、Verification、公共 API 或前端。

已完成 Slice 3B 的 [确定性 Policy 合同](DETERMINISTIC_POLICY_CONTRACT.md) 以 `zhifan_deterministic_policy_v1` 消费既有 `zhifan_decision_basis_v1`，只生成 BUILD / DIAGNOSE 或 DEFER / STOP 候选及显式理由。保留可行动的当前 focus、BUILD 优先和 lexical tie-break 均为 Engineering heuristic；unknown 与累计 contestation 保持 abstention。无第二份 Policy 持久化、schema/API/前端、Verification、MAINTAIN 或 mode/deadline/history 选择语义；沿用 3A stale-basis gate。COMPLETE 不宣称 shipped 或已稳定化。

已完成 Slice 4A 的[产品投影合同](LEARNING_LOOP_PRODUCT_PROJECTION_CONTRACT.md) 复用 `prepare_decision_basis()` 与 `evaluate_policy()`；SELECT / SWITCH 投影为 `policy_action`，仅按既有 STOP reason codes 区分 `abstention` 与 `no_active_action`，无法识别的 Policy 合同报错。保留 exact GoalVersion / ObjectiveVersion 身份，Objective 展示文本仅来自 exact sealed definition，不暴露原始合同、grounding、basis、Claim Profile 或 fingerprint。STOP 不表示 Goal 完成，support 不表示 mastered / verified，unknown / abstention 不表示失败。4A 本身保持只读；投影不授予执行授权。

当前为 v0.2-alpha stabilization / Slice 4B1。[行动执行合同](ACTION_SESSION_EXECUTION_CONTRACT.md) 在 immediate transaction 内重算 exact Decision Basis 和 Policy v1，复用 3A stale-basis gate，以 DecisionTrace + append-only ActionEvents 表示会话。`retrieval_probe` 原子保存一个 exact Objective-bound Question，提交时原子创建普通 AnswerAttempt 并以其 ID 完成行动；提交前只交付题干和输入方式。`review_grounded_material` 只交付 exact ObjectiveVersion 冻结资料，完成只记录行为，不产生 competence Evidence。支持 started → completed / abandoned；完成不表示 learned / mastered / verified / supported / successful。4B1 只结束行动，不选择下一步或引入 BUILD → probe 规则。无新表、schema/migration、公共 API、前端、Goal → Objective compiler 或 learner-state semantics；不启动 Policy v2 / Slice 4B2。阶段状态不等于发布或 release gate 完成。

4B1 的 COMPLETE 表示本任务分支实现及本地验证完成；focused / affected regressions 为 459 passed，完整 canonical backend suite 为 1032 passed，均有 3 个既有弃用警告。验证命令见[行动执行合同](ACTION_SESSION_EXECUTION_CONTRACT.md#validation)。当前授权在 4B1 收口，不包含 commit、push、PR、merge 或后续阶段。

## Previous / superseded context

旧路线图的 D0 Desktop Surface Truthfulness、D1 LearningUnit Readable V1、D2 No-Key Basic Mode V1 已不再定义当前开发顺序；此对齐不声明它们已完成。历史 E2 closeout 与 Agent 治理背景保留在 Git history。

## Future 与 Non-Goal

Future 工作必须另行定义目标、范围和验收证据；不得借路线图默认进入实施。当前 Non-Goal 仍包括通用 RAG Chat、向量数据库作为当前必需能力、完整知识图谱或通用 Wiki 编辑器、云端多人协作、团队知识库、账号同步、通用 Agent 平台，以及未经单独授权的复杂调度或资料处理扩展。
