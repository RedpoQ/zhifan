# DSH Learning Agent Profile 的 Cordis 实验

[#190](https://github.com/RedpoQ/zhifan-learning/issues/190) 验证 [#142](https://github.com/RedpoQ/zhifan-learning/issues/142) 的扩展机制。产品 `DshRuntime` 接线结果见 [DSH_LEARNING_PROFILE_PRODUCT_INTEGRATION.md](DSH_LEARNING_PROFILE_PRODUCT_INTEGRATION.md)，MCP 领域工具接入见 [DSH_MCP_DOMAIN_TOOLS_INTEGRATION.md](DSH_MCP_DOMAIN_TOOLS_INTEGRATION.md)。行为合同是通过 SDK 驱动锁定版 DSH，在模型收到首个请求前应用 Agent 作用域内的教学段落和上下文，通过原生工具按需加载一份合成教学 Skill，并在取消或移除扩展时观测执行结果。实验 fixture 与公共装配和 MCP 实验分开。完整断言见 [回归入口](../../backend/tests/test_dsh_learning_profile_experiment.py)。

## 实验条件

- 知返基线 `961812afd1b21f3c2eb6d3632ee5b6f0f0b01420`。DSH 使用官方 npm `@deepseek-ai/dsh@0.2.1-rc.5`，上游 tag 指向 `b830ec950faba0a46dda564be3e2d854afed94f1`。实际 `dsh --version` 输出 `0.2.1-rc.5`，`--dump-default-config` 的 100 个 ID 与知返锁定清单一致。Linux x86_64，Node `v24.22.3`，Python `3.12.14`。
- npm 版运行真实 DSH SDK 和 Agent Loop，使用 Node 启动。该版本的 PyPI 单文件 carrier 未发布，本报告的数据适用于 npm 载体。运行时只写实验 worktree 的 `.logs/`，使用独立 `HOME`、`DSH_HOME` 和工作目录。运行命名空间只有 `lo`，模型地址是动态端口上的 `127.0.0.1`。输入和凭据值均为合成测试值。
- 三个场景复用产品生成的收敛和 persona Patch。扩展场景叠加一个 `.mjs` fixture，关闭 `skill-office`、文件 Skill 的默认根与监听，允许 `tool-skill` 加载唯一发布目录，并设置 `session-log-deepseek.enabled: false`。现有 18 个禁用行中，只有 `tool-skill` 在该场景被临时打开。激活失败场景加入同一个 fixture 的故障配置。回滚场景重新启动并去掉实验 Patch。
- npm `package-lock.json` 的 SHA-256 为 `6a56d26632f96f8b6259705315f744db5f662da5c240825e518b52e3f17d2ee0`。实际 CLI 入口 `lib/bin.js` 的 SHA-256 为 `80112efe368efb1a39720c7ada0af00442e5131fb2744edaaff8a3e8bb499e6f`。[官方 tag](https://github.com/deepseek-ai/deepseek-harness/tree/dsh-v0.2.1-rc.5) · [官方 npm 版本](https://www.npmjs.com/package/@deepseek-ai/dsh/v/0.2.1-rc.5)

## 真实运行证据

`run-03` 的实验用例通过，pytest 报告 `1 passed in 5.87s`。模型端点收到 **5 个** `POST /v1/messages`，扩展场景 4 个，回滚 1 个。原始材料在 worktree 的 `.logs/cordis-profile/run-03/`。每个场景留存 SDK `rpc.jsonl` 和进程 `stderr.log`，请求场景另有 `provider.jsonl`，扩展场景另有 `plugin.jsonl`。只抓合成数据的 HTTP 正文，省去请求头。

| 验证 | 状态 | 观测 |
| --- | --- | --- |
| `agent/created`、`agent/pre-step` 和 Prompt 时序 | PASS | A 的首个请求在 `system` 有 `ZHIFAN_SYSTEM_A`，用户内容中有一份 `ZHIFAN_CONTEXT_A`，以及 `pre-step` 加入的 `ZHIFAN_PRE_STEP_A`。SDK 的 `user/message` 为上下文记录了 `runtime-context` 来源。Plugin 观察到的直接用户消息 ID 与 SDK 收据相同。 |
| 原生 Skills 与作用域 | PASS | A 首个请求列出 `zhifan-retrieval-probe` 的目录说明，首次 `skill` 调用前没有正文，下一步模型请求收到正文。cwd 和 home 各自的合成外部探针 Skill 都没进入目录。B 和 A 共用一个 DSH 进程，B 可见同一受控 Skill 目录，但模型请求看不到 A 的系统段落、上下文、输入和已加载的 Skill 正文。A 的 scoped pre-step 也没有收到 B 的事件。 |
| 已提交事件顺序 | PASS | A 的正常 turn 依次记录 `turn/start`（4）、`step/start`（6）、`tool/call`（15）、`tool/result`（16）、第二步 `step/start`（18）、最终 `assistant/message`（19）、`turn/end completed`（21）。事件 `seq` 严格递增。调用和结果对齐 `call_probe_skill`，`session/wait` 响应前收到该 turn 的已提交事件。 |
| 取消 | PASS | 本地 Provider 已发送首个文本片段并保持流打开，实验发出 SDK `shutdown`。A 的本步 `AbortSignal` 只触发一次，进程以 0 退出。该片段未出现在已提交的 `assistant/message`，取消 turn 的 `turn/end` 也未出现在 SDK stdout。这个结果覆盖整个 SDK 进程关闭。 |
| Plugin 激活失败 | PASS | `apply()` 主动抛出 `deliberate activation failure`。DSH 将原因写入 stderr，同时仍返回成功的 `initialize`。实验的必需能力检查在发 prompt 前发现缺少激活记录，该场景产生零个模型请求。 |
| 回滚 | PASS | 去掉实验 Patch 后，`--dump-config` 回到 100 个锁定 ID 和 18 个禁用行。重新发起的 turn 成功结束。模型请求没有工具、实验 Prompt 标记或实验 Skill。 |

### 实际请求字段

| 场景 | 请求工具名 | `dsh_session_log` | `dsh_plugin_packages` | A 的上下文出现次数 |
| --- | --- | --- | --- | --- |
| A 加载前 | `skill` | 无 | 有 | 1 |
| A 加载后 | `skill` | 无 | 有 | 1 |
| B 普通 turn | `skill` | 无 | 有 | 0 |
| A 被取消的 turn | `skill` | 无 | 有 | 1 |
| 回滚 | 空 | 有 | 有 | 0 |

所有进程都设置了现有的 `DSH_TELEMETRY_DISABLED=1`。回滚请求仍携带 `dsh_session_log`，实验组通过关闭对应请求扩展移除了该字段。`dsh_plugin_packages` 由另一模块贡献，两个组合都实际发送了它。模型请求还包含 DSH 默认注入的工作目录和权限说明。需要在集成裁决中明确允许的请求字段和上下文范围。[会话日志扩展源码](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.1-rc.5/packages/session/session-log-deepseek/src/index.ts#L181-L199)

### 失败经过与边界

- `run-01` 的假模型端点按 OpenAI Chat Completions 编写。锁定版的 `deepseek-official` 实际发 `POST /v1/messages`，因此收到 `HTTP_422`，没有 `tool/call`。fixture 改为 Messages API SSE，并增加对最终 assistant 文本和 `turn/end completed` 的断言。`run-02` 和 `run-03` 通过。
- 可复用原生技能目录、加载工具、Agent 作用域、系统段落和用户上下文注入、提交事件及 SDK 关闭。最小 Plugin 只注册作用域内的段落与 hook。技能发现、日志字段和启停均由 Patch 配置。
- `initialize` 对可选 Plugin 的失败仍可成功。集成若依赖 Plugin，需要独立就绪判据。SDK 关闭期间已观察到取消信号和进程退出，调用方仍需自己保证产品 run 终态。现有产品取消入口、Native、MCP、真实模型输出质量、Windows 和单文件载体均为 `NOT RUN`，本实验直接驱动 SDK。独立领域读取与教学事件到正式学习证据的映射也属于后续集成验收。
- 实验未增加业务状态、API、SQL、领域规则或跨资源事务。测试只读取产品补丁生成逻辑和模块清单，运行时文件留在本次实验目录。架构门禁基线未改。

## 复跑

在候选 worktree 根目录运行。依赖既有 `backend/.venv`、可用的 Node 和 Linux 用户网络命名空间。npm 命令只把官方实验运行时放入 `.logs/`。

```bash
mkdir -p .logs/cordis-profile/npm
npm --prefix "$PWD/.logs/cordis-profile/npm" \
    --cache "$PWD/.logs/cordis-profile/npm-cache" \
    --registry https://registry.npmjs.org install --ignore-scripts --no-audit \
    --no-fund --save-exact @deepseek-ai/dsh@0.2.1-rc.5
unshare -Urn bash -c '
  ip link set lo up && ip -brief address &&
  ZHIFAN_EXPERIMENT_DSH="$PWD/.logs/cordis-profile/npm/node_modules/.bin/dsh" \
  ZHIFAN_EXPERIMENT_OUTPUT="$PWD/.logs/cordis-profile/replay-01" \
  bash scripts/backend-python.sh -m pytest -o addopts= -vv \
    tests/test_dsh_learning_profile_experiment.py
'
bash scripts/verify.sh changed --base 961812af --dry-run
bash scripts/verify.sh changed --base 961812af
```

每次运行使用新的 `ZHIFAN_EXPERIMENT_OUTPUT`。普通 pytest 缺省跳过真实 DSH 实验，避免 CI 隐式下载或启动外部运行时。

交付验证的 dry-run 选择文档检查、本实验 pytest 和四个架构门禁文件。常规验证 PASS，`85 passed, 1 skipped`，其中真实 DSH 用例由上方独立命令实跑通过。前端与 Tauri 不在改动面内。
