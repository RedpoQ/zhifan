# ADR：Agent 运行时装配与凭据送达

- **状态：已实施（ACCEPTED）**
- 日期：2026-11-13
- 分支：`feat/agent-runtime-assembly-20261113`
- 范围：`backend/app/services/agent/{runtime_assembly,run_credential_delivery,dsh_runtime,runtime_adapter,provider_service}.py`、
  `backend/app/main.py` 装配钩子、`backend/tests/`、本文与 `docs/CURRENT_PRODUCT_SCOPE.md` 的一段现状描述。
  真实网关的开发环境验收脚本随本地验证记录保存。
- 不受本文影响：任务 A 的 `ADR-provider-config-source-of-truth.md`（其状态与索引由任务 A 负责）；
  `R1-005`/`R1-014` 仍为 `BLOCKED`

---

## 1. 决策

### 1.1 启动期装配，装配失败不阻塞启动

后端启动时由 `main.init_app_state()` 追加的钩子调用
`runtime_assembly.register_persisted_runtime(...)`，把 DSH 适配器注册到既有的
`ConfigurableRuntimeProvider`。装配是 provider 无关的：每次 run 的 provider、模型、
endpoint、protocol 与凭据都来自该 run 的 `RuntimeConfigSnapshot`，因此设置页新增/修改
provider **不需要重启**。

装配失败（没有二进制、目录不可写、静态收敛 patch 写不出）只记一条 warning 并保持
runtime 注册表为空；`GET /api/agent/capability` 如实返回 `runtime_ready=false` /
`reason=no_runtime`，`POST /api/agent/runs` 返回 503 `no_runtime`，启动本身不受影响。

装配在**后台线程**执行（#274）：探针要 spawn 锁定版 DSH 最多三次（Windows 实测
505–532 ms），而它只决定 Agent 能不能跑，不决定资料、笔记与复习是否就绪。装配期间
`capability` 返回 `runtime_state=assembling`，装配结束后重读可得到 `ready` 或
`unavailable`。业务就绪无需等待装配，既有 `reason` 词表继续用于阻塞原因。

**开关**：`ZHIFAN_DSH_BIN` 指向可执行的 `dsh`；未设置时尝试
`deepseek_harness_runtime.resolve_bundled_launch_args()`（即 `deepseek-harness-runtime-bin`
包）。两者都没有 = 产品默认 `no_runtime`。

**回滚**：清除 `ZHIFAN_DSH_BIN`（且不安装 runtime 包），或 `git revert` 装配提交。
没有迁移、schema 或数据格式变化。

### 1.2 静态收敛 patch 是硬前置

DSH `sdk` profile 默认带 shell / 文件系统 / 网络 / 子代理 / 工作流 / todo / goal 等
模型工具（`dsh --profile sdk --dump-default-config` 可枚举），并会把工作目录里的
`AGENTS.md` 注入 system prompt 发往 provider。本产品阶段的 Agent 是**只读对话**，
不接受运行时自己执行工具（写操作必须走 `ActionDispatcher` 的 propose→confirm），
也不把仓库说明文件送给模型，因此装配必须写一份静态收敛 patch：

- `runtime_assembly.convergence_patch_text()` 显式禁用
  `CONVERGENCE_DISABLED_MODULES` 中的每一个模块（含 `tool-bash`/`tool-fs`/`tool-web`/
  `tool-subagent*`/`tool-workflow`/`tool-todo`/`tool-goal`/`plan-mode`/
  `agent-instructions` 等）；
- `DshRuntimeConfig` 在 `run_preparation` 存在但 `patches` 为空时抛 `ValueError`——
  生产运行时不能靠“忘记传 patch”退回默认工具名册；
- patch 写失败时装配返回 `False`（诚实 `no_runtime`），不装配一个带 shell 的运行时。

**工作台 MCP（`mcp-zhifan`）本阶段不接**：产品侧 MCP server 尚不存在（仓库只有
`backend/scripts/trial_mcp_server.py`）。Agent 当前不具备工作台工具，这是下一阶段的
明确依赖。

验证方式（验收脚本每次真实执行并断言）：用一个本地 OpenAI 兼容 endpoint 截获 DSH 的
真实 provider 请求，断言 `tools == []`、请求体不含 `AGENTS.md`、system prompt 只剩产品
persona 与运行时上下文。

### 1.3 凭据：每次 run 独立、只给子进程、不在任何可枚举位置

`credential_ref`（`secret:agent/<provider_id>`）在每次 run 开始时由适配层解析：

- 每 run 一个 `<data>/agent-runtime/run-config/<run_id>/`（`0700`）和
  `provider.patch.yml`（`0600`），写入方式为同目录 staging → `os.replace`；run 终态、
  cancel、close、spawn/handshake 失败都会删除；
- patch 只写环境变量**名**（含 run id），secret 只通过 `env=` 交给 DSH 子进程；
  父进程 `os.environ` 不注入，argv 不含值；子进程 env 是固定白名单
  `{DSH_HOME, DSH_TELEMETRY_DISABLED} ∪ preparation.env`；
- 适配层把本次凭据值作为 redaction 集合交给运行时；stderr 尾巴、诊断、JSON-RPC
  错误、终态 `errorMessage`、日志在出口前统一替换为 `***`（截断不算脱敏）；
- 启动时清理超过 24h 的残留 run 目录（崩溃兜底）。

### 1.4 无凭据 provider 与不匹配 target

依据 `m0015` 与 `ProviderRequest` 的既有契约，`credential_ref` 为 NULL 是合法的
“本地网关不需要 key”状态：

- NULL → 不读取凭据、不把任何值放进子进程 env，run 正常进行；
- 引用存在但文件不可读 → `no_credential`（`MISSING_CREDENTIAL`）；
- 引用指向别的 provider → `credential_ref_mismatch`（`CREDENTIAL_REF_MISMATCH`）；
- 凭据 target 与当前 `baseUrl` 不匹配 → `credential_target_mismatch`
  （`CREDENTIAL_TARGET_MISMATCH`），旧 key 不发送、不尝试空 key。

**已知运行时约束（偏差记录）**：DSH（pi-ai 0.2.1rc2）没有真正的“无认证头”模式。
其 `assertRequestAuth` 要求 API key 或 `authorization`/`x-api-key`/
`cf-aig-authorization` 之一非空，且 `llm-pi-ai` 在没有 `apiKeyEnv` 时回落到 pi-ai
自己的环境发现。因此 keyless provider 的 per-run patch 携带常量占位头
`authorization: none`：它不是用户凭据、不是空 key，也不会随 provider 变化。同一个值由
`provider_headers.keyless_auth_headers()` 给出，设置页连接探测也必须用它，否则「测试连接通过」
与「侧栏 401」会并存（#695）。直连模型调用不在这个值上：它发 `Bearer <占位符>`，是 #695 之前
就可用、本次刻意不动的一条路径（把它改成裸占位头会让接受无认证头、拒绝占位头的网关退化）。
要做到字面意义的“完全不发送认证头”，需要运行时侧支持或更换适配层；本文档记录该限制，产品
需在下一阶段决定。

### 1.5 DSH home 与隐私

`<data>/agent-runtime/dsh-homes/<run_id>` 是 `0700` 的 per-run 目录，含会话记录
（用户输入与模型输出）。默认在 run 终态后删除（`keep_home=False`，仅排障时显式保留）；
崩溃残留由启动期 `>24h` 清理兜底。`~/.dsh` 从不读写。

### 1.6 protocol 进入快照并显式映射

`RuntimeConfigSnapshot.protocol` 与 `ProviderProfile.snapshot()` 同步。适配层用
`DSH_API_BY_PROTOCOL` 显式映射：`openai-compatible`/`dsh-adapter` → `openai-completions`；
其他值在 run 启动时以 `MODEL_CAPABILITY_UNSUPPORTED` 明确失败，不静默抹平。
版本兼容性不在此处协商（见 §2）。

---

## 2. 未解决 / 已知限制

1. **二进制未打包**：`deepseek-harness-runtime-bin` 不在 `backend/pyproject.toml` 依赖中，
   所以默认产品状态是 `no_runtime`；只有显式安装/指定 `ZHIFAN_DSH_BIN` 才装配。这是
   当前阶段的有意约束（不新增 302 MiB 依赖），不是遗漏。
2. **DSH 版本未强制**：装配只校验“存在且可执行”；版本不匹配会在 run 的
   initialize/handshake 阶段以 `PROVIDER_UNAVAILABLE` 暴露。后续应加版本探测/白名单。
3. **Windows**：`chmod 0600/0700` 在 Windows 只影响只读位，凭据文件的实际保护来自
   `secret_store` 的 DPAPI；`os.access(X_OK)` 在 Windows 对已存在文件近乎恒真。真实
   Windows 桌面验收尚未执行。
4. **capability 判据属于任务 A**：`/api/agent/capability` 的 `credential_configured`
   由任务 A 改为 provider 侧判定；本任务不改 `api/agent.py`。keyless provider 在
   capability 中仍会显示为“未配置凭据”，而 run 实际可跑——这是已知的判据不一致，
   需任务 A/产品统一“无凭据是否算就绪”。
5. **静态工具清单需随 DSH 升级复审**：`CONVERGENCE_DISABLED_MODULES` 是从
   `--dump-default-config` 得出的显式列表；新版本新增工具必须补入，否则会重新打开。
6. **并发的真实压力**：单元测试覆盖两线程同时 `start()`；未做多 run 长时间并发压测。
