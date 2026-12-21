# 可视化能力路由原型：内容协商、分层渲染与学科无关接入

> 状态：`ARCHIVED`（试验报告，非规范或验收依据）。
> 候选基线：`main@6b1fbd5c`。证据等级：L1/L2 离线确定性/合成请求；**L3 真实模型路由与教学质量 `NOT RUN`，L4 真人学习效果 `NOT RUN`**。
> 零模型、零网络、零端口、零数据库写入；未改任何既有渲染器、模板、CSP、OpenUI catalog 或产品默认路径。

## 1. 这次运行做了什么

把上一轮 reframe 的提示词当作任务简报，在仓库内落成一个最小、可证伪的**能力注册 + 内容协商路由**原型，并实际运行离线审计：

- 新增 `backend/app/services/visual_capability_routing.py`：纯函数能力注册表与 `route_visual`；
- 新增 `backend/evals/visual_capability_routing_offline.py`：只读审计当前渲染层文件与 22 个代表性路由请求；
- 新增 `backend/tests/test_visual_capability_routing.py`：覆盖注册表闭集、显式需求/偏好、约束过滤、回退、未知能力忽略、无能力可用、学科无关键、运行器零预算；
- 新增本报告；`docs/ARCHITECTURE_CONTRACT.md` 登记这个未接入产品的实验性纯模块并更新模块计数；`docs/reports/README.md` 登记本报告。

这次没有接产品路由，也没有新增渲染器或学科模板；它只验证“能力层能不能按 reframe 的方式先站住”。

## 2. 分层与职责核对

运行器只读检查了以下现有实现文件，全部存在（`layerAudit.status=PASS`）：

| 层 | 现有实现（只读核对） | 负责 | 不负责 |
| --- | --- | --- | --- |
| OpenUI | `frontend/src/lib/workspace/openui/catalog.ts`、`validate.ts`、`renderers.tsx`、`OpenUIView.tsx` | 应用内结构化组件白名单（当前 11 个：`markdown/steps/comparison/slider/hint/shortAnswer/choice/result/diagram/codeTrace/plot`）、属性契约校验、本地交互与提交动作、React 渲染 | 任意 HTML/CSS/脚本；外部网络；拥有学习事实或证据写入 |
| HTML | `frontend/src/components/workspace-host/ExplainerSandboxFrame.tsx`、`frontend/src/lib/study-thread/visual-explainer-html.ts`、`backend/app/services/explainer_document.py` | 语义文档结构、受信 iframe 壳与 `sandbox="allow-scripts"`、CSP meta、数据 JSON 节点、独立 HTML 导出/预览模板 | 模型写 HTML；拥有样式/交互逻辑 |
| CSS | OpenUI 宿主样式与 token、`explainer_demo_templates.py` 的冻结样式与主题变量 | 呈现、布局、对比度、密度、主题；设计令牌统一视觉语言 | 内容语义、脚本行为、模型写 CSS |
| JS | OpenUI React 渲染器、冻结 iframe 脚本、`explainer_param_demo` / `explainer_generic_formula` 等后端确定性内核 | 受信交互、本地状态、渲染与确定性计算；动作派发/提交桥 | 模型生成 JS；AI 生成数值直接当正确性；直接持有领域证据 |

审计还记录了当前可路由的现有能力背景：解释器形态 8 种（`steps/mechanism/param/process/trace/relation/vector/svg`）、通用场景 4 类（`process/trace/relation/vector`）、显性可视化计划 6 个字段（`needed/type/medium/genre/rationale/learningIntent`）。其他实现路径仍是：静态内联 SVG、受信模板生成的交互 HTML、OpenUI 结构化卡片、独立 HTML 导出、文字/步骤/Markdown 回退，以及未来由确定性内核驱动的新能力（如电路求解器）；Canvas/WebGL/任意脚本不在当前安全面内。

## 3. 能力注册表与路由规则

`visual_capability_registry_v1` 当前登记 18 项现有能力，每项声明：`id`、`version`、`family`（`explainer_template/openui_component/static_svg/text`）、`renderer`、`needs`（显式表征需求）、`interaction`（`none/local/submit`）、`compute_owner`（确定性计算所有者，可空）、`safety_surface`、`schema_ref` 与有界 `fallback_ids`。

路由输入是 `VisualRequest`：显式 `need`、可选可用能力集合、偏好顺序、是否要求交互/提交/确定性计算。路由规则：

1. 只按 `need` 与显式约束匹配能力，不读取学科名称或主题关键词；`subject_pack` 只作为请求端审计字段，不参与选择。
2. 在可用且满足约束的候选中，按请求偏好顺序、再按注册表固定顺序选择；同输入输出完全确定。
3. 没有可用候选时，沿该需求的 `fallback_ids`、请求偏好和默认回退链 `openui.markdown → explainer.steps → text.markdown` 选择，并显式记录 `fallbackUsed`、`fallbackChain`、`unmetRequirements` 与排序去重原因码。
4. 未知可用能力被忽略并留痕；无任何可回退能力时返回 `capabilityId=null` 与 `no_fallback_available`，不静默假装成功。
5. 注册表本身做闭集校验：重复 ID、未知回退目标、非法 family/interaction 或空 needs 直接拒绝。

## 4. 离线运行结果

运行结果（L1/L2，固定代表性请求）：

- 层审计：`PASS`；8 个分层文件全部存在；OpenUI catalog 11 个组件全部匹配；9 个 OpenUI 能力引用的组件全部存在；解释器 8 形态、通用 4 场景、计划 6 字段与源码一致。
- 22 个路由场景全部符合预期（`matchedExpectation=22/22`），6 个走显式回退。
- 学科无关性：4 个需求 × 5 个学科包（electronics/math/history/chemistry/generic）输出完全相同（`subjectInvariance.allIdentical=true`）。
- 未满足原因计数：`need_not_in_registry=3`（如 electronics `circuit_dc_simulation`、chemistry `stoichiometry_balance`、electronics `transient_waveform`），`capability_unavailable=2`，`requires_deterministic_compute=1`，`no_fallback_available=1`。
- 典型路由：
  - `electronics/static_schematic → explainer.static_svg`；
  - `electronics/network_graph → openui.diagram`；
  - `math/function_relation + compute → explainer.generic_relation`；
  - `math/single_series_plot + preferred(openui.plot) → openui.plot`；
  - `history/comparison_table → openui.comparison`；
  - `cs/code_trace + preferred(openui.codeTrace) → openui.codeTrace`；
  - `chemistry/process_sequence → explainer.mechanism`；
  - `generic/learner_explanation + submit → openui.shortAnswer`；
  - `electronics/circuit_dc_simulation（需交互+提交+计算）→` 回退 `openui.markdown`，`need_not_in_registry`，显式暴露能力缺口；
  - `history/network_graph + requires_compute →` 回退 `explainer.static_svg`，记录 `requires_deterministic_compute`；
  - 无可用能力时返回 `null` + `no_fallback_available`。
- 预算：Provider 0、网络 0、端口 0、token 0、数据库写入 0、模型延迟 `NOT RUN`；运行器约 0.6 ms–秒级（见报告 JSON 的 `runnerElapsedMs`，本次约 0.6 ms 计算路径，不含启动解释器时间）。

## 5. 推荐与否掉的选择

- **推荐**：把“学科包 → 显式表征需求 → 能力协商 → 既有渲染器/确定性计算内核 → 显式回退”作为后续可视化接入骨架；路由必须记录 `selected capability / renderer / fallback / unmet requirements / reason codes`。
- **否掉**：按学科名或主题关键词硬路由；为每个学科直接造独立模板；模型自写 HTML/CSS/JS；在无能力时静默伪装成已渲染；把学科包写成新的证据/状态所有者。
- **仍未决定（需用户确认）**：
  1. 是否以及在哪条产品运行路径接入这个能力注册与路由（当前保持未接入）；
  2. 为哪些学科包新增哪些能力/确定性内核（例如电路 DC 求解器、化学计量内核、波形能力），各自边界与验收；
  3. 是否修改渲染模板、CSP/脚本哈希或 OpenUI catalog；
  4. 真实 Provider 预算与 L3/L4 评估/真人试点授权。
- **限制**：本运行只验证声明式能力注册与路由算法，不渲染真实 UI、不证明真实模型会按能力路由、更不证明降低学习成本；真实学习效果仍需 L3/L4 且当前 `NOT RUN`。

## 6. 可复现命令

```bash
bash scripts/backend-python.sh -m evals.visual_capability_routing_offline \
  --out ../.logs/visual-capability-routing/report.json \
  --markdown-out ../.logs/visual-capability-routing/report.md
bash scripts/backend-python.sh -m pytest tests/test_visual_capability_routing.py -q
bash scripts/verify.sh changed --base 6b1fbd5c05d2469ec81b4bf8d527358188b8462a
```
