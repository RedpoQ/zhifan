# Agent Run 生命周期状态图

本文件由 `backend/tests/test_agent_run_lifecycle_properties.py` 校验，必须与
`backend/app/services/agent/runtime_adapter.py` 的 `RUN_STATE_ORDER` 与
`FINISH_REASON_TO_STATE` 一致；改状态表后同一改动里更新本文件。

状态成员：

- `queued`
- `running`
- `awaiting_confirmation`
- `completed`
- `failed`
- `cancelled`
- `interrupted`

## 状态转移图

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> cancelled
    queued --> failed
    queued --> interrupted
    queued --> running
    running --> awaiting_confirmation
    running --> cancelled
    running --> completed
    running --> failed
    running --> interrupted
    awaiting_confirmation --> cancelled
    awaiting_confirmation --> failed
    awaiting_confirmation --> interrupted
    awaiting_confirmation --> running
```

终态（无出边）：`completed`、`failed`、`cancelled`、`interrupted`。

## RuntimeOutcome.finish_reason 到终态

| finish_reason | RunState |
| --- | --- |
| `completed` | `completed` |
| `max-tokens` | `completed` |
| `cancelled` | `cancelled` |
| `error` | `failed` |
| `interrupted` | `interrupted` |

## 运行时不变量

- 活动态只允许 `queued`、`running`、`awaiting_confirmation`；终态不可再转出。
- 一次 run 最多提交一个 `terminal` 事件，且它是事件序列的最后一个事件。
- 终态提交后任何迟到回调、取消、重放或重启收敛都不能改写终态或追加事件。
- `completed` 必须与 assistant 消息在同一事务提交；没有文本时转为 `failed` 并带错误码。
- `reconcile_after_restart` 把仍处于活动态的 run 收敛到 `interrupted`，不自动重试。
