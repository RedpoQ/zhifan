# ARCHITECTURE GATE

静态门禁，用标准库 `ast` 解析源码，不导入、不执行、不连接应用；唯一的例外是
`VISUALIZATION-CONTRACT`，它回放纯合同校验函数，仍然不写库、不联网、不调用模型。目标是让领域边界
在代码里可机检，而不是靠评审记忆。

## 规则

| 编号 | 规则 | 状态 |
| --- | --- | --- |
| G1 | `app/storage` 不得反向依赖 `app/services` | 已实现，1 条历史豁免（1 对关系 / 1 个导入点，附书面理由） |
| G2 | `app/services` 不得依赖 `app/api` | 已实现，基线为空 |
| G3 | `review_tasks` 的写 SQL 只能出现在 `app/storage` | 已实现，基线为空 |
| G6 | `app` 内**显式的模块级 import 语句**不得成环 | 已实现，基线为空 |
| G8 | `sqlite3.connect(` 只能出现在 `app/storage` | 已实现，基线为空 |
| G9 | 壳接触面唯一：全仓代码（`.ts/.tsx/.js/.jsx/.mjs/.cjs`，含 `*.d.ts`）不得出现 `@tauri-apps*`（含 `import('@tauri-apps/' + x)` 这类运行期拼接），也不得引用 `window.__TAURI__` / `globalThis.__TAURI__`；`frontend/src/lib/desktop-api.ts` 与 `*.d.ts` **都不再例外**；`frontend/package.json` 与 `package-lock.json` 的 `@tauri-apps*` 必须零命中 | 已实现，基线为空 |
| G10 | `app/api` 不得依赖 `app/storage` | 已实现，14 条登记例外（6 个模块 / 14 个导入点，见 `ARCHITECTURE_CONTRACT.md` §4.1，只许收缩） |
| G11 | `app/**/*.py` 物理行数预算：未登记文件 ≤800 行；登记文件不得超过 `architecture_baseline_g11.json` 的当前行数上限（20 个文件，只许收缩；文件变小或删除后必须同步收紧/删除基线条目，陈旧空档或条目也失败） | 已实现，20 条历史债务 |
| G12 | Agent 子进程的显式 `env` 必须由 `app/services/agent/child_env.py` 的 `child_environment()` 生成 | 已实现，无豁免 |
| G13 | 模型调用的完成预算与超时只能来自 `app/services/model_budget.py` 的登记表：`answer_with_context()` 必须传 `budget=` 且值是登记表行；调用点不得自带 `max_tokens` / `timeout_seconds` 数值；模块级不得声明 `*MAX_TOKENS` 常量 | 已实现，基线为空 |
| G14 | `app/services/config_dir.CONFIG_DIR` 只能在调用期通过模块读取：不得 `from app.services.config_dir import CONFIG_DIR` 按值绑定，不得在 `config_dir.py` 之外重新声明 `CONFIG_DIR` / `CONFIG_FILE` 模块级名字 | 已实现，无豁免（`backend/tests/test_architecture_gate_config_root.py`） |
| G15 | 已登记的状态表只允许由其写入所有者执行 DML，FSRS 卡片身份由现有入口构造与解析 | 已实现，基线为空（`backend/tests/test_architecture_gate_state_governance.py`） |
| G16 | tool handler 不得复制 `input_schema` 已经声明的参数形状规则（`additionalProperties` / `enum` / `minLength` / `maxLength` / `minimum` / `maximum` / `pattern`）；schema 表达不了的检查进本模块的允许清单，逐条写明理由 | 已实现，允许清单 4 条（`backend/tests/test_architecture_gate_handler_params.py`） |
| G17 | 「这次读没有写库」的断言不得比较数据库文件的原始字节，必须用 `tests.support.database_bytes.checkpointed_bytes`（先把 WAL 折进来） | 已实现，棘轮 25 条（`backend/tests/test_architecture_gate_database_bytes.py`，只许收缩） |
| LEARNER-PROJECTION | 面向学习者的下发投影（函数名以 `learner_delivery` 结尾）必须以显式字段清单构造返回值，不得用 `{**row}` / `dict(**row)` 展开；展开会把该行的每个列都带下去 | 已实现，基线为空 |
| VISUALIZATION-CONTRACT | 脱敏 trace 回放可视化合同：OpenUI props（#1137）、SVG 受信外壳 ID/ARIA 隔离（#1138）、Vega-Lite 空白图（#1139）、Mermaid 非法语句（#1140）、fallback 假阴性（#1141）；失败信息必须包含能力、payload 与错误分类 | 已实现，基线为空（`backend/tests/test_architecture_gate_visualization_contract.py`） |
| PROJECTION-CONSUMER-STRUCTURE | 呈现工作区的面不得从资料字段自拼学习结构。四个面：按引用 `LearningWorkspaceProjection` 发现的消费者（禁 `keyPoints`/`difficulties`/`LearningUnitResponse`）；侧栏面 `components/layout/`+`lib/study-thread/`（禁资料字段，允许 `LearningUnitResponse` 展示章节）；Concept Map 投影面 `pages/ConceptMapPage.tsx`+`concept-map/`（三者皆禁）；legacy 知识地图 `knowledge-map/`（禁资料字段，旧 `keyPoints` 拼装已由 #1191 移除） | 已实现，基线为空（`backend/tests/test_architecture_gate_projection_boundary.py`） |
| PROJECTION-AGENT-BYPASS | Agent 不得绕过统一投影读结构：`app/services/agent/**` 不得**导入**候选 / 覆盖层 / workspace 读取 owner，也不得读 `keyPoints` / `key_points` / `difficulties`（AST 导入与字符串常量判定，注释不算）；bridge `workspace_projection_context.py` 必须经 AST 证明仍**调用** `read_learning_workspace_projection` | 已实现，基线为空（同上模块） |
| PROJECTION-UNCONFIRMED-FACTS | 只读投影不得断言事实：投影模块（含 `writesFormalFacts` 的模块）里不得出现真值 `confirmed`（`True`/非零/非空串）、`status` 为 `confirmed`/`validated`/`mastered`、`writesFormalFacts: True`，也不得声明已确认的 `*STATUS*` 常量；`None`/`0`/`""` 与透传 owner 标记仍合法 | 已实现，基线为空（`backend/tests/test_architecture_gate_projection_semantics.py`） |
| PROJECTION-LEARNING-UNIT-ANCHOR | LearningUnit 保持资料章节锚点语义：检查构造器**实际构造**的键（字典字面量 + `for key in (...)` 索引写入），`_mounts_payload` 必须保留 `documentId`/`learningUnitId`/`chunkId`/`contentRevisionId`，`_add_learning_units` 必须保留 `documentId`/`learningUnitId`/`chunkIds` 并从单元自身绑定 `revision`；两者都不得挂 `title`/`summary`/`status`/`mastery`/`keyPoints` 等语义字段 | 已实现，基线为空（同上模块） |
| PROJECTION-STAMP | 三个消费者在**各自锚点函数体内**读同一投影身份：TS 侧 `buildSidebarWorkspaceSummary`/`ConceptMapPage` 必须读 `stamp` 与 `revision`（解构、改名均可），Python 侧 `stamp_fields` 的每个返回字典都必须含 `workspaceProjectionStamp`/`workspaceProjectionRevision`；不得自算摘要 | 已实现，基线为空（同上模块） |
| LEARNING-UI-FORMAL-STRUCTURE | 页面/组件/工作区库不得从资料字段（`keyPoints`/`difficulties`/`explanation`/`summary`/`rawText`）拼正式学习结构（`objectives`/`learningSteps`/`learningStructure`/`studyPlan`/`reviewQueue`）；后端字典字面量同样不得从 `key_points`/`difficulties` 构造这些键 | 已实现，基线为空（`backend/tests/test_architecture_gate_learning_ui_formal_structure.py`） |
| LEARNING-UI-PROJECTION-READ | Learning UI 只能经统一投影 reader 读取：投影消费者不得直接 `fetch`/`getTransport`/`@/lib/api`；除投影 owner 外不得调用 `build_learning_workspace_projection`；Learning UI owner 不得导入 `app.storage`/`sqlite3` 或执行 SQL；`learning_ui_selection` 与 `api/study_threads` 必须引用 `read_learning_workspace_projection` | 已实现，基线为空（`backend/tests/test_architecture_gate_learning_ui_projection_read.py`） |
| LEARNING-UI-RENDERER-CAPABILITY | renderer/capability 选择必须经 `app/services/visual_capability_routing.py`：`renderer_for_capability`/`select_learning_ui`/`build_learning_ui_contract`/circuit `_capability` 必须分别调用 `capability_by_id`/`route_visual`；前端 renderer 层不得硬编码 capability id，`ExplainerView` 必须调用 `selectArtifactRenderer` | 已实现，基线为空（`backend/tests/test_architecture_gate_learning_ui_renderer_capability.py`） |
| LEARNING-UI-HTML-SANDBOX | 受控 HTML 只能经冻结沙箱：唯一 `<iframe>` 属于 `ExplainerSandboxFrame` 且 `sandbox` 必须恰好是 `allow-scripts`；`ExplainerView`/`ThreadExplainPane` 必须使用该组件；后端 `validate_interactive_html`→`_validate_csp_meta`、编辑校验→`validate_explainer_document`、`project_known_script`→`validate_interactive_html`、`_render_html`→`CONTENT_SECURITY_POLICY` 均须保留 | 已实现，基线为空（`backend/tests/test_architecture_gate_learning_ui_html_sandbox.py`） |
| LEARNING-UI-EVENT-EVIDENCE | UI 事件不得直接写 Evidence：OpenUI/讲解组件不得直连 `fetch`/`getTransport`/goals/objectives/evidence client 或 `/evidence` 写入口；提交路径不得含 observation/evidence 表 DML，`submit_artifact_answer` 必须先调用 `record_observation` 且不得直调 `submit_answer` 等 evidence/answer writer | 已实现，基线为空（`backend/tests/test_architecture_gate_learning_ui_event_evidence.py`） |
| LEARNING-UI-ACTIVITY-MASTERY | Activity 完成不得被当作掌握：后端字典/关键字/赋值不得把 `mastered`/`mastery`/`masteryClaim` 等设为真值或 `mastered`/`activity_completed` 推导值；前端不得由 `completed` 计算掌握、写非中性 `mastery*` 字段或渲染「已掌握」标签 | 已实现，基线为空（`backend/tests/test_architecture_gate_learning_ui_activity_mastery.py`） |
| LEARNING-UI-FACT-OWNERSHIP | OpenUI 与 HTML 共用一份学习事实合同：`learning_ui_contract.py` 必须保有唯一共享常量（含 `TEXT_FALLBACK_ID = "text.markdown"`）与 `RevisionBinding`/`ActivityIdentity`/`LearnerAction`，其他模块不得复制事实字面量；`text.markdown` 是能力注册表 id，只允许出现在注册表条目（`visual_capability_routing.py`）、合同常量（`learning_ui_contract.py`）及两个声明的首选链引用点（`learning_ui_selection.py`、`agent/teaching_turn_guidance.py`）；circuit/renderer 必须从合同导入；模板/renderer 不得导入 storage 或调用写入 owner；前端 HTML decoder 不得声明学习事实字段，OpenUI adapter 不得自行提交 | 已实现，基线为空（`backend/tests/test_architecture_gate_learning_ui_fact_ownership.py`） |
| G4 | `review_tasks` 状态推导只在 Review 服务内 | 已实现，基线为空（排除来自「Review 服务模块」的定义，不是豁免） |
| G5 | `app/api/**` 的 GET 处理器不得直接打开可写连接或初始化数据库 | 已实现，基线为空 |
| G7 | 不得跨模块导入 `app` 内私有符号；私有为单下划线开头且非 dunder，包重导出不改变私有性，跨模块星号导入一律违规 | 已实现，4 条登记债务（只许收缩） |

G13 用于模型预算与超时（#527）。G14 用于测试配置根晚绑定（#583）。G15 用于状态写入与卡片身份所有权（#580）。
G16 用于 tool handler 不再复制参数形状规则（#515）。G17 用于「读路径不写库」断言必须折 WAL（#421/#524，
#615 合入后才红是一次收集失败，见下节）。

### G4 检测语义

- **状态值**：`schema.sql` 的 `CHECK` 约束列出的四个 `review_tasks` 状态——`pending` /
  `in_progress` / `awaiting_validation` / `validated`。两种写法等价：字符串字面量，或末段名字等于
  该值大写的引用（`PENDING`、`review_task_service.VALIDATED`）。
- **Review 服务**（唯一允许推导的位置，按 `ARCHITECTURE_CONTRACT.md` §2 与 §4.6.1）：
  `app/services/review_task_service.py`（reconcile 决策与 start/complete 转换）、
  `app/services/review_validation_service.py`（E2 转换）、`app/services/recall_service.py`
  （回忆型 `review_tasks`）。排除按模块定义执行，不是基线豁免。
- **推导形态**：条件结构产出一个状态值——`if`/`elif`/`else` 或 `match`/`case` 分支里的 `return`
  或赋值右值含状态值（嵌在调用实参里也算）；三元表达式（`IfExp`）任一支含状态值；字典字面量
  的 value 含状态值（状态转移表）。
- **相关性门槛**：所在函数体内（模块级代码看模块体，嵌套函数各自成域）至少出现**两个不同**的状态
  值。只出现一个通常是把常量递给写入点，不是推导。
- 不算（有意不抓）：裸调用语句里的实参常量（`insert_weakness_item(..., review_status="pending")`）；
  只判定不产出状态的守卫（`if status not in (...)` 之后 raise / rollback）；把 `status` 映射成
  非状态词表的只读投影（`legacy_review_adapter._verification` 的 `verified_this_round`）；SQL
  字符串里的状态值（G3 与评审负责）；其它域复用 `pending` 的写法（credential 槽位、生成题目 id、
  goal 任务状态）。
- key 为 `<模块相对路径> -> <函数名>`；同一函数内多处推导按行号升序追加 `#2`、`#3`。

### G5 检测语义

- **API 模块**覆盖 `app/api/**/*.py`，包括子包和 `__init__.py`。
- **GET 处理器**：模块级函数，装饰器形如 `@<x>.get(...)`，或 `@<x>.api_route(..., methods=[...])`
  且 `methods` 里含 `GET`（大小写不敏感）。
- **只读连接入口**：本仓库实际存在两个，都在 `app/storage/database.py`，并由 `app.storage`
  重导出：`get_readonly_connection(...)`（`?mode=ro`，缺库即报错）与 `readonly_connection(...)`
  （前者的关闭上下文管理器）。任何只读读取都经这一处实现；服务层的只读包装（如
  `recall_service.readonly`）也都包在这两个之上。
- **写连接入口**：`connection(...)`（可写上下文管理器）、`get_connection(...)`（裸可写连接）、
  `init_database(...)`（创建/迁移存储），从 `app.storage` 或 `app.storage.database` 导入。
- **违规**包括直接调用导入的写入口（如 `connection(...)`），以及通过模块属性或完整点号路径调用
  （如 `database.connection(...)` 或 `app.storage.database.connection(...)`）。识别绝对导入、
  相对导入和导入别名。
- key 为 `<模块相对路径> -> <处理器名>`；同一处理器内多处写入口按行号升序追加 `#2`、`#3`。
- 抓不到：处理器调用的服务函数内部打开写连接（读写选择在那个服务里）；`getattr`/`importlib`/`exec`
  取得的工厂或作为参数传入的工厂；裸 `sqlite3.connect`（G8 负责）；`add_api_route` 或运行期拼装的
  路由。

### G7 检测语义

- **跨模块**：导入方文件与语法上被导入的模块不是同一个 Python 模块；同包不同文件、父子包之间都算跨模块，`__init__.py` 也是独立模块。只检测目标在 `app` 包内的导入，第三方模块的私有符号不在本规则范围内。函数内和 `TYPE_CHECKING` 内的导入同样检测。
- **私有符号**：来源名称以单个 `_` 开头（`_name`），但 `__name__` 一类首尾均双下划线的 dunder 不算。`from x import _name as public_name` 仍按来源 `_name` 判违规；`from x import name as _local` 合规。`import app._internal` 也按私有模块名判违规。
- **`__init__.py` 重导出**：不把 `_name` 变成公共 API。`from .b import _name` 的重导出本身违规，别的模块 `from pkg import _name` 也违规。
- **星号导入**：`from app.other import *` 无法静态证明只导入公开符号，因此一律违规，即使目标声明了仅含公开名称的 `__all__`。
- key 为 `<导入方相对路径> -> <来源模块>.<符号>`；同一关系的重复站点追加 `#2`、`#3`，避免一处基线掩盖新增导入。存量 4 条见 `ARCHITECTURE_CONTRACT.md` §4.4。

### G11 检测语义

行数口径为 UTF-8 文本 `splitlines()` 的物理行数，包含空行与注释，范围仅 `backend/app/**/*.py`。未登记文件超过 800 行失败；登记文件以独立基线 `backend/tests/architecture_baseline_g11.json` 中的整数为上限，只许降低或删除，测试中的初始上限快照阻止提高基线或新增文件。基线条目必须等于当前物理行数：文件拆分后变小或删除要在同一改动里收紧或删除条目，否则陈旧空档/条目会失败；收紧用 `bash scripts/backend-python.sh "$PWD/scripts/tighten_g11_baseline.py"`（只下调或删条目，扩容和新增文件仍失败）；继续变大必须先把职责拆成聚焦模块，再合并新代码。

### G12 检测语义

在 `app/services/agent/` 下（`child_env.py` 除外），直接调用标准库 `subprocess` 和 `asyncio` 的启动函数时，显式 `env=` 必须来自导入的 `child_environment(overrides)`。可以直接传入结果，也可以先赋给同一作用域内只赋值一次的局部变量。省略 `env` 或传 `None` 仍合规。门禁也检测 `.update(os.environ)`，避免复制整个父环境。报错会指向应调用的所有者。

G12 识别直接导入及导入别名。它不追踪动态调用、位置参数、`**kwargs`、导入重绑定或运行时对象变更。

### LEARNER-PROJECTION 检测语义

规则的存在理由：#524 里 `pack_learner_delivery()` 用 `{**pack, "items": [{**item, ...}]}` 构造
「学习者在提交前能收到的唯一形状」，docstring 写着「nothing that answers the item」，而 item 级的
`noteTakeaway` 就是那句答案（判断题「两个变量同时变化。」的 takeaway 是「两个变量是先后关系。」）。
字段不是作者加的，是展开时带下去的——所以任何只检查作者心里那几个字段的测试都不会红。

规则：函数名以 `learner_delivery` 结尾的函数体内，出现 `{**mapping}` 或 `dict(**mapping)` 即违规，
报出文件、行号与函数名，并在信息里指向本节的理由。展开在别处合法：内部结构复制、非学习者投影
都不受这条规则约束（`test_architecture_gate_learner_projection.py` 有对应用例）。

为什么是「禁止展开」而不是「字段允许清单」：允许清单要有人维护，而展开的问题恰恰是**没有清单**。
禁止展开让「新增一列」和「学习者能看到它」变成两件必须分别决定的事。

静态边界：只看函数名与本模块内的构造语句。抓不到的是——在别的模块拼好再按引用返回、构造后用
`del` 删字段、以及不按 `learner_delivery` 命名的投影（所以门禁同时有一条反空转断言：
仓库里必须存在至少一个 `app.models.question_delivery` 的 `learner_delivery`，否则规则视为失效）。

### G14 检测语义

G14 用 `ast` 静态检查 `backend/app/**/*.py` 里除 `config_dir.py` 之外的三类写法：

1. `from app.services.config_dir import CONFIG_DIR`——绝对或**相对**（`from .config_dir import ...`、
   `from ..config_dir import ...`）、带别名（`... import CONFIG_DIR as root`）都算。相对导入按
   导入方自身的包路径**解析成完整模块名再比**，不用后缀匹配：`app.services.other_config_dir` 不会被误判。
2. `from app.services.config_dir import *`——星号导入同样把 `CONFIG_DIR` 按值绑进调用方。
3. 模块级把常量冻进另一个名字：`ROOT = config_dir.CONFIG_DIR`、`CONFIG_FILE = cd.CONFIG_FILE`
   （`cd` 是 `config_dir` 的别名）。函数体内读 `config_dir.CONFIG_DIR` 是**允许**的形态，不判违规。

静态上限：它只做语法层判定，不追踪运行期 `setattr`、`globals()` 改写、`getattr` 取计算名、或运行期
拼出来的导入字符串。它也不认为「函数内把常量存进局部变量再返回」是违规——那是短生命周期，
不是模块级冻结。

为什么要有这条：`config_dir.CONFIG_DIR` 在导入时算一次，后端测试会话为了不碰开发者真实的
`~/.zhifan` 会把它改到临时根。任何按值拷贝这个常量的模块都不受这次改写影响，于是测试一边看起来全绿，
一边把真实 provider 凭据写进真实用户目录。2026-12-06 就是这样发生的，当时靠人记得 patch 三处常量。
G14 让第二份拷贝无法写出来；`backend/tests/conftest.py` 再对真实配置根做会话前后指纹比对，
两层一起才覆盖「记得 patch」和「补丁打错地方」两种失效。

### G15 检测语义

- **状态写入**扫描 `backend/app/**/*.py` 的字面量 DML，包括带 schema 前缀、引号、注释和冲突子句的写法。
  检测表为 `documents`、`learning_units`、`agent_providers`、`learning_activities`、
  `study_thread_receipts`、`fsrs_review_history`、`artifacts`、`agent_runs`。
  拥有写入权限的模块、顶层函数和 SQL 操作类型见检测器的 `WRITE_OWNERS`。例如 `agent_runs` 的状态转换经
  `agent_repository.cas_run_state`。同一模块另一处函数直接更新也会报违规。已登记的启动期写入仍可运行。
- **卡片身份**识别以 `release:` 或 `pack-card-` 开头的普通字符串和 f-string，以及别名表名的字面量引用。
  当前 ID 由 `release_projection_service.practice_card_id` 构造，旧 ID 经 `fsrs_repository.resolve_card_id`
  查询别名。`study_thread_due_review._pack_question_id_from_card` 保留旧备份的只读前缀解析。
- **迁移**目录不参与扫描，版本化迁移需要按历史版本回填与重建。其运行期依赖与数据保全仍按合同 §6.1 验证。
- key 为 `<模块相对路径> -> <顶层函数>: <操作和表名或身份前缀>`，同一 key 的多处按行号升序追加序号。
- **静态边界**。检测需要完整、可静态辨认的表名或身份前缀。运行期计算、外部 SQL 文件、ORM 生成的写入
  不在扫描范围。列级权限、授权函数内部的业务转换和前端派生状态由领域测试与评审核对。

### G16 检测语义

工具参数形状的唯一所有者是每个工具声明的 `input_schema`，由
`app/services/agent/tools/spec.py::validate_tool_arguments` 在 handler 之前执行（四个执行边加上
`mcp_stdio`，见 §5）。#503（PR #514）删掉了 handler 里十处已经收不到输入的同类检查，但那条判据
当时只活在提交信息与注释里。G16 把它变成机检。

- **扫描范围**：`backend/app/services/agent/tools/**.py`（递归，含未来的子包）。
- **违规形态**：handler 里一个**拒绝**（`if` 体里 `raise`）对工具参数、或对参数对象的键，做字面量比较。
  按它复制的 schema 关键字归类：
  - `additionalProperties`：`if arguments:`、`"goalIds" in payload`、以及
    `unknown = [... if key not in KEYS]` 之后 `if unknown: raise` 的白名单扫描；
  - `enum`：`kind not in ("openui", "lesson")`、`kind == "openui"`；
  - `minLength` / `maxLength`：`len(value) > N`、`not value.strip()`、`value.strip() == ""`；
  - `minimum` / `maximum`：`topK > MAX_TOP_K`（上限可来自模块级数值常量）；
  - `pattern`：`DAY.fullmatch(value)` 这类编译好的正则在参数上取匹配。
- **允许清单**：`backend/tests/test_architecture_gate_handler_params.py::HANDLER_PARAM_EXCEPTIONS`，
  每条是 `(模块, 函数, 类别)` 加一句「schema 为什么表达不了」。当前 4 条：`require_argument` 的
  非空白判断（`minLength: 1` 放过一串空格，且没有 `pattern`）、`activity` 的日历日正则（同上没有
  `pattern`）、`artifacts._artifact_practice_question` 的 trim 后非空与 trim 后长度上限（`maxLength`
  量的是未 trim 的原文，是另一条规则）。清单是棘轮：条目不再命中任何检查时门禁失败，只许删。
- **不在清单里也不需要豁免的**：`note.patch` 的 `(noteId, expectedRevision)` 作用域绑定。它比的是
  服务端已校验的运行期绑定，不是字面量，检测器不匹配，所以它既不是「允许」，也不该被加进清单充数。
- key 为 `<模块相对路径> -> <函数名>`，同一函数多个类别各占一个 key。
- **可信度**：把检测器指回 #503 之前的树（`137cde90^`）会点名 10 处，其中包括 #503 删掉的
  `_reject_goal_ids`、`NOTE_PATCH_KEYS` 白名单扫描、`kind not in _TOOL_ARTIFACT_KINDS`、
  `optional_positive_int` 的 `value <= 0`，以及四条保留项；指回当前树只剩这四条。

静态边界：只做一跳静态值流（`arguments` 参数的 `.get()` / 下标 / `strip()` / `str()` / `int()` /
`dict()` / `or` 兜底 / `require_argument`），所以经过无关 helper 中转之后再做的边界检查看不到；
运行期拼装的比较（`getattr`、`eval`、循环里拼出的界限）看不到；回到「归一化老字段名」或「给缺省值」
的转换（`artifacts.normalize_artifact_arguments`）不算复制规则，不抓。工具授权判定
（`app/services/agent/policy_snapshot.py` 会读 `arguments` 决定放行与否）属于策略层，按 §3/§4 评审，
不在本规则之内。

### G17 检测语义

`tests/support/database_bytes.py::checkpointed_bytes` 自 #421 起就是「这次读没有写库」断言的唯一合规快照方式：
开了 WAL 之后已提交的帧还在 `<file>-wal` 里，主文件的字节取决于**别人**什么时候 checkpoint，而不是被测
的那一次读，于是比较可能在「实际写了库」的请求上通过。#524 的 pptx 用例就是在 xdist 下差一个字节
（`\x02` vs `\x01`）失败，同一个测试单跑 9/9 通过。

这条判据从 #421 起就写成这个模块前身里的两条 pytest 断言（#618 改名，现在就是
`backend/tests/test_architecture_gate_database_bytes.py`），而且仍然失效：
PR #615（#606）往 `test_interactive_explainer.py` 加了 11 处 `db_path.read_bytes()` 比较，CI 全绿，合进
main 之后才红（#617 修）。失效的不是判据而是文件名——定向轨道按 `ARCH_GATE_PATTERNS` 收集门禁文件，那个
模块不匹配任何模式，`changed` 从不执行它。现在它是 `backend/tests/test_architecture_gate_database_bytes.py`，
判据照旧，形状换成合同要求的 `detect_raw_database_byte_comparisons(root: Path) -> list[Violation]`（#618）。

- **扫描范围**：`backend/tests/*.py`（一层，不递归；`tests/support/` 等子目录不在内）。
- **违规形态**：对 `db_path.read_bytes()` 或 `database.get_default_database_path().read_bytes()` 的调用。
  AST 解析，不是 grep：注释或字符串里只是提到该表达式不算，否则棘轮会替不存在的比较记账。
- **允许清单来源**：本模块的 `RAW_BYTE_COMPARISONS`（`模块名 -> 允许保留的比较次数`），当前 25 条历史债务。
  两个方向都在检测器的返回值里，不是两条独立断言——独立断言正是定向轨道有权跳过的东西：
  未注册的模块出现比较、或已注册次数被超过，是违规；已注册的次数达不到（迁到 `checkpointed_bytes`
  或模块已删），同样是违规，只有删行才能清账。
- key 为 `tests/<模块名>`；超次数时把行号指向第一条未被允许的调用，`detail` 里给出修法
  （`checkpointed_bytes`，#421/#524）。
- **不覆盖**（每条边界都有一条测试钉住，而不是只在文字里声明）：`p = db_path; p.read_bytes()`、
  `Path(...).read_bytes()`、以及对同一文件做 `os.stat` / `hashlib` 比较。这条规则是对**已经扩散的形态**
  做棘轮，不是证明。
- **可信度**：把检测器指回 #617 之前的树（`a8a3bbfb` 的 `test_interactive_explainer.py`），点名一处
  「compares raw database bytes 11 time(s)」，与 PR #615 带进来的 11 处一致；指回当前树为空。

### VISUALIZATION-CONTRACT 检测语义

规则的存在理由：可视化合同已经各自交付，但一条真实失败 trace 是否仍被正确分类，需要一条
不依赖模型、数据库或浏览器的回放门禁把它钉住；否则合同回归只会在下一次模型输出时静默出现。

- **夹具入口**：`backend/tests/fixtures/visualization-traces/*.json`，schema 为
  `visualization_trace_v1`。每条包含 `id`、`capability`、声明脱敏来源的 `provenance`、`payload`
  与期望的 `outcome`/`classification`；禁止放真实用户数据、凭据或未脱敏模型输出。
- **回放映射**：
  - `openui`：`payload.blocks` 经 `normalize_artifact_arguments` 后走
    `validate_revision_document`（组件属性所有权仍在 `openui_catalog`）；分类包括
    `openui_unknown_prop`、`openui_invalid_prop_value`、`openui_invalid_slider_reference` 等。
  - `svg`：`validate_inline_svg` + `render_svg_visualization_html`；接受分支再核对受信外壳 id
    唯一且全部使用 `zhifan-shell:` 命名空间、脚本目标全部带该前缀、SVG 根节点的
    `aria-labelledby`/`aria-describedby` 未被改写。
  - `vega_lite`：`validate_vega_lite_spec` 的稳定错误码；空白图（例如柱图使用 log 轴）分类为
    `zero_pixel_combination`。
  - `mermaid`：`validate_mermaid_diagram` 的稳定错误码，例如 `unsupported_statement`、
    `link_not_allowed`。
  - `fallback`：`assess_fallback_completeness` 的 `complete`/`diagnostic`/`missingConcepts`；
    自然语义改写不得假阴性，真实概念缺口仍为 `fallback:incomplete`。
- **比较与失败输出**：每次回放给出 `outcome`（`accept`/`reject`）与稳定 `classification`，与夹具
  的 `expect` 比较；还可核对最低召回率与缺失概念。失败信息必须同时包含 `capability`、`payload`、
  期望与实际 `errorClassification`，并指向夹具路径。格式错误的夹具、缺失夹具目录、重复 trace id
  与 `frontendPin` 丢失同样失败。
- **前端诊断码 pin**：`frontendPin` 只对前端源码做文本 pin，确保 `empty_chart`、
  `unsupported_statement` 等稳定诊断码仍存在；它不能替代前端渲染行为测试。
- **覆盖不可静默收缩**：`test_fixture_coverage_cannot_shrink_silently` 把夹具 id 集合与
  `DECLARED_TRACE_IDS`、每个能力必需的分类集合比对，删除夹具或缩小覆盖会失败。
- **边界**：回放的是提交的脱敏夹具与后端纯合同函数，不启动浏览器、不执行前端 TypeScript、不调用
  模型；夹具不是实时模型样本。前端真实渲染结果仍由既有 Vitest 套件验证。

### PROJECTION-* 检测语义

规则的存在理由（#1162）：统一投影 `app/services/learning_workspace_projection.py`（#1160）是「这个工作区
是什么」的唯一只读 owner，侧栏摘要（#1156）、Concept Map（#1158）与 Agent 上下文（#1161）都只能呈现它。
退化的形态永远是同一种——消费者嫌投影不顺手，就用地上的东西重拼一份：侧栏手里有资料单元，于是
`unit.keyPoints` 变成「学习节点」；Concept Map 同样把 `keyPoints` 升成正式 Concept；Agent 直接读候选 /
覆盖层 owner，拿到「只要概念」，却丢了这些概念所属的 workspace revision。三种写法本地都能跑，产出的是
第二份、没有版本的学习结构：它和用户刚看到的投影不再一致，学习者却把它当事实读。

两个模块，每个检测器都按合同形状 `detect_<rule>(root: Path) -> list[Violation]` 提供：

- `backend/tests/test_architecture_gate_projection_boundary.py`
  - `PROJECTION-CONSUMER-STRUCTURE`（`root` 为仓库根，与 G9 相同）。按面治理，面的判定是路径前缀或发现：
    - **unified projection consumer**：引用 `LearningWorkspaceProjection` 的前端模块，`DECLARED_CONSUMERS`
      断言「发现集合 == 声明集合」，改名或停止消费投影都必须显式改声明；
    - **sidebar learning summary**：`components/layout/` 与 `lib/study-thread/`。只禁资料结构字段，
      `LearningUnitResponse` 合法——`SidebarThreadsSection.tsx` 用它列出文档自己的章节，那是资料展示，
      不是学习结构；
    - **Concept Map projection view**：`pages/ConceptMapPage.tsx` 与 `concept-map/`，三者皆禁；
    - **legacy material knowledge map**：`components/study-thread/knowledge-map/`。它属于 Concept Map 面
      （它确实在画 Concept），早于统一投影；#1191 已移除把 `unit.keyPoints` 铺成 `kind: 'concept'` 节点的
      旧拼装，只剩资料单元节点与盲区筛选，新违规仍阻断。

    命中 `keyPoints` / `difficulties` / `LearningUnitResponse` 即违规。前端注释先剥离，且剥离跳过字符串
    字面量：`const u = 'https://x'; unit.keyPoints` 里的 URL 不会把同行后面的代码当注释抹掉。
  - `PROJECTION-AGENT-BYPASS`（`root` 为含 `app` 的目录）：`app/services/agent/**` 的**导入语句**与
    **字符串常量**用 AST 判定，命中候选 / 覆盖层 / workspace 读取 owner（`concept_candidate_projection`、
    `concept_overlay_projection`、`learning_workspace_service`、`build_*`、`read_workspace_concept_*`）
    或资料字段（`keyPoints` / `key_points` / `difficulties`）即违规。一条 import 只报最具体的那个目标。
    docstring 不算字符串常量，注释也不进 AST，所以「这里永不 import concept_candidate_projection」这类
    说明不会误报。反空转检查也走 AST：bridge 必须真的存在，且其 `_read_projection` 调用链里有对
    `read_learning_workspace_projection` 的 `Call`；只在注释里写一遍不算，缺 bridge 也报。
- `backend/tests/test_architecture_gate_projection_semantics.py`
  - `PROJECTION-UNCONFIRMED-FACTS`（`root` 为含 `app` 的目录）：投影模块按**声明 `writesFormalFacts`
    这个键**发现（新投影自动纳入），看字典字面量、`dict(...)` 关键字与模块级常量（含注解写法
    `STATUS_X: str = "confirmed"`）。`confirmed` 只在**真值常量**时报（`None` / `0` / `""` 不报，
    否则「未判定」会被当成事实），`status` 取 `confirmed`/`validated`/`mastered`、`writesFormalFacts`
    非 `False` 均违规。**有意不抓**透传 `value.get("confirmed") is True`：复制 owner 的标记不会凭空
    制造确认，假装它违规只会逼作者改写成更难读的形式。
  - `PROJECTION-LEARNING-UNIT-ANCHOR`：`ANCHOR_BUILDERS` 声明两个构造器、必需键与「是否绑定单元 revision」。
    判定读**实际构造的键**——字典字面量的字符串键，以及 `for key in ("documentId", ...)` 循环里
    `mount[key] = ...` 这种索引写入的常量元组；docstring 里提到键名既不算满足也不算违规。缺键失败
    （删掉 `contentRevisionId` 不是精简，是把锚点降级成自由文本），出现语义字段失败（锚点一旦带
    `title`，它就是换了名字的 Concept），`_add_learning_units` 把 revision 写成常量也失败（那把章节锚点
    钉在了它从未有过的文档修订上）。构造器被改名 / 删除同样失败。
  - `PROJECTION-STAMP`（`root` 为仓库根）：`STAMP_CONSUMERS` 声明三个消费者及其锚点，检查**限定在锚点
    函数体内**，不是整份文件：
    - TS：先按锚点找到函数（`_body_opening` 跳过参数里的解构花括号），再在函数体里找 `stamp` 与
      `revision` 的读取。属性访问（`projection.stamp`、`projection.workspace.revision`）和解构 / 改名
      （`const { stamp, workspace } = projection`、`({ stamp, revision })`）都算；
    - Python：解析 `stamp_fields` 的 AST，要求它返回的**每一个**字典都含
      `workspaceProjectionStamp` 与 `workspaceProjectionRevision`；只留在 fallback 分支里不算，
      注释里写 token 更不算；
    - 自算摘要（`createHash` / `sha256` / `hashlib`）在文件内任意位置都报。

每条规则的负向测试都在 `tmp_path` 里构造注入违规的合成树，断言报出的 `path` 指向注入文件、`line` 落在
违规行、`key` 以 `path` 开头、`detail` 带违规符号与修复提示；两个模块各有一条
`test_every_violation_names_a_file_a_line_*` 把「失败必须说清位置与修法」钉住，并断言 `detail` 不重复
`path:line`（位置由 `Violation.render()` 拼一次，其它门禁的渲染行为不变）。两者都匹配
`ARCH_GATE_PATTERNS`，`--list-arch-gates` 自动收集，`changed` 轨道因此会跑到。

**债务**：`architecture_baseline.json` 的 `PROJECTION-CONSUMER-STRUCTURE` 已无债务——#1191 移除了 legacy
知识地图从 `components/study-thread/knowledge-map/map-layout.ts` 的 `keyPoints` / `difficulties` 拼 Concept
节点的旧拼装，原来登记的两条债务同步清零。真实仓库测试仍跑 `assert_no_unexpected`（新站点失败 / 陈旧条目
失败），并断言检出集合恰好等于这份债务；新增违规直接阻断，不允许改成「已知可接受」。其余五条
PROJECTION 规则基线为空。

静态边界：这些是源码形状规则。

- 绕一层 helper 之后才读 `keyPoints`（`(unit as unknown as {...}).keyPoints`）、用计算键
  （`unit[field]`）、在别的模块先映射成 `points` 再消费，都看不见；
- `confirmed` 由表达式算出、用 `setattr`/`**kwargs` 拼字典、或从别的列推导，不报；只认字面量、
  `dict(...)` 关键字与模块级常量赋值/注解；
- 锚点键来自模块级列表（而不是同一函数里的字面量元组）时，门禁看不见它被构造；
- stamp 在消费者调用的 helper 里读取、或在声明文件之外重算，都看不见；TS 花括号扫描不建模模板字符串
  里的 `${...}`，可能提前结束函数体；
- 消费者、锚点构造器与 stamp 消费者的范围是**声明**而非发现，所以改名会让门禁变红，而不是让它静默失守。

### LEARNING-UI-* 检测语义

这组门禁来自 IU-06（#1177），覆盖 Learning UI 的六类重复退化，并额外保留统一投影读取的反绕过检查。
每条规则都由独立模块导出 `detect_<rule>(root)`，负向测试在 `tmp_path` 合成树里注入违规，断言失败信息带文件、
行号/符号和违反的语义；真实仓库测试仍跑 `assert_no_unexpected` 且基线为空（只许收缩，当前无债务）。

- `backend/tests/test_architecture_gate_learning_ui_formal_structure.py`：`LEARNING-UI-FORMAL-STRUCTURE`。
  前端注释剥离后扫 `pages`/`components`/`lib/workspace`/`lib/study-thread`，发现正式结构键直接取资料字段
  即报；后端 AST 扫 `app/**/*.py` 的字典字面量，正式结构键的值引用 `key_points`/`difficulties` 即报。
- `backend/tests/test_architecture_gate_learning_ui_projection_read.py`：`LEARNING-UI-PROJECTION-READ`。
  只检查声明/消费统一投影的前端文件与 Learning UI owner：不得绕过 typed client/transport，不得在投影
  owner 外调用 builder，不得导入 storage/SQL，选择器与 thread API 必须引用统一 reader。
- `backend/tests/test_architecture_gate_learning_ui_renderer_capability.py`：
  `LEARNING-UI-RENDERER-CAPABILITY`。AST 检查四个关键函数的 registry 调用仍在；前端 renderer 层禁止
  硬编码 `openui.*`/`explainer.*`/`text.*` 等 capability id，并要求 `ExplainerView` 调用共同降级链。
- `backend/tests/test_architecture_gate_learning_ui_html_sandbox.py`：`LEARNING-UI-HTML-SANDBOX`。
  前端只允许 `ExplainerSandboxFrame` 出现 `<iframe>` 且 `sandbox` 精确等于 `allow-scripts`；后端 AST
  检查 CSP 校验、持久化校验、脚本投影校验与 circuit HTML 渲染的 CSP 嵌入调用。
- `backend/tests/test_architecture_gate_learning_ui_event_evidence.py`：`LEARNING-UI-EVENT-EVIDENCE`。
  前端 UI 事件路径禁止直接网络/transport/evidence 写入口；后端提交路径禁止直接写 evidence/observation
  表的 SQL，并要求 `submit_artifact_answer` 调用 `record_observation` 且不直调 `submit_answer`。
- `backend/tests/test_architecture_gate_learning_ui_activity_mastery.py`：
  `LEARNING-UI-ACTIVITY-MASTERY`。后端 AST 检查 `mastery*`/`mastered` 键与赋值不为真值、不由
  `completed`/`activity_completed` 推导；前端禁止由 `completed` 计算掌握或渲染「已掌握」标签。
- `backend/tests/test_architecture_gate_learning_ui_fact_ownership.py`：
  `LEARNING-UI-FACT-OWNERSHIP`。共享合同常量/类型必须存在于 `learning_ui_contract.py` 且唯一；
  `SUBMIT_ACTION`/`SUBMISSION_OWNER`/`SUBMISSION_ENTRY`/`TEXT_FALLBACK_ID`/`ANSWER_SCHEMA_REF` 的事实字面量
  不得在别处复制。`text.markdown` 是能力注册表里的 capability id，允许出现处仅限：注册表自身条目
  （`visual_capability_routing.py`）、合同常量（`learning_ui_contract.py` 的 `TEXT_FALLBACK_ID`）、以及两个
  声明的首选链引用点（`learning_ui_selection.py` 的表达偏好链、`agent/teaching_turn_guidance.py` 的媒体形态
  首选链）——后两处是引用能力 id 而非重新声明事实常量，已在规则 docstring 与允许清单中写明。其余模块
  （包括新模块里的 `X = "text.markdown"`）出现该字面量即失败，失败信息点名文件、行号、重复的 capability id
  与允许位置；应改导入 `TEXT_FALLBACK_ID`。circuit/renderer 必须导入共享定义；模板/renderer 不得导入
  storage 或调用 artifact/activity 写入；前端 HTML decoder 不得声明学习事实字段，OpenUI adapter 不得
  自行提交或调用 observation writer。

静态边界：这些规则只看源码形状。运行期拼接的 URL/表名、经 `importlib`/`getattr`/别名隐藏的调用、
另一个 helper 里重命名的字段、计算属性键、以及浏览器运行时注入的 DOM/iframe 都不可见；
真实模型质量、真实学习者效果与浏览器实际渲染不在这些门禁的证明范围内（夹具是合成回放数据，不是评测结果）。

### G13 检测语义

规则的存在理由：#527 之前，一次模型调用能用多少完成 token、能跑多久，在客户端默认值、
`model_access._MAX_TOKENS` 与三个调用点里各有一份，而且**同一个动作**在两条 provider 路径上拿到
不同预算（2400/30 s 与 1200/30 s）。所有者改为 `app/services/model_budget.py` 的一张登记表。

三条同时生效，缺一条都留得下回退：

1. **声明必须存在且来自所有者。** `app/**` 里每个 `answer_with_context()` 调用都要传 `budget=`，
   其值必须是登记表行的名字——`from app.services import model_budget` 后的
   `model_budget.<ROW>`，或 `from app.services.model_budget import <ROW>` 直接引入的名字。
   传 `None`、传局部变量、传别的模块的常量都算违规。
2. **调用点不得自带数字。** 在传了 `budget=` 的调用里，`max_tokens=` / `timeout_seconds=` 出现数值
   字面量即违规（数字只能来自那一行）。另外，任何请求 payload 字典的 `max_tokens` /
   `max_completion_tokens` / `timeout_seconds` 键写成数值字面量也违规（`agent/provider_probe.py`
   的探测请求就是这样一条）。
3. **模块级不再声明完成预算。** `app/**`（登记表本身除外）模块级不得把数值字面量绑到以
   `MAX_TOKENS` 结尾的名字：在这个仓库里这个名字只表示完成预算，不允许有第二个。

不算违规（有意不抓）：`timeout_seconds=` 出现在**没有** `budget=` 的调用里（Agent runtime 关子进程
的 `adapter.close(..., timeout_seconds=5.0)` 不是模型调用）；模块级 `*_TIMEOUT_SECONDS` 常量本身
（它到不了模型调用——第 1 条要求调用点传登记表行）；运行时拼出来的值（`getattr`、按变量查表、
`importlib`）；提交前生成或构建期改写的代码。前端那一半（`frontend/src/lib/model-budgets.generated.ts`
必须与登记表一致）由 `backend/tests/test_model_budget_declaration.py` 检查，不在本规则内。

key 为 `<模块相对路径> -> <所在函数>`；同一函数内多处按行号升序追加 `#2`、`#3`。

## 检测合同

所有检测器遵循同一形状。共享合同（`Violation`、`iter_modules`、`string_constants`、`assert_no_unexpected`）在
`backend/tests/architecture_gate_support.py`；各规则的 `detect_*` 与测试在`backend/tests/test_architecture_gate_*.py`：

- `detect_<rule>(root: Path) -> list[Violation]` 是纯函数；`root` 是包含 `app`
  包的目录（本仓库的 `backend/`；G9 例外，指向仓库根）。这个形状本身就是身份：
  `detect_` 前缀 + 首个参数标注 `Path` + 返回 `list[Violation]` 即「这是一个机检模块」，覆盖集合
  自检（见「运行」）按它识别机检文件。
- 每条规则必须带负向测试：把同一个函数指向 `tmp_path` 下的合成目录树，证明注入
  违规后检测器确实失败。没有负向测试的规则不算门禁。
- `Violation.key` 是对照基线的稳定身份，`path:line` 只给人看。基线里已有的条目必须
  用能承受无关改动的 key（格式见下节「key 粒度」）。G2/G3/G4/G5/G6/G8/G9/G15 的基线现在为空，对应
  测试还断言它保持为空；给这几条规则新增豁免是一次需要评审的改动：同时改
  `architecture_baseline.json` 和那条断言，并把 key 换成稳定形式。G10 的基线不是空表，
  而是合同 §4.1 登记的 14 个只读例外——它只许收缩，不新增；`assert_no_unexpected` 的
  两个方向（新站点失败 / 过期条目失败）在这里同样生效。
- `assert_no_unexpected` 同时检查两个方向：基线里没有的新**导入点**要失败，基线里已经
  检测不到的旧条目也要失败（棘轮，只许收缩）。粒度是「一对关系里的一处导入」：
  已被豁免的关系下再加一处 import 会产生一个新 key，门禁会报警，不会塌缩进原条目。

## key 粒度

G1/G2/G10 共用同一个边界检测器，key 规则一致：

- 基础形式是 `<导入方文件相对路径> -> <目标模块>`，例如
  `app/storage/history.py -> app.services.question_delivery`。
- 同一对 `(导入方, 目标)` 只有一处导入时，key 就是上面的裸形式，不加后缀。
- 同一对关系有多处导入时，站点按 **行号升序** 编号：第 1 处沿用裸 key，第 2 处追加
  `#2`，第 3 处追加 `#3`，依此类推。例如历史豁免的两处
  `app/storage/history.py` → `app.services.question_delivery` 记为一条裸 key 加一条
  `...#2`。
- 每一处导入点都要在基线里单独有对应条目：在已豁免的关系下再写一行 import，会多出
  `#N` 这条新 key，门禁因此失败。这正是「塌缩成一条 key 会漏报」的修复点。

不会引起震荡的改动（key 集合保持不变，基线无需变动）：

- 同一文件内移动 import、增删空行、加注释、调整代码格式；
- 在 import 前后插入或删除与该边界无关的代码（行号变化不影响 key）；
- 交换同一对关系两处导入的先后顺序（裸 key 与 `#2` 的归属互换，集合不变）。

会改变 key 的情况（属于真实结构变更，需要同步更新基线并在评审中说明）：

- 新增或删除一处跨边界导入（新增得新 key，删除使对应条目变成「过期条目」）；
- 模块文件改名或换目录（key 里的导入方路径随之变化）；
- 改变 `from X import y` 中 `y` 是否为真实子模块，从而改变目标模块名。

注意：序号只依赖同一对关系内部站点的相对位置，不依赖绝对行号，因此行号漂移不会
产生误报。它的边界也要说清楚：key 表示「同一对关系的第 N 个站点」，**不是语法站点的
身份**。所以在同一对关系内删掉一处、又新增另一处（总数不变）时，key 集合不变，门禁
不会报警——它验证的是站点数量，不是每一处代码。纯新增（不删旧的）一定会失败，这一点
由 `test_g1_flags_a_second_import_site_of_an_exempted_relationship` 覆盖。

运行：

日常验证使用 `scripts/verify.sh`。定向后端验证会把脚本列出的门禁文件、DSH 启动冒烟测试和业务测试放在同一个 pytest 命令中。Linux 冒烟测试用本机 `cc` 编译临时 ELF 启动器，模拟 CI 的动态库查找条件。全量后端 pytest 会直接收集这些测试。

```bash
bash scripts/verify.sh backend --test tests/test_health.py
bash scripts/verify.sh backend --full
```

修改门禁规则或基线时，按 `docs/TEST_GATE.md` 使用全量后端验证。不要再先单独跑
几个门禁文件、再跑全量套件；那会重复执行同一批测试。

注意：定向轨道附带哪些门禁文件由 `scripts/verify.sh` 按路径约定收集，不再手工维护清单。
`ARCH_GATE_PATTERNS` 匹配 `backend/tests/test_architecture_gate_*.py` 与
`backend/tests/test_model_budget_gate.py`，`--list-arch-gates` 按稳定顺序（`LC_ALL=C` 排序、去重）
打印这份集合，路径相对 `backend/`。手工清单会漂移：#540 之前它只列了 5 个文件，于是 G11 的行数
基线和 G13 的预算门禁在多数改动走的定向轨道上其实没有执行，只有全量后端验证才跑到。另有一个
`BACKEND_SMOKES`（`test_agent_dsh_loader.py`）。

**覆盖集合自检。** `backend/tests/test_architecture_gate_collection.py` 断言「脚本收集到的文件
集合等于实际存在的机检文件集合」。机检文件按合同形状识别，不看文件名：模块级
`detect_<rule>(<root>: Path) -> list[Violation]` 函数。因此新增一条规则只要写成这个形状而没被收集，
门禁就失败并点名文件；反过来，被收集却不是机检的文件、收集到不存在的文件、`verify.sh` 缺失或
`--list-arch-gates` 失败，也都失败。自检自身也是这个形状的模块，所以它同样被这套集合覆盖，没有
任何允许清单能让它豁免自己。待校验的集合来自 `scripts/verify.sh --list-arch-gates` 的真实输出，
校验的就是脚本会跑的集合，不是另抄一份清单。

## 基线

`backend/tests/architecture_baseline.json` 按规则记录豁免，每条附原因。新增豁免必须
在评审里说明；修复后必须删除对应条目，否则门禁失败。G11 使用同目录的
`architecture_baseline_g11.json`（文件路径 → 当前行数上限），因为它的基线值是整数而非原因文本。
G17 的棘轮同样不是原因文本，而是「模块 → 允许保留的比较次数」，所以它放在
`backend/tests/test_architecture_gate_database_bytes.py::RAW_BYTE_COMPARISONS` 里，由检测器与过期条目检查
一起读；规矩和上面一致：只许收缩，修复后必须删行。

## 静态检测的边界

门禁不能证明下列情况，也不得对外宣称覆盖它们：

- 运行时拼接的 SQL（表名来自变量、`format`/`%`/字符串加法）。`executescript` 收到字面量
  时，其中的写语句会让门禁失败，但一个字面量只报第一处；运行期拼出来的片段看不到；
- 经 `importlib`、`__import__`、`exec`、`eval` 产生的导入；
- 提交前生成、构建期改写或配置驱动的代码路径；
- 跨仓库、跨进程的耦合；
- G7 只检测导入语句，不检测 `import app.b` 后通过 `app.b._name` 访问私有符号，也不解析赋值、`getattr` 或动态导入；星号导入采取保守失败策略；
- G11 只检测 `app` 下已提交的 `.py` 文件物理行数，不检测复杂度、职责数量、测试/脚本体积，也不限制单行长度。
- G13 只认「字面量」与「登记表绑定名」两种静态形态。抓不到：运行期取到的行
  （`getattr(model_budget, name)`、按变量查表、`importlib`）、把登记表行先存进模块级别名再传
  （别名绑定的仍是那一行，没有第二个数字，但静态上无法证明）、以及环境变量或配置文件在运行时
  改写客户端行为。它也**不**判断数值本身是否正确——那属于一次实测与评审（`Budget.evidence`）。
- G17 只认两种静态接收者（`db_path` 与 `database.get_default_database_path()`），所以换名中转
  （`p = db_path`）、`Path(...)` 构造、`os.stat`/`hashlib` 摘要比较都看不到；它也不判断断言本身是否
  合理（能用行/列断言的地方仍应优先用行/列）。
- G4 只抓「条件结构分支 / 三元分支 / 字典字面量 value 里出现状态值」且所在函数体至少出现两个不同状态值
  的写法。抓不到：条件在该函数外算好后作为参数传入（`_pick(cond)`）、状态转移表放在模块级常量而读取
  发生在另一个函数、状态值由 `getattr`/配置/运行期字符串拼出、以及把变量改名成 `state` 后只能人工看出
  语义的推导。G4 也不判断推导的**正确性**（合法性、前置条件），那些仍按 `ARCHITECTURE_CONTRACT.md`
  §4.6.1 由评审负责。
- G5 判断 `app/api/**` 中的 GET 处理器是否**直接**调用写连接入口。处理器调用的服务函数在内部
  开可写连接时看不见；`getattr(module, "connection")`、作为参数传入的工厂、`importlib`/`exec` 取得的
  入口同样看不见；裸 `sqlite3.connect` 由 G8 负责；`add_api_route` 与非装饰器注册的路由不在范围内。
  它也不检查事务：只读连接上再手写 `BEGIN;`（§4.2 已登记的 8 处债务）不在本规则内。

规则自身的范围限制也要如实写在这里：

- G6 只建模**显式的模块级 import 语句**。两类边界不覆盖：函数体内的延迟导入（本仓用
  它避免模块初始化期的反向依赖，但若函数在模块顶层被立即调用，其内部导入仍会在初始化
  期执行）；以及导入子模块时隐式执行祖先包 `__init__` 产生的边——本仓的
  `app/services/__init__.py`、`app/storage/__init__.py` 会重导出包内几乎所有模块，
  把这类边建模进去会让包本身永久成环，掩盖真正的初始化失败。
  `if TYPE_CHECKING:` 被保护的那一段导入不算运行期边——它不执行，而且正是打破类型期
  环的常规写法；`else` 和 `elif` 分支照常统计，它们在导入时确实会执行。只认
  `TYPE_CHECKING` 名字、`typing.TYPE_CHECKING`、`typing_extensions.TYPE_CHECKING` 三种
  写法；裸名假定来自 `typing`，若模块自己把同名变量赋成 `True`，这一段会被漏判。
  G1/G2 相反，仍然统计这类导入：它们判断的是依赖方向，不是执行时机。
- G3 覆盖单个字符串字面量中的写语句，包括冲突子句（`UPDATE OR IGNORE`）、SQL 注释，
  以及 schema 前缀（`main.review_tasks`、`"main"."review_tasks"`，点号两侧可夹注释）；
  双引号、单引号、反引号标识符用双写转义，方括号标识符不能含 `]`（SQLite 也不支持
  `]]`）。运行时拼表名、字符串加法、`%`、`format` 仍不覆盖。
- G8 只认**直接写出的调用**：`sqlite3.connect(...)`、`import sqlite3 as X; X.connect(...)`、
  `from sqlite3 import connect [as Y]; Y(...)`。`getattr(sqlite3, "connect")`、经
  `importlib`/`exec` 取得、或先把工厂另存别名（`open_db = sqlite3.connect; open_db(...)`）
  再调用的写法都看不到；扫描范围是 `root/app`，测试与 `scripts/` 天然在范围外。
- G9 是**文本级扫描**，扫描范围是全仓代码（`node_modules`/`dist`/`build`/`.venv`/`.logs`/`target`
  与 `frontend/scripts/`、`.claude/` 下的浏览器驱动不在内——后者是 C12 的 WebDriver 通道，归
  M7）。它挡的是：写成字面量的包名（静态/动态 import、require、re-export）、**以
  `@tauri-apps/` 开头的字面量**（所以 `import('@tauri-apps/' + module)` 与
  `` import(`@tauri-apps/api/${m}`) `` 都会命中）、以及三种 `__TAURI__` 全局写法。它挡不住：
  完全由片段拼出的包名（`const p = '@tauri'`）、从数据里读出的 specifier、通过别名间接取全局
  （`const g = window; g.__TAURI__`）、`window[key]`。注释会被先剥离（注释里的包名不会误报），
  但字符串字面量里只是提到包名仍会命中。它不能替代架构审查。
- G10 只挡**导入**，不挡导入之后的行为。已经在基线里的模块继续在 API 层写裸 SQL、开可写
  连接或自持事务，门禁看不见（对应 `ARCHITECTURE_CONTRACT.md` §4.2 的未清偿债务，靠评审）。
  粒度也是「一条 import 语句一条边」，不是「一个符号一条边」：`from app.storage.database
  import connection, readonly_connection` 只记一条 `-> app.storage.database`，在同一语句里
  追加同模块的符号不会产生新 key。要新增对另一个 storage 模块的依赖（另一条 key），仍然会被
  挡下；被放过的只是「同一模块、同一语句内多取一个符号」。

**文件名不是约束来源，`detect_` + 收集测试才是。** G17 的前身就是反例：同样一条判据、同样一批 AST 解析，
文件名不匹配 `ARCH_GATE_PATTERNS` 就完全不在定向轨道上，全量套件里仍然是绿的，于是 PR #615 带着 11 处
原始字节比较合进了 main。所以判断一条规则「有没有在跑」，只能看两处机器证据：模块是否暴露合同形状的
`detect_*(root: Path) -> list[Violation]`，以及 `scripts/verify.sh --list-arch-gates` 是否输出它
（`test_architecture_gate_collection.py` 比对这两个集合）。改名、换目录、只把断言挪进某个测试文件，
都不会让规则生效；反过来，规则写进合同形状之后，文件名只是让它被收集的手段，不是它的身份。

检测器只对自己能解析的源码断言。发现无法静态判断的写法时，应在评审中说明，而不是
放宽规则去“通过”。
