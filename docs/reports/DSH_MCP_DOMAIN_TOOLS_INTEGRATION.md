# DSH MCP 领域工具接入

[#198](https://github.com/RedpoQ/zhifan-learning/issues/198) 在 [#194](https://github.com/RedpoQ/zhifan-learning/issues/194) 的 Learning Profile 上接入 MCP 领域只读工具。实现复用 2026-11-15 删除的 `mcp_stdio` 协议服务，并按当前 run 策略重新建立授权边界。

## 运行契约

- DSH 每个 run 启动一个 `python -m app.services.agent.mcp_stdio` 子进程。
- 父运行把数据库路径、run ID、冻结的 `ToolPolicySnapshot`、授权材料和回执路径写入 per-run 私有 JSON 配置。
- MCP `tools/list` 只返回策略允许且可用的只读工具，并在发现完成时写入回执。
- 每次 `tools/call` 都经 `ActionDispatcher.execute_read`，重新检查 run 是否仍活动、策略、工具风险、参数和授权材料范围。
- 写工具、需要 grant 的工具和未知工具不进入 handler。
- DSH 适配器在发 Prompt 前核验 Profile 与 MCP 两份回执。MCP 启动失败时零模型请求。
- `mcp-resources` 保持禁用，实际模型工具面只有原生 `skill` 与当前策略允许的 `mcp__zhifan__*`。
- MCP 配置、回执和 per-run home 使用 0700/0600 权限，并随 run 结束清理。

## 当前工具面

DSH run 的候选工具来自产品只读目录，但策略只允许 `document.read_unit`，且仅在本次 run 有授权材料时允许。调用参数必须精确匹配该材料的 `documentId` 与 `unitId`，handler 返回冻结节选，不重新读取其他单元。

没有授权材料时，MCP 不插入，模型仍只看到 Learning Profile 的 `skill`。`document.list`、`document.search`、review 工具和所有写工具当前不暴露。

## 真实运行证据

基线 `main@ae51ca00`，DSH 使用官方 npm `@deepseek-ai/dsh@0.2.1-rc.5`。`run-05` 在 loopback-only network namespace 中使用隔离 SQLite、合成材料和本地 fake Provider，结果为 `5 passed in 14.33s`。原始材料在 `.logs/mcp-profile-run-05/`。

| 验证 | 状态 | 观测 |
| --- | --- | --- |
| MCP 领域读取 | PASS | 两个模型请求都包含 `skill` 与 `mcp__zhifan__document_read_unit`；首轮无授权节选，工具调用后第二轮出现 `AUTHORIZED_EXCERPT_A`。 |
| 工具面收敛 | PASS | `mcp-resources` 的四个资源工具未出现；没有 shell/fs/web 或额外 MCP 工具。 |
| 元数据 | PASS | 两个请求都没有 `dsh_session_log` / `dsh_plugin_packages`。 |
| 事件投影 | PASS | 产品 `tool_proposed` 与 `tool_result` 使用 `mcp__zhifan__document_read_unit`。 |
| run 终态与清理 | PASS | run 收敛为 `completed`，per-run DSH home 清空。 |
| MCP 激活失败 | PASS | 数据库路径无效时 MCP 启动失败，适配器在 Prompt 前失败，模型请求数为 0，run 收敛为 `failed`。 |
| 产品入口 | PASS | `/api/agent/runs` 只在预览戳核验通过后允许读取 `document.read_unit`，授权绑定资料、单元与内容修订。无材料时策略为空。 |
| 策略与协议 | PASS | 无材料、越界单元、非活动 run、未知工具、写工具和取消调用均由定向测试覆盖。 |
| Windows Python stdio | PASS | 使用现有便携 Python 和合成 SQLite 验证握手、工具列表、包含中文与 emoji 的 UTF-8 节选及 EOF 退出。 |

## 复跑

```bash
unshare -Urn bash -c '
  ip link set lo up &&
  ZHIFAN_EXPERIMENT_DSH=/absolute/path/to/dsh \
  ZHIFAN_EXPERIMENT_OUTPUT="$PWD/.logs/mcp-profile-replay-01" \
  bash scripts/backend-python.sh -m pytest -o addopts= -vv \
    tests/test_dsh_learning_profile_experiment.py
'
```

每次使用新的 `ZHIFAN_EXPERIMENT_OUTPUT`。普通 pytest 默认跳过真实 DSH 用例。

## 边界与后续

- 未启用直接写工具，所有正式写操作仍只走 `ActionDispatcher` 的 propose/confirm/dispatch 路径。
- 未调用真实付费模型，未修改正式数据库，未升级依赖，未删除 Native。
- Windows 完整 DSH 桌面链路、正式分发和真实模型输出质量为 `NOT RUN`。
- 回滚时撤销 #198 的改动，恢复 #194 的 `skill` 工具面。MCP Patch 与启动回执检查须一起撤销。恢复对照在 #194 候选上以同版 DSH 重跑，结果为 `1 passed in 2.02s`。
