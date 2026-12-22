# Learning UI L3 真实模型评测计划与 NOT RUN 记录（#1178）

> 状态：`NOT RUN`（本轮没有真实模型授权、USD 预算授权与 sender）。
> 本文件只记录纯本地的 `--plan` 输出摘要与未运行原因；不含任何真实模型输出，
> 不把自动化测试、离线计划或合成回放当作 L3 模型结果，也不从 L3 推断 L4 真人学习收益。

## 纯本地 `--plan` 摘要

入口：`scripts/ci/learning-ui-l3-eval.py --plan`（默认不传 `--run` 也走纯本地计划）。

- 冻结样本：`backend/evals/fixtures/learning_ui_l3/samples.json`，8 条（覆盖 7 种学习意图与分层），sha256 `408ea80e5a76b08686f97470c5cbb8451ea64f4b61103355fae8b5224b5a0798`。
- 四臂（2×2）：

| 臂 | 提示条件 | 选择 Skill |
| --- | --- | --- |
| `contract_no_skill` | 当前合同提示 | 不挂载 |
| `contract_with_skill` | 当前合同提示 | 挂载 Learning UI 选择 Skill |
| `capability_list_no_skill` | 显式能力清单 | 不挂载 |
| `capability_list_with_skill` | 显式能力清单 | 挂载 Learning UI 选择 Skill |

- 每臂样本数：8；计划调用数：32（4 臂 × 8 样本 × 1 次）。
- 调用上限：39（重试预留 20%，7 次）。
- USD 预算上限：未设置（`budgetUsd: null`；需显式用户授权，计划中没有预算金额）。
- 证据分层：L1/L2/L3/L4 分开记录；L4 不进入 L3 分母。

## NOT RUN 记录

运行 `scripts/ci/learning-ui-l3-eval.py --run`（未传真实调用参数）退出码 2，输出 `NOT RUN`，未发起任何网络请求。原因：

- 无真实调用授权：`--enable-real-model` / `--allow-real-model-cost` 未开启；
- 无 USD 预算：`budget_usd` 未设置（`0` / 非正数被拒绝）；
- 无 sender：`sender is empty`，且本机无 `MAGPIE_JUDGE_KEY`，不加载任何真实 Provider；
- 同时缺少 `provider_profile`、`model`、`max_calls` 与授权声明。

真实调用需要用户显式提供 `--provider-profile`、`--model`、正数 `--budget-usd`、
`--statement`、`--sender` 及不超过 39 的 `--max-calls`；在此之前真实模型 L3 保持 `NOT RUN`。
