# 可视化能力分级、降级链与质量评测调查（一次性探针）

> 证据等级：**L1/L2 only**（本地确定性检查 + 合成夹具走真实生产解析/渲染入口，零模型、零网络）。
> **L3 真实模型调用：NOT RUN；L4 真人学习效果：NOT RUN；真实 Provider 延迟/token：NOT RUN。**
> 不把 L1/L2 结果推断为学习效果或真实模型教学质量。

## 结论先行

1. **现有链路对 20 条冻结样本的确定性路径全部通过**：plan 20/20、payload 20/20、render 20/20、geometry 20/20、OpenUI fallback 20/20；降级 0/20（因为这些是合法正例）。
2. **负向测试全部符合 `6b1fbd5c` 基线合同**：SVG 白名单/协议/演示/OpenUI 负向共 15/15 + 5/5 通过；但暴露了一个策略缺口：**`needed=true` 的畸形 mechanism/param demo 在基线上是 `INVALID_MODEL_RESPONSE`（协议错误），不是降级**，而 `needed=false` 的同类 demo 会降级为 `mechanism:*` / `param:*`。原型 1 中 3/3 个畸形 param 变异都落在协议错误；后续 #1065 已在产品代码中改为降级（保留 summary/steps 与原因码，并移除自相矛盾的计划）。
3. **自由内联 SVG vs 约束模板族（原型 1）**：同一批 8 个用例（2 主题 × 4 变体），正例都 2/2 通过；6 个对抗变体都 0/6 通过。差异在失败方式：自由 SVG 3 个降级、0 个协议错误，但 **token 估算约 1.9×**（3128 vs 1661）；约束模板 3 个降级、3 个协议错误。自由 SVG 还缺**语义几何正确性**校验：把直线写成抛物线仍能过白名单（原型自己的几何断言才拦住）。
4. **文本替代（原型 2）**：强制降级场景下，必填策略覆盖 20/20、语义概念召回 1.0、额外 token 估算 214；仅降级时从现有 summary/steps 抽取覆盖 17/20（0.85）、召回 0.8392、额外 token 0；仅降级时二次调用覆盖 17/20、召回 1.0、但多 17 次调用、额外 token 182。**建议：文本替代作为必填轻量字段（或至少要求可抽取的 fallback 结构）而不是降级后二次调用；不把“只在降级时生成”当作零成本方案。**
5. **OpenUI 图形组件 vs 继续 SVG（原型 3）**：20/20 都过 OpenUI 校验，但 OpenUI 图形几何正确 17/20，**3/3 几何/向量样本因 catalog 缺 vector/arrow 图元失败**；token 估算 OpenUI 2389 vs SVG 4785。维护面：SVG 需维护 13 标签/41 属性/541 行校验器；新增 OpenUI 图形需动 catalog/validate/visuals/renderer/后端组件表一致性测试。**建议：流程/层级/参数关系/算法轨迹可优先用结构化图形组件（或约束模板）承接，几何/向量保留 SVG/generic vector 通道；不要为一个图元草率扩 catalog。**
6. **待用户决定**：是否投入 #1018 交互 HTML/CSS/JS、默认配图主题类别、真实模型授权与预算、以及哪些降级直接接受而不是重试。见文末。

## 证据等级与分母（按 LEARNING_EVALUATION_PROTOCOL.md）

| 证据 | 等级 | 分母 | 缺失 missing | 未知 unknown | 错误 error | NOT RUN |
| --- | --- | --- | --- | --- | --- | --- |
| 探针正例（20 条冻结样本） | L1/L2 | 20 条 × 校验/渲染/几何检查项 | 0 | 0 | 0 | L3 真实模型、L4 真人效果 |
| 原型 1（SVG vs 模板） | L1/L2 | 8 用例（2 主题 × 4 变体 × 2 策略） | 0 | 0 | 对抗变体单列，不计入正例分母 | 真实模型延迟/token |
| 原型 2（文本替代） | L1/L2 | 全样本 20；可降级视觉样本 17 | 0 | completeness unknown=0 | 0 | 真实模型二次调用成本 |
| 原型 3（OpenUI vs SVG） | L1/L2 | 20 条 × 两通道 | 0 | 0 | 0 | 真实模型样本 |
| 负向用例（SVG/协议/demo/OpenUI） | L1/L2 | 15 + 5 | 0 | 0 | 0（按预期拒绝/降级） | 不适用 |

以上均不构成 L3 模型教学质量或 L4 学习收益结论。

## 冻结样本与分母

- 冻结样本：`experiments/visualization-capability/frozen_sample.json`
- 20 条，sha256 `2ff5d222e136a34384c974576b49eda68b927fa6f497deda6bfae350950cf915`
- 分层：流程/机制 4、结构/层级 3、参数关系 4、算法追踪 3、纯定义 3、几何/向量 3。
- 来源：`backend/tests/explainer_b04_100_fixtures.py`、`backend/tests/explainer_b04_100_scenarios.py`、`explainer_demo_contract.py` 示例、`backend/tests/test_explainer_svg_visualization.py` 纯定义夹具、`backend/evals/coach_case_review_cases.json#deep-05`。每条含来源、预期学习意图、候选响应、渲染断言、语义概念与文本替代。
- 探针分母 20；缺失 missing=0、未知 unknown=0、错误 error=0；L3/L4 均 NOT RUN，不进入任何分母。

## 机器可读原始输出与复现命令

```bash
cd /home/redpoq/code/wt-viz-probe
bash scripts/backend-python.sh -m evals.visualization_capability_probe --freeze   # 重新冻结（仅在明确要改样本时）
bash scripts/backend-python.sh -m evals.visualization_capability_probe            # 正常运行，零模型/零网络
```

产物（均在 `experiments/visualization-capability/out/`）：

- `probe_results.json`：完整结果（探针行、3 个原型、负向用例、调用计划）
- `probe_rows.jsonl`：逐样本机器可读表（所选形态、校验、降级码、token 估算、本地延迟）
- `prototype1_svg_vs_template.json`、`prototype2_text_alternative.json`、`prototype3_openui_vs_svg.json`
- `negative_cases.json`、`call_plan.json`、`probe_summary.md`、`probe_stdout.txt`
- 能力分级草表：`experiments/visualization-capability/capability_tiers.json`

## 探针结果摘要（L1/L2，n=20）

| 项 | 分子/分母 | 说明 |
| --- | --- | --- |
| plan 校验通过 | 20/20 | `parse_visualization_plan` + `validate_plan_consistency` |
| payload 校验通过 | 20/20 | SVG allowlist / generic scene / demo / steps |
| 降级 | 0/20 | 正例设计为合法载荷；负向单列 |
| 渲染断言 | 20/20 | 复用 fixture `html_contains`/`html_excludes` + 结构断言 |
| 几何正确 | 20/20 | 曲线/轨迹/向量/流程/结构/步骤断言 |
| 几何确定性 | 20/20 | 同输入两次渲染 hash 相同 |
| OpenUI fallback | 20/20 | 真实 TS `validateOpenUIDocument` |
| OpenUI 图形校验 | 20/20 | `diagram` / `plot` / `codeTrace` / `steps` |
| OpenUI 图形几何 | 17/20 | 3 个几何/向量样本缺 vector 图元 |
| 响应 token 估算合计 | 4785 | 本地 `chars/4` 估算，非 Provider tokenizer |
| 本地管线延迟中位数 | 4.97 ms | 本机解析+校验+渲染耗时，**不是模型延迟** |

逐样本表见 `out/probe_summary.md` 与 `out/probe_rows.jsonl`。

## 原型 1：自由内联 SVG vs 约束模板族

命令：上述探针命令；原始输出 `out/prototype1_svg_vs_template.json`。

同一批 8 个用例：VPN 流程、二次函数关系各 4 个变体（canonical + 3 个模型式错误）。L1/L2，n=8/策略。

| 策略 | 正例通过 | 对抗通过 | 降级 | 协议错误 | token 估算 | 本地延迟中位 |
| --- | --- | --- | --- | --- | --- | --- |
| 自由内联 SVG | 2/2 | 0/6 | 3（`svg:rejected`） | 0 | 3128 | 1.42 ms |
| 约束模板族 | 2/2 | 0/6 | 3（`scene:process:*`） | 3（`INVALID_MODEL_RESPONSE`） | 1661 | 2.00 ms |

观察：
- 安全失败两者都能拒绝；自由 SVG 的失败落在 `svg:rejected` 降级，约束模板的畸形 `param` 因 plan consistency 直接协议错误，没有文字降级路径。
- 自由 SVG 缺少几何语义校验（`straight_line_not_parabola` 过白名单，靠原型几何断言才失败）。
- 约束模板 token 更低、几何由代码计算；自由 SVG 更适合模板族尚无图元的层级/图形主题。

**推荐**：默认走约束模板族（含 generic scene / demo）保证几何与成本；自由 SVG 作为受控兜底（T2），并补语义几何断言/结构约束；畸形 demo 建议统一降级到 steps 而不是协议错误（待确认）。

## 原型 2：文本替代必填 vs 仅降级生成

命令：同一探针；原始输出 `out/prototype2_text_alternative.json`。L1/L2，全样本 n=20，其中可降级视觉样本 n=17（3 条纯定义无视觉载荷可降级）。

| 策略 | 全样本覆盖（强制降级） | 全样本覆盖（无降级） | 强制降级覆盖 | 额外调用 | 额外 token 估算 | 概念召回 |
| --- | --- | --- | --- | --- | --- | --- |
| 必填产出 | 1.0 | 1.0 | 1.0 | 0 | 214 | 1.0 |
| 仅降级抽取 | 0.85 | 0.0 | 1.0 | 0 | 0 | 0.8392 |
| 仅降级二次调用 | 0.85 | 0.0 | 1.0 | 17 | 182 | 1.0 |

**推荐**：文本替代做成轻量必填字段（或至少强制 `fallbackBlocks` 覆盖语义概念），比降级后二次调用更可预测；避免二次调用带来的预算与延迟，且不把 0.8392 召回当成完整替代。此结论只覆盖信息完整度，不代表学习效果。

## 原型 3：OpenUI 新增图形组件 vs 继续 SVG 通道

命令：同一探针；原始输出 `out/prototype3_openui_vs_svg.json`。L1/L2，n=20。

| 通道 | 校验通过 | 几何正确 | 降级/缺图元 | token 估算 |
| --- | --- | --- | --- | --- |
| SVG / 现有模板通道 | 20/20 | 20/20 | 0 | 4785 |
| OpenUI 图形组件（diagram/plot/codeTrace） | 20/20 | 17/20 | 3 个 vector 缺图元 | 2389 |

维护面（静态事实，L1）：SVG allowlist 13 标签 / 41 属性 / 541 行校验器；OpenUI catalog 11 组件、其中 3 个图形组件；新增图形要动 `catalog.ts`、`validate.ts`、`visuals.ts`、渲染组件、后端提示词组件表与 `test_openui_catalog_consistency.py`。

**推荐**：继续保留 SVG 作为自由形态与几何/向量通道；流程/层级/参数关系/算法轨迹优先用结构化组件或约束模板，不急着新增通用图形组件；若新增，先补 vector 图元评估而不是泛化“通用图表”。

## 观察到的失败分类

1. **协议错误（不降级、不写库）**：plan 缺字段/未知字段、`needed` 与载荷矛盾、svg+scene 同时出现；畸形 demo 且 `needed=true`。
2. **安全降级**：SVG 非法标签/属性/外链/注释/无 viewBox/foreignObject → `svg:rejected`；generic scene 合同失败 → `scene:<code>`；demo 且 `needed=false` 失败 → `mechanism:<code>`/`param:<code>`。
3. **语义几何错误但未拦截**：SVG 直线冒充抛物线、缺关键标注；OpenUI vector 无箭头/夹角图元。
4. **OpenUI 局部恢复**：未知组件降级占位、悬空边丢弃、越界点丢弃、重复节点丢组件、空文档拒绝。
5. **文本替代不完整**：仅从 summary/steps 抽取时概念召回 0.8392；无降级时仅降级策略覆盖为 0。

## Capability tiers 草表（详见 `capability_tiers.json`）

| Tier | 形态 | 谁校验 | 准入 | 降级落点 / reason code | 文本替代要求 |
| --- | --- | --- | --- | --- | --- |
| T0 | `steps` 文本卡 | `_parse_legacy_answer`、`validate_explainer_document`、OpenUI validate | `needed=false` 且无 svg/scene/demo，或降级产物 | 终态；无 | 本身即替代 |
| T1 | `process`/`trace`/`relation`/`vector` generic scene | `parse_generic_scene`、`render_generic_html`、持久化门 | 合同边界、受限公式 DSL、有序域 | T0；`scene:<code>` | 保留 scene fallback 点 |
| T1b | `mechanism`/`param` demo | `parse_demo`、模板、`quadratic_readings` | 角色/消息/状态/参数范围、a≠0 起始 | T0；`mechanism:*`/`param:*`（`needed=true` 畸形当前协议错误） | 降级时必须保留 summary/steps |
| T2 | `svg` 自由内联 SVG | `validate_inline_svg`、`parse_svg_answer`、受信外壳、第二道 HTML 门 | viewBox、allowlist 13/41、无外链/脚本/事件 | T0；`svg:rejected` | summary/steps 必须保留；缺语义几何门 |
| T3 | OpenUI `diagram`/`plot`/`codeTrace` | `validateOpenUIDocument`、`visuals.ts` 布局 | 结构化记录、边界、记录级恢复 | 组件级丢弃/占位；`unknown-component`/`invalid-prop` | fallbackBlocks；缺 vector 图元 |
| T4 | 交互 HTML/CSS/JS (#1018) | 未实现 | 未准入 | 不适用 | 待决定 |

每个缺口的负向测试清单见 `capability_tiers.json` 的 `gaps[].negativeTests`；探针已执行其中 20 个负向用例（15 个 SVG/协议/demo + 5 个 OpenUI），全部通过。

## 已确认决策（用户 2026-12-21，全部按建议采纳）

1. **#1018 交互 HTML/CSS/JS：暂缓，之后再添加。**
   - 当前不开放任意 HTML/CSS/JS，不改 sandbox；后续只按声明式模板/SVG 的路线推进，待真实模型样本验证后再决定 #1018 的投入范围。
2. **默认配图类别：按建议采用分层默认。**
   - 流程/机制、结构/层级、参数关系、算法追踪、几何/向量默认允许配图（VPN 流量/协议流程属于流程/机制类的典型例子）；纯定义默认 `needed=false` 走文字；人文/语言/经济等其余类别由模型按 `learningIntent` 决定并写理由。
   - 仍由模型显性 `visualization.needed` + `rationale` + `learningIntent` 决定，不按主题关键词硬路由（保持 #1026 约束）。
3. **真实模型调用授权与预算：采纳建议的首轮小预算方案，但当前仍 NOT RUN。**
   - 首轮：20 条冻结样本 × 2 臂（自由 SVG vs 约束模板）= 40 calls，预留 20% 重试上限 48 calls；估算输入约 72k tokens、输出约 12k tokens（本地 `chars/4`，非 Provider 计费）。OpenUI 第三臂仅在需要时追加（完整 3 臂计划保留在 `out/call_plan.json` 的 `fullPlan`）。
   - 仍需你提供具体 `--provider-profile`、`--budget-usd`、`--statement`、`--sender` 后才能发出真实请求；没有这些参数时任何脚本都必须在请求前退出。
4. **降级 vs 重试：采纳建议。**
   - `svg:rejected` 与 `scene:<code>` 在 fallback 语义概念召回达标（建议 ≥0.9，且 summary/steps 非空）时直接接受降级、不重试；安全拒绝永不重试；仅 `INVALID_MODEL_RESPONSE` 协议错误或文本替代缺失时允许一次重试。
   - `needed=true` 的畸形 `mechanism`/`param` demo 在 `6b1fbd5c` 基线仍是 `INVALID_MODEL_RESPONSE`；按建议改为可降级（`mechanism:<code>`/`param:<code>`）已由后续 #1065 实现。本轮调查探针的原始输出仍保留基线结果。

## 仍待你提供

- 真实 L3 调用的 Provider profile、USD 预算、授权声明与 sender；在此之前 L3/L4 保持 `NOT RUN`。

## 证据等级与未运行项

- 本报告所有数字均为 L1（确定性静态/规则检查）或 L2（合成夹具走真实生产解析/渲染/校验入口）；分母见各节。
- 缺失 missing=0、未知 unknown=0、错误 error=0（探针正例）；负向用例单列，不混入正例分母。
- **L3 真实模型教学行为：NOT RUN**（无 Provider 调用、无真实模型延迟/token）。
- **L4 真人学习效果：NOT RUN**；不从 L1/L2 推断学习收益。
