# ADR: OpenUI Catalog v2 与“运行时如何消费 skill”

- **Status: ACCEPTED**
- Scope: `feat/herdr-131` worktree。前后端同步的 Catalog v2（`diagram` / `codeTrace` / `plot`）、`bindSliderId` 联动、提示词 JSON 与前端白名单对齐、v1 旧数据兼容。
- 边界：不引入新依赖、不改数据库 schema、不改 `frontend/src-tauri/`、不在后端生成或解析 SVG。
- 修订（2026-12-17，#758 / PR #772）：Catalog 组件表与 `render_openui_catalog_v2_guidance()` 已移到 `backend/app/services/agent/openui_catalog.py`；v1 段从 `system` 删除，v2 完整规范不再进 `system`，改为每 run 发布为 `openui-card-catalog` 文档、由 `skill` 工具按需加载，`system` 只留一行目录与触发条件。下方决定 5、6 与 Consequences 末条的旧表述保留作历史，已被本条取代；其余决定仍有效。

## Decisions

1. **Catalog v2 只做加法。** 前端 `frontend/src/lib/workspace/openui/catalog.ts` 从 8 个组件扩到 11 个：
   - `diagram`：`nodes[{id,label,group?}]` + `edges[{from,to,label?}]`，`layout` ∈ `flow|tree`；
   - `codeTrace`：`code` + `steps[{line,note}]`（1 起行号）；
   - `plot`：`xMin/xMax/yMin/yMax` + `points[{x,y}]` 单序列；波形是“x 为时间”的退化情形，不另开组件。
   - 新增两种属性形状：`records`（带字段规格的对象数组）与 `enum`。属性名仍由 catalog 白名单声明，`validate.ts` 只按声明校验。
2. **v1 数据必须继续渲染。** 版本号升到 2，但 `SUPPORTED_CATALOG_VERSIONS = [1, 2]`：v1 文档是 v2 白名单的严格子集，所以只用同一套校验器，不维护第二套 v1 规则。`artifact.catalogVersion` 保留原值（v1 卡片仍显示 `catalog v1`）。未知版本（例如 3）仍降级为只读原始文本。后端新写入的 artifact 标记 `ARTIFACT_CATALOG_VERSION = 2`。
3. **后端不生成、不解析 SVG。** 图形组件只接收结构化数据（节点/边、点坐标、代码行号与步骤），SVG 由前端 JSX 画。`app/services/agent/tools/artifacts.py` 与 `app/services/artifact_service.py` 仍只存储模型给的 `blocks`，不解释组件；形状不对的 `svg`/`html` 属性在 `validate.ts` 被当作未知属性忽略。
4. **`bindSliderId` 是同一张卡片内的只读联动。** 值是 `slider` 组件的 id；解析在整份文档规范化之后做（slider 可能排在引用者后面）：
   - 目标不存在/不是 slider/没有数值范围 → 删除该属性并告警（`invalid-bind`）；
   - `plot` 用它把标记夹到横轴 `[xMin,xMax]`；`codeTrace` 用它 `round` 后夹到 `[0, steps-1]` 选当前步骤；
   - 只改本地显示，不产生提交、不写库；滑杆自身输入边界仍是 `min<max`、`step>0`、`value∈[min,max]`，读取时再夹一次。
   - 范围明显无意义（滑杆区间与横轴无交集 / 与步骤数不对应）只告警、保留联动，由渲染层夹取。
5. **提示词里的 JSON 与前端白名单同源校验。**（#758 起所有者移到 `openui_catalog.py`）`backend/app/services/agent/prompt.py` 新增 `OPENUI_CATALOG_V2_COMPONENTS`（组件 → capability + 精确属性名）与 `render_openui_catalog_v2_guidance()`。`backend/tests/test_openui_catalog_consistency.py` 直接解析 `catalog.ts` 的 `OPENUI_COMPONENT_NAMES`、每个组件块与 `props` 键，与 Python 表逐项比对：任何一侧改名/增删都会失败。
6. **#130 的 v1 段保持原样，v2 段只追加。**（已被 #758 取代：两段都不再进 `system`） `STRUCTURED_TEACHING_GUIDANCE`（v1）一个字符都不改——它里面 `comparison.leftTitle/rightTitle`、`slider.title/initialValue`、`hint.title/text` 与前端 v1 不一致，由 #130 对齐。引入点写在 `prompt.py` 的 `# --- #131 引入点` 注释块：v2 段 = `OPENUI_CATALOG_V2_COMPONENTS` + `render_openui_catalog_v2_guidance()`，只被 `build_system_prompt()` 追加在 v1 段之后。v2 段自身声明“属性名以本表为准”，因此联调期间模型不会拿到两套互相矛盾的权威表。
7. **“定义辨析不硬画图”写进提示词规则。** 只有概念有结构（流程/层级/因果/依赖）、代码逐行执行、或数值随参数变化时才用 `diagram`/`codeTrace`/`plot`；纯定义辨析优先 `comparison`/`markdown`。理由：把两条定义塞进两个框里没有增加结构信息，只是模板味。

## Skill 可跟踪原则与运行时消费方式（原切片记录）

Catalog 和旧卡兼容决定仍有效。下述 DSH 无工具、仅 Native 消费 Catalog 的记录仅适用于 #131 当时。后续 DSH 按获准 run 发布产品内置 Skill 和 MCP 工具，Native 执行循环已退役；仍不读取开发仓库 `.agents/skills/**`。现行范围见 [当前实现](../CURRENT_PRODUCT_SCOPE.md) 与 [退役记录](../reports/DSH_WINDOWS_BUNDLE_AND_NATIVE_RETIREMENT.md)。

1. **可跟踪的 skill**：仓库只跟踪与产品行为直接相关、可离线执行、无用户私有内容的 skill（`.agents/skills/zhifan-*`，供开发 Agent 按 `AGENTS.md` 工作流读取）。用户级 skill（例如 `karpathy-visual-explainer`，存放在开发者自己的全局 skill 目录）是**个人资产**：只读参考，不整文件复制进仓库。其产品相关部分（四段式叙事、对照优先于装饰、定义辨析不硬画图、导出 HTML 的 CSP 底线）以“编译后的契约”落地为 `prompt.py` 常量 + 前端白名单，而不是把 SKILL.md 当运行时输入。
2. **运行时消费方式**：产品运行时**不读** `.agents/skills/**`。
   - 桌面发行包只带 `backend/`（`scripts/package_windows_portable.ps1` 从 `backend/` robocopy），任何运行期读仓库根 skill 路径的实现在打包后必然失效；`test_runtime_never_reads_skill_files_from_disk` 扫描 `backend/app/**/*.py` 禁止 `.agents/skills`、`SKILL.md` 字面量。
   - DSH 路径的 `convergence.patch.yml` 已静态禁用 `tool-skill` / `skill-filesystem` / `agent-instructions`，因此 DSH 既不读 skill 文件、也不会把 checkout 的 `AGENTS.md` 注入提示词；该路径当前也没有模型可调用的工具面（workspace MCP 未接入），系统提示只有 persona。
   - 带 `artifact.create` 工具面的 native（OpenAI 兼容）运行时是唯一消费 Catalog 指引的路径：`build_system_prompt()` 是唯一入口，`NativeOpenAIRuntime` 把它作为 `messages[0]`（system）发送。
3. **验证证据与不证明的部分**：
   - 已证明：提示词构造包含 v2 段；真实 `NativeOpenAIRuntime` 代码路径发出的请求在 HTTP 边界被捕获（`FakeHttpClientFactory`）且 system 消息包含 v2 组件与“不要硬画图”；前后端组件/属性名由测试强制一致；运行时源码不含 skill 文件读取。
   - **未证明**：真实模型会遵守这些规则。捕获的 provider 是测试替身；真实 provider 需要凭据与网络，本任务未运行（`acceptance_agent_runtime.py` NOT RUN）。任何“模型生成效果”的说法都必须区分**产品 Provider**与开发期 **Pi Provider**（本任务未用 Pi Provider 生成内容，也没有把 Pi 侧的观察当作产品行为）。
   - 视觉效果未在浏览器/桌面真机打开验证；前端只有几何/渲染单测与 vitest 断言，不宣称“视觉已验证”。

## Consequences and known limits

- 图形布局是确定性的极简分层/等距排布，不引入布局库；节点上限 12、点上限 120，超出白名单的组件仍按既有规则降级为说明块。
- `plot` 只支持单序列；多序列、坐标轴刻度自动生成、波形专用交互都没有实现。没有实现“表达式求值”——模型不能给公式，只能给点。
- `diagram` 的边标签在密集图上可能重叠；当前只做截断，不做避让。
- ~~提示词仍有两段 Catalog 说明（v1 段 + v2 段），在 #130 合并前这是有意的过渡状态；#130 对齐 v1 段后，v2 段保持不变即可。~~ 已被 #758 取代：`system` 前缀只留 `openui-card-catalog` 目录行，完整 v2 规范按需加载；前缀字节稳定性由 `backend/tests/test_coach_prefix_stability.py` 覆盖。
