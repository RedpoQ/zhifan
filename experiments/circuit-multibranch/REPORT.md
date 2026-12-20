# 多支路 DC 电路与节点电势静态端到端原型（#1090）

> 状态：ACTIVE（离线确定性原型，stacked on #1089 `5a81bd1a`）。证据等级：L1/L2 `PASS`（固定合成夹具），L3 真实模型质量 `NOT RUN`，L4 真人学习效果 `NOT RUN`。
> 本原型不接产品 API、提示词或前端默认路径，不改受信模板、样式、脚本、CSP 或 OpenUI catalog；零模型、零网络、零正式数据库写入。既有单回路原型 `circuit_static.py` 与其夹具/测试保持不变。

## 结论先行

1. 五个固定多支路夹具（12 V 串联分压、10 V 并联含反向声明支路、12 V 串并联、12 V/5 V 双源含吸收功率电源、含内部参考节点的平衡桥零电流支路）的节点电势、带符号支路电流、压降、方向读数与功率同手算一致；KCL 残差、KVL 残差与功率残差均为 0。
2. 40 个非法、超界或奇异网络输入全部在求解前或求解时以稳定错误码明确拒绝，不生成读数、SVG 或文字替代；参考节点缺失、为 null 或未知节点时不静默猜测。
3. 生成的静态 SVG 经既有 `explainer_svg_visualization.validate_inline_svg` 校验并规范化，不含脚本、事件属性、外链、外部样式或 XML 声明；同时输出覆盖同一解的文字回退。
4. 离线演示命令重放 5 个正例与 40 个拒绝例，报告 `status=PASS`，并记录零 Provider、零网络、零正式数据库写入；报告写到被忽略的 `backend/evals/out/circuit-multibranch/report.json`，可重复生成。

## 所有者与边界

- 纯模块：`backend/app/services/circuit_network.py`（schema `circuit-static/v2`、闭集校验、确定性 MNA 求解、KCL/KVL/功率校验、`SINGULAR_NETWORK` 拒绝）与 `backend/app/services/circuit_network_presentation.py`（读数、静态 SVG 与文字回退）。两者均为 Pure Service，无自有持久状态，无产品调用点。
- 离线运行器：`backend/evals/circuit_multibranch_demo.py`。
- 黄金夹具：`backend/evals/fixtures/circuit_multibranch/golden_cases.json`。
- 定向测试：`backend/tests/test_circuit_multibranch.py`。
- 复用既有安全所有者 `explainer_svg_visualization.validate_inline_svg` 与既有错误类型 `circuit_static.CircuitContractError`，未修改它们或任何模板、CSP、OpenUI catalog。
- 不做交互控件、产品接线或真实数据写入；交互/边界矩阵留给后续票 #1091/#1096 等。

## 冻结的符号与方向约定

- 载荷 schema 为 `circuit-static/v2`，字段闭集为 `schema`、`nodes`（2–12 节点）、`referenceNodeId`（必填且必须是已声明节点）、`sources`（1–6 个理想电压源）、`resistors`（1–24 个电阻支路）。
- 节点电势单位为 V，相对于 `referenceNodeId`（0 V）；参考节点缺失报 `MISSING_FIELD`，为 null/未知节点报 `INVALID_REFERENCE_NODE`，不静默猜测。
- 理想电压源满足 `V(positiveNodeId) - V(negativeNodeId) = voltageVolts`，范围 `(0, 1000]` V，两端不同；输出电流以正极流出进入外部网络为正，输出功率 `voltageVolts * current`，吸收功率的电源报告负电流与负输出功率。
- 电阻电流与压降以 `fromNodeId → toNodeId` 为正：`currentAmps = (V(from) - V(to)) / resistanceOhms`，`voltageDropVolts = V(from) - V(to)`，`powerAbsorbedWatts = currentAmps * voltageDropVolts`（非负）；阻值范围 `[0.001, 1000000]` Ω，两端不同。
- 网络方程由每个非参考节点的 KCL 与每个电压源的电压约束组成，用带部分主元的高斯消元确定性求解；奇异或解不唯一（浮空节点、冲突电压源、等值并联电压源）报 `SINGULAR_NETWORK`。
- SVG 箭头按电阻声明方向标注实际电流：正向为向右箭头、反向为向左箭头、零电流为空心圆与“等电势（零电流）”；文字读数保留相对 `fromNodeId → toNodeId` 约定的带符号电流。

## 黄金夹具与手算对照

夹具 `backend/evals/fixtures/circuit_multibranch/golden_cases.json`，sha256 `55e6907445973acedec791b4f6ca5bfd25c762d9ccb321f15532ffe75471a43a`，含 5 个正例与 40 个拒绝例。

| 用例 | 载荷要点 | 节点电势 (V) | 支路读数 | 电源读数 | 校验 |
| --- | --- | --- | --- | --- | --- |
| `voltage-divider-12v-4ohm-8ohm-ground-n0` | V1 12 V N1(+)→N0(-)，R1 4 Ω N1→N2，R2 8 Ω N2→N0，参考 N0 | N0=0（参考地），N1=12，N2=8 | R1 +1 A / +4 V / 4 W；R2 +1 A / +8 V / 8 W | V1 +1 A / 12 W | KCL/KVL/功率残差 0 |
| `parallel-10v-5ohm-10ohm-reversed-second` | V1 10 V N1(+)→N0(-)，R1 5 Ω N1→N0，R2 10 Ω N0→N1（反向声明），参考 N0 | N0=0（参考地），N1=10 | R1 +2 A / +10 V / 20 W（正向箭头）；R2 -1 A / -10 V / 10 W（反向箭头，实际 N1→N0） | V1 +3 A / 30 W | 功率 30 = 20 + 10 |
| `series-parallel-12v-2ohm-6ohm-3ohm` | V1 12 V N1(+)→N0(-)，R1 2 Ω N1→N2，R2 6 Ω 与 R3 3 Ω 并联 N2→N0，参考 N0 | N0=0（参考地），N1=12，N2=6 | R1 +3 A / +6 V / 18 W；R2 +1 A / +6 V / 6 W；R3 +2 A / +6 V / 12 W | V1 +3 A / 36 W | 功率 36 = 18 + 6 + 12 |
| `two-source-12v-5v-7ohm-10ohm-absorbing-source` | V1 12 V A→N0，V2 5 V B→N0，R1 7 Ω A→B，R2 10 Ω B→N0，参考 N0 | N0=0（参考地），A=12，B=5 | R1 +1 A / +7 V / 7 W；R2 +0.5 A / +5 V / 2.5 W | V1 +1 A / 12 W；V2 -0.5 A / -2.5 W（吸收） | 功率 12 - 2.5 = 7 + 2.5 |
| `balanced-bridge-zero-bridge-current-reference-b` | V1 12 V A→N0，R1/R3 2 Ω、R2/R4 4 Ω 构成桥臂，R5 6 Ω B→C，参考内部节点 B | N0=-8，A=4，B=0（参考地），C=0 | R1/R3 +2 A / +4 V / 8 W；R2/R4 +2 A / +8 V / 16 W；R5 0 A / 0 V / 0 W（零电流标记） | V1 +4 A / 48 W | 功率 48 = 8+16+8+16+0 |

## 非法、超界与奇异网络拒绝

夹具的 40 个拒绝例覆盖：载荷非对象、缺字段（schema/参考节点/sources/resistors）、顶层多余字段、schema 不匹配、节点非列表/过少/过多/非对象、节点多余字段、重复或非法节点 ID、参考节点为 null 或未知节点、sources/resistors 非列表或为空、分支非对象、分支多余字段、非法分支 ID、未知节点、同端短路、ID 冲突（节点与源、源与电阻）、电压为 0/越上界、电阻为 0/越上界，以及浮空节点、冲突并联电压源、浮空孤岛、等值并联电压源四类奇异网络（`SINGULAR_NETWORK`）。测试另补非有限数值（`NaN`/`±Infinity`）、布尔值、负值与越界值。

## 静态 SVG 安全与文字回退

- SVG 由代码基于已求解结果生成，再经 `explainer_svg_visualization.validate_inline_svg` 规范化返回；测试再次校验 canonical 形式一致。
- 图中只使用既有 allowlist 的静态标签与呈现属性；无 `<script>`、`<foreignObject>`、`style=`、`href=`、`url(`、`http(s)://`、`data:`、注释或 XML 声明。
- 图中标注全部节点电势（参考节点带参考地文字）、每个电源的端电压/输出电流/功率、每个电阻的阻值/带符号电流/约定/压降/吸收功率/实际方向，并用不同箭头与零电流标记区分正向、反向与零电流支路；底部给功率平衡与 KCL/KVL/功率残差。
- 文字回退 `textAlternative` 由同一份解与读数生成，包含节点电势、参考地、全部支路带符号读数、符号约定、实际方向与残差，可脱离 SVG 单独阅读。

## 离线演示与零副作用证据

```bash
bash scripts/backend-python.sh -m evals.circuit_multibranch_demo
bash scripts/backend-python.sh -m pytest tests/test_circuit_static.py tests/test_circuit_multibranch.py -q
bash scripts/backend-python.sh -m ruff check app/services/circuit_network.py app/services/circuit_network_presentation.py evals/circuit_multibranch_demo.py tests/test_circuit_multibranch.py
bash scripts/backend-python.sh -m mypy --follow-imports=silent --show-error-codes app/services/circuit_network.py app/services/circuit_network_presentation.py evals/circuit_multibranch_demo.py tests/test_circuit_multibranch.py
```

- 演示命令输出 `status=PASS valid=5/5 invalid=40/40 providerCalls=0 networkCalls=0 databaseWrites=0`，退出码 0；报告写入 `backend/evals/out/circuit-multibranch/report.json`。
- 报告 `budget` 记录 `providerCallsAuthorized=0`、`providerCallsMade=0`、`networkCallsMade=0`、`formalDatabaseWrites=0`；`evidenceLevels.L3` 与 `L4` 保持 `NOT RUN`。
- 定向测试包含 #1089 既有 19 例与 #1090 新增 19 例；演示运行前把 `socket.socket`、`sqlite3.connect`、`urllib.request.urlopen` 与模型访问入口替换为直接失败函数，并用 AST 检查新模块与运行器不导入网络、数据库或模型模块。

## 未验证项与后续

- 交互控件、参数滑块、边界矩阵与产品 API/提示词/前端默认路径接入：`NOT RUN`，本票明确不做，留给后续票 #1091/#1096 等。
- L3 真实模型质量与 L4 真人学习效果：`NOT RUN`，零模型预算且本原型只验证确定性求解与静态呈现。
