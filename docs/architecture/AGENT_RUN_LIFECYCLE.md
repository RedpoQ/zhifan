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

## 动作提交阶段与恢复（A06）

`GET /api/agent/runs/{run_id}/actions` 是只读投影，不新增表、状态值或写入路径；
它从 run 行与既有事件流推导每个服务所有提议的 `phase`：

- `draft`：运行已不在等待确认时残留的未确认提议；从未执行、没有写入，也不会自行执行。
- `pending_confirmation`：run 仍处于 `awaiting_confirmation`，只等用户明确确认或拒绝。
- `committed`：已有 `applied` 回执；同幂等键重试只重放回执，不重复写入。
- `unconfirmed` / `declined` / `failed`：已确认但无回执、已拒绝或失败，均不算已提交，也不会自动重试。

超时、断网、重启或换模型后，恢复只允许重放安全步骤（只读步骤，或已提交动作的
幂等回执）；未确认草稿和没有回执的确认必须由用户重新提出。失败 run 保持终态与明确
错误码，不写 assistant 消息、不把半成品当完成，也不改变已选 provider 或已冻结的授权范围。
