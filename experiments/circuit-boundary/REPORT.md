# 电路边界状态与安全降级静态端到端原型（#1091）

> 状态：ACTIVE（离线确定性原型，stacked on #1090 `d3aa4f8b`）。证据等级：L1/L2 `PASS`（固定合成夹具），L3 真实模型质量 `NOT RUN`，L4 真人学习效果 `NOT RUN`。
> 本原型不接产品 API、提示词或前端默认路径，不改受信模板、样式、脚本、CSP 或 OpenUI catalog；零模型、零网络、零正式数据库写入。既有单回路 `circuit_static.py`、多支路 `circuit_network.py` 及其夹具/测试保持不变。

## 结论先行

1. 两个既有合法夹具（单回路 12 V/4 Ω、多支路 12 V 分压 4 Ω/8 Ω）经边界入口后仍返回 `valid`，其 `solution`、`readings`、`svg`、`textAlternative` 与原有各自原型逐字段完全一致。
2. 29 个边界夹具（22 个 `invalid` 与 7 个 `unknown`）全部返回确定性状态、原因码与安全降级：开路、理想短路、零阻、负阻、阻值/电压越界与非有限值归 `invalid`；悬空节点、断开网络、冲突/冗余理想源归 `unknown`。
3. 所有 `invalid`/`unknown` 结果都不产出 `solution`、`readings` 或任何节点电势/电流/压降/功率数字，只输出文字与处理步骤，以及一张只含状态、原因码、说明和步骤的静态状态卡；状态卡经既有 `explainer_svg_visualization.validate_inline_svg` 校验，不含方向箭头或读数。
4. 离线演示命令重放 2 个合法例与 29 个边界例，报告 `status=PASS`，并记录零 Provider、零网络、零正式数据库写入；报告写到被忽略的 `backend/evals/out/circuit-boundary/report.json`，可重复生成。

## 所有者与边界

- 纯模块：`backend/app/services/circuit_boundary.py`。它拥有 `valid`/`invalid`/`unknown` 状态闭集、边界原因码闭集、对既有 v1/v2 载荷的边界分类、安全降级文字/步骤与无读数静态状态卡；合法载荷委托既有 `circuit_static` / `circuit_network_presentation` 生成原样呈现。
- 离线运行器：`backend/evals/circuit_boundary_demo.py`。
- 黄金夹具：`backend/evals/fixtures/circuit_boundary/golden_cases.json`。
- 定向测试：`backend/tests/test_circuit_boundary.py`。
- 复用既有 `circuit_static.CircuitContractError` 与安全所有者 `explainer_svg_visualization.validate_inline_svg`，未修改既有原型模块、错误类型、模板、CSP 或 OpenUI catalog。
- 不做交互控件、滑块/开关、产品接线或真实数据写入；后续交互留给 #1096 等票。

## 冻结的状态与原因码约定

- 结果 schema 为 `circuit-boundary-result/v1`，状态闭集为 `valid`、`invalid`、`unknown`。
- `invalid` 原因码：`OPEN_CIRCUIT`、`IDEAL_SHORT`、`ZERO_RESISTANCE`、`NEGATIVE_RESISTANCE`、`RESISTANCE_OUT_OF_RANGE`、`ZERO_VOLTAGE`、`NEGATIVE_VOLTAGE`、`VOLTAGE_OUT_OF_RANGE`、`NON_FINITE_VALUE`、`CONTRACT_VIOLATION`。
- `unknown` 原因码：`FLOATING_NODE`、`DISCONNECTED_NETWORK`、`CONFLICTING_IDEAL_SOURCES`、`REDUNDANT_IDEAL_SOURCES`、`SINGULAR_NETWORK`。
- 边界分类发生在既有闭集契约拒绝之后与求解之前：契约字段缺失、未知字段、ID 冲突与 schema 不匹配保留为 `CONTRACT_VIOLATION`，并在 `detailCode` 中保留原稳定错误码；数值边界在 `detailCode` 中保留 `INVALID_RESISTANCE` / `INVALID_VOLTAGE` / `RESISTOR_ENDPOINTS_SAME` / `SOURCE_ENDPOINTS_SAME`。
- 载荷中电阻 `resistanceOhms` 为 `null` 或字符串 `"open"`/`"inf"`/`"infinity"`（以及 Python 侧正无穷）视作开路支路；同端电阻或同端电压源视作理想短路；零阻、负值、越界与非有限数值分别给出独立原因码。
- 已通过校验的网络再做连通性检查：无任何支路的节点报 `FLOATING_NODE`，未与参考节点连通的子网络报 `DISCONNECTED_NETWORK`；理想电压源约束图若出现电压矛盾报 `CONFLICTING_IDEAL_SOURCES`，若出现并联或成环的一致冗余约束报 `REDUNDANT_IDEAL_SOURCES`；其余求解期奇异仍兜底映射到 `SINGULAR_NETWORK`。

## 黄金夹具与安全降级对照

夹具 `backend/evals/fixtures/circuit_boundary/golden_cases.json`，sha256 `1415b55d9fc36babc8f20fde95f465048b03b41484f667248cbfc94f1979c0d6`（以实际文件为准），含 2 个合法正例与 29 个边界拒绝例（22 `invalid` + 7 `unknown`）。

| 边界类别 | 夹具示例 | 状态 | 原因码 | 降级结果 |
| --- | --- | --- | --- | --- |
| 开路 | `open-circuit-null-resistance-v2`、`open-circuit-string-resistance-v2`、`open-circuit-null-resistance-v1` | `invalid` | `OPEN_CIRCUIT` | 无 `solution`/`readings`，仅文字与步骤 |
| 理想短路 | `ideal-short-resistor-same-endpoints-v2`、`ideal-short-source-same-endpoints-v2`、`ideal-short-source-same-endpoints-v1` | `invalid` | `IDEAL_SHORT` | 无 `solution`/`readings`，仅文字与步骤 |
| 零阻/负值/越界 | `zero-resistance-v1/v2`、`negative-resistance-v1/v2`、`resistance-below-min-v2`、`resistance-above-max-v2`、`zero-voltage-v2`、`negative-voltage-v2`、`voltage-above-max-v2` | `invalid` | `ZERO_RESISTANCE` / `NEGATIVE_RESISTANCE` / `RESISTANCE_OUT_OF_RANGE` / `ZERO_VOLTAGE` / `NEGATIVE_VOLTAGE` / `VOLTAGE_OUT_OF_RANGE` | 无读数，仅文字与步骤 |
| 契约拒绝 | 缺参考节点、未知顶层字段、节点与电源 ID 冲突、非数字阻值、非对象载荷、schema 不匹配、缺 schema | `invalid` | `CONTRACT_VIOLATION` | 无读数，`detailCode` 保留原错误码 |
| 悬空/断开 | `floating-node-v2`、`disconnected-island-v2`、`disconnected-source-island-v2` | `unknown` | `FLOATING_NODE` / `DISCONNECTED_NETWORK` | 无读数，仅文字与步骤 |
| 冲突/冗余理想源 | `conflicting-parallel-ideal-sources-v2`、`conflicting-ideal-source-loop-v2`、`redundant-parallel-ideal-sources-v2`、`redundant-ideal-source-loop-v2` | `unknown` | `CONFLICTING_IDEAL_SOURCES` / `REDUNDANT_IDEAL_SOURCES` | 无读数，仅文字与步骤 |

## 安全降级与静态状态卡

- `invalid`/`unknown` 结果固定 `solution=null`、`readings=null`、`degraded=true`，`steps` 为闭集处理步骤，`textAlternative` 含状态、原因码、原因、安全降级说明与编号步骤。
- 状态卡由代码基于闭集常量生成，再经 `explainer_svg_visualization.validate_inline_svg` 规范化返回；只含状态、原因码、原因、明细码与步骤文字，不含节点电势、电流、压降、功率读数、方向箭头或任何电路数值。
- 测试用正则检查文字回退与状态卡均不含“数字 + V/A/W/Ω”读数与既有读数标签，并断言无 `<script>`、`<foreignObject>`、`style=`、`href=`、`url(`、`http(s)://`、`data:`、注释或 XML 声明。

## 离线演示与零副作用证据

```bash
bash scripts/backend-python.sh -m evals.circuit_boundary_demo
bash scripts/backend-python.sh -m pytest tests/test_circuit_static.py tests/test_circuit_multibranch.py tests/test_circuit_boundary.py -q
bash scripts/backend-python.sh -m ruff check app/services/circuit_boundary.py evals/circuit_boundary_demo.py tests/test_circuit_boundary.py
bash scripts/backend-python.sh -m mypy --follow-imports=silent --show-error-codes app/services/circuit_boundary.py evals/circuit_boundary_demo.py tests/test_circuit_boundary.py
```

- 演示命令输出 `status=PASS valid=2/2 invalid=22/22 unknown=7/7 boundary=29/29 providerCalls=0 networkCalls=0 databaseWrites=0`，退出码 0；报告写入 `backend/evals/out/circuit-boundary/report.json`。
- 报告 `budget` 记录 `providerCallsAuthorized=0`、`providerCallsMade=0`、`networkCallsMade=0`、`formalDatabaseWrites=0`；`evidenceLevels.L3` 与 `L4` 保持 `NOT RUN`。
- 定向测试覆盖 #1089 既有 19 例、#1090 既有 19 例与 #1091 新增 17 例；演示运行前把 `socket.socket`、`sqlite3.connect`、`urllib.request.urlopen` 与模型访问入口替换为直接失败函数，并用 AST 检查新模块与运行器不导入网络、数据库或模型模块。

## 未验证项与后续

- 交互控件、参数滑块、开关行为与产品 API/提示词/前端默认路径接入：`NOT RUN`，本票明确不做，留给后续票。
- L3 真实模型质量与 L4 真人学习效果：`NOT RUN`，零模型预算且本原型只验证确定性边界状态与安全降级。
