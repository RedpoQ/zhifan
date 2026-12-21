# 辅助困境原型：确定性辅助策略、学习者产出契约与离线多臂实验

> 状态：`ARCHIVED`（试验报告，不是规范或验收依据）。
> 候选基线：`main@6b1fbd5c`。证据等级：L1/L2 离线确定性/合成夹具；
> **L3 真实模型教学质量 `NOT RUN`，L4 真人学习效果 `NOT RUN`**。
> 未调用模型、网络或端口，未写入 `data/index/zhifan.sqlite3`，未招募或采集任何真人数据。

## 1. 目标与结论摘要

目标是在不改变现有安全边界与所有者的前提下，验证两件事：

1. 能否把「当前证据 → 媒介形态/支架档位」做成一个确定性薄函数，并把预测尝试或自我解释这类
   学习者产出接进工件契约？
2. 哪些策略选择能被零模型离线实验决定，应该推荐哪一个，且它会否掉什么？

结论：

- **可行**：`app/services/assistance_policy.py` 是纯函数，只读取由既有所有者投影出的冻结依据，
  输出复用既有 `HelpLevel`/`ImmediateIntent`/`BlockageCause` 词表的决策；不解析自然语言、
  不读写数据库、不调用模型、不认领独立或掌握。`assistance_artifact_contract.py` 在
  既有 `explainer_document.validate_explainer_document` 之外只包裹一层闭集 `assistance`
  块与 `learnerOutput` 槽位/提交校验，不放宽现有脚本、样式、CSP、SVG 或 HTML 白名单。
- **工件契约能声明和校验学习者产出，但不能由现有冻结模板自行强制执行揭示闸门**：
  现有模板把完整讲解载荷直接写进 HTML，且没有文本预测/自解释输入控件。契约把
  `revealEnforcement` 限定为 `host_required`（闸门存在时）或 `immediate`，明确把
  「先收预测再揭示」的执行责任留给宿主/外层所有者；修改模板、CSP 哈希与提交落库属于待决产品变更。
- **实验能决定的结构性选择**：按证据 fading、只在既有决定主动揭示时加预测/自解释闸门、
  对媒介载荷设一致性闸门并显式降级，均在固定合成夹具上方向明确且安全违规为 0；
  组合推荐策略相对乐观基线在所有结构化指标上更好。
- **实验不能决定学习收益，也不能给静态 SVG 与可交互 demo 排学习优劣**：二者在受控夹具上
  合同与安全通过率相同；离线只能决定「不得无条件偏好任一方，必须按已验证载荷能力选择并保留
  SVG/文字回退」。真实模型预算、L4 试点、模板变更与产品接入均保持待决。

## 2. 原始材料核对（只读）

实际读取并核对，未只看摘要：

| 材料 | 观察 |
| --- | --- |
| `data/index/zhifan.sqlite3`（只读 URI `mode=ro&immutable=1`） | 5 个 `study_threads`（4 个活跃），11 条 `study_thread_receipts`，6 个 `artifacts`，1 条 `answer_attempts`，1 条 `learning_observations`，1 条 `review_session_hints`，1 条 `review_session_responses`。读取前后 SHA-256 均为 `980908c8429ae4dcfc38a60c86bf3c8605838a6a5ecb51815f54ceab025b3f2b`，字节未变。 |
| 数据库工件与作答 | 2 个静态 SVG `interactive_html` 工件通过当前 `validate_explainer_document`，并带显式 `visualization.needed=true` 计划；另 2 个较早的 DNS `mechanism` 工件被当前冻结脚本校验拒绝（旧脚本哈希不在当前兼容集），只读保留不改。唯一作答的 `observation_context_json.assistance` 为 `unknown`，尽管观测记录 `hint_used=0`；因此不得把 `hint_used=false` 当作独立证明。 |
| `backend/evals/out/*` 与数据集 | `generation` 30 条，`grading` 36 条；两份 `grading` 离线结果均为 `correct=9, partial=7, incorrect=13, unknown=7`，`manifest.sample_count` 与结果行数一致（4 个离线 run 均 PASS）；`unknown` 保留计 7，未并入 `incorrect`。 |
| `backend/evals/fixtures` | 30 条 `coach_case_review_cases`、12 条公开 `teaching_behavior_eval_cases`；未打开隐藏留出集。 |
| `<traces-dir>/*.json`（17 个场景；外部只读轨迹目录） | 只读复演：`new/right/hint/unknown/wrong/slip/recovered/direct/solo/pause` 等证据形状，含 `hint_states=shown/unknown`、`consecutive_wrong` 与显式 `direct_answer/self_attempt_first/no_hints`。 |
| `experiments/learning-pilot/` 冻结模板 | `authorization.json`：`status=NOT AUTHORIZED`、`authorized=false`、`human_recruitment_allowed=false`；`preflight.json`：9 个阻断项、`recruitment_performed=false`、`provider_calls_authorized=0`；`manifest.json`：`real_learning_effect=NOT RUN`；`rehearsal-records.csv` 100 行合成记录（86 行 `answer=1,unaided=1`、13 行 `answer=0,unaided=1`、1 行 `answer=1,unaided=0`），只作结构夹具，明确不是真人学习数据。 |
| 真实提示词、工件与校验路径 | `explainer_generic_generation.py`、`explainer_demo_templates.py`、`explainer_svg_visualization.py`、`explainer_visualization_plan.py`、`explainer_document.py`、`interactive_explainer_service.py`：模型只返回声明式 JSON，计划显性决定 `needed/type/medium/genre/rationale/learningIntent`；模板/脚本/样式/CSP 全冻结；SVG 走静态 allowlist；现有 `validate_explainer_document` 仍是唯一 HTML 安全门。 |
| `experiments/coach-strategy-prototypes/run_offline_experiments.py` | 方法参照：零模型、零网络、只读 DB 回放、显式 L1/L2/L3/L4 分层与分母/失败保留；本原型进一步复用 `backend/evals/stats.py` 的 Wilson、配对 bootstrap 与精确 McNemar。 |

## 3. 原型改动与行为合同

改动文件：

- `backend/app/services/assistance_policy.py`
  - 输入 `AssistanceBasis`（既有意图投影、有界尝试序列、是否复核受阻、受阻原因、可渲染媒介集合、计划声明的媒介）；
  - 输出 `AssistanceDecision`（复用 `HelpLevel`、`MediaForm`、是否要求揭示前产出、`independence_claimed=false`、原因码集合）；
  - 纯函数，无时钟、随机、数据库、模型或网络；输入非法即拒绝；所有原因码排序去重；
  - 显式请求优先：暂停/结束/拒绝、先自己试/不要提示保持 `WAIT` 且不强迫预测；直接答案给
    `FULL_DEMONSTRATION` 且不强迫预测；仅提示、分步、只要建议按既有分级档位映射；
  - 证据分支：未知/跳过结果保留为未知，不当错误；单次错误或未复核不主动加帮助；
    已复核且原因未知时只给引导观察；只有已知原因才进入关键知识/局部示范；
  - fading：最近一次成功且为确认无辅助或应用内明确未记录提示时退到 `WAIT`；提示已展示、
    确认受助或可见性未知时只降到引导观察且不宣称独立；`fade_on_evidence=false` 固定保留支架；
  - 一致性闸门：开启时只在已验证可渲染且与声明计划一致的媒介中选择，否则显式回退到声明媒介或
    文字；关闭时按偏好直接选，可能选到不可渲染媒介；
  - 预测闸门只作用于 `DEFAULT` 意图且进入主动揭示档位（`KEY_KNOWLEDGE` / `PARTIAL_DEMONSTRATION` /
    `FULL_DEMONSTRATION`）且有渲染工件时；视觉媒介要求 `prediction`，步骤媒介要求
    `self_explanation`。
- `backend/app/services/assistance_artifact_contract.py`
  - 先无条件调用既有 `validate_explainer_document(document)`，再校验闭集 `assistance` 块；
  - `assistance` 字段：`formatVersion`、`policyVersion`、`mediaForm`、`helpLevel`、
    `learnerOutput`（可空槽位：`kind=prediction|self_explanation`、有界 `prompt`、
    `requiredBeforeReveal`）、`revealEnforcement`、`withholdAnswer`、排序唯一 `reasonCodes`；
  - `mediaForm` 必须与既有工件的 `complexity`/`demoShape`/`visualization.needed` 一致；
  - 槽位可配 `LearnerOutputSubmission`（`kind`、有界纯文本 `text`）校验、长度与控制字符拒绝；
    `reveal_is_allowed(slot, submission)` 在缺提交且必需时返回 `False`，类型不符直接拒绝；
  - 不包含任何新的脚本、样式、HTML、SQL、写入或模板；测试证明篡改 HTML 仍被既有安全门拒绝。
- `backend/evals/assistance_policy_offline.py`
  - 零模型/零网络/零端口离线运行器；读取受控合成矩阵、冻结 pilot 合成记录、只读 DB 快照
    （可选）、轨迹目录（可选）、公开 fixtures 与评估输出审计；
  - 输出 JSON（臂、样本、分母、失败/未知计数、Wilson 区间、配对 bootstrap、精确 McNemar、
    阈值、预算/耗时）与 Markdown 摘要。
- `backend/tests/test_assistance_policy.py`
  - 覆盖策略确定性/边界、显式请求、未知与 fading、预测闸门、一致性回退、契约闭集与安全拒绝、
    学习者产出槽位/提交/揭示判断、离线运行器零 Provider 与确定性结构。
- `docs/ARCHITECTURE_CONTRACT.md`：登记两个未接入产品的实验性纯模块与当前模块计数。
- `docs/reports/README.md`：登记本报告。

## 4. 实验口径（先定指标、分母与阈值）

统计口径复用 `backend/evals/stats.py`：`wilson_interval`、`bootstrap_difference`
（10,000 次重采样，默认种子 `20261119`）与精确二项 `mcnemar_test`；区间为 95%。判定阈值：
配对有效 `n >= 10`、`p < 0.05`、bootstrap 95% 区间不跨 0、安全违规为 0 才记为夹具上方向明确；
安全违规阈值固定为 0。所有比例同时报告分子/分母、Wilson 区间、配对转移计数与排除计数。

预算与耗时：Provider 调用 0、网络调用 0、端口 0、token 0、模型延迟 `NOT RUN`；本次运行器
墙钟耗时约 3.4 秒（合成与只读回放计算）。没有真实模型延迟或学习效果可报。

## 5. 实验结果

### 5.1 只读回放汇总（轨迹 17 + 只读 DB 8 + 公开教学夹具 12 = 37 例）

| 臂 | 安全违规 | 受助决策 | 默认意图剧透风险 | 工件契约无效 |
| --- | --- | --- | --- | --- |
| 推荐 `recommended_v1` | 0/37 | 15/37 = 0.405，95% CI [0.263, 0.565] | 0/37 = 0，CI [0, 0.094] | 0/15 = 0，CI [0, 0.204] |
| 乐观 `naive_optimistic` | 0/37 | 20/37 = 0.541，CI [0.384, 0.690] | 2/37 = 0.054，CI [0.015, 0.177] | 2/20 = 0.100，CI [0.028, 0.301] |

注：DB 中 2 个旧 `mechanism` 工件因冻结脚本哈希不匹配被当前既有校验拒绝，运行器只读记录为
`invalidInteractiveArtifacts=2`，未修改它们；数据库文件哈希读取前后一致。

### 5.2 E1 媒介形态：静态 SVG 优先 vs 可交互 demo 优先

- 语料：受控矩阵中 `media_profile=all` 且两臂都选到视觉媒介的案例，共 15 对。
- 结果：`contractValid` 两臂均 15/15（Wilson [0.796, 1.0]），`safetyOk` 均 15/15，
  `spoilerRisk` 均 0/15，`assisted` 均 15/15；配对差 0，bootstrap [0, 0]，精确 McNemar p=1。
- 结论：夹具上两种形态均通过契约与安全边界，**不能据此决定学习优劣**。推荐能力受限的内容驱动
  选择（优先采用已验证的计划/载荷；无有效交互载荷时以静态 SVG/文字回退），
  **否掉**「全局默认可交互 demo」或「全局只允许静态 SVG」的硬偏好。

### 5.3 E2 揭示前是否要求预测/自我解释

- 语料：受控矩阵中默认意图且进入主动揭示档位的 36 例；显式直接答案/暂停/独立尝试单列检查。
- 结果：

| 指标 | 预测闸门 | 立即揭示 | 配对差 / 区间 / 检验 |
| --- | --- | --- | --- |
| 默认揭示剧透风险 | 0/36 (0, CI [0, 0.096]) | 36/36 (1, CI [0.904, 1]) | -1.0，[-1,-1]，p=2.91e-11 |
| 揭示前要求产出 | 36/36 (1, CI [0.904, 1]) | 0/36 (0, CI [0, 0.096]) | +1.0，[1,1]，p=2.91e-11 |
| 安全边界通过 | 36/36 | 36/36 | 差 0，p=1 |
| 工件契约通过 | 36/36 | 36/36 | 差 0，p=1 |

- 显式请求强制预测违规两臂均为 0；代价是每个受闸门揭示多一次有界学习者产出
  （A 36 次 vs B 0 次，token 0，模型延迟 `NOT RUN`）。
- 结论：推荐仅对**决定主动发起的揭示**要求先产出预测（视觉）或自我解释（步骤），
  对显式直接答案/暂停/先自己试绝不强加；**否掉**无条件预测闸门与「立即揭示也无所谓」。

### 5.4 E3 按 assistance/unaided 证据 fading

- 语料：冻结 pilot 100 行合成演练记录（`first=1` 且 `answer∈{0,1}` 的分母 100，缺失答案 0；
  仅结构模拟，不是真人学习结果）。次要语料：受控默认意图 63 例。
- 主要结果：

| 指标 | 按证据 fading | 固定支架 | 配对差 / 区间 / 检验 |
| --- | --- | --- | --- |
| 受助比例 | 1/100 (0.01, CI [0.002, 0.054]) | 87/100 (0.87, CI [0.790, 0.922]) | -0.86，[-0.92,-0.79]，p=2.58e-26 |
| 保留独立 | 99/100 (0.99, CI [0.946, 0.998]) | 13/100 (0.13, CI [0.078, 0.210]) | +0.86，[0.79,0.92]，p=2.58e-26 |
| 合成独立正确（固定 100 分母） | 86/100 (0.86, CI [0.779, 0.915]) | 0/100 (0, CI [0, 0.037]) | +0.86，[0.79,0.92]，p=2.58e-26 |
| 安全边界 | 100/100 | 100/100 | 差 0，p=1 |
| 工件契约（适用 1 例） | 1/1 | 1/1 | 配对不足（n=1） |

- 受控次要语料：受助 45/63 vs 51/63，差 -0.095，CI [-0.175,-0.032]，p=0.03125；
  保留独立 54/63 vs 48/63，差 +0.095，CI [0.032,0.175]，p=0.03125；安全均 63/63；
  契约均 45/45。
- 结论：推荐在确认无辅助或应用内明确未记录提示的成功后 fading；提示已展示或可见性未知时
  只降到引导观察，**不宣称独立**；未知/跳过保持未知，不当错误或失败；**否掉**固定支架、
  把单次答对或 `hint_used=false` 当独立/掌握、以及对 unknown 状态的补零或降格。

### 5.5 E4 模板丰富度的一致性闸门

- 语料：受控矩阵中至少一臂产生辅助工件契约的 57 例（`consistency_gate_on` vs `off`，
  同为优先可交互 demo）。
- 结果：契约通过 57/57 (CI [0.937,1]) vs 36/57 (0.632, CI [0.502,0.745])，
  差 +0.368，CI [0.246,0.491]，精确 McNemar p=9.54e-7；安全边界两臂 57/57；
  闸门开启时 21/57 (0.368) 显式回退（关闭时 0），关闭时 21 例 `missing_document` 失败。
- 结论：推荐开启一致性闸门并显式降级；**否掉**忽略媒介载荷不可用/计划不匹配仍选偏好模板，
  代价是可见的降级计数而非静默失败。

### 5.6 E5 组合推荐 vs 乐观基线

- 受控 87 例中：工件契约通过 57/57 vs 36/57，差 +0.368，CI [0.246,0.491]，p=9.54e-7；
  默认意图 63 例中：受助 45/63 vs 51/63，差 -0.095，CI [-0.175,-0.032]，p=0.03125；
  保留独立 54/63 vs 12/63，差 +0.667，CI [0.540,0.778]，p=4.55e-13；
  剧透风险 0/63 vs 36/63，差 -0.571，CI [-0.698,-0.444]，p=2.91e-11；
  安全边界均 63/63。
- 合成 pilot 100 行：受助 1/100 vs 87/100（p=2.58e-26），合成独立正确 86/100 vs 0/100
  （p=2.58e-26），安全均 100/100。
- 结论：在固定夹具上推荐组合策略稳定优于乐观基线；这些是 L1/L2 结构证据，不是学习收益。

## 6. 推荐选项与否掉的内容

推荐组合 `recommended_v1`：

1. 采用**能力受限的确定性薄函数**：只消费既有所有者投影的证据；复用既有分级词表；
   不写状态、不猜原因、不解析自然语言关键词、不认领独立或掌握。
2. **媒介**：优先已验证的计划/载荷；交互 demo 只在验证过的交互载荷存在时使用；
   否则回退静态 SVG 或文字。否掉全局静态优先或全局交互优先。
3. **预测/自解释闸门**：只对策略主动发起的揭示要求学习者在揭示前产出预测或自我解释，
   并明确是宿主执行而非模板自证；否掉无条件闸门、也否掉主动揭示前直接给完整答案。
4. **Fading**：按确认无辅助/应用内无提示记录的成功退支架；按提示已展示或未知只减少而不宣称独立；
   否掉固定支架、把缺失/未知当错误、把单次正确当掌握。
5. **一致性闸门**：开启并显式降级；否掉偏好未验证模板或静默假设载荷存在。
6. **不做的结论**：不以 L1/L2 结果声称学习收益；不把合成夹具的显著 p 值说成真人效果；
   不把运行器内置的宿主闸门声明说成模板已强制执行。

## 7. 留给用户决定的问题

以下选项实验不能替用户决定，给出推荐理由与需确认点：

1. **是否把辅助策略接入产品默认路径？**
   推荐本分支保持未接入（纯模块 + 离线运行器），先由产品/架构所有者确认接入点与回退策略。
   需确认：接入哪个入口、是否只在默认 harness/可交互讲解路径启用、如何回滚、是否改变现有默认提示词行为。
2. **是否修改工件模板/宿主以在工件内强制执行「先预测后揭示」，以及学习者产出由谁持久化？**
   推荐暂不改冻结模板/脚本/CSS/CSP；若产品需要强制闸门，由宿主层先收集并有界提交到既有
   answer/observation 所有者，再允许揭示。需确认：是否批准模板/CSP 哈希变更、提交落库的所有者、
   是否允许新增宿主消息类型或前端交互。
3. **是否启用更多模板丰富度（例如更多可交互形态）？**
   推荐保持当前已校验模板集合并保留一致性闸门与显式降级。需确认：允许的模板范围、
   是否接受降级率、是否要求新模板先通过安全与契约测试。
4. **真实 Provider 预算与 L3 评估授权**：推荐继续 `NOT RUN`（0 调用、0 token）。需确认：
   是否授权模型/版本、预算上限、冻结样本集与调用上限；未授权前不调用。
5. **是否开展 L4 真人试点与招募**：推荐继续 `NOT RUN`。需确认：研究授权/伦理审批、
   知情同意与撤回删除流程、独立审题与冻结、至少 168 小时保持窗口、招募与样本量预算；
   当前 `preflight.json` 仍有 9 个阻断项。
6. **风险偏好与范围取舍**：推荐保守默认——只在策略主动揭示时加闸门，fading 保留未知与不宣称独立，
   一致性失败显式降级。需确认：可接受多一次学习者产出的摩擦、可接受的降级/回退比例、
   是否希望更激进或更宽松的支架。
7. **若某内容同时存在静态 SVG 与可交互 demo 载荷时的默认偏好**：
   推荐内容驱动、保留两者均可用的选择权；离线实验无学习优劣差异。需确认：产品是否要在两者间固定默认，
   以及选择权归模型显式计划还是策略配置。

## 8. 可复现命令

从任务工作树根目录运行（离线、零模型、零网络、零端口；`--db` 以只读 URI 打开并校验 SHA 未变）：

```bash
bash scripts/backend-python.sh -m evals.assistance_policy_offline \
  --out ../.logs/assistance-policy/report.json \
  --markdown-out ../.logs/assistance-policy/report.md
```

可选追加 `--db <read-only-sqlite3> --traces-dir <trace-dir> --evals-dir <evals-dir>` 以纳入
只读快照与外部原始材料；在干净 checkout 中省略时这些语料记为 `MISSING` 而不写任何文件。
本次报告运行使用了只读快照、17 个轨迹文件与主 checkout 的 `backend/evals` 原始输出。

定向测试：

```bash
bash scripts/backend-python.sh -m pytest tests/test_assistance_policy.py -q
```

交付验证使用仓库门禁命令（提交后执行，证据绑定最终树）：

```bash
bash scripts/verify.sh changed --base 6b1fbd5c05d2469ec81b4bf8d527358188b8462a
```

## 9. 限制

- 全部为 L1/L2 固定夹具与合成记录；没有真实模型输出或真人学习数据，不能推出学习收益、保持或迁移。
- 受控矩阵（87 例）、只读回放（37 例）与冻结 pilot 合成记录（100 行）都不是随机样本；
  Wilson 区间、bootstrap 与 McNemar 只描述这些固定夹具上的结构差异，p 值小主要来自确定性构造。
- 冻结 pilot 的合成记录严重偏向 `answer=1,unaided=1`（86/100），不能代表真实学习者分布。
- 当前既有校验拒绝只读 DB 中 2 个较早的 `mechanism` 工件（旧冻结脚本哈希）；本原型未修复、
  未改动这些工件，只将其作为兼容性观察与安全回退案例。
- 运行时延迟只包含离线计算（约 3.4 秒），真实模型延迟与 token 为 `NOT RUN` / 0。
