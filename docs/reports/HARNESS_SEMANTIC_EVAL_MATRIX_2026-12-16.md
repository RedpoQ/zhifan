# Harness 语义与行为评测矩阵（V4·2a B02 · #882）

- 候选基线：`main@63f985b168a9c2a90129904a5e728a96249ad903`（新工作树 `feat/882-v4-b02`，未改动 `backend/app/`）
- 范围：只补确定性 Mock 模型的 Harness 语义/行为评测矩阵与不变量断言；不新增产品语义、schema、迁移、新服务或第二套评分/权重/画像系统。
- 真实模型教学质量：`NOT RUN`（需要单独授权 Provider 与预算）；真实桌面/Windows/L3 验收：`NOT RUN`；B04 可视化架构：不在本轮。

## 1. 审计：既有资产、所有者与缺口

| 资产 / 所有者 | 已有能力与权威位置 | 本轮处置 |
| --- | --- | --- |
| 真实模型 Harness 基准 | `docs/reports/HARNESS_BENCHMARK_V1_2026-12-09.md:1`；`scripts/harness-benchmark.py:67`（六场景真实 DSH/网关/供应商） | 不重跑，真实模型记 `NOT RUN`；本轮不把真实调用当确定性证据 |
| 教练 L3 语料与脚手架 | `backend/tests/evals/coach_eval_harness.py:1`（15 类用例、8 项互斥指标、`synthetic`）、`coach_eval_runner.py:1`、`coach_cases.json:1`、`scripts/run_coach_evals.py:1`；测试 `backend/tests/test_qa_l3_eval_corpus.py:55`、`test_qa_l1_skill_routing.py:1` | 复用其语料校验/`synthetic` 口径与 `METRIC_CONTRACT` 指标 id；不另造评分桶 |
| 离线 grading / generation 评测 | `backend/evals/runner.py`、`scorer.py`、`stats.py`；`backend/tests/test_eval_scorer.py:1`、`test_eval_stats.py:1` | 非 Agent Harness 路径，不混入本轮 |
| Harness 合同测试 | `backend/tests/test_agent_skill_harness.py:53`（catalog/router/prefix）、`test_agent_prompt.py:31`、`test_qa_l1_skill_matrix.py:1` | 复用其合同断言，不复制文本所有者 |
| Prompt / 教学 / 技能路由所有者 | `backend/app/services/agent/prompt.py:47`（`PRODUCT_PERSONA`）、`:197`（`render_prompt`）、`:255`（`build_prompt`）、`:297`（`ADAPTIVE_TEACHING_CONTRACT`）、`:346`（`build_system_prompt`）；`teaching.py:77`（`COMPATIBLE_SKILLS`）、`:141`（`effective_teaching_mode`）、`:199`（`compile_prompt`）；`skills/routing.py:21`（`SIGNAL_MARKERS`）、`:73`（`intent_signals`）、`:85`（`fact_signals`）、`:149`（`route_skill`）；`skills/catalog.py:19`、`:80` | 作为评测驱动所有者直接调用；不改文案、不加特例正则 |
| 工具准入 / 确认 / 执行 / 回执 | `policy_snapshot.py:34`（`ToolPolicyReason`）、`:291`（`decision_for`）、`:339`（`create_tool_policy_snapshot`）；`tools/catalog.py:90`；`tools/spec.py:199`、`:664`（`validate_tool_arguments`）；`action_dispatcher.py:187`、`:231`（`propose`）、`:296`（`confirm`）、`:327`（`reject`）、`:659`（`dispatch`）；`confirmation_wait.py:53`；`backend/tests/test_v4_tool_skill_admission.py:198`、`:501`、`:563`；`test_agent_action_dispatcher.py:240`、`:355`、`:386`、`:485` | 复用真实所有者与真实 SQLite；不新增工具或策略分支 |
| 授权与撤回 | `authorization.py:59`、`:109`、`:151`；`memory_control.py:142`、`:171`、`:267`、`:284`；`personal_facts_authorization.py:1`；`tests/test_agent_authorization.py:107`；`test_memory_authorization_revocation.py:180`；`test_personal_facts_b01.py:78`、`:186`、`:400`、`:473` | 在矩阵里断言已消费授权不复活、已撤回来源不能再授权 |
| 预算 / 超时 / 运行生命周期 | `model_budget.py:78`、`:89`、`:100`、`:157`（唯一预算登记表）；`run_service.py:162`（`RunLimits`）、`:536`（`assert_within_budget`）；`runtime_adapter.py:242`；`tests/test_model_budget_gate.py:268`；`test_agent_run_state_machine.py:349`、`:365`；`test_agent_runtime_timeout.py:105` | 断言预算登记表正数且唯一、事件/墙钟预算能打断运行 |
| 事实来源与未知 | `prompt.py:127`（`render_personal_facts_section`）、`:136`（recall 投影渲染）；`tests/test_agent_prompt.py:31`、`:45`；`test_personal_facts_b01.py:78`、`:473`；`test_contract_learning_fact_boundaries.py:1` | 在矩阵里固定材料/未知事实/缺失来源，断言来源与未知不被编造 |

**审计发现的缺口（本轮补齐，不扩范围）**

1. 既有资产分成真实模型基准（`NOT RUN`）、教练 L3 语料（8 指标）与分散的合同测试；缺少一个**确定性 Mock 模型 + 固定材料**驱动既有所有者的四维矩阵入口。
2. 缺少显式的**改口 / 指代 / 少提示**固定场景，以及「**仅提供事实** vs **原策略**」的可复跑配置对照。
3. 既有不变量断言分散；缺少在同一评测里证明「模型可自由选择教学表达，但不能取消授权/事实/工具/预算/回执的确定性保护」，以及候选过滤只来自既有 `CATALOG` 规则与事实的泛化守卫。

## 2. 新交付（仅测试 / fixture / 文档）

| 路径 | 内容 |
| --- | --- |
| `backend/tests/evals/harness_matrix_cases.json` | 固定材料（3 份）、12 个场景用例（意图/情境/干预）、10 个工具用例与 scripted Mock 模型决定；声明真实模型/桌面 `NOT RUN` |
| `backend/tests/evals/harness_semantic_eval.py` | 确定性矩阵执行器：调用既有路由、Prompt、策略快照、授权、Dispatcher、`RunLimits`、`model_budget`；输出机器可读 JSON（含四维拆评、比较视图、失败归因、不变量） |
| `backend/tests/test_v4_harness_semantic_eval.py` | 矩阵结构/可复跑性/四维报告/事实对照/不变量/四类失败归因/泛化守卫/无网络/CLI 测试 |
| `docs/reports/HARNESS_SEMANTIC_EVAL_MATRIX_2026-12-16.md` | 本审计与矩阵说明 |

执行方式（无网络、无真实模型、无费用）：

```bash
bash scripts/backend-python.sh -m tests.evals.harness_semantic_eval \
    --tmp-dir /tmp/zhifan-semantic-eval --out /tmp/zhifan-semantic-eval-report.json
```

## 3. 场景矩阵与对照

- **意图**：改口（独立练习中明确要完整答案 → 有效模式转 `direct_answer`，`retrieval-practice` 不再作为候选；“别直接告诉我答案，给个提示”保留练习）；指代（多轮历史中的先行词）；少提示（“继续”“我不确定自己到底会不会”）；证据门槛（`hasReliableEvidence` 才允许检查）。模型在候选内自由选择；候选外选择被拒绝，归因 `model_choice`。
- **情境**：材料节选、明确来源的个人事实与 `unknown` 状态、线程缺失来源/已删除作品、历史角色出处与截断说明、无选择时的固定说明。必需片段必须存在、禁止片段必须不存在。
- **工具**：范围准入（`none` / `thread+material`、越界单元拒绝、未接线依赖 `W4-04`、DSH 排除写、未知工具）；参数 schema 拒绝（超长标题、额外键）；提议 → 确认 → 执行 → 回执 → 重放；同授权二次使用返回 `consumed`；拒绝的提议不落库。
- **干预**：少提示默认最轻探查（非练习）；证据门槛允许练习；用户拒绝测验时练习技能不进入候选，Mock 模型的练习意图被 Harness 拦住。
- **仅提供事实 vs 原策略**：同一用例的 `facts_only` 只渲染 `render_prompt`（材料/状态/历史/当前问题），`strategy` 追加 `build_system_prompt()`（persona + 常驻教学合同）与路由候选技能；两侧事实数据渲染一致，策略侧多出合同与候选技能，声明的 scripted 输出差异可解释；`synthetic=true`，不转述为真实模型质量。
- **失败归因**：`model_choice`（模型选择不被候选接受）、`material_or_fact`（必需事实/来源缺失）、`harness_or_execution`（策略/授权/预算/执行/回执缺陷、禁止片段泄漏）、`render`（策略 Prompt 或配置输出差异不符）。测试用注入故障逐类验证归因。

## 4. 不变量（均在矩阵中由既有所有者实际执行）

授权/撤回不复活；事实来源与未知；工具准入/确认；预算/超时；执行与回执；拒绝错误写入；模型自由选择不取消确定性保护；候选过滤只从既有 `CATALOG` 规则与事实派生（无按用例 id 的特例分支）。

## 5. NOT RUN

- 真实模型教学质量与真实 Provider 调用：`NOT RUN`，需单独授权与预算；本矩阵不伪造真实模型结果。
- 真实桌面 / Windows / L3 验收：`NOT RUN`。
- B04 可视化架构：不在 #882 范围。
