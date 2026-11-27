# 开发成本观测

状态：ACTIVE。范围：#146 的最小只读统计，不是预算控制系统。

## 1. 边界

`scripts/dev_metrics.py` 只读取 Pi JSONL 会话、可选的 GitHub 元数据和可选的 Herdr
终端快照，输出聚合统计。它不写数据库、台账、监控服务或 Dashboard，不要求 Agent 填报表，
不修改 Pi、Herdr、Magpie、pstack、产品代码或现有测试体系。

脚本只输出白名单字段。提示词、工具参数、命令、工具结果、文件路径和凭据都不会进入输出。
GitHub 查询失败时返回 `UNKNOWN`，不打印 `gh` 的 stderr。任何字段缺少权威记录时返回
`UNKNOWN`，不按模型名、零费用或重复调用猜测。

## 2. 使用

脚本不导入应用模块，使用仓库固定解释器即可。项目验证仍按 `TEST_GATE.md` 走现有 wrapper。

```bash
backend/.venv/bin/python scripts/dev_metrics.py --self-check
backend/.venv/bin/python scripts/dev_metrics.py "$PI_SESSION_FILE" --issue 146
backend/.venv/bin/python scripts/dev_metrics.py <session-a.jsonl> <session-b.jsonl> --pr 187
```

`--issue` 和 `--pr` 是显式选择器，不会把一个混合任务会话中的每一轮自动拆分到对应 Issue。
PR 正文里的 `Closes #N` / `Fixes #N` / `Resolves #N` 会提取为 `closed_issues`。
用户消息中的 Issue/PR 引用只输出为 `mentioned_*`，不作为归因证据。

可选 Herdr 快照：

```bash
hc ls --all --json > .logs/herdr.json
backend/.venv/bin/python scripts/dev_metrics.py "$PI_SESSION_FILE" \
  --issue 146 --herdr-json .logs/herdr.json
```

Herdr 当前快照没有可靠的 Pi session join key，也没有完整历史时间戳时，只统计终端与 Agent 种类，
任务墙钟时间保持 `UNKNOWN`。Pi 会话中记录的 `herdr_task_board` Agent 地址也只作为
`herdr_board_agent_ids_mentioned`，不冒充任务归因。

## 3. 指标语义

| 指标 | 来源 | 口径 |
| --- | --- | --- |
| Issue / PR | 显式选择器、GitHub 元数据 | PR closing 引用可关联 Issue；混合会话不自动分配成本 |
| Agent | Pi session header、pstack 路径 | 每个选中 session 一个 Agent 实例；父 session 可从 `/pstack/<id>/agents/` 识别 |
| Model | assistant message 的 `provider` / `model` | 按实际消息统计，不按当前配置推断 |
| 请求数 | assistant message 数 | 已记录的模型响应数；Provider 内部重试不在 Pi 中，标 `UNKNOWN` |
| Input / Output / Cache Tokens | `usage.input` / `output` / `cacheRead` / `cacheWrite` | 任一 assistant 缺字段，总量标 `UNKNOWN`；`totalTokens` 直接取记录值，不重算 |
| 会话观察跨度 | 活动分支首末 timestamp | 包含空闲间隔，不是有效工作时长；任务墙钟标 `UNKNOWN` |
| 工具调用 | assistant 的 `toolCall` | 统计直接记录的工具调用；嵌套工具不重复猜测 |
| 工具耗时 / 失败 | `toolResult.durationMs` / `isError` | 耗时同时输出覆盖率；失败是工具级失败，不冒充测试失败 |
| 测试执行 | 高置信 bash 测试命令、`herdr_task_check` | 统计命令/检查调用与工具耗时，不把调用数当测试用例数 |
| 停止原因 | assistant `stopReason` | 模型停止原因；不等于任务验收结果 |
| 返工 | 无权威关联 | `UNKNOWN`；重复调用不自动认定为返工 |
| 实际费用 | 无账单 | `UNKNOWN` |
| 订阅用量 | 无订阅账单 | `UNKNOWN`；模型名或零费用不作为订阅证据 |
| 目录费用估算 | Pi `usage.cost.totalFromProvider=false` | 单列 `catalog_estimate_usd`，不冒充实际发票 |

Pi 会话可能保留废弃分支。脚本从最后一条完整记录沿 `parentId` 回溯，只统计活动分支；
正在追加且不完整的最后一行会被忽略并标记 `truncated_tail=true`。完整行 JSON 损坏会报错，
不输出原始行。

## 4. 历史执行记录验证

2026-11-27 用三个已结束的执行会话回放。数字来自脚本输出，并由独立解析脚本
按 assistant usage 与 toolResult 重新求和核对。

| session | 模型请求 | Input | Output | Cache Read | Cache Write | Total | 观察跨度 | 工具 / 错误 | 测试调用 / 耗时 | 目录估算 USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `6f08e323…` | 16 | 226,366 | 25,845 | 1,605,184 | 0 | 1,857,395 | 464.227s | 56 / 4 | 0 / 0ms | 0 |
| `bed0b110…` | 35 | 71,650 | 20,484 | 2,186,624 | 0 | 2,278,758 | 326.441s | 37 / 1 | 0 / 0ms | 0.02959777 |
| `01a21317…`（Issue #173） | 108 | 219,642 | 55,761 | 9,508,736 | 0 | 9,784,139 | 1,411.157s | 130 / 5 | 16 / 840,420ms | 0.09492911 |

验证结果：

- 同一历史会话连续运行两次，输出 SHA-256 相同。
- 合成自检通过 22 项，覆盖活动分支、缺失 Token 字段、工具耗时/失败、测试识别、Herdr Agent
  地址、Issue 引用、费用分离和提示词/命令 canary 不泄漏。
- 三个样本的实际费用、订阅用量、任务墙钟、Provider 重试、返工和任务结果均为 `UNKNOWN`。
- Cache Read 占比高只证明缓存被使用，不能证明重复阅读或浪费；本次不把任何 Token 认定为浪费。

## 5. 初始建议与限制

样本只有三个已结束 Agent，且 Provider 与任务类型不同，不足以制定可靠的费用硬上限。以下仅作为试运行建议，
不是自动限制：

| 项目 | 建议 | 性质 |
| --- | --- | --- |
| 单 Agent 检查点 | 100 次已记录模型请求、1,000 万 Total Tokens 或 15 分钟观察跨度，先到者触发人工检查 | 建议，不自动停止 |
| 并发 | 独立任务最多试运行 3 个 Agent；共享文件或端口不并行 | 建议，需 Owner 判断 |
| 重试 | 同一错误出现两次停止；一次 fix-forward 后同类 CI 失败升级 | 已有治理阈值，行为规则 |
| 无进展 | 15 分钟记录检查点；30 分钟或两次无变化检查点后 blocked | 已有治理阈值，行为规则 |
| 验证 | 同一代码树与环境复用已有证据；只重跑变化、失败或来源不明的检查 | 已有证据复用规则 |
| 付费 / 凭据 / 用户数据 | 未获任务授权不调用、不读取 | 现有授权硬边界 |

新的 Token、费用或并发硬限制需要用户裁决后另行授权实现。本脚本不执行预算、不熔断、不限额。

## 6. #146 原始验收核对

| 原始条件 | 结果 | 说明 |
| --- | --- | --- |
| Issue/run 关联模型、Input/Output/Cache Tokens、请求数、重试、时间、Agent 数及结果；未知标 UNKNOWN | PASS | 选择器关联 Issue/PR 与 session；模型、Token、请求、Agent、观察跨度、停止原因可统计；重试、任务墙钟和任务结果按规则为 UNKNOWN |
| 实际费用与订阅使用量分别统计；日志去敏；不读取输出凭据 | PASS | 两者分别为 UNKNOWN；目录估算单列；白名单输出，自检 canary 不泄漏 |
| 按样本制定初始预算、检查点、重试/并发上限、停止条件；区分建议与硬限制 | NEEDS DECISION | 已给建议并引用现有阈值；是否批准新的硬限制需用户裁决，本任务不实施 |
| 优先复用 Pi/Herdr 统计；评估减少重复阅读/审计/验证收益；不进行未授权付费调用 | PASS（有限） | 复用 Pi usage/toolResult 与 Herdr board/快照；给出同树证据复用建议；样本不足以量化重复阅读收益，未发起付费调用 |

第 3 项明确保留为裁决，不通过新增预算机制或扩大范围来假装完成。
