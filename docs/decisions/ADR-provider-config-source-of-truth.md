# ADR：Agent Provider 配置的单一事实源与「当前使用 provider」

- **状态：已接受（ACCEPTED）**，产品负责人 2026-11-13 批准（基线 `735f1495` 已合入本 ADR）
- 日期：2026-11-13
- 方案：**A（`agent_providers` 为唯一事实源）**，按 **A2 分两阶段**执行
- **实施状态：第一阶段已完成，第二阶段未开始。** 第一阶段（后端配置统一）落在
  `m0016_agent_settings` / `AgentSettingsService` / `ProviderConfigService` 的凭据判据 /
  启动期一次性迁移 / `/api/desktop/config*` 兼容降级，见下节「实施记录」。
  第二阶段（题目生成 / AI 回忆 / 资料问答切统一 provider 路由）仍待实施。
- 不受本文影响：`R1-005`（ReviewTask 双形状）、`R1-014`（failed 资料是否接管会话）仍为
  `BLOCKED`，本文不对它们作任何表述

> 本文正文是**草案时期的原文**：其中「本文不实施」「待产品决策」以及 §8 的待决问句保留为当时的
> 论证记录。以「实施记录」与本仓库代码为准，不要照 §8 的问句再决定一次。

## 实施记录（第一阶段，2026-11-13）

| ADR 条目 | 落点 |
| --- | --- |
| §4.2 单行 `agent_settings`（`active_provider_id` + 迁移标记，外键 `ON DELETE SET NULL`） | `backend/app/storage/migrations/m0016_agent_settings.py` |
| §4.2 选中规则（active → 唯一候选 → 明确拒绝，不按 id 顺序） | `app/services/agent/settings_service.py::resolve_selection`；`POST /agent/runs`、`GET /agent/capability` 共用 |
| §4.2/§4.3 唯一写入口 `PUT /agent/active-provider`；首个 provider 自动 active；删除由外键置空 | `app/api/agent.py`、`app/services/agent/provider_service.py::create` |
| §2.1 `credential_configured` 改由 provider 侧判定（含 §4.4 的 keyless 语义） | `app/api/agent.py::get_capability`、`app/services/agent/provider_service.py::authentication_ready`（`credential_readable` 仍是「存了且可读」的逐条事实） |
| §5.2 幂等（标记而非「表为空」）、映射、凭据复制与 target 重绑、不覆盖他人文件、同事务写行+标记 | `app/services/agent/legacy_provider_migration.py`；启动期唯一调用点 `app/main.py` desktop 分支 |
| §2.1/§8.5 `/api/desktop/config*` 降级：读投影、`409 llm_config_moved`、探针不持久化且默认目标为统一配置 | `app/api/desktop_config.py`、`app/services/desktop_llm_projection.py` |
| §8.1 范围选 A2 分两阶段 | 第一阶段完成；**第二阶段未做**：题目生成 / AI 回忆 / 资料问答仍经 `apply_saved_config_to_env()` 读旧 `llm`，见 `docs/DECISIONS.md` 同日条目 |
| §8.2–§8.11（其余 10 条） | 按 §8 括注的建议执行：id 用旧枚举、`models` 只放旧 model、`enabled=false` 不迁移、只复制不删除、已有 provider 时跳过、不新增 provider tag、`last_test_*` 不迁移、不导入 pi `models.json`、不做订阅/OAuth、不改所有权表 |

**已知遗留（不阻塞第一阶段，需第二阶段或另批处理）**：

1. 非 Agent LLM 链路（题目生成 / AI 回忆 / 资料问答）仍读旧 `llm`；在第二阶段完成前，
   设置页必须分别标注「Agent 使用」与「其他 AI 功能仍使用旧设置」（§2.1 A2 子选择的风险）。
2. `credential_ref` → runtime 的注入链路仍未验证（附录 B 第 1 条）：第一阶段只保证
   「配置事实一致」，不保证「真实 run 能用这把 Key」。
3. 前端那一半（`no_active_provider` 分支、设置页「设为当前」入口、类型更新）由并行前端切片交付；
   本阶段只保证后端契约稳定可消费。
4. `backend/app/services/desktop_config_service.py` 的旧写路径（`save_config` /
   `update_llm_config` / `begin_connection_test` / `save_test_result`）已无请求路径可达，
   计划在第二阶段随旧链删除。
5. `agent_settings` 未登记进 `ARCHITECTURE_CONTRACT.md` 的所有权表（§6.7 决定不改该表），
   所有权目前只写在模块 docstring 与本节。

本文的每一条现状描述都尽量落到 `文件:行号`。**没有**在本仓库核实的内容显式标
【本仓库未核实】；只根据代码推断、但没有运行验证的行为也同样标注。

---

## 1. 问题陈述

### 1.1 两条事实源分别是什么、谁在写、谁在读

「Agent 已配置」今天不是一件事，而是两条互不相认的链：

| | 旧链：desktop LLM 配置 | 新链：Agent Provider 配置 |
| --- | --- | --- |
| 载体 | `~/.zhifan/config.json` 的 `llm` 段（`desktop_config_service.py:34-35`） + `~/.zhifan/secrets.json`（`:168-171`） | `agent_providers` 表（`m0015_agent_providers.py:45-58`） + `~/.zhifan/agent-providers/<provider_id>.json`（`provider_service.py:694-704`） |
| 写入口 | `PUT /api/desktop/config`、`PUT /api/desktop/config/llm`（`api/desktop_config.py:27,38`） → `save_config`（`desktop_config_service.py:449-490`，凭据落 `secrets.json`，`config.json` 里 `api_key` 被清空，`:212-216`） | `/api/agent/providers` 的 create/update/delete（`api/agent.py:527-577`） → `ProviderConfigService`（`provider_service.py:399,450,497`） |
| Agent 跑一次时读谁 | **不读** | `build_services` 构造 `ProviderConfigService` 并 `sync_registry()`（`wiring.py:89-101`）→ `ProviderProfileRegistry`（`usage_service.py:179-234`）→ `/agent/runs` 取 profile（`api/agent.py:368-383`） |
| 「已配置」判据 | `GET /agent/capability` 的 `credential_configured` 读它（`api/agent.py:702-705`），实现是 `build_config_status(...).configured == bool(llm.api_key)`（`desktop_config_service.py:528-549`） | `profile_ready` 只表示 registry 非空（`api/agent.py:702`）；**不检查该 profile 是否有可读凭据** |
| 「测试连接」结果 | 写入 `llm.last_test_success` / `last_test_message`（`desktop_config_service.py:533-548`），持久化在 `config.json` | 探测是无状态的，不写回任何「已测试」标记（`provider_service.py:598-640`） |
| 能表示几个 provider | 一个对象；provider 被枚举限死为 `deepseek`/`mimo`（`models/desktop_config.py:18`、`desktop_config_service.py:50-63,93-96`） | N 行；`base_url` 无唯一约束，同一家可建多条（`m0015:45-58`） |
| 同一家多把 key | 不可能：一个 target 一份 secret（`desktop_config_service.py:168-171`） | 可能：每个 `provider_id` 一份凭据文件（`provider_service.py:694-704`） |

### 1.2 用户可见的症状

以下症状按「哪条链在说真话」排列。**注意一个会掩盖症状的现状**：默认启动没有装配任何
runtime（`main.py:104-112` 只 `build_services`，没注册 runtime；`wiring.py:139` 默认
`ConfigurableRuntimeProvider()` 为空），所以 `capability` 当前在真实产品里最先返回
`no_runtime`（`api/agent.py:707-713`）。一旦 runtime 被装配（DSH trial / 后续版本），
下面第 1、2 条就会直接暴露；在此之前，设置页与实际保存位置的分裂已经存在，只是被
「运行时未装配」挡在前面。

1. **设置页说「已配置/连接成功」，Agent 说「没有模型路由」。**
   旧卡保存成功只写旧链（`desktop_config_service.py:449-490`）；provider 表仍为空，
   `profile_ready=false`（`api/agent.py:702`），`AgentDock` 渲染 `no-profile`
   （`AgentDock.tsx:124-132,210-218`）。用户看到的两句话都「没错」，但说的不是同一件事。

2. **provider 列表里已有 Key，Agent 仍说「凭证未配置」。**
   反向也成立：通过 `/api/agent/providers` 建的 provider 有凭据文件，但
   `credential_configured` 仍读旧 `config.json`（`api/agent.py:703-705`），于是
   `reason=no_credential`，`AgentDock` 让用户「去设置配置模型」
   （`AgentDock.tsx:220-228`），而设置页的新列表里 Key 明明在。

3. **旧配置中的 Key 在新 provider 列表里看不见。**
   旧链的 Key 存在 `~/.zhifan/secrets.json`，target 是 `{provider: deepseek|mimo, base_url}`
   （`desktop_config_service.py:168-171`）；新链按 `provider_id` 读
   `~/.zhifan/agent-providers/<id>.json`，target 是 `{provider: <id>, base_url}`
   （`provider_service.py:694-710`）。两个文件、两个 target 命名空间，互不识别。
   即使前端切到 `/api/agent/providers`，用户也必须重新输入 Key。

4. **删 provider 后旧配置仍说「已配置」。**
   `DELETE /agent/providers/{id}` 只删 provider 行、价格行和 provider 凭据文件
   （`api/agent.py:570-577`、`provider_service.py:497-511`），完全不触碰
   `config.json` / `secrets.json`。于是设置页旧卡仍显示 configured/connected，
   Agent 却已无 profile。

5. **「测试通过」不能证明 Agent 会用这把 Key。**
   旧卡的测试结果只写旧链（`desktop_config_service.py:533-548`）；新链的探测不持久化
   （`provider_service.py:598-640`）。两者可以指向不同的 `base_url` / Key / model，
   而 UI 都叫「测试连接」。另外，本仓库**未发现**把 `ProviderProfile.credential_ref`
   解析并注入 DSH runtime 的代码：`DshRuntime.start()` 只消费 `provider`、`model_id`、
   `max_output_tokens`（`dsh_runtime.py:884-911`），trial 用的是进程 env +
   `apiKeyEnv` patch（`backend/scripts/trial_dsh_real_run.py:144,177-183`）。
   **因此「provider 里存了 Key」与「真实 run 能用这把 Key」之间是否已经接通，本仓库未核实。**
   这一点不解决，「单一事实源」只能解决「哪一行算已配置」，不能保证「真能跑」。

6. **「当前用哪个 provider」不可解释。**
   不传 `profileId` 时取 `profiles[0]`（`api/agent.py:368-378`），而 registry 的
   `list()` 按 `profile_id` 字典序（`usage_service.py:214-215`）。两条 provider 并存时，
   实际选择取决于 id 的字母序，既不等于设置页选中的模型，也不等于最后一次测试的
   provider。前端当前正是**不传** `profileId`（`AgentDock.tsx:287`），所以多 provider
   一出现，用户无法解释也无法选择。

7. **能力端点的三个事实无法表达「选中的那个 provider 缺 Key」。**
   `profile_ready` 只看数量（`api/agent.py:702`）；`credential_configured` 只看旧链
   的全局布尔（`:703-705`）。「A 有 Key、B 没 Key、当前选中 B」这种合法状态，
   端点没有字段能说清。

### 1.3 为什么这不是「前端换个数据源」就能修

前端把设置页从 `/api/desktop/*` 切到 `/api/agent/providers` 只解决「看哪一行」，
不解决「谁算已配置」。只要 `GET /agent/capability` 还读旧链（`api/agent.py:703-705`），
两个数据源就会继续给出不同答案。而 `credential_configured` 是 `AgentDock` 的就绪判据
（`AgentDock.tsx:124-132`），所以这是**公共接口语义**变更，按 `AGENTS.md` §7 需要 ADR。

现状还被测试固化了：`backend/tests/test_agent_api.py:507-575` 用「desktop 配置里的 Key +
注入的 registry」组合断言三事实；改判据必然要改这批测试。这不是反对改，而是说明
「切换事实源」不是零成本。

### 1.4 旧链的第二个消费者（容易被漏掉）

旧 `llm` 段不只为 Agent 服务，它还被**非 Agent 的 LLM 链路**读取：

- `ai_learning_service._configured_client()` 直接读 `settings.CONFIG_FILE` 并取
  `config.llm.api_key/base_url/model`（`ai_learning_service.py:24-34`）；
- `apply_saved_config_to_env()` 把旧配置写入 `DEEPSEEK_*` / `ZHIFAN_LLM_*` 环境变量
  （`desktop_config_service.py:406-425`），`create_llm_client_from_env()` 从这些变量
  建客户端（`llm_client.py:164-185`），被题目生成（`question_service.py:384-386`）
  与资料问答（`api/documents.py:321`）使用。

所以「旧 desktop llm 之后不再读」若按字面执行，会连带切断题目生成 / AI 回忆 / 资料问答
的模型配置。**这不是 Agent 域内部的改动，必须显式列为选项的一部分**（见 §2.1 的 A1/A2）。

### 1.5 现有设计中应当保留的部分

无论选哪个方案，以下性质是对的，不应在实施时丢掉：

- provider 是**多行**的，`id` 是主键，`base_url` 不唯一（`m0015:45-58`）；
- 行里只存凭据**引用**，不存值（`provider_service.py:124-132`）；
- 凭据 target 绑定 `provider + base_url`，换地址后旧 Key 不会被静默发送
  （`provider_service.py:706-710`、`desktop_config_service.py:168-171` 的同一条原则）；
- 删除 provider 会按外键级联删除价格行（`m0015:75-77`）；
- 「没有凭据」是合法状态（本地网关），不是坏数据（`m0015:10-15`）；
- 重复 create 在写入前拒绝，且零副作用（`provider_service.py:399-412`，提交 `b3e7e0e8`）。

### 1.6 本草案要产品回答的那一个问题

**「Agent 已配置」和「设置页显示已配置」是否必须由同一行数据决定？**

拆成三个子问题：

1. 旧 `~/.zhifan/config.json` 的 llm 段，是**一次性迁移源**，还是长期并存的第二事实源？
2. 如果迁移，非 Agent 的 LLM 链路（§1.4）跟不跟着迁？不跟，就要接受「同一个设置页里
   有两套模型事实」。
3. 多 provider 并存时，「当前使用哪一个」是显式状态，还是继续由 id 字典序决定？

---

## 2. 选项对比

三个方案的差别只有一句话：**哪一份存储被允许继续定义「已配置」**。

### 2.1 方案 A：`agent_providers` 为唯一事实源，旧配置仅启动期一次性迁移

**做法**：`agent_providers` 成为 Agent runtime、能力端点、设置页共同读取的唯一存储。
启动期把旧 `llm` 段（含 `secrets.json` 里的 Key）一次性迁移成一条 provider，之后
Agent 侧不再读旧文件。旧文件保留但只读（作为回滚备份），不再被 Agent 判据使用。

这个方案有一个必须先定的**范围子选择**：

| 子选项 | 内容 | 后果 |
| --- | --- | --- |
| **A1：只切 Agent 面** | Agent/能力/设置页读 provider；旧 `llm` 继续喂题目生成、AI 回忆、资料问答（§1.4） | 本 ADR 的阻塞解除，但「同一个设置页」仍有两套模型事实；非 Agent 链路仍然「在旧卡里改 Key 才生效」 |
| **A2：全部切** | 非 Agent LLM 链路也改为读同一 provider 路由（或明确的同一凭据解析器），旧 `llm` 只作迁移源 | 真正的单一事实源；工作量更大，且要动 `llm_client` / `ai_learning_service` / 资料问答三个调用点 |

**要改的所有者 / 接口**：

- 所有权：`ProviderConfigService` 继续拥有 provider 行与 registry 投影
  （`wiring.py:89-101`），但「已配置」的判据从 `desktop_config_service` 移走；
  `api/agent.py:702-705` 改为由 provider 侧计算。
- `GET /agent/capability`：`credential_configured` 改为「当前可解析的 provider 有凭据引用，
  且引用文件存在」；新增可选的 `activeProviderId` / `selectionReady` 等字段（向后兼容，
  不改三个旧字段名）。
- `/api/desktop/config*`：`llm` 写接口降级为迁移期兼容；设置页不再把它当 Agent 事实。
- 启动期：在 `main.py` 的 desktop 分支（`:118-132`）之后增加一次性迁移；不放进任何
  请求路径，不在 GET 里写库（不变量 4）。
- A2 额外改：`ai_learning_service._configured_client()`（`ai_learning_service.py:24-34`）、
  `apply_saved_config_to_env()` 的消费者（`desktop_config_service.py:406-425`、
  `llm_client.py:164-185`、`question_service.py:384-386`、`api/documents.py:321`）。

**迁移方式**：见 §5。一句话：读旧文件 → 写 provider 凭据文件（staging → 原子命名）→
同一事务插入 provider 行 + 记迁移标记；旧文件不删不改。

**失败与回滚**：失败时无 provider 行、无标记，启动继续（能力端点诚实返回未配置），
下次启动重试。回滚 = 换回旧二进制；旧文件仍在，旧设置页仍显示原配置。详细边界见 §5.4。

**对用户已存数据的影响**：旧 Key 被**复制**一份到新 provider 的凭据文件；旧
`config.json` / `secrets.json` 不动。学习数据、复习数据、价格数据不受影响。
旧卡里的 `last_test_success` 没有等价列，迁移后「已测试」状态丢失（只是 UI 状态）。

**不可逆点**：数据层几乎为零（旧文件保留，provider 行可删）。真正的不可逆点是
**判据切换**：一旦 `credential_configured` 不再读旧链，用户就不能再靠旧卡让 Agent
「看起来已配置」。这是产品语义上的单向门，不是数据丢失。

**工作量级别**：中高。一次启动迁移 + capability 改判据 + 设置页切数据源 + active provider
（§4）+ 测试更新；A2 再加三个非 Agent 调用点。

### 2.2 方案 B：保留双源，capability 改为「任一源有凭据即已配置」

**做法**：`credential_configured = 旧链有 Key OR provider 表有凭据`。设置页继续可以
两处都写；运行时仍只读 provider 表。

**要改的所有者 / 接口**：只改 `api/agent.py:702-705` 一处判据；`desktop_config_service`
和 `ProviderConfigService` 的所有权不变。

**迁移方式**：零迁移。

**失败与回滚**：随时可回滚，零数据风险。

**对用户已存数据的影响**：无。

**不可逆点**：没有技术不可逆点，但有一个**长期语义债务**：OR 不是一个可解释的事实。

**为什么它会长期漂移**（这是不推荐的核心，不是「不够优雅」）：

- 「已配置」为真仍可能跑不起来：旧链有 Key、provider 表为空时，
  `credential_configured=true` 而 `profile_ready=false`（`api/agent.py:702-705`），
  Agent 仍报 `no_profile`。用户看到「已配置」却不能跑。
- 反向也不可解释：provider 有 Key、旧链为空时，OR 为真，但 `AgentDock` 的
  `readinessFrom` 仍先看 `profile_ready`，再看 `credential_configured`
  （`AgentDock.tsx:124-132`）；用户无法知道是哪条链满足了判据。
- 两把 Key / 两个 base_url 可以同时存在且不同（§1.1），OR 无法说明**哪一把**会被发送。
- 删除 provider 后旧链仍让 OR 为真（症状 4），于是「删除」在 UI 上永远删不干净。
- 两个测试状态、两个模型列表、两个 provider 枚举（`deepseek|mimo` vs 任意 id，
  `desktop_config_service.py:93-96` vs `api/agent.py:539-550`）会继续各自演进；
  每加一个功能（标签、active、用量归属、价格）都要在两处各做一次。
- 与 `ARCHITECTURE_CONTRACT.md` §5「同一业务规则不得复制」直接冲突。

**工作量级别**：低（当下）／高（长期，每次功能都要付第二遍）。

### 2.3 方案 C：以 desktop 配置为主，`agent_providers` 作为派生投影

**做法**：`config.json` 的 `llm` 段是唯一可写事实；启动或每次保存后，把 `llm` 投影成
`agent_providers` 里的一行（或按 provider 枚举投影成固定两行），runtime 继续读投影。

**要改的所有者 / 接口**：`desktop_config_service` 变成写主源；`ProviderConfigService`
降级为同步器；`/agent/providers` 的 CRUD 要么改成写 `config.json`，要么被禁用；
`/api/desktop/config*` 重新成为唯一写入口。

**迁移方式**：从现有 provider 表往 `config.json` 回填，或者直接丢弃表内容重建投影。

**失败与回滚**：投影失败会导致「设置显示 A、运行用 B」；回滚需要把表恢复到投影前，
而投影过程可能已经删过行。

**对用户已存数据的影响**：**破坏性**：

- 旧 `LLMProviderConfig` 只有一个 provider 对象（`models/desktop_config.py:15-24`），
  无法表示 N 个 provider；要表示就得把 `config.json` 扩展成列表 —— 那等于在 JSON 文件里
  重新实现一张表，失去事务、外键和 CHECK。
- `agent_model_prices` 以 `provider_id` 外键指向 provider 行（`m0015:66-77`，
  `ON DELETE CASCADE`）。投影如果删除/重建 provider 行，价格行会跟着级联删除；
  用量表里的 `provider_profile_id` 也会指向已不存在的 id。
- 凭据 target 命名空间不同（`{provider, base_url}` vs `{provider_id, base_url}`，
  §1.1）。投影时要么丢掉 provider 凭据文件，要么把两套 target 混用，破坏
  「换地址不静默发旧 Key」的保护（`provider_service.py:706-710`）。
- 同一家多把 Key（多行、不同 id、同 `base_url`）在单对象 `llm` 里没有位置；
  这正是用户「兼容很多 API Key」的目标，C 直接否决它。

**不可逆点**：一旦投影过程清理过 provider 行，价格与用量归属就无法还原；没有
「读旧列还原」的退路。回滚只能靠迁移前备份。

**工作量级别**：中（如果只支持一个 provider）／高且方向错误（如果要支持多 provider）。

### 2.4 方案 D：只加 `activeProviderId`，暂不统一事实源（过渡选项）

**做法**：保留双源，先修「用哪个」：新增 active provider，设置页分别显示
「旧配置状态」和「provider 列表状态」。

**代价**：症状 1–4 全部保留；用户仍会在同一页看到两句互相矛盾的话。它可以是 A 的
第一步，但**不能作为终点**。本文把它列出来，是为了避免「只做了 active 就以为问题解决了」。

### 2.5 对照表

| 维度 | A（A2 全切） | B 双源 OR | C desktop 为主 |
| --- | --- | --- | --- |
| 「已配置」是否单一判据 | **是** | 否（析取，不可解释） | 是，但事实只有一个 provider |
| 设置页与 runtime 是否同一行 | **是** | 否 | 是（投影行，但投影会漂移） |
| 多 provider / 多 Key | 保留 | 保留但显示分裂 | **破坏** |
| 凭据隔离（换地址不静默发旧 Key） | 保留 | 保留 | **破坏或需要重做** |
| 迁移成本 | 中高（一次启动迁移 + 三处非 Agent 调用） | 零 | 中高（投影 + JSON 扩展 + 价格/用量回填） |
| 不可逆点 | 判据切换（语义） | 无（但永久债务） | **价格/用量归属可能丢** |
| 回滚 | 旧文件在，换回旧二进制即可 | 随时 | 需迁移前备份 |
| 工作量级别 | 中高 | 低（当下） | 中高且方向与目标相反 |

---

## 3. 推荐

### 推荐：**方案 A**，并按 **A2（全部切）** 分两阶段落地

理由（按权重，不只说好处）：

1. **它是唯一让「已配置」与「将要用哪一行」变成同一个判据的选项。** B 的 OR 无法解释
   「哪把 Key 会被发送」，C 无法表达多 provider；而用户的原始需求正是「兼容很多 API Key」。
2. **它不触碰学习数据，也不改写历史事实。** 迁移只新增 provider 行和一份凭据副本；
   旧 `config.json` / `secrets.json` 保留。与 R1-005 那类「改写历史行」的迁移相比，
   这里的不可逆点小得多。
3. **机会成本最低。** B 当下最便宜，但 active provider、删除语义、用量归属、设置标签
   每一项都要在两条链上各做一次；C 会把价格行和用量归属置于级联删除风险之下。
   A 的一次性成本换来后面所有功能只维护一处。
4. **与现有设计一致。** provider 表、凭据引用、target 绑定、级联价格、多行并存
   已经是契约（§1.5）；A 是把能力端点和设置页接到这份契约上，不是另造一套。
5. **A2 而非 A1 才能兑现「设置统一」。** 如果只做 A1，用户在新 provider 列表里换了 Key，
   题目生成/AI 回忆仍读旧卡（§1.4），下一个 ADR 还得再回答一次「为什么两个地方都要配」。
   分两阶段是为了控制单次改动面，不是把 A1 当终态。

### 选择 A 的代价（不掩饰）

- 需要在启动期新增一次跨资源迁移，并新增一个幂等标记；标记放在哪里、什么时候算完成，
  都是新的设计点（§5.2）。
- `GET /agent/capability` 的语义变化会打破现有测试
  （`backend/tests/test_agent_api.py:507-575`），也会要求 `AgentDock` 增加
  `no_active_provider` 之类的分支（§4.3）。
- 非 Agent 链路（A2）要改三个调用点，且它们今天依赖进程环境变量
  （`desktop_config_service.py:406-425`），改成按 provider 解析凭据会触及启动顺序。
- **一个前置缺口**：本仓库未发现 `credential_ref` → DSH runtime 的实际注入路径
  （§1.2 第 5 条）。如果这一环还没接通，A 只能保证「配置事实一致」，不能保证
  「run 真能用这把 Key」。建议在实施 A 之前先用一次真实 run 验证这一环；否则
  「已配置」会再次变成一句不能兑现的承诺。

### 什么情况下应改选

- 如果产品决定未来 6 个月只支持**一个** provider、一个 Key，C 的简单性才可能压过它的
  数据风险；但那样就不该保留 `/agent/providers` 的多行 CRUD。
- 如果 A2 的非 Agent 迁移被判定超出本阶段，则选 **A1 作为明确过渡**，并在
  `DECISIONS.md` 里写清「题目生成/AI 回忆仍读旧设置」的债务与到期条件；不要用 B
  的 OR 来假装统一。

---

## 4. 「当前使用哪个 provider」的设计

### 4.1 三个选项

| 选项 | 做法 | 优点 | 代价 |
| --- | --- | --- | --- |
| **D1：显式 `activeProviderId`** | 全局持久化一个选中的 provider；设置页显示「Agent 当前使用」；`/agent/runs` 不传 `profileId` 时用它 | 可解释、可选择、可显示；删除时有明确语义 | 新增持久化位置与一次迁移；需要定义默认值与删除回退 |
| D2：继续 `profiles[0]` | 保持现状（`api/agent.py:368-378`、`usage_service.py:214-215`） | 零改动 | 多 provider 时按 id 字典序，用户无法解释；增删/改名会改变路由；与设置页选中项无关 |
| D3：每次 run 必须传 `profileId` | 去掉默认分支，缺失即 422/409 | 最显式；调用方必须自己决定 | 破坏所有现有调用方：前端 `AgentDock.tsx:287` 不传，多个后端测试不传；UI 每次都要带 id；不适合「一个输入框直接发」的常驻面板 |

**推荐 D1**，并保留 `profileId` 作为**显式覆盖**（脚本/桌面/测试可以指定某一次 run 用哪个），
但覆盖不改变全局 active。

### 4.2 `activeProviderId` 存在哪、默认值、删除处理

**存在哪**：不要放回 `config.json`（那会重新制造第二事实源）。推荐新增一张单行设置表
（新迁移 `m0016`，本文不实施）：

```text
agent_settings(
  id TEXT PRIMARY KEY CHECK(id = 'agent'),
  active_provider_id TEXT NULL,
  legacy_desktop_llm_migrated_at TEXT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(active_provider_id) REFERENCES agent_providers(id)
    ON DELETE SET NULL ON UPDATE RESTRICT
)
```

理由：

- 单行表把「全局选中」与「N 个 provider」分开，不引入 `is_active` 部分唯一索引的并发写；
- `ON DELETE SET NULL` 让删除 provider 自动清空选中，不会留下悬空 id；
- 同一张表顺带放迁移幂等标记（§5.2），避免再造第二个元数据位置；
- 连接层已启用 `PRAGMA foreign_keys = ON`（`database.py:292,478`），外键可用。

**默认值**（推荐规则）：

1. 新建 provider 时，若当前没有 active，则把新 provider 设为 active（用户可见，不隐式）；
2. 删除 active provider 后由外键置空；若只剩一个 provider，解析时可回退到它；
3. 有多个 provider 且 active 为空时，**不猜**：`/agent/runs` 返回明确的
   `no_active_provider`（或 `MODEL_NOT_CONFIGURED` + 新 reason），设置页要求选择；
4. 不做「最近一次使用自动成为 active」——那会让选择随运行历史漂移，仍然不可解释。

**与 `currentModelId` 的关系**：`currentModelId` 是**provider 内**的模型选择，已存在
于 `agent_providers` 行（`m0015:54`）并由 `ProviderConfig.profile()` 使用
（`provider_service.py:134-155`）。active 只决定「哪个 provider」，模型仍由该 provider
的 `currentModelId` 决定。**不新增全局 `currentModelId`**；如果未来要跨 provider 的
全局模型选择器，那是另一个决定。

### 4.3 对既有 `/agent/runs` 调用方的影响与兼容

| 调用方 | 现状 | D1 下的行为 | 兼容策略 |
| --- | --- | --- | --- |
| 前端 `AgentDock` | `createRun({ input })`，不传 `profileId`（`AgentDock.tsx:287`） | 用 active；只有一个 provider 时回退到它 | 保持不传；若多 provider 且无 active，显示「请先在设置选择当前提供商」而不是静默挑第一个 |
| 后端测试 | 多处 `POST /agent/runs` 不传 `profileId`（如 `tests/test_agent_api.py:55,64,75,91`），但注入 registry | 现有单 profile 测试继续通过（唯一候选回退）；多 profile 测试需显式传或先设 active | 保留「唯一候选」回退，避免无意义地改一批测试 |
| 脚本 / 外部客户端 | 本仓库 `scripts/`、`frontend/src-tauri/` 未发现调用 `/agent/runs`；仓库外调用方【本仓库未核实】 | 传 `profileId` 则显式覆盖；不传则 active/唯一候选，否则报错 | 显式覆盖保持旧行为；错误信息说明缺 active，不回退到 `profiles[0]` |
| 桌面壳 | 未发现直接调用 Agent runs【本仓库未核实】 | 同脚本 | 同上 |

**接口建议**（不实施，仅契约）：

- `GET /agent/providers` 的每项增加 `active: bool`（或 `GET /agent/selection` 返回
  `activeProviderId`），避免前端自己推断；
- `PUT /agent/active-provider`（body `{providerId}`）为唯一写入口；删除 provider 由外键
  清空，不额外写；
- `GET /agent/capability` 保留三个旧字段，新增可选 `activeProviderId`、
  `selectionReady`；`reason` 增加 `no_active_provider`（`AgentDock` 需要新分支，
  `AgentDock.tsx:124-132` 当前只映射三个 reason）。

### 4.4 keyless provider（`credential_ref IS NULL`）与「未配置凭据 ≠ 不可用」

`agent_providers.credential_ref` 是**定位符**，可以为 `NULL`：本地网关不需要认证，
「没有凭据」是合法状态而不是坏数据（m0015:9-13）。因此 capability 不能把
「有没有存 Key」当成「能不能发请求」，否则同一个 provider 会同时出现
「capability 说 `no_credential`」和「run 真的跑成功」——这正是本小节的由来。

**判据**（`GET /agent/capability` 的 `credential_configured`，字段名保留兼容）：

| provider 状态 | `credential_configured` | `reason` |
| --- | --- | --- |
| `credential_ref IS NULL`（keyless，本地网关） | `true` | 外层事实满足时为 `null` |
| `credential_ref` 非空且文件可读（target 匹配） | `true` | 同上 |
| `credential_ref` 非空但文件缺失 / 不可读 / target 不匹配 | `false` | `no_credential` |
| 没有可解析的 provider（无 profile / 无 active） | `false` | `no_profile` / `no_active_provider` |

实现上这是 `ProviderConfigService.authentication_ready()`：`credential_ref IS NULL` **或**
凭据可解析。`credential_readable()` 仍然只回答「存了且可读」，两者不是同一个问题。

**与设置页列表的关系**：`GET /agent/providers` 每行的 `credentialConfigured`
（及 `credentialMasked`）仍是**逐条 provider 的「有没有存凭据」事实**，keyless 行显示
`false`（即「未配置凭据」）。这条事实**保持不变**：它描述的是行内容，不是可用性。
两个问题分开回答：

- 「这个 provider 能用吗」→ capability 的 `credential_configured`（keyless 为 `true`）；
- 「这个 provider 存了凭据吗」→ 列表的 `credentialConfigured`（keyless 为 `false`）。

UI 文案必须按这两个问题分别表述：keyless 行的「未配置凭据」是**描述**（本地网关本来不需要），
不能渲染成「不可用」或引导用户去填 Key；真正不可用的是 `reason=no_credential`
（ref 非空但文件缺失）与 `no_active_provider`（没选）。兼容入口
`/api/desktop/config*` 的 `has_api_key` / `configured` 仍是旧链的「存了 Key」语义（该面在
A2 第二阶段退役），不随本条改变。

**不做**：不因为 keyless 往 `credential_ref` 里写占位值，也不新增「是否有凭据要求」的列——
`NULL` 本身已经表达了这件事（m0015 的 `credential_ref` 可空就是为此）。

---

## 5. 迁移与回滚

### 5.1 触发时机与顺序

- **只在启动期**，与现有 desktop 凭据迁移同一位置：`main.py:118-132` 的
  `ZHIFAN_DESKTOP_MODE == "1"` 分支（Tauri 启动后端时确实设置该变量，
  `frontend/src-tauri/src/lib.rs:1736`）。
- 顺序：先跑既有 `migrate_legacy_credentials()`（把 `config.json` 里的明文 Key 搬进
  `secrets.json`，`desktop_config_service.py:359-385`），再跑 provider 迁移；
  这样 provider 迁移只需读 `secrets.json`，也可兼容仍含明文的旧文件。
- 任何请求路径（`GET /agent/capability`、`GET /api/desktop/config` 等）**不得**触发迁移
  或写库；不变量 4 与既有 `test_desktop_config_read_side_effects.py` 的口径必须保持。
- 迁移失败：记日志，不阻塞启动；不写标记；下次启动重试。此时能力端点应诚实返回
  「没有 profile」，旧设置页仍显示旧配置——症状会持续存在，但不制造半迁移数据。

### 5.2 幂等与「不要复活已删除的 provider」

这是最容易写错的地方。**不能用「provider 表为空就迁移」作为幂等条件**：用户在新 UI 里
主动删光 provider 后，下次启动会把旧 Key 又迁回来，等于删除无效。

推荐：

1. 先查 `agent_settings.legacy_desktop_llm_migrated_at`；非空 → 直接跳过，不再看旧文件。
2. 标记为空且 `agent_providers` 非空 → 跳过并记日志（用户已经有新配置，不猜、不合并）。
3. 标记为空、表为空、旧 `llm` 段有意义（有 `api_key`，或至少 `base_url`/`model` 非默认）
   → 创建恰好一条 provider。
4. 迁移成功时，在同一 DB 事务里写 provider 行 + 标记；标记只在**真的创建了行**时写。
   没有旧配置时不写标记，下次启动再检查（成本可忽略）。
5. 旧文件永远不改不删（本阶段），见 §5.3/§5.4。

**旧配置到 provider 的映射建议**（产品可改，见 §8）：

| 字段 | 建议 |
| --- | --- |
| `id` | 旧 provider 枚举值（`deepseek` / `mimo`），前提是表为空；避免与未来用户创建的 id 冲突时被覆盖 |
| `name` | `PROVIDER_CATALOG` 的显示名（`desktop_config_service.py:50-63`） |
| `kind` | `api_key`（旧链没有订阅/OAuth 行为） |
| `protocol` | `openai-compatible` |
| `base_url` | 旧 `llm.base_url`（已由 `_normalize_llm_config` 补默认值，`:99-110`） |
| `models` | **只放旧 `llm.model` 一个**。旧卡下拉的 catalog 模型未必被该端点支持，凭空补全等于造数据；用户可在新 UI 里再添加 |
| `currentModelId` | 旧 `llm.model` |
| 凭据 | 若 `secrets.json` 的 target 匹配旧 `{provider, base_url}`，把 secret **复制**到 `agent-providers/<id>.json`，target 改为 `{provider: <id>, base_url}`；没有 Key 时 `credential_ref=NULL`（合法） |
| `last_test_success/message` | 无等价列，不迁移；新 UI 显示「未测试」 |
| `enabled=false` | 见 §8 待决；本文建议**不迁移**，尊重「用户关闭了远程模型」 |

### 5.3 跨资源写入顺序与失败清理

沿用 `ARCHITECTURE_CONTRACT.md` §6 与 `ProviderConfigService.create` 的既有模式
（`provider_service.py:399-449,711-736,766-810`）：

1. 读旧 secret（只读）；
2. 写新凭据文件：先 staging、再原子命名；记录「本次写了什么」；
3. 同一事务插入 provider 行 + 写迁移标记；`BEGIN IMMEDIATE`；
4. 提交失败：只删除**本次写入且内容仍匹配**的新凭据文件（`_rollback_credential` 的
   判定标准，`provider_service.py:766-810`）；旧 secret 不动；
5. 若目标路径已存在一份不属于本次的凭据文件：**不覆盖**。建议改为「建 provider 但
   `credential_ref=NULL`，并在结果里标需重填 Key」，避免迁移吃掉别人的 Key；
6. 迁移过程不打印 Key，不把 secret 写日志；异常信息只带类型与 provider id。

### 5.4 回滚与数据丢失边界

| 场景 | 回滚后用户看到什么 | 数据会不会丢 |
| --- | --- | --- |
| 迁移成功后换回旧版本 | 旧设置页仍显示迁移前的 provider/base_url/Key（旧文件未改）；Agent（旧版本）行为不变 | 不丢。新 provider 行被旧版本忽略，旧文件仍在 |
| 迁移后在新 UI 改了 Key，再回滚 | 旧设置页显示**迁移前**的 Key，新 Key 只在 `agent-providers/<id>.json` 里，旧版本不读 | 新 Key 不丢（文件在），但旧版本看不到；这是回滚的已知盲区，必须写进发布说明 |
| 迁移后在新 UI 删除 provider，再回滚 | 旧 Key 回来（旧 `secrets.json` 未删） | 不丢；但「删除」在跨版本语义上不是全局删除，UI 文案要说明 |
| 迁移失败 | 旧设置页正常；Agent 诚实报未配置 | 不丢；下次启动重试 |
| 迁移中途进程被杀 | 可能留下一个未提交的新凭据文件或一个已提交的行；用 §5.3 的清理/重试逻辑收敛 | 旧文件不丢；新文件可能残留，需在下次启动识别 |

**本阶段不提供 down 迁移**：仓库迁移框架只记录已执行版本（`database.py:632-645,781-795`），
没有回滚步骤。这里的「回滚」指**换回旧二进制 + 保留旧文件**，不是把 provider 行反向写回
`config.json`。因此旧文件在退役前必须保持可读、不被清理。

---

## 6. 不做什么

本文明确不覆盖、也不隐含以下内容：

1. **不做环境变量凭据来源。** `ProviderProfile.api_key_env` 字段存在且只校验「是变量名」
   （`usage_service.py:95-105,128-132,163`），但 `provider_service._validated()` 从不写入它，
   运行时也没有解析路径。保留空槽，不在此次打开。
2. **不把「同一 provider 多账号」做成新模型。** 多条 provider 行（不同 id、同 `base_url`）
   已经可以并存多把 Key（`m0015:45-58`、`provider_service.py:694-704`）；不新增账号表、
   不在 provider 内做 key 列表。
3. **不做跨币种折算 / 预算。** 价格表按 `currency` 存（`m0015:66-77`），用量侧已决定
   未知保持 `null`、不相加；本文不改。
4. **不导入 pi `models.json`。** 字段映射、冲突策略、不支持的 `api`/`headers`/OAuth/
   cache 价格等，见另一份调研（`.logs/PROVIDER-SETTINGS-IA.md`，不在本仓库版本控制内；
   其上游文档本仓库未核实），本文不把它作为方案前提。
5. **不做订阅/OAuth。** `kind='subscription'` 当前只是枚举/校验占位
   （`m0015:48`、`provider_service.py:649-655`），没有行为；不在此次赋予语义。
6. **不做全局模型选择器。** 模型仍由 provider 内 `currentModelId` 决定（§4.2）；
   跨 provider 的统一模型搜索是另一个产品决定。
7. **不改 `docs/ARCHITECTURE_CONTRACT.md` 的所有权表。** 那需要单独批准；本文只在
   §2.1 描述「应改哪些所有者」，不作为已生效的所有权变更。
8. **不改 `docs/DECISIONS.md`、`docs/FRONTEND_SPEC.md`、`docs/ux/INFORMATION_ARCHITECTURE.md`。**
   其中 `FRONTEND_SPEC.md:439-455` 仍写「设置页禁止展示 provider / API Key / 模型切换」，
   与现状和本方向冲突；这是后续要同步的文档债务，不在本文处理。
9. **不删除 4 个未挂载的设置组件**（`DeepSeekSettingsCard`、`AdvancedRetrievalSettings`、
   `RetrievalModeCard`、`DocumentSettingsCard`）。那是前端清理任务，不是事实源决定。
10. **不改任何学习域数据、review 表、documents 表或迁移 0015。** 迁移只新增 provider 行
    与（建议的）`agent_settings` 表。

---

## 7. 验收与判断标准

产品负责人同意/否决时，看这 5 条；每条都可观察，不依赖实现细节：

1. **同一判据可复现。** 在「只有旧配置有 Key」「只有 provider 有 Key」「两者都有但不同」
   「删掉 provider」四种状态下，`GET /agent/capability` 的 `credential_configured` 与
   「下一次 `/agent/runs` 会使用的 provider 是否真有可读凭据」给出同一个答案；改 Key/删
   provider 后无需重启即翻转。
2. **迁移幂等且不会复活。** 带 Key 的旧配置首次启动后恰好生成 1 条 provider；第二次
   启动不再新增；在新 UI 删光 provider 后重启仍为 0（旧 Key 不被重新迁回）；旧
   `config.json` / `secrets.json` 内容与 mtime 在 GET 路径上不变。
3. **「用哪个」可见且可控。** 两条 provider 并存时，设置页能显示并切换 active；
   不传 `profileId` 的 run 使用 active；删除 active 后不静默按字典序回退，
   而是要求重新选择（只有一个候选时可用它）；显式 `profileId` 仍可覆盖单次 run。
4. **回滚演练通过。** 在迁移后的数据上启动旧版本：旧设置页仍显示原配置，旧版本
   忽略 provider 行，学习/复习/价格数据无变化；发布说明写明「迁移后在新 UI 改的 Key
   不会回写旧文件」。
5. **凭据不泄漏且不误发。** 迁移、能力端点、设置页、错误信息与日志都不出现 Key 值或
   引用内容；换 `base_url` 后旧 Key 不会被发送到新地址（沿用现有 target 绑定语义，
   `provider_service.py:706-710`）；provider 删除只删自己的凭据文件，不触碰旧
   `secrets.json`（本阶段）。

---

## 8. 待决清单

以下每条都需要产品拍板；括号内是本文的建议，**不是已决**。

1. **事实源范围选 A1 还是 A2？**（建议 A2 分两阶段：先统一 Agent 判据与设置面，再切
   题目生成 / AI 回忆 / 资料问答；若只能做一半，选 A1 并登记债务，不要用 B 的 OR 冒充统一。）
2. **`activeProviderId` 存在哪？**（建议新增单行 `agent_settings` 表，不写回 `config.json`；
   迁移标记也放同一张表。）
3. **active 的默认值与删除规则？**（建议：首个 provider 创建时自动成为 active；删除
   active 后置空；只剩一个时回退到它；多个且为空时要求显式选择。）
4. **多 provider 且无 active 时，不带 `profileId` 的 `/agent/runs` 怎么办？**（建议返回
   明确的 `no_active_provider`/`MODEL_NOT_CONFIGURED`，不回退 `profiles[0]`；前端新增
   对应文案与「去设置选择」入口。）
5. **`/api/desktop/config*` 的 llm 写接口保留多久？**（建议保留一个发布周期、改为只读/
   兼容并显示 deprecated；设置页切到 `/api/agent/providers` 后再删除，避免旧自动化
   突然断掉。）
6. **已有 provider 时还迁移旧配置吗？**（建议跳过并记日志，不做自动合并；需要时可做
   一次性「导入旧配置」的手动入口，但不在本 ADR。）
7. **迁移成功后要不要删除/清空旧 `secrets.json` 与 `config.json` 的 llm 段？**（建议本阶段
   **只复制不删除**，保留回滚能力；等旧链退役的 ADR 再决定清理。）
8. **旧 `llm.enabled=false` 是否迁移？**（建议不迁移，尊重用户关闭远程模型；旧文件保留，
   用户在新 UI 里显式创建 provider 才启用。）
9. **非 Agent 的 LLM 链路（题目生成 / AI 回忆 / 资料问答）是否同批切到 provider？**
   （建议同批（A2）；如果产品决定暂不切，设置页必须分别标注「Agent 使用」与「其他 AI
   功能仍使用旧设置」，并写进 `DECISIONS.md` 的债务清单。）
10. **「带标签」指什么？**（建议只指设置分区页签（IA 的 5 个标签），provider 的 `name`
    就是显示标签；不新增 provider tag 字段。若产品要的是 provider 自定义标签/分组，
    那是新 schema 与筛选交互，另立条目。）
11. **迁移映射的细节是否接受？**（建议：id 用旧 `deepseek`/`mimo`；`models` 只放旧
    `llm.model`；`kind=api_key`、`protocol=openai-compatible`；`last_test_*` 不迁移；
    目标凭据已存在且不属于本次时**不覆盖**，标「需重填 Key」。）

---

## 附录 A：本文引用到的现状证据

| 主张 | 证据 |
| --- | --- |
| Agent runtime 经 provider 表 → registry 投影 | `backend/app/services/agent/wiring.py:89-101`、`provider_service.py:390-397`、`usage_service.py:214-234` |
| `/agent/capability` 的凭据判据读旧 desktop 配置 | `backend/app/api/agent.py:702-705`、`desktop_config_service.py:528-549` |
| 不传 `profileId` 取 `profiles[0]`，registry 按 id 排序 | `backend/app/api/agent.py:368-378`、`usage_service.py:214-215` |
| 前端 Agent 面板不传 `profileId` | `frontend/src/components/layout/AgentDock.tsx:287` |
| Agent 就绪判据与三事实映射 | `AgentDock.tsx:124-132,170` |
| provider 表：id 主键、base_url 无唯一约束、credential_ref 可空 | `backend/app/storage/migrations/m0015_agent_providers.py:45-58` |
| provider 凭据按 id 文件、target 绑定 provider+base_url | `backend/app/services/agent/provider_service.py:694-710` |
| provider create 的跨资源写入与回滚 | `provider_service.py:399-449,711-736,766-810` |
| 旧链 Key 存 `~/.zhifan/secrets.json`，config.json 里 api_key 被清空 | `desktop_config_service.py:168-171,212-216,449-490` |
| 旧链启动迁移只在 desktop 模式 | `backend/app/main.py:118-132`；Tauri 设置该变量：`frontend/src-tauri/src/lib.rs:1736` |
| 旧链 provider 枚举固定 deepseek/mimo | `backend/app/models/desktop_config.py:18`、`desktop_config_service.py:50-63,93-96` |
| 旧链还被非 Agent LLM 使用 | `ai_learning_service.py:24-34`、`desktop_config_service.py:406-425`、`llm_client.py:164-185`、`question_service.py:384-386`、`api/documents.py:321` |
| capability 测试固化双源 | `backend/tests/test_agent_api.py:507-575` |
| provider CRUD / 测试 / 价格端点 | `backend/app/api/agent.py:520-630` |
| provider id 由 name 派生 | `backend/app/api/agent.py:539-550` |
| `ProviderProfile.api_key_env` 是空槽 | `usage_service.py:95-105,128-132,163`；`provider_service.py:649-695` 未写入 |
| 迁移框架只 up、无 down | `backend/app/storage/database.py:632-645,781-795` |
| 连接层启用外键 | `backend/app/storage/database.py:292,478` |

## 附录 B：本仓库未核实 / 需要实施前验证的点

1. **`credential_ref` 是否真的被运行时消费。** 本仓库未发现 DSH runtime 解析 provider
   `credential_ref` 的代码：`DshRuntime.start()` 只用 `provider`/`model_id`/
   `max_output_tokens`（`dsh_runtime.py:884-911`），凭据来自 `DshRuntimeConfig.env`
   （`:886-888`）；trial 用 `apiKeyEnv` + 进程 env（`backend/scripts/trial_dsh_real_run.py:144,177-183`）。
   若这一环未接，A 只统一「配置事实」，不保证真实 run 可用。
2. **生产是否装配 DSH runtime。** 默认 `main.py:104-112` 未注册 runtime，
   `wiring.py:139` 默认空；因此按默认装配启动的 `capability` 会先报 `no_runtime`。
   何时/如何装配，本仓库未核实（可能在其他分支或桌面包）。
3. **仓库外是否还有调用 `/api/desktop/*` 或 `/agent/runs` 的客户端。** 本仓库 `scripts/`、
   `frontend/src-tauri/`、`frontend/src/` 已 grep；仓库外工具/用户脚本未核实。
4. **`~/.zhifan` 之外的旧配置副本、手工编辑的 `config.json`。** 本仓库未核实是否存在；
   迁移只按 `CONFIG_FILE` 与 `secrets.json` 的当前路径处理。
5. **pi `models.json` 的字段与冲突策略** 引用自另一 worktree 的调研
   （`.logs/PROVIDER-SETTINGS-IA.md`），其上游文档本仓库未核实；本文不据此下结论。
6. **真实用户数据的规模与迁移耗时** 未测量；迁移逻辑应在启动期有上界（单行 + 单文件），
   但仍需在真实 profile 上做一次时间/失败演练。
