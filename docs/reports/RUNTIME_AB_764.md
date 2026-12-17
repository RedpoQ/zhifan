# 进程内 NativePythonRuntime 与 DSH 同模型 AB（#764）

**结论：维持 DSH。** 本期不切流：Windows 真机六场景 AB 六项数字没有在本机
（Linux）跑，因此没有任何同模型实测数据支持切流；DSH 路径保持默认与唯一装配，
进程内运行时只作为 `ZHIFAN_AGENT_RUNTIME=native` 的显式 AB 选项存在。

## 行为合同

- `NativePythonRuntime` 实现 `runtime_adapter.py` 的 `RuntimeAdapter` 契约，
  与 `DshRuntime` 共用 `RunService`、`ActionDispatcher`、`ConfirmationWaiter`、
  `ToolCatalog` 与 `provider_headers`；不新增依赖、不改业务层、前端、领域服务、
  SQLite schema、DSH 适配路径与 `model_budget.py`。
- 两个运行时通过同一套确定性契约测试（`backend/tests/test_agent_runtime_ab_contract.py`）：
  越界工具调用终态一致（`failed` / `TOOL_NOT_ALLOWED`）且不执行、未提交题的标准答案不进模型输入、
  确认挂起后恢复只提交一次、取消前不提交；取消后不再产生事件或写入，取消时已流出的半句回复由
  `RunService` 提交为带 `state=cancelled` 标记的 assistant 消息（不冒充已完成回复）。
- `scripts/harness-benchmark.py` 增加 `--runtime dsh|native` 与 `--ab`：同一个
  Benchmark 入口顺序跑两个运行时并写 `comparison.md`/`comparison.json`。

## 已跑证据（Linux 主机）

- 目标测试：`backend/tests/test_agent_runtime_ab_contract.py`，13 passed。
- 改动文件名与落点：`backend/app/services/agent/native_runtime.py`（进程内运行时）、
  `backend/app/services/agent/runtime_assembly.py`（显式环境变量开关，默认不变）、
  `backend/tests/fixtures/fake_dsh_runtime.py`（确定性测试桩新增 MCP 调用桥）、
  `backend/tests/test_agent_runtime_ab_contract.py`、`scripts/harness-benchmark.py`。

## NOT RUN（Windows 真机 AB 六项数字）

| 指标 | 状态 | 原因 |
| --- | --- | --- |
| TTFT | NOT RUN | 本机是 Linux，没有 Windows 真机与真实网关授权；现有 Benchmark 也不采集首 token 时间 |
| 总耗时 | NOT RUN | 同上，没有同模型六场景真实运行 |
| 缓存命中 | NOT RUN | 同上，需要真实网关记录 |
| 工具一次成功率 | NOT RUN | 同上 |
| 内存 | NOT RUN | 同上，且 Benchmark 不采样运行时进程内存 |
| 包体积 | NOT RUN | Windows 便携包产物不在本机，不能用 Linux 数字代替 |

在有网关与 Windows 真机时用下面的同一个入口补测：

```bash
bash scripts/backend-python.sh -u "$PWD/scripts/harness-benchmark.py" \
    --ab --gateway <gateway> --gateway-admission-key <key> \
    --model <same-model>
```

驱动会把两套证据写到独立目录，并在 `comparison.md` 中保留六项里未采集的
`NOT RUN`，不会把其它平台的数字冒充 Windows 结果。
