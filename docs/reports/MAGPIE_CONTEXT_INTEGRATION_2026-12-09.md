# 知返接入 Magpie Context 评分：身份归属与基线

| 项 | 值 |
| --- | --- |
| 性质 | 接入与观测（**不做 Harness 优化**），含一处最小代码改动 |
| 分支 | `feat/magpie-context` |
| base | `261a7b22` |
| 改动面 | `backend/app/services/provider_headers.py`、`backend/app/services/agent/run_credential_delivery.py`、两个对应测试文件 |
| 环境 | Magpie 0.1.5560（tray，gateway `[::]:3425`），知返后端 `0.2.0-alpha.2`（本 worktree 源码），DSH `0.2.1-rc.5`（`~/.cache/zf/dsh-linux/dsh`） |

本报告只写实测到的东西。每条结论后面都跟着产生它的命令或数据行；没有实测支持的判断标了「推断」。

---

## 0. 结论摘要

1. **身份不是靠改代码修好的，是靠身份键。** Magpie 的 `agentOf` 先看请求路径、再看 `Authorization` 里 `magpie-<app-id>` 这个键，**最后**才看 `User-Agent`（`internal/gateway/gateway.go` `agentOf`）。把知返 provider 的 API Key 配成 `magpie-zhifan`，教练（DSH）与直连两条路的请求就都归入 `zhifan`，**零代码**。实测 11/11 步真机流程全 PASS。
2. **DSH 路径不能靠改 `User-Agent` 冒充。** `@deepseek-ai/dsh-llm` 的 `attributionHeaders()` 会把 provider 配置里声明的 `user-agent` 从请求头里删掉（`requestHeaders()` 按大小写不敏感做冲突剔除），固定发 `deepseek-harness/<version> (+url)`，源码注释写明「nothing can suppress attribution entirely」。所以教练请求的身份只能来自它携带的键。
3. **会话归并确实缺一段代码。** 零代码那次 5 条请求的 `session` 全是空。改动后同一学习线程的 3 次教练 run + 2 次直连调用落在同一个 `conversation-6689da…` 会话里。
4. **独立 DSH 身份没有被污染。** 改动前后，非知返发起的 DSH 请求在 Context 页仍是 `DeepSeek Harness`（4 个请求 · 2 个会话，87 分）。
5. **Context 页面可以给知返单独评分。** 截至 21:00「今天」：`zhifan` 23 个请求 · 11 个会话，**88 分（优秀）**，缓存 23/35、起步轻 25/25、增速 20/20、可靠性 20/20。

---

## 1. Magpie 本机能力核实

```bash
magpie.exe --version          # magpie 0.1.5560
magpie.exe update check       # ✓ 0.1.5560 is up to date on the stable channel（daily 已到 0.1.6028）
magpie.exe status --json      # running, url http://127.0.0.1:3425, addr [::]:3425, role tray, pid 15216
magpie.exe gateway-key list   # 一个启用中的网关键（name=Magpie, lan, full）
curl -s http://192.168.208.1:3425/api/hello            # {"name":"magpie","version":"0.1.5560"}
```

- **Context 评分能力存在**：`internal/gui/context.go` 于 `586f2bce`（2026-10-07）引入，早于本机 0.1.5560（2026-12-07 构建）。页面路径：用量 → **上下文**。每个 agent 一张卡：总分 100（缓存 35 + 起步轻 25 + 增速 20 + 可靠性 20）、标签、典型/最大/起步提示词、每次增长、缓存命中、窗口大小、提示词构成（系统提示词/工具/技能/记忆/文件/工具结果/会话内容），下面是会话列表与逐轮增长。
- 网关侧另有 `/v1/magpie/usage`、`/v1/magpie/usage/requests`、`/v1/magpie/quotas` 可取汇总与完整请求日志；`/v1/magpie/context` 不存在（GUI 才有）。

## 2. 身份识别优先级（Magpie 0.1.5560 / main）

`agentOf(r)` 的顺序（`internal/gateway/gateway.go`）：

1. `pathAgent` — 地址里的 `/agent/<已知 agent id>/…`（`zhifan` 不是 Magpie 已知 id，`usage.IsAgent("zhifan") == false`，**这条路对知返不可用**）；
2. **`Authorization` 或 `x-api-key` 里的 `magpie-<id>`** — 命中即 `usage.AgentOf(id)`，即 `zhifan`；
3. Claude Desktop / Claude Science 专用判定；
4. Cursor UA、Codex host、clone、scoped Codex UA；
5. `User-Agent` 首词；命中 SDK/HTTP 库（`python-httpx` 等）时才回落到网关键的名字。

`callerKey` 取 `callerKeys()` 的**第一个**（`Authorization` → `x-api-key` → `x-goog-api-key` → `?key=`）。实测：

| 实验 | 请求头 | 记录下的 `agent` |
| --- | --- | --- |
| A | `Authorization: <网关键>`, UA `python-httpx/0.28.1` | `python-httpx` |
| B | `Authorization: <网关键>`, UA `zhifan/0.2.0-alpha.2` | `zhifan` |
| D | `Authorization: magpie-zhifan` + `x-api-key: <网关键>` | **`zhifan`**（UA 仍是 `python-httpx`） |
| G | `Authorization: <网关键>` + `x-api-key: magpie-zhifan` | `dsh` / `python-httpx`（**不生效**：键看第一个） |
| I | `Authorization: magpie-zhifan`（经 `/wsl-<key>/v1` 路径） | `zhifan`，`session` 生效 |

## 3. 根因

零代码那次真机跑（20:33）用真实网关键，Magpie 的记录是：

```
20:33:11 agent=dsh    session=-  in=4684 stop=tool_calls  (教练第 1 轮)
20:33:18 agent=dsh    session=-  in=854  stop=tool_calls  (教练第 2 轮)
20:33:40 agent=dsh    session=-  in=2170 stop=stop        (教练第 3 轮)
20:33:47 agent=python-httpx session=-  in=1818           (直连：讲解工件)
20:34:43 agent=python-httpx session=-  in=36             (直连：练习包)
```

两个缺口，各有各的原因：

- **身份**：教练走 DSH，DSH 只声明自己（`deepseek-harness/…`），直连走 httpx（`python-httpx/…`）。知返既没在地址里写自己，也没在键里写自己，而 Magpie 只有这三条路。`docs/integrate` 原文：*"Send magpie-&lt;your-app-id&gt; … and every call is counted as acme in Usage"*。
- **会话**：知返的 `llm_client` 与 DSH patch 只给 `opencode.ai` 家族发 `x-opencode-session`（#512 的规则），网关地址不在该家族下，所以一条会话头都没有；DSH 这条 profile 连 `x-deepseek-harness-session-id` 都不发（`native_session` 为空）。

## 4. 接入方式（零代码部分）

- 产品形态（Windows 桌面，Magpie 与后端同机）：`base URL = http://127.0.0.1:3425/v1`，`API Key = magpie-zhifan`，`model = opencode-go/deepseek-v4.1-flash`。本机网关对 loopback 客户端接受任意 token，`magpie-zhifan` 因此既通过认证又承担身份。
- WSL 开发环境（跨主机）：本机网关对「另一台机器」要求一个已启用的网关键（`lan.go` `local()`/`lanGuard`）。WSL 只有在请求里带上 Magpie 写给自己 WSL 的那个键时才算「本机」（`fromWSL`）——键可以走请求头，也可以走地址前缀。本次验证用后者：

  `base URL = http://192.168.208.1:3425/wsl-***/v1`，`API Key = magpie-zhifan`

  这样身份仍然只由 `magpie-zhifan` 决定，WSL 的键只负责「放行」，且不写进任何提交物（报告与日志里一律 `***`）。

## 5. 代码改动（唯一一处）

`backend/app/services/provider_headers.py`：

- 新增 `APP_ID = "zhifan"`、`USER_AGENT_HEADER`、`MAGPIE_SESSION_HEADER = "X-Magpie-Session"`；
- `app_user_agent()` → `zhifan/<version>`（版本读发布清单，缺失时仍叫 `zhifan/unknown`，每进程只算一次）；
- `gateway_session_for(conversation_id, fallback=…)` → 会话头取值：**有对话就用对话**，否则用调用方自己的 fallback（一次 run 的 id）；**故意没有进程级默认值**——那个 id 是给「按会话计费」的端点用的，拿去当会话会把互不相干的调用报成一个会话；
- `request_headers()` 新增 `session_fallback` 与 `user_agent=False` 两个参数，并合并这两个头（调用方已声明的照旧保留）。

`backend/app/services/agent/run_credential_delivery.py`：

- `dsh_provider_patch()` 新增**必填** `run_id`，并**总是**调用 `request_headers()`（此前只在有 `conversation_id` 时才调）；
- `user_agent=False`：DSH 会把声明的 `user-agent` 剔除，写进去只是一行运行时不会发的文本；身份在这条路上由 `apiKeyEnv` 里的键承担；
- `PerRunRuntimeEnvironment.prepare()` 把 `run_id` 传进去，于是「没有对话的 run」也以自己的 `zhifan-<run_id>` 作为一个会话，而不是每轮一个。

没有新增会话事实源：用的就是现有 `conversation_id`（学习线程的 `conversation-<hex>`）与现有 run id。

## 6. 验证

### 6.1 机械门禁

```bash
bash scripts/verify.sh changed --base 261a7b22 --dry-run
# run_backend=true backend_scope=full reason=shared backend boundary changed
bash scripts/verify.sh --reuse-local changed --base 261a7b22
# 4568 passed, 34 skipped, exit 0  → PASS（log .logs/verify/changed-20261209-204112-kWktxS.log）
```

### 6.2 真机流程（真实模型，真实 DSH）

```bash
bash scripts/backend-python.sh "$PWD/scripts/verify-real-flow.py" \
  --api-key magpie-zhifan --base-url "http://192.168.208.1:3425/wsl-***/v1" \
  --model opencode-go/deepseek-v4.1-flash
```

- 改动前（零代码，身份已对、会话未归并）：11 passed / 0 failed。
- 改动后：11 passed / 0 failed，`coach` 三行、`explainer`、`pack` 全 PASS。

### 6.3 会话归并、Skill、工具调用、取消

同一线程 `thread-2ec47cb8…`，先跑一次完整驱动，再手动补两条教练追问：

```
20:46:20 zhifan sess=conversation-6689da… in=4684 stop=tool_calls   (教练第 1 轮)
20:46:25 zhifan sess=conversation-6689da… in=707  stop=tool_calls
20:46:41 zhifan sess=conversation-6689da… in=2496 stop=stop
20:46:50 zhifan sess=-                  in=1816            (讲解工件，无对话)
20:47:54 zhifan sess=conversation-6689da… in=676             (练习包)
20:49:13 zhifan sess=conversation-6689da… in=1552 stop=tool_calls  (教练第 2 次 run)
20:49:36 zhifan sess=conversation-6689da… in=2109 stop=tool_calls
20:49:55 zhifan sess=conversation-6689da… in=2414 stop=stop
20:50:22 zhifan sess=conversation-6689da… in=1884 stop=tool_calls  (教练第 3 次 run)
20:50:56 zhifan sess=conversation-6689da… in=2484 stop=tool_calls
20:51:05 zhifan sess=conversation-6689da… in=1931 stop=stop
20:52:14 zhifan sess=conversation-6689da… in=0   status=499        (取消)
```

该 run 的事件流（`GET /api/agent/runs/run_dd83380f…/events`）：

- **Skill 调用**：`tool_proposed {"tool":"skill","arguments":{"name":"guided-explanation"}}` → `tool_result <skill_content name="guided-explanation">…`；
- **业务工具调用**：`tool_proposed {"tool":"artifact.create", …component:"comparison"…}` → `tool_result {"tool":"artifact.create",…}` → `artifact_ready`；
- 另有 3 条 `usage`、1 条 `text_delta`、1 条 `terminal`（streaming 有实际增量，Magpie 侧同步记录了 `ttft_ms`）。

取消：`POST /api/agent/runs/{id}/cancel` → 知返 `state=cancelled finishReason=cancelled`；Magpie 侧同一会话里一条 `status=499`、`ms=3504` 的记录。取消没有被记成成功，也没有污染会话。

### 6.4 非知返的独立 DSH

`usage.jsonl` 12-08 起 `agent=dsh` 共 80 条（12-08 15:36 起，全部来自本机独立 DSH 使用），改动后仍是 `dsh`；Context 页 `DeepSeek Harness` 卡片保持 4 个请求 · 2 个会话 / 87 分，未被并入 `zhifan`。

## 7. 基线（Context 页面实际读数，`今天`，2026-12-09 21:00）

| Agent | 请求 | 会话 | 总分 | 缓存 | 起步轻 | 增速 | 可靠性 | 典型/最大/起步 | 每次增长 | 缓存命中 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **zhifan** | 23 | 11 | **88 优秀** | 23/35 | 25/25 | 20/20 | 20/20 | 5.3K / 9K / 3.5K | +2.1K | 60.28% |
| DeepSeek Harness | 4 | 2 | 87 优秀 | 22/35 | 25/25 | 20/20 | 20/20 | 5.7K / 7.8K / 3.5K | +2.1K | 56.16% |
| 脚本（python-httpx） | 5 | 4 | 48 待改进 | 0/35 | 25/25 | 20/20 | 3/20 | 37 / 839 / 0 | — | — |
| Pi | 1779 | 12 | 100 | 35/35 | 25/25 | 20/20 | 20/20 | 152K / 270K / 26.7K | +768 | 98.78% |
| Alma | 15 | 3 | 95 | 30/35 | 25/25 | 20/20 | 20/20 | 22.4K / 24.3K / 18.7K | +868 | 77.91% |

`zhifan` 提示词构成：系统提示词 32% · 工具 13% · **技能 2%** · 记忆 2% · 工具结果 8% · 会话内容 42%。窗口 1M，标签：起步轻、稳定。

Requests 明细（`/v1/magpie/usage/requests`，今天）：`zhifan` 24 行 = 23×`200` + 1×`499`；`/v1/chat/completions` 一条路径。连接探针走 `GET /v1/models`，**不进** Requests 明细（Magpie 只为 `chat/completions` 这类模型调用记行），这一点与「探针不算请求」的预期一致。

## 8. 未覆盖与限制

1. **本次基线未按 6 个场景分开统计**（自由学习 / 教材陪学 / 连续多轮 / 教学 Skill / 工件生成 / 工具调用）。Context 页是「按 agent、按时间窗」聚合的，一个场景一份基线需要每场景一次独立时间窗，本次只做到「按线程/会话」可分辨：`conversation-6689da…` 是教材陪学 + 多轮 + Skill + 工件 + 工具调用的合成样本。
2. **会话数 11 > 应有的会话数**：改动前的请求无会话头（各算一个），`explainer` 这类没有 `conversation_id` 的直连调用仍不发会话头（Magpie 用提示词开场哈希自己归并）。要更干净可以把这两类调用也接入会话，但那会新增会话事实源，超出本次范围。
3. **Windows 桌面路径只按地址语义验证过**：loopback + `magpie-zhifan` 是 Magpie 的明文规则（`lan.go` `local()` 与 `agentOf`），本次真机流程跑在 WSL + `/wsl-***/v1`，没有重新打包桌面件。
4. **真·远程 Magpie（另一台机器）**：那里必须用已启用的网关键，`magpie-zhifan` 会被拒（实测 401）；此时直连调用靠 `User-Agent: zhifan/<version>` 仍能归入 `zhifan`，但教练（DSH）无法改名——这需要 Magpie 侧给知返一个 adapter 行，不在本次范围。
5. 本报告不含任何凭据；WSL 键、网关键在文中一律 `***`。
