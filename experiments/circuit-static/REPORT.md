# 单回路 DC 电路静态端到端原型（#1089）

> 状态：ACTIVE（离线确定性原型）。证据等级：L1/L2 `PASS`（固定合成夹具），L3 真实模型质量 `NOT RUN`，L4 真人学习效果 `NOT RUN`。
> 本原型不接产品 API、提示词或前端默认路径，不改受信模板、样式、脚本、CSP 或 OpenUI catalog；零模型、零网络、零正式数据库写入。

## 结论先行

1. 三个固定单回路夹具（12 V/4 Ω 以 B 为参考地、5 V/2 Ω 以 N1 为参考地且电阻方向反转、9 V/3 Ω 以正极 P 为参考地）的节点电势、带符号电流、压降、功率与方向读数同手算一致，KVL 残差与功率残差均为 0。
2. 30 个非法或超界输入全部在求解前以稳定错误码明确拒绝，不生成读数、SVG 或文字替代。
3. 生成的静态 SVG 经既有 `explainer_svg_visualization.validate_inline_svg` 校验并规范化，不含脚本、事件属性、外链、外部样式或 XML 声明；同时输出覆盖同一解的文字回退。
4. 离线演示命令重放 3 个正例与 30 个拒绝例，报告 `status=PASS`，并记录零 Provider、零网络、零正式数据库写入；报告写到被忽略的 `backend/evals/out/circuit-static/report.json`，可重复生成。

## 所有者与边界

- 纯模块：`backend/app/services/circuit_static.py`（Pure Service，无自有持久状态，无产品调用点）。它拥有单回路 DC 声明式载荷闭集、确定性求解、静态 SVG 与文字呈现。
- 离线运行器：`backend/evals/circuit_static_demo.py`。
- 黄金夹具：`backend/evals/fixtures/circuit_static/golden_cases.json`。
- 定向测试：`backend/tests/test_circuit_static.py`。
- 复用既有安全所有者 `explainer_svg_visualization.validate_inline_svg`，未修改它或任何模板、CSP、OpenUI catalog。
- 不做多支路、交互控件、产品接线或真实数据写入；多支路留给后续票 #1090。

## 冻结的符号与方向约定

- `nodes` 只允许恰好两个节点，构成单闭合回路；`referenceNodeId` 必须指向其中一个节点，电势为 0 V。
- 理想电压源满足 `V(positiveNodeId) - V(negativeNodeId) = voltageVolts`，范围 `(0, 1000]` V，且正负节点不同。
- 电阻连接两个声明的节点，阻值范围 `[0.001, 1000000]` Ω，且两端不同。
- 电阻电流与压降以 `resistor.fromNodeId → resistor.toNodeId` 为正方向：
  `voltageDropVolts = V(from) - V(to)`，`currentAmps = voltageDropVolts / resistanceOhms`，`powerAbsorbedWatts = currentAmps * voltageDropVolts`。
- 电源输出电流与输出功率以“从正极流出、向外部电阻供电”为正；同一回路由 `source.deliveredPowerWatts` 与 `resistor.powerAbsorbedWatts` 核对。
- SVG 箭头表示实际电流方向（电阻支路电流自高电势节点流向低电势节点）；文字读数保留相对 `fromNodeId → toNodeId` 约定的带符号电流。

## 黄金夹具与手算对照

夹具 `backend/evals/fixtures/circuit_static/golden_cases.json`，sha256 `391cdb7d67e571ce592d29fdae4a7d18616fbe19e3e32e1c4dfd3c852a727b57`，含 3 个正例与 30 个拒绝例。

| 用例 | 载荷要点 | 节点电势 (V) | 电阻电流 / 压降 / 吸收功率 | 电源输出电流 / 功率 | 实际方向与箭头 |
| --- | --- | --- | --- | --- | --- |
| `single-loop-12v-4ohm-ground-b` | V1 12 V 正极 A 负极 B，R1 4 Ω 由 A 到 B，参考地 B | A = 12，B = 0（参考地） | +3 A / +12 V / 36 W | +3 A / 36 W | A → B，向下 |
| `single-loop-5v-2ohm-reversed-resistor-ground-a` | VS 5 V 正极 N2 负极 N1，RLOAD 2 Ω 由 N1 到 N2，参考地 N1 | N1 = 0（参考地），N2 = 5 | -2.5 A / -5 V / 12.5 W | +2.5 A / 12.5 W | N2 → N1，向上 |
| `single-loop-9v-3ohm-ground-positive-node` | V9 9 V 正极 P 负极 N，R9 3 Ω 由 N 到 P，参考地 P | P = 0（参考地），N = -9 | -3 A / -9 V / 27 W | +3 A / 27 W | P → N，向下 |

## 非法与超界输入拒绝

夹具的 30 个拒绝例覆盖：载荷非对象、缺字段、多余字段（顶层/节点/电源/电阻）、schema 不匹配、节点数不是 2、节点非对象、重复或非法节点 ID、未知参考节点、电源/电阻非对象、非法分支 ID、未知节点、同端短路、ID 冲突、电压为 0/越上界/布尔值、电阻为 0/越下界/越上界/字符串。每个用例都要求抛出 `CircuitContractError` 且错误码与夹具 `expectedCode` 一致；测试另补非有限数值（`NaN`/`±Infinity`）、错误类型与负值。拒绝发生在求解前，不产生伪造读数或 SVG。

## 静态 SVG 安全与文字回退

- SVG 由代码基于已求解结果生成，再经 `explainer_svg_visualization.validate_inline_svg` 规范化返回；测试再次校验 canonical 形式一致。
- 图中只使用既有 allowlist 的静态标签（`svg/g/rect/circle/line/polygon/text/title/desc`）与呈现属性；无 `<script>`、`<foreignObject>`、`style=`、`href=`、`url(`、`http(s)://`、`data:`、注释或 XML 声明。
- 图中标注两个节点电势（参考节点带参考地符号与文字）、电源正负极与电压/输出电流、电阻阻值与约定方向、带符号电流读数、实际电流方向箭头、功率平衡与 KVL/功率残差。
- 文字回退 `textAlternative` 由同一份解与读数生成，包含节点电势、参考地、电源/电阻读数、符号约定、实际方向和残差，可脱离 SVG 单独阅读。

## 离线演示与零副作用证据

```bash
bash scripts/backend-python.sh -m evals.circuit_static_demo
bash scripts/backend-python.sh -m pytest tests/test_circuit_static.py -q
bash scripts/backend-python.sh -m ruff check app/services/circuit_static.py evals/circuit_static_demo.py tests/test_circuit_static.py
bash scripts/backend-python.sh -m mypy --follow-imports=silent --show-error-codes app/services/circuit_static.py evals/circuit_static_demo.py tests/test_circuit_static.py
```

- 演示命令输出 `status=PASS valid=3/3 invalid=30/30 providerCalls=0 networkCalls=0 databaseWrites=0`，退出码 0；报告写入 `backend/evals/out/circuit-static/report.json`。
- 报告 `budget` 记录 `providerCallsAuthorized=0`、`providerCallsMade=0`、`networkCallsMade=0`、`formalDatabaseWrites=0`；`evidenceLevels.L3` 与 `L4` 保持 `NOT RUN`。
- 定向测试在运行演示前把 `socket.socket`、`sqlite3.connect`、`urllib.request.urlopen` 与模型访问入口替换为直接失败函数，再断言演示通过；同时用 AST 检查新纯模块与离线运行器不导入网络、数据库或模型模块。

## 未验证项与后续

- 多支路/串并联网络、更多节点与通用拓扑：`NOT RUN`，属于后续票 #1090。
- 交互控件、参数滑块、产品 API/提示词/前端默认路径接入：`NOT RUN`，本票明确不做。
- L3 真实模型质量与 L4 真人学习效果：`NOT RUN`，零模型预算且本原型只验证确定性求解与静态呈现。
