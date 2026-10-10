# ACTIVE DEVELOPMENT ROADMAP

## 使用规则

本路线图只锁定当前阶段顺序，不改变 `PRODUCT_CHARTER.md`、`PRD.md`、`CURRENT_PRODUCT_SCOPE.md`、`DECISIONS.md` 或 `TEST_GATE.md` 的 canonical 职责。每一阶段遵守 `TEST_GATE.md`。阶段状态不等于 shipped capability。

阶段顺序不可因便利功能、技术探索或未审查修复而跳跃。除当前阶段外，后续阶段都不是已完成能力或交付承诺。

## 当前任务授权补充：Phase 3 / Slice 3D 候选

本轮用户从已核验远端 `main@63bd8280d97955679c7e926a7a46520e09e96401`
（3A/3B/3C 已合并）明确授权独立 `feat/phase3d-ai-tasks` 候选：可信 AI 学习任务、
冻结参考反馈、复用 3C 回答/自主核对/只读历史/手动复习及工程验证。
此任务级授权替代下方 3C 记录对“尚未授权 3D”的当前适用性；保留历史授权事实。

仍禁止 Commit、Push、创建 PR、Merge 或 Release；原 dirty main 保留。
真实付费模型调用须额外授权。独立 Review 待定；Phase 4 的真实模型 12 题人工验收和
Windows E2E 及 Phase 5 发布决策均未启动。技术合同见
[AI_LEARNING_TASK_CONTRACT.md](AI_LEARNING_TASK_CONTRACT.md)，验证见
[PHASE_3D_AI_TASKS_REPORT.md](reports/PHASE_3D_AI_TASKS_REPORT.md)。

## 当前任务授权补充：Phase 3 / Slice 3C 候选

本轮用户明确授权从 Slice 3B 合并基线
`242eb1beb7fe5d488bfc49cba722ccdc6b8009ea` 在独立 worktree/分支实施
无 Key 来源绑定主动回忆、自主核对追加修订、只读资料历史及主动再次复习。
这是对下方历史阶段授权记录的任务级补充，不改写此前审计/决策事实，不隐含启动
Slice 3D、真实 AI、Phase 4 或 Phase 5。

候选分支 `feat/phase3c-no-key-loop`；实施与验证记录见
[PHASE_3C_REVIEW_REPORT.md](PHASE_3C_REVIEW_REPORT.md)。最终停止在独立 Review 待定状态，
不 Commit、Push、创建 PR、Merge 或发布；原 dirty main 的 24 个修改文件及 1 个未跟踪
文件保持原样。工程测试不是真实产品验收，后续阶段仍须单独授权。

## v0.2-alpha 产品阶段（2026-10-09）

依据用户批准的 Phase 0-B v1.1：Materials-first；AI 是长期核心语义能力，alpha 至少提供可信任务与参考反馈；无 Key 可靠阅读、主动回忆、自主核对及历史访问；完整 Learning Loop 用户集成、知识同步、通用 AI 自动评分和 4B2 延期。详细 P0 / P1 / DEFER 与验收以 [PRD.md](PRD.md) 为准，不重开范围讨论。

| 阶段 | 状态 | 工作与退出门槛 |
| --- | --- | --- |
| Phase 0-A / 架构与 API 审计 | PASS | 对 `main@6717e73a497862ef41e3e9eb84d8cd4e55efeac8` 静态审计，区分用户路径、内部 Service 和未提交候选；没有应用测试通过声明 |
| Phase 0-B / 产品合同 v1.1 | PASS | 用户批准范围、样本定义、自主核对、AI 人工质量门槛、最低历史及隔离规则；Phase 0 PASS 不等于实现验收 |
| Phase 1 / 产品合同与文档对齐 | COMPLETE / 用户批准 | 四份文档已审核通过，两项 P2 审查问题已修复；合同一致、每项 P0 可执行、事实与计划分离；正式 Git 收口须通过 documentation-only 检查、原工作区保留核验及 PR 合并核验，不表示产品实现或业务验收通过 |
| Phase 2 / 技术选型与开源对照 | NOT_STARTED / NOT_AUTHORIZED | 固定样本补齐和标注、三类版本隔离对照，功能/保真/性能/Windows 打包成本有证据；方案推荐等待用户决定 |
| Phase 3 / 最小 P0 实现 | PLANNED / NOT_AUTHORIZED | Phase 2 对照通过、选型获用户批准且另获实施授权后，按 P0 最小合同复用现有模块；N1–N3 经对照选择、独立 Review；适用工程检查与集成回归通过才可进入业务验收，P0-01/P0-03 正式重构不得提前启动 |
| Phase 4 / 真实业务验收 | PLANNED / NOT_AUTHORIZED | 无 Key / AI 两条真实用户流程分别通过；真实 Provider / Model 生成固定 12 个 AI 任务，覆盖四格式并逐题人工核验，关键项目全部通过；历史/版本/快照适用回归通过；在明确候选 Windows 构建/包上通过启动、导入、阅读、任务、核对、历史、复习及失败路径的真实 Windows E2E。必需证据缺失或失败不得宣称验收通过 |
| Phase 5 / 发布决策 | PLANNED / NOT_AUTHORIZED | 单独执行 GO / NO-GO / DEFER；GO 须 Phase 4 通过且适用完整 TEST_GATE 有当前通过证据，发布仍须用户明确批准；验收通过不自动等于 GO 或发布授权 |
| 完整 Learning Loop / 同步 / 4B2 | DEFER | 不作为 alpha 阻塞，目标、验收和授权另定 |

后续阶段不是隐含授权。完成文档、开源评估、测试或 Review 均不自动授权代码写入、提交、推送、PR、合并或发布。

## 当前 Phase 1 授权

从指定已提交基线创建独立文档 worktree，只修改 `docs/PRODUCT_CHARTER.md`、`docs/PRD.md`、`docs/CURRENT_PRODUCT_SCOPE.md`、`docs/ACTIVE_DEVELOPMENT_ROADMAP.md`。本轮不改源码、测试、数据库、配置或依赖，不跑应用测试、不操作真实学习数据库、不开始 N1–N3 修复、不安装解析库、不启动 Phase 2。原 dirty main 的 24 个修改文件和 1 个未跟踪文件保留，不清理、覆盖、暂存或提交。

文档检查遵守 [TEST_GATE.md](TEST_GATE.md) 的 documentation-only gate：检查事实、canonical 链接及私密信息，执行 `git diff --check` / `git diff --cached --check`，确认仅四份授权文件变化及原工作区完整。独立审查的两项 P2 已修复：PRD 与路线图统一 Phase 3 实现 / Phase 4 真实业务验收 / Phase 5 发布决策及硬门槛；开源对照按候选实际能力执行，独立 Parser 的 B03/C01 可记录 NOT_APPLICABLE，但不计通过，也不降低集成后的全部缺陷回归门槛。用户已批准 Phase 1 文档完成及正式 Git 收口，授权文档提交、推送当前文档分支、创建仅含四份文档的 PR，并在范围、基线、差异和检查结果通过且无阻塞项时以普通 Merge Commit 合并到 main；超范围修改、冲突或检查失败时停止，不强制合并。仅在文档 worktree 执行，不在原 dirty main 同步或改写工作内容；远端合并结果须另行核验。批准不启动或授权 Phase 2，Phase 2 保持 NOT_STARTED / NOT_AUTHORIZED。

## Phase 2 的独立版本与对照合同（待授权）

| 对照对象 | 必须形成的稳定身份 |
| --- | --- |
| 已提交 main | 精确 commit SHA；初始基线 `6717e73a497862ef41e3e9eb84d8cd4e55efeac8`；测试环境与配置 |
| N1–N3 候选 | 基础 SHA、完整 diff 内容与摘要/哈希、未跟踪文件完整内容与摘要/哈希、快照身份及环境；冻结后变化必须建立新身份并重验 |
| 开源候选 | Docling / Docling Core（含 docling-slim 方案）、Unstructured、Microsoft MarkItDown 等的精确项目/版本、配置、依赖、许可证、模型及环境；不以 latest 或项目热度作选型证据 |

三个对象分别运行、分别归属结果。候选快照保留未知来源修改，不追责会话身份；测试在隔离环境和测试数据中执行，不能覆盖原工作区或破坏真实学习数据。比较工具与依赖不同时写入正式知返依赖。

统一固定样本目录、资产身份与预期来自 PRD，但按各候选实际能力执行对应测试。B01/B02 可比较解析结果；B03/C01 不要求独立 Parser 执行，对应项使用 NOT_APPLICABLE 并记录不适用理由。具备任务生成或评价/Evidence 能力的候选须执行对应适用测试。NOT_APPLICABLE 不计通过，不得掩盖实际失败、缺资产、未执行或阻塞；NEEDS_ASSET/NOT_RUN/BLOCKED 也不算通过，人工最小反例标记 SYNTHETIC_REGRESSION。对照必须记录：

1. 功能与章节准确性，包括重复标题、多级标题、表格及主题归属。
2. 原始事实、代码缩进、技术标识符、文件名完整性及正文/摘要区分。
3. 来源追溯：PDF 页码、PPTX 幻灯片编号、DOCX 逻辑位置、Chunk 与阅读正文对应。
4. 分块长度、语义边界、跨章节与重叠行为；关键内容不能静默损坏。
5. CPU、峰值内存、处理时间；记录硬件、输入大小、配置与测量方法，基于实测比较。
6. Windows Desktop 打包体积、运行/安装依赖及兼容成本；其他系统的数据不得冒充 Windows 实测。
7. 本地离线运行要求，包括是否下载或运行第三方模型。
8. 许可证、第三方模型依赖及分发条件；未知项明确记录，不臆断允许。
9. 接入 Document / Chunk / LU / SourceRef、Revision 与历史模型的适配及维护成本。

各候选报告逐样本 PASS/FAIL/BLOCKED/NOT_RUN/NOT_APPLICABLE、适用范围、实际输出与限制，缺资产保留 NEEDS_ASSET；适用的关键保真/来源断言全部通过，不能可靠保真的部分需明确限制，不生成可信任务。选取满足既定样本验收且维护合理的方案；性能与打包资源预算须在比较前明确，尚未指定具体数值，不凭缺失测量宣称可接受。扫描 PDF 全面 OCR 延期，无法提取文本必须明确告知。

开源对照通过只允许进入方案决策讨论，不授权替换 Parser、重构、提交或合并。选型集成后另执行 B01/B02/B03/C01 的适用端到端验证；独立解析对照不替代 Phase 4 真实业务验收，不降低固定缺陷回归覆盖门槛。新解析器不得改写旧 Instrument Snapshot / AnswerAttempt，历史兼容须有适用回归证据。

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

4B1 的 COMPLETE 是既有技术切片收口记录。原记录报告 focused / affected regressions 为 459 passed，完整 canonical backend suite 为 1032 passed，均有 3 个既有弃用警告；这些是历史候选验证，不是本轮、N1–N3 或 v0.2-alpha 产品验收的执行证据。验证命令见[行动执行合同](ACTION_SESSION_EXECUTION_CONTRACT.md#validation)。旧授权在 4B1 收口；本次授权仅本文当前 Phase 1 文档与 Git 收口，不包含后续阶段或发布。

## Previous / superseded context

旧路线图的 D0 Desktop Surface Truthfulness、D1 LearningUnit Readable V1、D2 No-Key Basic Mode V1 已不再定义当前开发顺序；此对齐不声明它们已完成。历史 E2 closeout 与 Agent 治理背景保留在 Git history。

## Future 与 Non-Goal

Future 工作必须另行定义目标、范围和验收证据；不得借路线图默认进入实施。当前 Non-Goal 仍包括通用 RAG Chat、向量数据库作为当前必需能力、完整知识图谱或通用 Wiki 编辑器、云端多人协作、团队知识库、账号同步、通用 Agent 平台，以及未经单独授权的复杂调度或资料处理扩展。
