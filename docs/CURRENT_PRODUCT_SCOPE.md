# 知返当前实现与验证事实

更新：2026-12-21 视觉效果调查与实现（#1065–#1068，候选 `1071aefe`，后续审核修复候选）：只核对 §6 工件与交互式讲解行的 tree 通用场景、`textAlternative`/`fallbackBlocks` 投影、降级/一次重试策略及 L3 评测入口源码事实；其余行未重跑。2026-12-19 W3 人工发布清单增量复测（修复后候选 `440908d9`）：W3-1 安装/卸载、W3-2 正式首次启动、W3-3 便携 Python/DSH 与缺运行时按名失败 PASS（修复 `8c7940c5` 暴露的可见控制台窗口与 release PATH 回落；保留冷启动观察）；W3-4/W3-5 NOT RUN、W3-6 BLOCKED（Windows 安装版 L3 仍未执行）；W2 证据沿用 #974（候选 `d9db22b9`，本轮未重跑）。2026-12-18 真实桌面/Windows 验收（候选 `d9db22b9`）：Windows 11 VM 的 `acceptance` 18/18、`business` 15/15、`smoke` 7/7 与 Linux 本机 `verify-linux.sh --desktop`（Playwright primary 85/0/0、restart 35/0/0、WebKitGTK 历史回读）通过（§7）；12-13 后新增面仍未覆盖（W3 增量见上条）。2026-12-18 二次核对（基线 `e80f66b0`）：逐行复核 §2/§3/§5/§6.2/§6.3/§8/§9 的旧行，修正资料自由问答入口、笔记编辑位置、资料历史摘要读取、工作台视图、工件演示形态、Agent 快照与工具目录、版本号，并移除已修复缺口（静态路径边界、健康身份探测、上传阻塞/读取量、历史列表逐条详情读取、无来源线程双练习入口、前端镜像条件常量）；§2.1 与 §7 历史证据条保持原基线记录未重跑。2026-12-18 按当前 HEAD `98cefba1` 核对 12-13 之后的主线用户可见面：补 `/coach/now` 路由清单，新增轻量定时自测、笔记草稿局部求助、线程疑问/返回/收尾、换版回看、开放成果自评与撤回复习、教练错题纠正、到期复习同题面读取、学习选择只读投影、Agent 草稿/确认/重放、目标与计划工具、12-16~18 前端 UX 改版；B04 2D 小样与 100 场景首批只作自动化证据（§7）。本轮只核对了这些新增行与路由清单的源码事实，其余旧行未重新核对。2026-12-13 补记 #760：released 的单元目标不再永久退出每日队列（只排最后、保持到期），观测动作分为作答／声明暂时不会／跳过三态（§2 证据与复习一行）。2026-12-13 核对 §3 首页、§6 主导航源码与首页裁决。2026-12-11 补记 W4「随堂题包题型与未判定回执」（§6.2 一行），只核对了该行的源码事实，其余行未重新核对。2026-12-01 收盘本轮 DOM 交付：按 #287 改写 §6「资料导入与 LU」一行为「资料导入与教学组织」（默认按需组织），并按 #285/#286/#288/#289 补 §3 §6 §7 §8 的能力、证据与缺口；基线推进到 `main@a3a1f450`（本轮两条旅程、打包与 main CI 均在该基线上跑过）；此前 2026-11-22、2026-11-28 的核对记录保留；2026-11-22（文档治理：结构、导航事实与缺失能力）；2026-11-28 补核 §3「首页与导航」、§6「资料导入与 LU」「主导航」三行——按 #223 合并 `455c79fd` 记录 `/` 改为今日学习台、问题表单移到 `/threads`、资料导入一步直达工作台；其余行未重新核对。静态源码基线：`main@e80f66b0`（2026-12-18 二次核对，#970 合并之后）；`main@a3a1f450`（2026-12-01，DOM-01..05 全部合入之后）、`cb714061`（PR #134 之后）与 `b6f4b1a6`（导航三行）为旧记录，保留可追溯。
本文件只记录该基线的**代码事实**；目标产品看 [PRD](PRD.md)，执行入口看 [路线图](ACTIVE_DEVELOPMENT_ROADMAP.md)。

结构：§1 核对边界 · §2 架构事实 · §3 能力矩阵（概览）· §4 验证与发布 · §5 仍需处理 ·
§6 当前实现与入口（详细）· §7 已有证据 · §8 缺口与风险 · §9 历史候选 · §10 Source of Truth。
状态词只在本文件使用，含义见 §5 末尾；任何 `VERIFIED` 缺 SHA/平台/场景之一即降级为 `INTEGRATED`。

## 1. 核对边界

2026-11-06 首轮（当时宿主为 Tauri/Rust，属历史记录）：读取 GitHub 主线目录、路由、Transport、Python worker、配置/凭据与既有合同，核对当时 454 条主线可达提交与开放 PR。
2026-11-22 复核：在 `cb714061` 上重新核对路由表与导航入口、`app/services`/`app/storage`/`app/api` 模块与迁移清单、Agent 与工件链路、API 层写入点与既有合同；**未运行应用、真实模型、数据库迁移、桌面包或 Windows 验收**。
2026-12-18 二次复核（基线 `e80f66b0`）：静态核对 §2/§3/§5/§6.2/§6.3/§8/§9 的既有条目与源码/路由/迁移，并运行文档与验证地图检查；**未运行应用、真实模型、Windows 或桌面包验收**。

IMPLEMENTED 表示源码存在；INTEGRATED 表示正式调用链静态接通；两者均不等于本轮运行通过。
历史测试只在原候选与场景内有效。新产品 PRD 不作为实现证据。

## 2. 当前架构事实

- 浏览器开发：React → `src/lib/api.ts` → `transport.ts` 的 HTTP 分支 → FastAPI。
- 正式 Desktop 业务：React → api/Transport → `desktop-api.ts` → 生成的 `desktop-client` → `window.mygo.call("Desktop.*")` → Go/MyGo 宿主（`desktop/`）→ stdio NDJSON → Python worker → ASGITransport → FastAPI。
- 正式桌面业务不依赖 uvicorn 或固定业务 TCP 端口；Vite、HTTP 开发与验收端口属于各自环境。
- Go/MyGo 宿主（`desktop/main.go`、`desktop/backend.go`、`desktop/internal/ipc`、`desktop/internal/worker`）负责进程、请求关联和协议传输；业务与 SQLite/文件仍由 Python 核心处理。
- 配置与凭据分开；Windows 凭据使用 DPAPI，其他平台为受限权限独立文件，不声称等价加密。普通配置不保存明文 Key。
- Transport 已有 signal/timeout 和 IPC cancel 路径；页面是否传 signal、后端取消后的业务原子性仍需逐用例核验。

依据：[Transport](../frontend/src/lib/transport.ts)、[desktop-api](../frontend/src/lib/desktop-api.ts)、[配置 client](../frontend/src/lib/desktop-config-api.ts)、[Go 宿主](../desktop/main.go)、[worker](../backend/app/ipc_worker.py)、[secret store](../backend/app/services/secret_store.py)、[IPC 合同](DESKTOP_IPC_PROTOCOL.md)。

### 2.1 教学技术收敛核对（2026-12-08 静态基线 `aa790c0`）

本小节仅覆盖本轮核对过的学习执行链，不把历史验收迁到本提交。以下是实际连通的部件与差距，而不是新规范：

| 路径 | 已有实现 | 尚未满足或未验证 |
| --- | --- | --- |
| 资料到学习线 | React 经 [Transport](../frontend/src/lib/transport.ts) 走浏览器 HTTP 或 MyGo IPC；桌面的 Go 宿主（`desktop/backend.go`）启动 Python worker，[worker](../backend/app/ipc_worker.py) 经进程内 ASGI 调同一 FastAPI 应用，业务仍由同一领域服务与 SQLite 持有。资料可先阅读、再组织单元；问题也可直接开学习线。Goal/Objective 不等于单元、线程或卡片。 | 局部源码核对不是重跑打包或整条真实学习旅程。 |
| 教练与现场 | [run](../backend/app/services/agent/run_command.py) 装配近期对话和有界的领域上下文；[DSH](../backend/app/services/agent/dsh_launch.py) 按 run 发布允许的产品 Skills 和 MCP 工具，运行回执与领域提交分开。题包、互动讲解、挑战点评等仍有专用模型调用；共用对话身份不等于同一事实投影。 | 普通教练的线程上下文已带本题当前未提交的题（作答前投影，无正确键）与本线程真实到期（#743），未直接投影的是用户另指的挑战与提交；受限 `document.read_unit` 仅返回授权摘录。挑战点评仍要求追问，专项复盘按可绑题预选建议；未证明只改提示词就足够。 |
| 工件、作答与失败 | [OpenUI 提交](../backend/app/services/artifact_service.py) 按工件、修订、组件记录观察，再委托已有判定/复查所有者；卡片与新绑定题面可同事务落库。桌面取消守卫约束未提交写入，不撤销已提交事实；模型点评失败不抹去已存回答。结构化图与可交互讲解并存，后者部分例子有 [确定性计算](../backend/app/services/explainer_param_demo.py)。 | 展示、草稿和本地联动不等于正式作答；没有通用任意仿真或 AI 开放题正式判定验收。 |
| 证据、正式 Policy、复习 | [解释器](../backend/app/services/evidence_interpretation_service.py) 有界解释冻结的 `retrieval_access` 表现；正式 Policy 有内部投影与 Action Session 消费，不是课堂调度器。FSRS 复用 Unit／ObjectiveVersion 卡；[release queue](../backend/app/services/release_projection_service.py) 的每日选择保留已 released 的单元目标，只把它排在最后（答对拉长间隔、不取消到期）；声明跳过／暂时不会不写复习历史也不改到期。 | 持续保持仍按既有 FSRS-7 参数与 0.9 目标留存排期（#760 用例实测：跨日释出后 66 → 214 → 655 天递增），不是「3／7／30 天」这套数字；无资料正式路径仍受冻结文本标准与来源条件限制，不等于已交付免逐字、通用自由探索复习。开放讨论只记观察；评分映射、开放自评和长期复习身份未验证。 |
| 跨天与适配 | 线程、检查点、提交、对话与到期各由原所有者恢复；[M1](../backend/app/services/agent/recall_projection.py) 已接线，是有范围和预算的只读召回。[B01 个性化事实](../backend/app/services/agent/personal_facts_projection.py) 只读投影背景、已确认记录、被取代判断、相反新证据与用户纠正，带真实来源与按 [A14 控制表](../backend/app/services/agent/memory_control.py) 计算的授权依据；撤回在状态所有者侧按来源过滤全部分组副本（含全局线程与 reviewPressure），不再由下游投影硬编码状态形状，并在 prompt 与面板逐字段契约中校验。旧弱点任务与线程下一步可成为有限线索，不是当前 FSRS 或事实终判。 | 未证明不同入口跨天都恢复到用户当前指向的提交；跨线程原文回读 M2 与真实长期适配收益不作为已交付。B01 只有自动化测试（后端/前端单测，静态字段契约），未运行真实模型或桌面验收（`NOT RUN`），不新增画像表、后台任务或迁移，也不写正式 Evidence。 |

## 3. 产品能力矩阵

| 能力 | 主线静态事实 | 未完成/未验证边界 |
| --- | --- | --- |
| 资料导入、阅读、回忆、自评、历史与再次复习 | 已有资料主路径与正式路由；PDF/DOCX/Markdown/PPTX 基础路径已有代码 | 复杂版面、扫描内容、语义质量和当前 Windows 完整业务验收未在本轮执行 |
| Goal/Objective/Evidence/Policy/Action Session | 能力目标与证据链**已有产品入口**：`POST /api/objectives` 可从零素材创建并密封目标（#285），`POST /api/objectives/{id}/instruments` 生成仪器，`GET /api/objectives/{id}/evidence` 与 `.../claim-profile` 只读给出账本与结论（#286）；三种仪器家族（既有 `whole_contract`、新增 `criterion_text_contract`、`material_set_contract`）各声明一维，`no_executable_instrument` 是显式失败而非空结论；无来源线程的工作台内有「能力目标」区（#288 P2 前端接线）；`POST /api/study-threads/{id}/objectives` 把目标版本与线程绑定在同一事务里，从 `/threads` 点回该线程即回到上次密封的版本与已有作答（#153） | 不等于统一学习 Agent、多目标计划或完整产品入口已交付；Policy 对两个新覆盖维度只 abstain、不选动作；多来源题目生成仍被显式拒绝 |
| Transport 与 IPC | 已合入 main；不是“下一阶段才迁移” | 新能力仍须验证两种传输与失败路径；代码存在不等于当前包已验收 |
| 凭据隔离 | DPAPI/独立 secret store 已存在 | 不等于完整安全评估，不能改回普通配置或日志 |
| 首页与导航 | 根路由 `/` 展示「今天」（`frontend/src/pages/TodayDeskPage.tsx`）。根据真实复习与学习记录给出一个可切换的行动，保留主题创建和文件导入。复习清单汇总到期卡、可续接的到期排期与最多五个未结束会话，其他排期另列。最近学习最多三条。到期卡提交后按队列继续或结束本轮（`frontend/src/pages/DueReviewPage.tsx`）。问题表单与完整记录在 `/threads`，资料库在 `/upload`。按需组织模式下导入只打开资料。一级入口为「今天」「资料」「练习」「笔记」，设置固定底部。`/materials` 提供导入、资料管理、章节树、自由课题和目标计划，`/practice` 提供按资料练习、闭卷回忆、薄弱点和按资料查看作答记录（`frontend/src/pages/StudyCollections.tsx`）。旧路由按 [DECISIONS](DECISIONS.md) 2026-12-04「旧路由处置表（#159 收口）」与 2026-12-05 追加裁决逐条处置：`/overview`、`/review`、`/read`、`/reading`、`/recall`、`/history` 这 6 条**裸别名已删除、不再注册**（产品负责人 2026-12-05 裁决），与未知路径走同一条兜底 `*` → replace 回 `/`。仍保留并渲染自己页面的：`/analysis`、`/analysis/:documentId`（学习地图）、`/goals`、`/goals/:goalId`、`/notes`、`/threads`、`/threads/:threadId`、`/upload`、`/review/due/:cardId`（到期复习）、`/read/:documentId*`、`/reading/:documentId*`、`/recall/:documentId/:unitId`、`/history/:documentId*`、`/study*`（学习工作台）、`/weakness*`（弱点）、`/settings`（设置）、`/coach/now`（全屏教练「现在」，`frontend/src/pages/CoachNowPage.tsx`，只读今日事项与 30 分钟计划）。`/learning` 仍可达但只声明路径：它是应用壳的常驻工作区，不渲染页面元素（依据：`frontend/src/routes/app-routes.tsx`、`frontend/src/routes/index.tsx`、`frontend/src/lib/routes.ts`、#159 收口） | 首页形态已于 2026-12-13 裁决，见 [PRD](PRD.md) §5。此处仅记录源码行为。 |
| 学习线程工作台 | `StudyThreadPage` 三个工作台视图（1. 讲解 / 2. 巩固测验 / 3. 坑点笔记，`frontend/src/lib/study-thread/workbench-view.ts`）、线程列表、断点与下一步、题目标准判定、按题绑定工件与跨天恢复的持久化（`study_threads`/`checkpoints`/`challenges`/`receipts`，m0020–m0022）；解释/笔记/练习三 pane 的内容相位（未生成 / 读取中 / 生成中 / 已就绪 / 失败）由 `frontend/src/lib/study-thread/pane-content-state.ts` 统一持有（#189） | 视图顺序与类型是**当前实现**，不是目标 UX；教练决策与「按具体内容自由开窗」仍是提案（PR #135） |
| 启动界面 | 独立启动台已移除；启动门 `AppStartupGate` 负责启动/重试，诊断入口在设置页 | 失败重试与诊断的 Windows 真机验收未收口（issue #76） |
| 统一 Agent、工件与 OpenUI | Agent run 生命周期、对话消息、工具策略快照、动作确认/授权、工件创建（`artifacts`，`renderer_kind` 区分 openui/lesson/interactive_html）、用量记账、启动期 DSH 装配已有代码与路由（`/api/agent/*`、`/api/artifacts`） | Windows 便携包默认装配 DSH，源码运行可配置 `ZHIFAN_DSH_BIN`；有限教学方法、受控工具和交互卡片已有可达路径；自主切换教学方式、精准现场与长期适配质量未在本轮通过产品验收，见 §2.1 |
| 模型配置 | 已有配置、连接测试及 OpenAI-compatible 适配 | 多配置、所有网关、订阅额度统计和教学质量须各自验证 |

依据：[路由表](../frontend/src/routes/app-routes.tsx)、[API 注册](../backend/app/api/router.py)、[前端业务入口](../frontend/src/lib/api.ts)及对应服务。API endpoint 存在不等于产品 UI 已接入。

## 4. 验证与发布

- 历史 PR #55、#67、#68 以及 R1/IPC 报告保留各自的提交、平台与结果，不改写为当前 PASS。
- 2026-11-22 的文档治理只核对**静态源码与文档引用**，未运行应用、真实模型或桌面验收；那部分一律 `NOT RUN`。
- 2026-11-06 查询本仓库 GitHub Releases 返回空列表。这不证明其他分发渠道不存在安装包；旧 README 的“当前公开可下载 v0.1-alpha”缺可核实资产，不继续写成事实。
- 源码版本标签、提交、打包产物、公开发布是不同状态；本轮不修改版本号，不宣布产品可发布。
- 完整发布仍遵守 [TEST_GATE](TEST_GATE.md) 和 [GIT_WORKFLOW](GIT_WORKFLOW.md)。

## 5. 仍需处理的事项

| 项目 | 状态与处置 |
| --- | --- |
| R1-005 ReviewTask 双形状 | 阶段 1 已经 PR #134 进入 main：弱点侧不再生成复习任务（`reconcile_*` 返回 `created=0`）、历史 `legacy_weakness` 只读（409 `LEGACY_WEAKNESS_READ_ONLY`，`backend/app/services/review_task_service.py:54`）、`legacy_recall` 仍可写。该行为最初实现于 2026-11-13 的**未合并分支** `bb152348`，不是直接合入的 SHA。`validated` 的长期展示方式仍待产品决定 |
| R1-014 failed 资料是否接管会话 | 产品决定已有：failed 资料可在新 tab 打开并显示错误，原有有效活动的阅读位置与身份不变（[DECISIONS](DECISIONS.md) 2026-11-05「Desktop V1 A 波次」）。实现与验收 **NOT RUN**（本轮未核对）；`R1_BACKLOG` 仍标 `BLOCKED` 属历史任务状态 |
| 已发现的规范冲突 | 审查规则、导航形态和默认首页均已裁决，见[文档地图 §7](README.md#7-冲突裁决记录)。其他未决机制仍按该节区分。 |
| 一致性备份、历史规模与解析风险 | 旧报告是问题来源，实施前对当前候选复现和界定影响 |
| 旧 HTTP 启动/身份修复候选 | 与已落地主线 IPC 重新比较，不能整条合入过时启动逻辑 |
| 用户本机工作与未推送更新 | 本轮未访问；后续开工先核对实际 worktree，不覆盖未知改动 |

- **IMPLEMENTED**：本基线源码已有实现。
- **INTEGRATED**：正式路由和调用链静态接通，不代表本轮运行通过。
- **HISTORICAL EVIDENCE**：注明候选 SHA、平台和场景的既有记录，不外推到全部功能。
- **INTERNAL-ONLY**：内部服务已有，但没有完整用户入口。
- **PENDING ACCEPTANCE**：需要精确候选上的真实验收，不能因实现存在就标 PASS。
- **CANDIDATE / DEFER**：后续产品候选或延期，不计当前交付。

旧版 `6717e73`、`242eb1b`、`63bd828` 基线及“3C/3D 未提交候选”表述
是历史任务快照，已不代表本基线。旧版全文及授权保留在 Git 历史。

## 6. 当前实现与入口

### 6.1 架构与存储

Go/MyGo 宿主（`desktop/`）+ React + 本地 Python FastAPI（开发/浏览器用 uvicorn，桌面经 worker ASGI）；SQLite、FTS5、原文件和
revision sidecar 构成存储。Windows Desktop 是主要交付形态，当前无账号或云同步。
当前组合适合单用户工作台；本轮没有性能、Windows 包体或运行可靠性的新增测量。

### 6.2 用户流程

| 能力 | 本基线可核对事实 | 入口 / 限制 |
| --- | --- | --- |
| 资料导入与教学组织 | PDF/DOCX/Markdown/PPTX 解析与 Chunk 已存在；**导入只产生可读资料**，教学分组由显式「组织教学」动作按需产生（#287 P4 默认）：`POST /documents/{id}/generate-learning-units` 可带声明区间，返回「已组织 / 未组织」覆盖报告；`GET /documents/{id}/teaching-outline` 只读给出资料结构。**导入的颗粒度就是学习颗粒度**（#396 裁决，落地于 #414）：一个单元 = 一个顶层章节，没有标题的资料 = 整篇一个单元、标题用资料名；相邻小节在 chunk 层合并到 800~1200 字，chunk 不跨章节。**一个笔记 = 一份资料**（#424）：`POST /documents/import-batch` 一次读一个目录 / 一份路径清单 / 一组文件内容，逐文件返回 `imported[]` 与 `failed[]`，部分失败仍是成功响应（已导入的资料留下并在列表可见）；资料身份是内容指纹（与 `metadata.json` 的 `sourceFingerprint` 同值），同样的字节再导一次返回既有资料、不产生副本。Markdown 文字目标地址保留，LU 要点分句已保护标识符内句点并保留所选句子 | 资料页 `/upload`（选文件 / 导入文件夹）或今日学习台投入框 → 解析就绪后进入学习地图 `/analysis/:id`；没有章节时侧栏显示资料结构与该显式入口，点章节只打开阅读视图、不建线程。批量入口的 `organizeUnits` 由请求声明，前端按开关决定是否在导入时声明组织（默认按需 = 只产生可读资料）。重解析只重建可读正文（chunks + revision），不新建、不改写、不重排单元：未组织的资料重解析后仍是 0 单元，已组织的资料保持数量、顺序与标题（单元保持它被组织时的 revision，因此重解析后当前版本列表为空，需再显式「组织教学」一次才回到地图；#414 不隐式重排章节）。回退：`ZHIFAN_UNITS_ON_DEMAND=0` 时前端打开资料地图会自动调用组织接口并选中第 1 个单元（组织仍是显式接口请求，不是导入或读取的副作用）。同一路径改了内容再导入会得到一份新资料，改动回流既有资料仍走「重新解析」。摄取是单事务：解析在事务外，正文、chunks、完整性校验与 `ready` 在同一个 `BEGIN IMMEDIATE` 内提交，0 chunk 在落库前被拒绝（`NoChunksError`），`documents.status` 没有 `parsed` 中间态；历史 `parsed` 行由迁移 `m0553` 一次性收敛为 `ready`（有非空 chunk）或 `failed`（一个非空 chunk 都没有，见 [DECISIONS](DECISIONS.md) 2026-12-07）。`POST /documents/{id}/reprocess` 不校验 `status`，`failed` 行可重试，但 0 chunk 的源文件重试仍然返回 `422 NO_CHUNKS`；资料页 `ready` 行给重新解析入口；非 `ready` 行也提供「重新解析」与「查看已有历史」（#581），0 chunk 失败仍给出明确错误。不是全格式/复杂版面保真保证 |
| 完整有效正文阅读 | reading API 与 ReadingPage 已接通；DOCX/Markdown 使用逻辑来源，PDF/PPTX 保留 PAGE_SCOPE 边界 | 正文页；页级内容可能含相邻单元，不宣称精确字符定位 |
| 资料内问答（阅读页） | `POST /api/documents/{document_id}/ask`（FTS5 + LLM，`topK` 1–10 默认 5，返回原文引用）；阅读视图 `ReadingQaPanel` 一次一问，引用可点回原文，经统一 Transport 走 HTTP/IPC；空问题 422 `INVALID_QUESTION`，未就绪 409，未配置模型 503 `MODEL_NOT_CONFIGURED` | 不做流式/多轮/会话历史，不新建路由；真实模型质量与桌面验收 `NOT RUN` |
| 主动回忆与自主核对 | 来源绑定任务、原始回答或 skip、提交后冻结参考已接入；页面只有一条主线（#278），AI 生成与资料生成只影响任务来源 | 正式 recall 页面；不调用远程模型，不自动语义评分；**出题需要模型，直接从资料开始回忆不需要** |
| AI 学习任务 | 显式生成 API、单元资料上下文、结构/来源/revision gate、生成身份保存、已存在任务复用；需要已配置并**选中**的模型 Provider | 与基础回忆分开；新生成与历史复用明确区分；引用合法不证明答案正确；没有可用模型时返回统一的 `MODEL_NOT_CONFIGURED` 引导，不写库 |
| 检查题（出题） | 只来自模型：`POST /learning-units/{id}/generate-questions` 走 LLM 候选 + 结构与来源校验；本地规则题生成已删除（[ADR](decisions/ADR-model-is-required.md)） | 学习工作台；没有可用模型时明确失败并给出「设置 → AI 与模型」入口，**不**生成规则机械题；已生成题目照常读取与作答 |
| 自主核对 | 四枚举自评及追加修订保存；不覆盖原始回答或旧事实 | 回忆反馈 / 学习记录；自评不形成能力结论 |
| 资料历史 | 资料内历史列表、详情、冻结来源与历史评价入口已存在；列表只读摘要（`list_attempt_summaries`），不再逐条读取详情 | 所有 Attempt 的资料内查询；当前未分页，规模/耗时尚无测量 |
| 手动再次复习 | 从已保存记录启动原任务复习，新建回答并保留原身份 | 历史入口；可在重处理后使用合格冻结任务；不是完整自动调度 |
| 新复习会话 | `review_sessions` 的创建、出题、开始、作答、结束与历史回读已接通前端；服务支持 `resource_section` / `note` / `concept` / `capability` / `phase` 五类 scope，学习地图「为这个单元开始复习」创建 `resource_section` 会话；会话在中央工作区的 `review` 标签里激活、作答、收尾与只读回读（裸路径 `/review` 已删除，未知路径由路由表兜底返回首页），作答幂等键由会话+题目+内容派生（`review-session-adapter.ts`），重试不重复写入；不改写旧 `ReviewTask` | 学习地图单元「为这个单元开始复习」→ 工作区 `review` 标签；作答只在 `active`，`prepared` 打开即激活；完成不等于掌握；桌面证据：`review-journey` `.logs/verify-desktop/20261203-144941-review-merged/`（候选 `c4384fa5`，25 项检查全过，历史记录） |
| 独立笔记 | 笔记导航页列表（全部 / 最近编辑 / 搜索 / 目标筛选）与新建；笔记在中央工作区的笔记视图打开与编辑（`NoteView`），正文保存带 `expectedRevision`，冲突时保留本地草稿；笔记视图挂文件夹 / 标签 / 目标组织面板（`NoteOrganizer`，组织操作不改正文 revision）；列表行内两步删除走软删接口，`applied` 与 `already_applied` 都算成功（可重复调用）。**摘录到笔记**（#1186，m1186 `note_source_anchors`）：已组织资料的单块选区在阅读视图显式摘录成一条笔记，正文可继续编辑，来源锚点冻结 `documentId`/`learningUnitId`/`contentRevisionId`/`blockId`/字符区间/原文，笔记来源条按既有单元阅读路由 `/read/:documentId/:unitId?chunkId=` 回跳；修订不可读、单元或段落不存在时显示「来源已失效（…）」及原因，不换成当前版本 | 锚点是各笔记一行的冻结位置，摘录命令不产生 Attempt/Observation/Evidence/复习卡或排期；不支持跨块摘录、不支持未组织资料的章节级锚点（Q3 裁决，需另立 ADR）；锚点写入口只有 `POST /api/notes/from-selection`，不能改挂或重新锚定；删除是软删；未做导出或协作 |
| 旧工作台兼容 | 旧路由和记录保留；当前开放文本回答无可靠评分条件时 unknown，符合适用合同的两类题保留规则评价（完整二值判断题，以及文本逐字等于某个已声明选项文字的单选 / 多选题）；文本对不上任何选项、或同一段文字对应多个已声明选项时 unknown 带具名原因、不建复习卡 | 不可沿用旧审查结论认定所有开放题仍按关键词评分；历史评价不重算 |
| revision / 快照 | 重处理更新当前 Pages/Chunks 并保留历史 LU、Question、Attempt、Review 与冻结快照；自评记录独立保存。重处理不新建单元，单元保持它被组织时的 revision，旧版本正文仍可读（#414） | 保留关系仍须候选迁移/重处理回归验证 |
| 主导航 | 「今天 / 资料 / 练习 / 笔记」四个一级入口，设置固定底部；目标和导入在「资料」内。旧路由处置见 §3「首页与导航」。 | 窄屏和焦点回归有前端用例，桌面端完整业务验收另计。 |
| 启动 | 启动门 + 无 Key 自动启动；无独立启动台，诊断在设置页 | Windows 真机验收未收口（issue #76） |
| 学习线程 | 后端 `study_thread_service` + `study_thread_repository`（线程/断点/挑战/命令收据），前端 `StudyThreadsEntryPage`/`StudyThreadPage`；复核见 [STUDY_THREAD_V1_HANDOFF](architecture/STUDY_THREAD_V1_HANDOFF.md) | 工作台当前为讲解 / 巩固测验 / 坑点笔记三个视图（`WORKBENCH_VIEWS`），图解附着在讲解内——这是现状，不是目标 UX |
| 随堂题包题型与未判定回执（W4） | 题型准入清单只有一处：`PACK_KINDS`（`backend/app/services/study_thread_pack_items.py`），在 W4 之前是 `true_false` / `single_choice` 两种，现在是四种：新增 `multiple_choice` 与 `short_answer`。组成规则同时从「1 判断 + 1~2 单选」改成「2~4 道，至少 1 道服务端可判定的题（判断/单选/多选），判断题最多 1 道」，纯简答题包被拒（`_composition_error`）。多选按冻结选项集逐键判定，复用既有选择题判定所有者，零模型调用；简答题不带选项，`answer` 是冻结参考要点 | **简答题不被判定**（`judged=false`、`result=unknown`）：写一条 `result=unknown` 的 AnswerAttempt（学员原文只去首尾空白；上限 20,000 字符，超出由 API 返回 422 而非静默截断）与一条题包回执供刷新回显；**不**产生 `weakness_items` 行、**不**建 FSRS 卡、**不**排复查（回执 `review=null`、`wrongOrHint=false`），提示只被记录、不构成 hint dependency。界面横幅是中性的「参考要点」，既不显示对错也不显示排期回执。出题仍需 Provider，所以默认隔离环境里浏览器短答提交是 `NOT RUN`，现有证据是 TestClient 与组件测试 |
| 轻量定时自测（#872） | `POST /api/self-tests`、`GET /api/self-tests/{id}`、`start`、`PUT .../items/{item_id}`、`submit`；固定范围与题目的轻量自测，服务端持久化 deadline/remaining 计时续答，支持草稿/标疑/跳过与幂等交卷；判分与 Attempt 复用「题目与作答」所有者（m0872）；练习页资料卡片「定时自测」按钮创建，`?selfTest=<id>` 打开 `TimedSelfTestPanel`（`frontend/src/pages/StudyCollections.tsx`） | 不写 Weakness/FSRS/Evidence，不做完整试卷管理（F04）；真实桌面走查与 Windows 验收 NOT RUN |
| 笔记草稿局部求助与自述尝试（#869 / A12） | `NoteDraftWorkPanel`（`frontend/src/components/notes/NoteDraftWorkPanel.tsx`）挂在笔记视图：草稿选区按空行步骤解析，只把选中步骤发给既有 Agent 会话 `askDraftStep`（不带学习上下文）；独立/看过提示的自述尝试以 `user_report` 存入既有手动复习会话，保存后重开可恢复 | 不写正式 Evidence、不推进 FSRS 或排期；跨步骤/超长选区显式拒绝；真实模型质量验收 NOT RUN |
| 线程疑问、返回与收尾（#852 / A05） | `study_thread_continuity.py` 与线程 API：记录并搁置疑问、返回主线、收尾保留主线下一步；`ThreadContinuitySection`（`frontend/src/components/study-thread/ThreadContinuitySection.tsx`）挂到 `StudyThreadPage`，同一时间只允许一条搁置疑问 | 搁置疑问不因其他检查点消失；旧工作台的下一步字段仍由线程所有者读取；真实桌面验收 NOT RUN |
| 换版回看（#824） | `study_thread_source_recovery.py` 与 `ThreadSourcePane`：资料换版后回看保留旧段落出处并提供显式选择新版；新版来源身份与旧版出处分开显示 | 换版不会静默替换旧出处；真实桌面验收 NOT RUN |
| 开放成果自评与撤回复习（#863 / A08） | 线程挑战提交支持可选 `selfAssessment`（复用核对表三档自评），与作答同事务写入既有 `review_session_responses` 并纳入提交指纹与快照回读；复习作答区与无资料演练区可记录自评，回看分开显示自评、模型点评与正式判定；复习视图有「撤回本次复习（保留原记录）」按钮（`frontend/src/components/review/ReviewView.tsx`） | 自评、跳过未作答与撤回均不写正式 Evidence、不推进 FSRS 或排期；无来源变式拒绝沿用既有可读原因 |
| 教练错题纠正与迁移提示（#709） | `challenge-correction.ts`、`ChallengeFactsView`、`ThreadChallengeSection` 与 `AgentThreadNotices`：题包/挑战答错后展示纠正与迁移练习提示，并区分未完成作答与已提交结果 | 只读展示既有判定与提示，不新增正式判定或排期；真实模型质量与桌面验收 NOT RUN |
| 到期复习同题面读取（#518） | 到期复习读取侧带出同一题面 ID 与到期时间（`release_projection_service.py`、`fsrs_repository.py` 读取字段） | 只读扩展既有 `dueItems`，不改释放投影额度与排期规则 |
| 学习选择只读投影（#880） | `GET /api/review/selection`（`study_selection_service.py`）：依据既有队列、目标期限与释放状态，在每日上限内给出只读训练/保持选择；每日上限与积压仍由 `release_projection_service` 所有者决定 | 只读、重排不新增排期或权重；无依据保持 unknown；**未接前端** |
| Adaptive 教学回合入口与 Legacy 回退（#1027） | `backend/app/services/agent/adaptive_teaching.py` 可选接线 `start_conversation_run`（默认 Legacy；`teaching_harness="adaptive"` 或 `ZHIFAN_TEACHING_HARNESS=adaptive` 切换）：模型输入含当前请求、带来源学习事实信封、近期 Observation（#1134）、历史、全部内置技能目录与 Markdown 对话呈现（#1136：不携带 JSON explainer 的可视化合同，对话可视化经既有 artifact/Activity 载体）；模式由模型自主判断，用户模式只作弱默认，不做关键词/正则改写；Turn Guidance 纯函数适配层真实调用既有辅助策略与可视化能力路由（#1142/#1143），Support 等级/媒介/学习者产出与 visualRoute 写入 `adaptiveTrace`；每个 Adaptive run 经 `teaching_activity_service` 创建确定性 teaching Activity（#1135，等待学习者 Observation、异常走既有 abandoned、完成不等于 Objective 掌握）；`adaptiveTrace` 区分计划与学习者实际表现（#1145：activity/assistanceDecision/expectedObservation/visualRoute 与 recentObservations/observationIds/basisObservationIds/basisAttemptIds/priorActivityId）；权限仍复用 `tools_for_turn` / `create_tool_policy_snapshot` 且不扩大，不泄漏凭据、不写正式证据。合同见 [ADAPTIVE_TEACHING_TURN](architecture/ADAPTIVE_TEACHING_TURN.md)。 | 内部/配置入口已静态接通，无前端/桌面开关；离线 L1/L2 测试覆盖 Legacy/Adaptive 入口、事实/权限等价、回退与无正式写入，并含递归调用栈双回合验收（#1147：既有 Evidence → 结构化支架/预测要求 → actual Observation → 下轮按 recentObservations 改变 Activity 且身份不混淆、Activity 完成不算掌握）；真实模型 L3 与真人学习效果 L4 `NOT RUN` |
| Agent 草稿/确认/重放（#859 / A06） | `agent_actions.py` 与 `action_recovery.py`：Agent 动作区分草稿、待确认与已提交，只重放安全步骤；前端动作确认区显示对应状态（`AgentDock.tool-confirmation`） | 桌面取消守卫不撤销已提交事实；真实模型与桌面验收 NOT RUN |
| 教练卡在对话流可见（#762） | `AgentConversationArtifacts` 把对话已知工件 ID 在有界消息区内呈现，默认收起、可展开为既有卡片并在中央工作区打开；刷新后旧库消息无 refs 时经 `list_artifact_refs` 窄投影恢复 | 复用既有工件所有者与工作区入口，不新建第二套卡片状态；真实桌面验收 NOT RUN |
| Agent 目标与计划工具（#861 / A16） | `backend/app/services/agent/tools/goals.py`：Agent 经工具读取目标与计划，提案/修订走既有目标所有者并保留确认边界 | 提案不等同于用户已提交；工具只经授权入口写入，真实模型验收 NOT RUN |
| 前端 UX 改版（2026-12-16~18） | Direction A 工作台顶栏与可折叠区域、4px Gestalt 间距 token、学习线程练习测验改版、到期复习与练习/考试/挑战流程、知识地图弹窗与焦点、Agent 面板上下文与确认、笔记搜索与下一步提示、阅读嵌套框扁平化；对应前端组件测试已存在 | 这批改版只有组件/单测证据；真实桌面走查、Windows 验收与真实模型表现 NOT RUN；`UI_DESIGN_SPEC.md` 仍按 2026-12-13 版本 |
| 学习线程起点（#288 P1） | `sourceRef` 是判别联合、按字段存在判别：资料区间 `{documentId, learningUnitId, chunkId?, contentRevisionId?}`、会话上下文 `{conversationId}`、无来源 `null`；`study_thread_scope` 是唯一所有者，会话起点复用既有 `conversations` 行而不新建，`sourceState` 只描述资料绑定（会话起点投影为 `none` + `conversation_context`）；线程只由显式动作创建，创建幂等 | 两个线程理论上可指向同一段对话（消息归 Agent 所有者，线程只持指针）；会话上下文没有版本，「非当前」只能是行已不存在，返回 404 |
| 资料侧显式学习入口（#288 P3） | 学习地图的单元行与详情面板各有「开始学习」，经 `findOrCreateUnitThread` 先找后建跳到既有 `/threads/:id`；点章节仍只打开阅读、不建线程；资料陪学与自由探索共用同一个 `StudyThreadPage` 与同一个教练面板 | 无来源且未密封目标的线程只保留一个手动题面/自定义标准入口，`practice-pack-needs-source` 仅是说明；旧题包入口已隐藏（#303），不再出现两个练习入口 |
| 能力目标与证据（#285/#286/#153） | `prepare_objective(sources=())` 合法，无资料快照写 `sourceMode: no_material`，`grounding_freshness` 对它返 `not_applicable`；`questions.learning_unit_id` 可空（m0285），绑定触发器按「目标有无资料」分流且两种情况都要求已密封；解释层接受 v3 快照，覆盖维度由 `taskScope` 单源映射 | 无资料目标可加入 Goal（#719）：目标版本的资料范围可以为空，边身份是目标版本而不是资料；有资料的版本仍不能被空范围覆盖，也仍要求资料未重新解析。无资料仪器与资料侧旧弱点写入已解耦，但 unit 作用域弱点对它是「不存在」而非「已满足」 |
| 复习身份（#289 / #577） | `fsrs_cards.learning_unit_id` 可空、新增 `objective_version_id`（m0289，带「至少命名一个目标」CHECK）；身份判定只有 `fsrs_card_service.review_target` 一处（Objective 优先、unit 回退），队列/到期读取/写守卫都从它取目标；卡片 id 的唯一定义是 `release_projection_service.practice_card_id`（`release:<unit>` / `release:objective:<版本>`），**题包作答与标准答题走同一张卡**（#577，m0577 把历史 `pack-card-*` 行与复习历史一起收敛到该 id）；`fsrs_review_history.attempt_id` 让同一 Attempt 的重放不重复推进计划；覆盖结论只读转发 #286 | 卡片只决定「何时」，`derive_release` 未改；换境题与闭卷自查都读单元原文，所以无资料目标在到期卡读取（`/api/review/today/{card}` 的 `preparation`）就返回「不可用 + 原因 + 文案」，不再等到用户点完才回 409（#719）；同一个单元的多道题包题共享一张卡，三分钟窗口内的重复作答不再各推进一次（这是该模型的意图，不是回归） |
| 工件（讲解 / 图解 / 练习卡） | `artifact_service`（kind `openui`/`lesson`，`renderer_kind` 区分 `interactive_html`）、`/api/artifacts`；练习卡可绑定已存题目（m0018）；生成式 HTML 可由桌面壳在默认浏览器打开（[EXPLAINER_HTML_EXPORT](EXPLAINER_HTML_EXPORT.md)）；交互式讲解有七种既有演示形态（`demoShape`：`steps` 翻页 / `mechanism` 报文+状态迁移 / `param` 拖参数 / `process` 分步模式 / `trace` 数组与指针追踪 / `relation` 多曲线与交点 / `vector` 2D 向量）及新增通用层级 `tree` 形态（`scene.kind=tree`，节点 2..12、边 0..24，确定性分层布局并由受信静态 SVG 渲染）与模型显性可视化计划（`document.visualization` 的 `needed/type/medium/genre/rationale/learningIntent`，经 `explainer_visualization_plan.py` 校验/投影、前端 `decodeExplainerArtifact` 解码）；模型可显性选择不做图（`visualization.needed=false` + 理由），判断需要静态图解时可返回单个自包含内联 SVG（`demoShape: svg`），后端按静态 allowlist 校验后套入固定 CSP/冻结样式/高度与笔记快照桥脚本（`explainer_svg_visualization.py`，合同见 [EXPLAINER_SVG_VISUALIZATION](EXPLAINER_SVG_VISUALIZATION.md)），非法 SVG 载荷安全降级为文字讲解；形态契约在 `explainer_demo_contract.py`，通用 2D 合同与公式在 `explainer_generic_contract.py`/`explainer_generic_formula.py`，页内模板在 `explainer_demo_templates.py`，冻结脚本在 `explainer_demo_script.py`，参数算术与几何在 `explainer_param_demo.py`；文本替代与降级完整性门槛在 `explainer_fallback.py`（模型顶层 `textAlternative` 必填、投影到 `fallbackBlocks`，语义概念召回门槛 >=0.9，缺失概念可诊断，旧响应无该字段仍只读兼容） | 没有独立的「图解」kind（`interactive_html` 存成 `lesson`，靠 `renderer_kind` 区分）；工件默认 write-once；`openui`/`lesson`/`interactive_html` 均经 `artifact_revision_service` 追加修订（编辑/恢复，m0876），`interactive_html` 生成刷新仍经 `update_artifact`（唯一调用方 `interactive_explainer_service`）；静态 SVG 复用 `sandbox="allow-scripts"`（无 `allow-same-origin`）的既有 iframe 与消息协议；旧七种形态与无 `visualization` 的历史工件只读兼容；模型生成的交互式 HTML/CSS/JS、动画与网络能力按 #1018 不实现，旧默认响应路径收敛按 #1019 不实现；`param` 目前只有 `quadratic` 一个 family；B04 2D 小样只有自动化断言（[B04 2D 小样](reports/B04_2D_SAMPLE_2026-12-17.md)），真实模型 L3 与真实桌面验收 `NOT RUN`；真实模型生成质量与跨天恢复验收未做 |
| 模型配置 | Provider、模型、Key、本机配置、连接测试和脱敏响应 | 配置成功/连接成功不等于题目质量验收 |

**模型可用性与本地能力**：无可用模型时，出题、AI 学习任务和资料问答统一返回 HTTP 503
`MODEL_NOT_CONFIGURED`，响应含 `reason` 与 `settingsPath`；本地 keyless provider 可用，不要求填写 Key
（`backend/app/services/model_access.py`）。模型可用性以所选 provider 的持久化配置为准。
设置原因词表由 `backend/app/services/agent/settings_service.py` 定义。

**离线评测**：`backend/evals/` 提供 runner、确定性 scorer 与统计模块，可分别运行固定数据集并比较两个 run
（`backend/evals/README.md:3-10,20-30`）。离线 arm 无需模型；模型 arm 仅 generation 可用，必须显式传
`--arm model`，grading 不调用模型（`README.md:10,14-16`）。

**Agent run 快照**：每个 run 在进程内保存运行配置快照（`_snapshots`）和不可变工具策略快照（`_tool_policies`，`backend/app/services/agent/policy_snapshot.py`），创建时把工具策略决策写入 run 的 `config.toolPolicy`，run 结束后释放；启动恢复（`reconcile_after_restart`，由 `main.py` 生命周期调用）会把仍活跃的 run 收敛为 `interrupted`，不自动重试（`backend/app/services/agent/run_service.py`）。

**题目反馈口径**：未跳过且判定结果不是 `unknown` 时，反馈区展示「判分器未匹配到的参考要点」；
边界说明（只表示参考答案的要点没有被匹配到）在 `title` 里，不再写成对学习者的缺陷断言
（`frontend/src/pages/StudyWorkbenchPage.tsx`）。

**Agent persona**：产品行为合同只在后端一份 `PRODUCT_PERSONA`（`backend/app/services/agent/prompt.py`），
由 `runtime_assembly.persona_patch_text()` 写成 DSH 的 `system-prompt.personaPrefix`
（`backend/app/services/agent/runtime_assembly.py`）；规则 4 只允许使用本次提供的有限只读学习状态快照，
快照之外的资料库、笔记等内容不可访问；规则 5 要求先回应用户当前问题。

**工作区布局快照（已接线）**：`AppShell` 只实例化一次持久化控制器（`frontend/src/components/layout/AppShell.tsx` 的 `useWorkspaceSync`），
编排全部归 `frontend/src/lib/workspace/workspace-persistence.ts`：挂载时读一次服务端快照（坏快照只重置布局）、
结构变化去抖 800 ms 后保存、`unavailable` 静默降级为纯本地；冲突时保留本地布局、
由「保留本地布局 / 采用服务端布局」二选一，保存失败可重试（`frontend/src/components/workspace-host/WorkspaceSyncStatus.tsx`）。

依据：[解析](../backend/app/services/document_parsers.py)、
[单元](../backend/app/services/learning_unit_service.py)、
[阅读](../backend/app/services/document_reading.py)、
[回忆/历史](../backend/app/services/recall_service.py)、
[AI 任务](../backend/app/services/ai_learning_service.py)、
[评分边界](../backend/app/services/answer_service.py)、
[重处理](../backend/app/services/document_ingestion.py)、
[学习线程](../backend/app/services/study_thread_service.py)、
[工件](../backend/app/services/artifact_service.py)、
[工作区持久化](../frontend/src/lib/workspace/workspace-persistence.ts)、
[路由](../frontend/src/routes/index.tsx)、
[启动门](../frontend/src/components/desktop/AppStartupGate.tsx)、[启动状态](../frontend/src/lib/desktop-startup.ts)。

### 6.3 能力目标公开切片与内部正式循环

| 模块 | 已提交实现及边界 | 用户产品集成 |
| --- | --- | --- |
| Goal / Objective versions | sealed 版本、exact membership、冻结 historical grounding、freshness 元数据 | Objective 有建档、密封及线程绑定入口；不等于完整版本管理或 Goal–Policy 管线开放。freshness 不是学习者能力 |
| Objective-aware Instrument | 显式 exact ObjectiveVersion 绑定；与 nullable generic 任务区分 | Objective 仪器有产品调用；普通学习任务不自动补 target |
| Evidence Interpretation | 逐 Attempt 只读派生 supporting/counter/unjudgeable/excluded；窄 typed retrieval 合同、冻结来源及条件 gate | Objective 证据有只读 API 与工作台投影；活动、skip、自评、generic/unbound 记录不自动成为能力 Evidence |
| Claim Profile | exact-version 派生聚合，support 与 contestation 可并存、coverage 有边界 | 无持久化 Claim 表；Objective 的只读 claim-profile 已接入，不等于完整 Policy 产品化 |
| Decision / Policy | immutable basis/trace、stale fingerprint gate；确定性 BUILD/DIAGNOSE、DEFER/STOP；排序为工程 heuristic | 无用户 Policy 集成；未实现完整 VERIFY/MAINTAIN 或个性化模式/截止期策略 |
| Learning Loop Projection / Action Session | 薄只读投影；trace+append-only event 原子执行 retrieval_probe 或 grounded review，支持完成/放弃（合同见 [ACTION_SESSION_EXECUTION_CONTRACT.md](ACTION_SESSION_EXECUTION_CONTRACT.md)） | 无公共 API/UI；阅读完成只记录活动，不产生 competence Evidence；无自动下一步/BUILD→probe |
| 资料自由问答 | `POST /api/documents/{document_id}/ask` 已接入阅读视图（`ReadingQaPanel`，见 §6.2「资料内问答」） | 不再是「未接入」项；不做通用 RAG Chat 或流式多轮对话 |

依据：[实际 API 注册](../backend/app/api/router.py)、[正式前端路由](../frontend/src/routes/index.tsx)、[启动门](../frontend/src/components/desktop/AppStartupGate.tsx)、[前端 API](../frontend/src/lib/api.ts)、[Goal/Objective](../backend/app/services/goal_objective_service.py)、[Evidence](../backend/app/services/evidence_interpretation_service.py)、[聚合](../backend/app/services/evidence_aggregation_service.py)、[Policy](../backend/app/services/deterministic_policy_service.py)、[Session](../backend/app/services/action_session_service.py)。内部服务的技术合同保留在相应既有文档，不能因此列为用户已交付。


## 7. 已有证据及其适用范围

以下除标注「本轮实跑」者外，是从既有 PR 核对的记录，本轮未独立重跑，也未取得所有原始运行日志：

| 来源 | 已记录证据 | 不能据此宣称 |
| --- | --- | --- |
| [PR #55](https://github.com/RedpoQ/zhifan-learning/pull/55) | 最终提示合同修复报告 83 项 focused 测试；此前 Prompt 的真实 DeepSeek 四格式批次 11/12 候选准入，PDF 空白不一致引用被拒绝 | 最终 Prompt 的新一轮真实 Provider 已验收，或 12 题逐题人工语义质量通过 |
| [PR #67](https://github.com/RedpoQ/zhifan-learning/pull/67) | 候选 `911107bf00ccd475c03b0c5926dbc6b15f19e2bf`：前端 329、后端 1270 等历史检查及 Linux 浏览器记录 | 当前主分支已重新执行全套，或真实 AI 与完整 Windows 发布 gate 通过 |
| [PR #68](https://github.com/RedpoQ/zhifan-learning/pull/68) | Windows 候选 `88885f0fee98e20a17f48855e7127e242d2f6650`：Sprint 3A 原生验收 33 PASS，覆盖焦点/窄屏修复、剩余验收项、冒烟及退出释放端口 | 四格式 AI/no-Key 全业务、旧库迁移或 v0.2-alpha 整体发布通过 |
| [草稿 PR #69](https://github.com/RedpoQ/zhifan-learning/pull/69) | 未合并候选 `82e05a0a980f7fba661346a9f7003175180c5383`：后端身份校验，报告 Linux Rust 19 项测试及 Tauri 构建通过（Tauri 时期历史记录）；版本仅作诊断 | main 已包含修复，或 Windows 原生验收已收口；本轮未重跑 |

| 2026-12-17/18 B04 2D 小样与 100 场景首批（本条为本轮核对） | [B04 2D 小样记录](reports/B04_2D_SAMPLE_2026-12-17.md)（#911，基线 `main@27973397`）：11 个合法 2D 样例 + 4 个降级 reason 的自动化断言与既有修订/恢复链路；[100 场景首批](reports/B04_100_SCENARIOS_BATCH1_2026-12-18.md)（#933）为固定 catalog 与首批 fixture | 真实模型 L3 生成 NOT RUN；真实桌面/WebView2 验收 NOT RUN；#04 摆锤动画/连杆/拖拽按 [ADR](decisions/ADR-a11-12-bench-and-b04-route.md) 保持不实现 |
| 2026-12-18 真实模型流（#970） | 本地 Magpie 网关 + 真实 DSH 运行时执行 `scripts/verify-real-flow.py`：`opencode-go/deepseek-v4.1-flash` 与 `auto/deepseek-v4.1-flash` 各 11 passed, 0 failed（PR #970 记录；本机运行日志不入库）；修复题包禁用语校验与 `process` 场景验证器 | 只证明本机 Linux 真实模型核对路径，不是 12 题人工质量验收、Windows 安装版或真实桌面验收；本轮未重跑 |
| 2026-12-18 Windows VM + Linux 桌面实跑（W2 证据沿用 PR #974，候选 `d9db22b9`，本轮未重跑） | Windows 11 VM（WebView2 159.0.4402.55，无 Provider，三份 `dirty=false`）：`acceptance` 18/18 PASS（运行 ID `20261218-220252-2580610`）、`business` 15/15 PASS（`20261218-222104-2645250`）、`smoke` 7/7 PASS（`20261218-222042-2644390`），证据目录 `.logs/verify-windows-vm/`；Linux 本机 `bash scripts/verify-linux.sh --desktop`：Playwright primary 85/0/0、restart 35/0/0、WebKitGTK MyGo 历史回读 PASS（运行 ID `20261218-222245-2649921`，证据目录 `.logs/verify-backend-flow/`） | 覆盖 11 条无模型路径、导入/笔记/重启、release 启动与隔离；不覆盖 W3 安装包/便携运行时/DPI/输入法，也不覆盖 12-13 后新增功能面；L3 真实模型仍 NOT RUN；只用 Markdown 样本 |
| 2026-12-19 W3 人工发布清单增量（修复后候选 `440908d9`；证据 `~/Windows/zhifan-verify/w3/`） | W3-1 安装/卸载 PASS：`zhifan-setup-w3fix.exe`（161,968,122 B，sha256 `2a4a213c…b9175a24`）`/S /D=C:\zf\w3-fix` 退出码 0，装出 `知返.exe`（sha256 `292e5635…a3482d4`）、便携 Python、DSH；`Uninstall.exe /S` 退出码 0，移除安装目录/快捷方式/卸载注册表，保留 `%APPDATA%\知返` 与 `%LOCALAPPDATA%\知返`；W3-2 正式首次启动 PASS：窗口 `今日学习台 · 知返`、WebView2 + bundled Python，`backend.autostart.finished ok=true`、`frontend.settled ok=true requests=5`，无可见控制台窗口、无自动化 socket，关闭 `exited=True python_after=0`（含安装后立即冷启动曾超 15 s 前端预算、等待约 2 分钟后重跑通过的观察）；W3-3 便携运行时 PASS：Python `3.12.10` + DSH `0.2.1-rc.5`/Node `v24.14.1`，`deps-ok`/`worker-import-ok`，缺内置运行时时 release 立即按名失败并显示 `python executable not found: set ZHIFAN_PYTHON_PATH`，不回落 PATH（仅显式 `ZHIFAN_HOST_MODE=dev` 保留 `.venv`/PATH）；W3-4/W3-5 NOT RUN（未改 VM DPI/输入法）；W3-6 BLOCKED（网桥转发送不到宿主 Magpie，未发起真实调用，监听已清理） | 本轮只增量验证 W3；修复 `8c7940c5` 的可见控制台窗口（`b069b0da`）与 release PATH 回落（`440908d9`）；W2 未重跑；Windows 安装版 L3 仍 NOT RUN；DPI/输入法保持 NOT RUN；冷启动耗时需后续复核 |
| 2026-12-01 DOM 收尾（历史实跑记录） | 基线 `a3a1f450`：`VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh` 退出码 0，十张证据图覆盖「上传落到学习地图 → threads=0 → 组织教学 → 读两章后仍 0 → 显式开始学习 → 同一单元回同一线程 → 草稿保存与刷新恢复 → 教练无 Provider 边界 → 列表重开」；`frontend/scripts/check-free-journey-browser.mjs` 8/8 PASS，增量 `documents +0 / learning_units +0 / provider_calls +0 / study_threads +1`，答对与答错各得 `supporting` 与 `counter`；全量前端单测 1931 例、后端 3585 例在本轮 CI 与本地各自通过；Windows portable 包由 `ba28dc13` 构建（669,670,938 B，sha256 `04E74CDF…5C27`），真实启动后端 ready、退出码 0 | 只跑了 Markdown 样本；PDF/DOCX/PPTX 导入 NOT RUN；真实付费模型 NOT RUN（`provider_calls` 增量 0）；包落后 main 一个合并 |

3B/3C/3D 实施报告及 v0.2 并行审查报告保留各自原始基线和 NOT_RUN 的历史含义。
报告中的“未提交”“旧开放题关键词评分”“图片文字地址遗漏”等结论需对照本基线，
不能不经复核作为仍未修复的当前事实。不能把历史报告原文改造成伪造的新验收记录。

## 8. 当前缺口与待验证风险

| 观察 | 证据 / 边界 | 计划 |
| --- | --- | --- |
| 应用内备份恢复已打开（#713） | `POST /api/backups/{snapshot_id}/restore` 可用了：显式确认、维护锁与写入互斥、恢复前完整性/版本校验、失败回滚，跨数据根恢复会重写 `documents.file_path`。设置页提供逐行「恢复」+ 二次确认（`frontend/src/components/settings/BackupsCard.tsx`）。离线 CLI 恢复（`backup_offline_service`）仍保留 #837 披露的跨根路径限制；安装版真机 L3 验收未完成。 | 待 Windows 安装版 L3 验收 |
| 启动台已移除；启动失败重试与诊断入口在启动门与设置页 | [AppStartupGate](../frontend/src/components/desktop/AppStartupGate.tsx)、[诊断](../frontend/src/components/settings/LocalServiceDiagnostics.tsx)；Windows VM 的 `smoke` 已在候选 `d9db22b9` 验证 release 自动启动、WebView2 页面与无自动化 socket（7/7 PASS）；W3 增量（修复后 `440908d9`）确认安装/卸载、首次启动无可见控制台窗口、缺内置运行时按名诊断 | W3-1/W3-2/W3-3 已 PASS；保留安装后立即冷启动耗时观察；W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED` |
| 完整真实 AI 与 Windows 候选证据待收口 | 第 3 节的部分通过不能补齐 PRD 全部条件；#970 只给出本机真实模型流证据；Windows VM 无模型确定性 W1/W2 已过（候选 `d9db22b9`，见 §7）；W3 安装/首次启动/卸载与便携运行时已在修复后 `440908d9` 通过（W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`） | 待 W3-4/W3-5、冷启动复核、12 题人工质量与 Windows 安装版真实模型 L3 验收 |
| 历史列表未分页 | `list_history` 已改为摘要读取（`list_attempt_summaries`），不再逐条读取详情；规模/耗时尚无测量 | 待有规模数据后评估（B01 历史计划） |
| 重解析后回到未组织态 | 重解析只重建正文（#414），单元行及其 revision 不变，所以当前版本列表为空、需再显式「组织教学」一次；若要求单元跟随新 revision，得先解决冻结快照按单元 revision 校验身份的问题 | 待产品裁决 |
| 全量前端套件顺序相关假失败 | #236；本轮修掉 `ExternalLearningSources` 漏等编辑器就绪标记的一处，`ReadingPage.integration` 的 10 秒就绪预算仍按常量写死 | #236 |
| 12-13 之后新增产品面未做真实验收 | Windows VM 无模型确定性 W1/W2 已在候选 `d9db22b9` 通过（`smoke` 7 项、`business` 15 项、`acceptance` 18 项，见 §7）；以下新增面不在固定 VM 旅程检查中，仍只有源码与自动化测试证据（IMPLEMENTED/INTEGRATED）：定时自测、笔记草稿求助、线程疑问/续接/收尾、换版回看、开放自评、教练纠错、教练卡对话展开、Agent 草稿/重放与目标工具、12-16~18 UX 改版 | 需扩展固定 VM 旅程后验收（PENDING ACCEPTANCE） |

PDF/PPTX 的页级定位、复杂版面、提取顺序等已知边界仍须准确展示并按固定样本验证。
结构合法、SourceRef 存在、测试数量或一次演示不能证明语义正确或学习有效。

## 9. 历史候选与未来范围

2026-10-09 的 N1–N3 未提交实验及当时工作区状态只属于旧审计背景；本轮没有访问、
清理或验证用户其他机器上的工作区。不能把旧的“24+1 文件”当作当前环境事实。
主线已选择性发展相关能力，不整体移植旧候选；未来要采用旧实验时重新冻结身份并比较。

DSH Agent 已由启动期装配接入（`docs/decisions/ADR-agent-runtime-assembly.md`），当前
范围是**带学习上下文的多轮对话与受控领域工具**（`docs/decisions/ADR-agent-learning-loop-continuity.md`）：
同一 `conversationId` 的有界历史进入真实 DSH prompt，assistant 回复与 run 终态同事务写入
`messages`，刷新/重启可继续；用户可显式选择可选目标与当前学习单元的节选，预览即发送；
`completed` 回复可由用户确认保存为笔记并关联冻结的目标。Learning Profile 通过每 run MCP stdio 暴露工具目录中策略允许的领域工具（`backend/app/services/agent/tools/catalog.py`：读取类 `document.*`、`review.queue`、`review.task`、`attempt.search`、`attempt.detail`，写入/提案类 `artifact.create`、`note.create`、`note.patch`、`note.link`、`goal.create`、`plan.propose`、`plan.apply`、`activity.record_external`、`study_thread.suggest_practice`、`review.record_attempt`）；是否可用由冻结的 `ToolPolicySnapshot` 与授权范围决定。读取只返回授权范围，工件由 `ActionDispatcher` 在同一事务中写入并记录回执，笔记写入需用户确认。
Profile 禁用内置 shell、文件系统和网络工具。教学方法由 DSH 的 `skill` 工具加载。Windows 便携包从包内路径自动装配锁定版 DSH 和 Node。源码运行可用 `ZHIFAN_DSH_BIN` 显式指定 DSH。**装配不阻塞业务就绪**：真实运行时由启动后的后台线程装配，资料、笔记与复习在探针跑完之前已可用，`/api/agent/capability` 在这段时间回 `runtime_state=assembling`，装好后无需重启即变为可用。未装配运行时时，本地工作台仍可使用。
交互式理解、断点续学、困惑标记、对比辨析、渐进提示、错例修复及日期复习中，
部分已有 12-16~18 的源码实现（如线程疑问/返回/收尾 #852、教练错题纠正 #709、B04 2D 小样），
逐行状态见 §6.2；其余仍为后续候选，不声明已有产品集成。完整 Goal/Policy、Formal Verification、同步、全面 OCR、高级算法
和 4B2 继续延期。既有多个资料独立保存不等于跨资料知识融合。

README 当前不声明公开可下载版本（`v0.1-alpha` 只保留在历史文档与旧记录中）；源码版本号为
`0.2.0-alpha.2`（`frontend/package.json`、`backend/pyproject.toml`、`desktop/mygo.json` 同值），
待重新构建与核验。本轮未核验公开资产，不把版本号当作已发布。

## 10. Source of Truth

| 内容 | 权威来源 |
| --- | --- |
| 长期定位、AI 角色与原则 | [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) |
| Evidence / Interpretation / Verification / Policy 语义 | [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md) |
| alpha 范围、交互与验收合同 | [PRD.md](PRD.md) |
| 当前代码事实、入口、验证及候选 | 本文 |
| 阶段顺序与授权 | [ACTIVE_DEVELOPMENT_ROADMAP.md](ACTIVE_DEVELOPMENT_ROADMAP.md) |
| 测试与发布门禁、Git 操作 | [TEST_GATE.md](TEST_GATE.md)、[GIT_WORKFLOW.md](GIT_WORKFLOW.md) |
| API 实现 | [router](../backend/app/api/router.py)、Handler / Service / repository；测试文件不等于测试通过 |
| 历史决策、旧版本与设计 | [DECISIONS.md](DECISIONS.md)、[旧 PRD](archive/PRD_V0_1_ALPHA.md)、[FRONTEND_SPEC.md](FRONTEND_SPEC.md)、[DESIGN.md](DESIGN.md)、[DEV_PLAN.md](DEV_PLAN.md) |

[API_CONTRACT.md](API_CONTRACT.md) 尚非完整当前接口清单；README 提供概览，不替代上述来源。旧设计、治理与发布记录均须在其时间和版本背景下阅读。

2026-10-22 的完整旧快照可从 [固定历史版本](https://github.com/RedpoQ/zhifan-learning/blob/0e24bb01d10f9db7f4e0b8205212460a49b16b1c/docs/CURRENT_PRODUCT_SCOPE.md) 查询。它不再覆盖本文件的当前事实。
