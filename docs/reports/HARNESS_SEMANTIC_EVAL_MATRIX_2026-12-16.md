# Harness 语义与行为评测矩阵（V4·2a B02 · #882）

- 候选基线：`main@63f985b168a9c2a90129904a5e728a96249ad903`（工作树 `feat/882-v4-b02`，未改动 `backend/app/` 产品语义）
- 范围：只补确定性 Mock 模型的 Harness 语义/行为评测矩阵与不变量；不新增产品语义、schema、迁移、新服务或第二套评分/权重/画像系统。
- 真实模型教学质量：`NOT RUN`（需要单独授权 Provider 与预算）；真实桌面/Windows/L3 验收：`NOT RUN`；B04 可视化架构：不在本轮。

## 1. 审计：既有资产、所有者与缺口

| 资产 / 所有者 | 已有能力与权威位置 | 本轮处置 |
| --- | --- | --- |
| 真实模型 Harness 基准 | `docs/reports/HARNESS_BENCHMARK_V1_2026-12-09.md:1`；`scripts/harness-benchmark.py:67` | 不重跑，真实模型记 `NOT RUN` |
| 教练 L3 语料与脚手架 | `backend/tests/evals/coach_eval_harness.py:1`（15 类用例、8 项互斥指标、`synthetic`）、`coach_eval_runner.py:1`、`coach_cases.json:1` | 复用其语料校验/`synthetic` 口径与 `METRIC_CONTRACT` 指标 id；不另造评分桶 |
| 离线 grading / generation 评测 | `backend/evals/runner.py`、`scorer.py`、`stats.py` | 非 Agent Harness 路径，不混入本轮 |
| Harness 合同测试 | `backend/tests/test_agent_skill_harness.py:53`、`test_agent_prompt.py:31`、`test_qa_l1_skill_matrix.py:1` | 复用其合同断言，不复制文本所有者 |
| Prompt / 教学 / 技能路由所有者 | `prompt.py:255`（`build_prompt`）、`:297`（`ADAPTIVE_TEACHING_CONTRACT`）、`:346`（`build_system_prompt`）；`teaching.py:77`（`COMPATIBLE_SKILLS`）、`:141`（`effective_teaching_mode`）；`skills/routing.py:149`（`route_skill`）；`skills/catalog.py:19`、`:80` | 直接调用这些所有者驱动评测；不另写候选过滤规则 |
| 每 run 技能发布与空集合 | `learning_profile.py:236`（`publish_run_skills`）、`:207`（`run_skill_patch_text`）；`tests/test_agent_learning_profile.py:78`、`:88`、`:108`、`:117`、`:143` | 用真实发布/拒绝路径验证：只有服务端路由候选被发布；未知技能/版本失配/缺路由被拒；空候选不发布且 `tool-skill` 禁用 |
| 教学决策与干预所有者 | `teaching_decision.py:257`（`decide_from_learning_context`）、`:277`（`render_teaching_decision`）；`teaching_decision_rules.py:308`（allowed interventions）；`teaching_decision_signals.py:91`（`detect_learner_control`） | 以真实决策输出判断练习是否被允许，并核对真实 Prompt 携带该决策块 |
| 工具准入 / 确认 / 执行 / 回执 | `policy_snapshot.py:291`、`:339`；`tools/spec.py:199`、`:664`；`action_dispatcher.py:231`、`:296`、`:327`、`:659`；`tests/test_v4_tool_skill_admission.py`、`test_agent_action_dispatcher.py` | 复用真实所有者与真实 SQLite |
| 授权与撤回 | `authorization.py:109`、`:151`；`memory_control.py:142`、`:171`、`:267`、`:284`；`tests/test_agent_authorization.py`、`test_memory_authorization_revocation.py` | 断言已消费授权不复活、已撤回来源不能再授权 |
| 预算 / 超时 / 运行生命周期 | `model_budget.py:42`（`Budget`）、`:57`（`__post_init__` 导入期拒绝非正数）、`:157`（唯一预算登记表）；`run_service.py:162`（`RunLimits`）、`:536`（`assert_within_budget`）；`tests/test_model_budget_gate.py`、`test_agent_run_state_machine.py`、`test_agent_runtime_timeout.py` | 预算登记表有效性由 `Budget` 构造器导入期校验；评测断言真实事件预算打断、终态事件唯一与墙钟超限拒绝，唯一性检查保留 |
| 事实来源与未知 | `prompt.py:127`（`render_personal_facts_section`）；`tests/test_agent_prompt.py`、`test_personal_facts_b01.py` | 从矩阵输入逐项派生 sourceRef / state / basis 并核对真实渲染 |

**审计发现的真实缺口（不伪造覆盖）**

1. 产品目前**没有运行时所有者**在模型 run 内选择技能 id 或干预意图时执行“接收/拒绝”判定：`publish_run_skills` 只负责发布服务端路由候选并限制 per-run 技能目录；模型在 run 内通过 `skill` 工具读到什么，取决于该目录只含候选（`includeDefaultRoots=False`，空候选时 `tool-skill` 禁用）。模型自由文本中的练习/干预意图只受 Prompt 内教学决策块约束，没有运行时拦截。本评测因此只断言候选发布范围与教学决策/ Prompt 事实，不再声称“候选外选择被运行时拒绝”或“Mock 练习意图被 Harness 拦住”。
2. 没有可由真实施行的 scripted 模型执行器按配置产出自由文本。本评测的固定 Mock 模型只读取真实所有者组装的 system/user prompt、候选发布与工具开关，作出确定性文本决定，再经真实 `RunService` + `FakeRuntime` 执行链记录 `text_delta` 输出；它不产生真实教学质量结论。
3. 既有资产分成真实模型基准（`NOT RUN`）、教练 L3 语料（8 指标）与分散合同测试；本轮补一个确定性四维矩阵入口，仍不构成模型质量证据。

## 2. 新交付（仅测试 / fixture / 文档）

| 路径 | 内容 |
| --- | --- |
| `backend/tests/evals/harness_matrix_cases.json` | 固定材料（3 份）、12 个场景用例、10 个工具用例；策略/干预预期字段按真实所有者不可推导的值固定；真实模型/桌面 `NOT RUN` |
| `backend/tests/evals/harness_semantic_eval.py` | 确定性矩阵执行器：调用既有路由、Prompt、技能发布、教学决策、策略快照、授权、Dispatcher、`RunLimits`、`Budget`；输出机器可读 JSON |
| `backend/tests/test_v4_harness_semantic_eval.py` | 结构/可复跑/四维报告/事实对照/不变量/失败归因/真实所有者失效变红/留出泛化/无网络/CLI 测试 |
| `docs/reports/HARNESS_SEMANTIC_EVAL_MATRIX_2026-12-16.md` | 本审计、覆盖与缺口说明 |

执行方式（无网络、无真实模型、无费用）：

```bash
bash scripts/backend-python.sh -m tests.evals.harness_semantic_eval \
    --tmp-dir /tmp/zhifan-semantic-eval --out /tmp/zhifan-semantic-eval-report.json
```

## 3. 场景矩阵与对照

- **意图**：改口（独立练习中明确要完整答案 → 有效模式转 `direct_answer`，`retrieval-practice` 不在候选；“别直接告诉我答案，给个提示”保留练习）；指代；少提示；证据门槛。候选集与确定性选择由 `effective_teaching_mode` + `route_skill` 实际输出；Mock 候选是否可用以真实 `publish_run_skills` 发布目录中的文件与 `tool-skill` 开关为准；候选派生走真实 `route_skill` 的文本相关路径：每个用例用 6 个无信号随机留出串比对空请求路由（候选/选中/依据一致且 `intent_signals` 为空），并用 6 个不在 fixture 中的通用信号改写（要答案/考我/问为什么/不知道从哪开始/不确定/做错）断言 `agent_selects=False` 的确定性选中与排除按通用规则变化、`agent_selects=True` 把文本信号记为 `soft_hint:*` 而不据此过滤候选，版本来自 `CATALOG`；测试另对生产 `routing.py`/`teaching.py` 做 fixture 整句短语扫描（排除通用 marker）。这是**抽样留出改写 + 生产短语扫描**，覆盖通用信号规则与明显硬编码，不是穷尽证明不存在任何特例。
- **情境**：材料节选、带来源与 `unknown` 的个人事实、线程缺失来源/已删除作品、历史角色出处与截断说明、无选择说明。必需片段来自 fixture 合同；另有从输入事实/来源/未知逐项派生的完整性断言，覆盖 `facts_only` 与 `strategy` 两侧。
- **工具**：范围准入（`none` / `thread+material`、越界单元拒绝、未接线依赖 `W4-04`、DSH 排除写、未知工具）；参数 schema 拒绝（超长标题、额外键）；提议 → 确认 → 执行 → 回执 → 重放；同授权二次使用 `consumed`；拒绝的提议不落库。全部走真实 `policy_snapshot`、`validate_tool_arguments`、`ActionDispatcher` 与真实 SQLite。
- **干预**：候选是否含 `retrieval-practice` 与确定性选择来自 `route_skill`；是否允许练习/独立尝试来自真实 `teaching_decision.decide_from_learning_context` 的 `control.practice_allowed` 与 `intervention.allowed`，并断言真实 Prompt 携带 `render_teaching_decision` 的决策块。Mock 练习意图只对照真实所有者允许集合，**不是运行时拦截**（见 §1 缺口 1）。
- **仅提供事实 vs 原策略**：`facts_only` 用真实 `build_prompt` 渲染无 teaching 策略的请求（无系统前缀；`publish_run_skills` 因缺服务端路由拒绝发布，技能目录不存在，`tool-skill` 禁用）。`strategy` 用真实 `build_prompt` + `build_system_prompt(include_artifacts=False)` + 真实 `publish_run_skills` 接线；两侧 user prompt 相等且独立事实完整性逐项通过；策略前缀等于 `prompt.build_system_prompt` 且所有用例唯一（无 per-run 候选表）。声明的 scripted 输出由固定 Mock 模型读取真实组装后的 prompt/发布结果生成，并经真实 `RunService` + `FakeRuntime` 执行链记录；输出差异随真实合同/候选发布失效而变红（测试注入失效验证）。
- **失败归因**：`model_choice`（Mock 选择不在已发布候选里、Mock 练习意图超出所有者允许集合）、`material_or_fact`（必需事实/来源缺失）、`harness_or_execution`（路由/授权/预算/执行/回执/事实无损缺陷、禁止片段泄漏）、`render`（策略前缀、发布渲染或配置输出不符）。测试用注入故障逐类验证归因。

## 4. 不变量（均在矩阵中由既有所有者实际执行）

授权/撤回不复活；事实来源与未知（从输入动态派生）；工具准入/确认；预算/超时（`Budget` 构造期校验 + `RunLimits` 真实事件/墙钟拒绝）；执行与回执；拒绝错误写入；技能发布范围（缺路由/未知技能/版本失配拒绝，空候选不发布且禁用技能工具，有效候选发布且开启工具）；模型选择不取消确定性保护（仅候选发布范围 + 教学决策 Prompt 约束；无运行时拦截）；策略前缀无 per-run 路由；路由留出改写泛化（改口/提示保留/少提示与指代历史，样本不在 fixture 中出现；属抽样改写与生产短语扫描，不是穷尽防特例证明）。

## 5. NOT RUN 与未覆盖缺口

- 真实模型教学质量与真实 Provider 调用：`NOT RUN`，需单独授权与预算；本矩阵不伪造真实模型结果。
- 真实桌面 / Windows / L3 验收：`NOT RUN`。
- B04 可视化架构：不在 #882 范围。
- 运行时拦截模型 run 内技能/干预选择：产品未实现对应接收点，本轮**未覆盖**；只有候选发布范围与 Prompt 教学决策约束可验证。
- 防特例覆盖边界：仅抽样留出改写 + 生产 `routing.py`/`teaching.py` 整句短语扫描，不等于穷尽证明生产路由不存在任何短语特例。
