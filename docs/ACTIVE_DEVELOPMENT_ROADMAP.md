# ACTIVE DEVELOPMENT ROADMAP

## 1. 当前入口（2026-10-22）

代码核对基线：`main@a827a59ad5f7c6e7d03cbe402d4bb71793d42606`。
阶段状态、实现能力、候选验证和发布分别记录。产品行为由 [PRD](PRD.md) 定义，
实现与证据由 [Current Scope](CURRENT_PRODUCT_SCOPE.md) 定义，
任务 ID、依赖和退出条件由 [产品演进计划](PRODUCT_EVOLUTION_PLAN.md) 维护。

本轮工作：更新 PRD、路线图、Current Scope、存储设计中的历史冲突，
新增产品演进计划；在任务分支执行文档检查、创建草稿 PR；
将任务与详细解决方案登记为 GitHub Issues，复用既有同类问题。
不修改产品代码、依赖、数据库或发布元数据，不合并或发布。
后续实施按具体 Issue 的范围与适用 TEST_GATE 开展，不从候选登记推断全量实施授权。

## 2. 当前阶段事实

| 阶段 | 当前事实 | 下一步 |
| --- | --- | --- |
| Phase 0/1 | 既有审计和产品合同为历史基线；本轮更新已过时的现状与执行记录 | 文档和 Issue 评审，不把文档通过当业务验收 |
| Phase 2 / 选型 | 原阶段表的 NOT_STARTED 不足以描述现在已有解析和后续切片；本轮未重验完整历史选型材料 | 新 Parser 替换仍按 PRD 第 10 节做固定样本对照；不补造历史 PASS |
| Phase 3 / 实现及收口 | 3A–3D 已进入主线；阅读、基础回忆、自评、历史、AI 任务及后续导航修复已有代码 | 执行演进计划 A 类最小修复及适用回归 |
| Phase 4 / 真实业务验收 | 已有此前 Prompt 的真实模型试跑、部分 Windows 原生验收记录；完整 alpha 验收未收口 | 精确候选上的真实 12 题人工质量与完整 Windows 业务验证 |
| Phase 5 / 发布决策 | 无本轮 GO 或发布结论 | Phase 4 和适用完整 TEST_GATE 通过后单独决定 GO / NO-GO / DEFER |
| DSH / 交互式理解 / 其他候选 | 已登记产品方向；没有集成或原型验证声明 | B04/B05 独立评估，再决定后续实施 |
| 完整 Learning Loop / 同步 / 4B2 | DEFER | 不作为 alpha 阻塞 |

证据边界：PR #55 的 11/12 是此前 Prompt 的候选准入记录；PR #68 的 33 PASS 是
Sprint 3A Windows 范围。它们不等于当前版本所有 AI 语义、迁移或发布场景通过。
详情与链接见 Current Scope。

## 3. 发布准备顺序

1. A01/A02：校正文档事实，消除重处理删除历史的旧指令。
2. A03–A07、A10：资源目录边界、后端身份、导入响应、恢复方案、
   AI 任务生命周期和启动体验。A06 的建议发布门槛须在发布决定中明确处置。
3. 固定候选 SHA、样本与包身份，执行 A08/A09 和适用 TEST_GATE。
4. 单独作发布判断；不把部分 PASS、文档合并或 Issue 关闭当发布授权。

A04 已有 [草稿 PR #69](https://github.com/RedpoQ/zhifan-learning/pull/69)，
先收口该候选的 Windows 验收与评审，不重复开发。A10 的正常就绪判断依赖 A04；
实施分支应基于已评审的接口，集成后重新验证启动流程。

B 类工作用于评估和验证，C 类保留为后续候选；具体状态只在演进计划与相关 Issue
按实际证据更新，不把新的产品想法全部塞进 v0.2-alpha。
每个实施任务须明确负责范围、依赖、失败处理和验证证据位置。

## 4. 旧任务记录与选型边界

旧 Phase 1 文档专属授权、3C/3D 未提交候选状态以及原工作区 24+1 文件记录，
保留在 Git 历史及对应实施报告，已不作为当前执行入口。本轮未访问或清理那些工作区。
N1–N3 不整体移植；需要使用历史实验时重新冻结 base SHA、diff/内容身份和环境，
在隔离测试数据上与当前主线比较。

新的解析方案仍遵守 PRD 的固定样本、来源/章节保真、Windows 成本、离线、
许可与历史兼容合同。独立 Parser 对任务生成/评分的非适用项可标
NOT_APPLICABLE，但不计通过，也不替代集成业务验收。
不能以旧表“未开始”否认主线代码，也不能因代码存在补填未核验的选型审批或验收结果。

## 历史内部技术切片

下表 COMPLETE 表示已有内部实现/历史收口，不表示本次产品 CURRENT VALIDATED 或公共 API/UI 交付。Slice 0A/0B 与此次 Phase 0-A/0-B 是不同命名空间。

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
| Slice 4A | Learning Loop Product Projection | COMPLETE | 在既有 basis / Policy 上建立薄只读产品合同，保留 exact versions 与理由。 |
| Slice 4B1 | Action Session Execution | COMPLETE | 通过既有 DecisionTrace / ActionEvents 原子执行一次 Policy v1 行动。 |
| Slice 4B2 | 后续产品工作 | DEFER | alpha 明确延期；未经单独授权不得启动。 |

## 历史切片技术事实与边界

Slice 1A 只建立 Goal → GoalVersion → exact ObjectiveVersion set，以及 Objective → ObjectiveVersion → exact historical LearningUnit/content revision。sealed 只表示版本集合完整并冻结；grounding freshness 是资料元数据，不是学习者能力状态。

Slice 1B 的 nullable Question target 在 INSERT 时确定，之后不可修改；bound Instrument payload 与 v2 snapshot 一起原子创建并冻结。binding 仅表示“该 Instrument 被设计来观察此 exact ObjectiveVersion”，不表示 Attempt 已成为有效 Evidence 或 Objective Claim。新 generic snapshot 为 v2/null target；旧 v1 不改，legacy 缺失 snapshot 仍重建 v1，不补 binding。Objective-aware service 以显式版本和 bound LU 为入口，材料限于两者 grounding 的交集；所有 Objective sources 在创建时须 current/ready，写入时重新检查。

已创建 Instrument 的 execution 只服从自己的 Question/LU revision gate；其他 Objective source 后来 stale 不增加 execution gate。review 与 replay 使用原 Question、原 target 和原 snapshot。ObservationContext 不复制 target。

Slice 2A 的 [解释合同](EVIDENCE_INTERPRETATION_CONTRACT.md) 只从 exact sealed ObjectiveVersion、immutable Instrument 与历史 Attempt 派生每次 contribution。新 typed retrieval generation 对齐一个 LU 的完整冻结文本；其他合同或覆盖无法证明时 abstain。app delivery 条件只描述当前 Instrument delivery，不能证明闭卷或独立作答。read path 不补写历史、不读 current chunks、不使用 Goal 或 ReviewTask 状态。保持历史 scorer。

Slice 2B 的 [聚合合同](EVIDENCE_AGGREGATION_CONTRACT.md) 保留 exact-version 历史 contribution，support 与 contestation 可同时存在；只表达一个可执行 whole-contract 维度，无法表示的 coverage 保持 unknown。Slice 2B 无持久化 Claim、schema/API/前端扩展、mastery/confidence/priority、Policy、MES 或 Verification。

Slice 3A 的 [决策与行动记录合同](DECISION_ACTION_TRACE_CONTRACT.md) 只记录调用者提交的候选集合与选中项、exact sealed GoalVersion 全部绑定 ObjectiveVersion 的决策时 Claim Profile 快照，以及 append-only ActionEvent。写事务重新读取 basis 并核对 fingerprint，拒绝过期依据；完成行动不表示学习成功。不实现 Slice 3B Policy、排序、MES、Verification、公共 API 或前端。

已完成 Slice 3B 的 [确定性 Policy 合同](DETERMINISTIC_POLICY_CONTRACT.md) 以 `zhifan_deterministic_policy_v1` 消费既有 `zhifan_decision_basis_v1`，只生成 BUILD / DIAGNOSE 或 DEFER / STOP 候选及显式理由。保留可行动的当前 focus、BUILD 优先和 lexical tie-break 均为 Engineering heuristic；unknown 与累计 contestation 保持 abstention。无第二份 Policy 持久化、schema/API/前端、Verification、MAINTAIN 或 mode/deadline/history 选择语义；沿用 3A stale-basis gate。COMPLETE 不宣称 shipped 或已稳定化。

已完成 Slice 4A 的[产品投影合同](LEARNING_LOOP_PRODUCT_PROJECTION_CONTRACT.md) 复用 `prepare_decision_basis()` 与 `evaluate_policy()`；SELECT / SWITCH 投影为 `policy_action`，仅按既有 STOP reason codes 区分 `abstention` 与 `no_active_action`，无法识别的 Policy 合同报错。保留 exact GoalVersion / ObjectiveVersion 身份，Objective 展示文本仅来自 exact sealed definition，不暴露原始合同、grounding、basis、Claim Profile 或 fingerprint。STOP 不表示 Goal 完成，support 不表示 mastered / verified，unknown / abstention 不表示失败。4A 本身保持只读；投影不授予执行授权。

历史 v0.2-alpha stabilization / Slice 4B1 的实现边界：[行动执行合同](ACTION_SESSION_EXECUTION_CONTRACT.md) 在 immediate transaction 内重算 exact Decision Basis 和 Policy v1，复用 3A stale-basis gate，以 DecisionTrace + append-only ActionEvents 表示会话。`retrieval_probe` 原子保存一个 exact Objective-bound Question，提交时原子创建普通 AnswerAttempt 并以其 ID 完成行动；提交前只交付题干和输入方式。`review_grounded_material` 只交付 exact ObjectiveVersion 冻结资料，完成只记录行为，不产生 competence Evidence。支持 started → completed / abandoned；完成不表示 learned / mastered / verified / supported / successful。4B1 只结束行动，不选择下一步或引入 BUILD → probe 规则。无新表、schema/migration、公共 API、前端、Goal → Objective compiler 或 learner-state semantics；不启动 Policy v2 / Slice 4B2。阶段状态不等于发布或 release gate 完成。

4B1 的 COMPLETE 是既有技术切片收口记录。原记录报告 focused / affected regressions 为 459 passed，完整 canonical backend suite 为 1032 passed，均有 3 个既有弃用警告；这些是历史候选验证，不是本轮、N1–N3 或 v0.2-alpha 产品验收的执行证据。验证命令见[行动执行合同](ACTION_SESSION_EXECUTION_CONTRACT.md#validation)。旧授权在 4B1 收口；这段历史记录不定义本轮文档和 Issue 任务的授权。


## Future 与 Non-Goal

完整 Goal-first/Today-first、自动同步、正式能力验证、高级调度和 4B2 继续延期。
DSH 作为可替换学习能力候选，交互式理解服务具体认知任务；二者不把知返改为通用
Agent 平台、通用 RAG Chat 或任意程序执行平台。未来实施范围以明确产品决定和
对应任务合同为准，验证遵守 [TEST_GATE](TEST_GATE.md)，Git 操作遵守
[Git Workflow](GIT_WORKFLOW.md)。
