# 知返产品事实审计

> 状态：基于 `origin/main` 的只读产品事实审计。本文记录审计时点事实，不替代产品总纲或版本发布说明。

> Canonical 状态：该文档是产品定位过程材料，继续保留用于事实追溯。正式定义请查看 `docs/PRODUCT_CHARTER.md`、`docs/PRD.md` 和 `docs/CURRENT_PRODUCT_SCOPE.md`。

> 事实与产品决策分离：本文的代码、页面和能力结论保持审计时点口径；其中原先作为待决方向提出的类别、用户、核心循环、产品形态和术语问题，已由同目录 Product Charter 与 PRD v2 草案收敛。产品决策不反向改写尚未实现的事实。

## 1. Repository Baseline

| 项目 | 审计值 |
| --- | --- |
| 审计分支 | `docs/product-positioning-v2` |
| 审计基线 HEAD | `af4d306c8d58994f77376dc013a5b7727c8cd731` |
| `origin/main` HEAD | `af4d306c8d58994f77376dc013a5b7727c8cd731` |
| 审计日期 | 2026-07-20 |
| 起始工作树状态 | clean，无未跟踪文件 |
| 当前公开版本依据 | `v0.1-alpha`，提交 `3fa32feea454bccb35825fefdb299617dc760d9a` |
| 源码维护候选 | `v0.1-alpha.2`，尚未由当前 README 声明为公开可下载版本 |

事实优先级采用：`origin/main` 代码、数据库与 API、前端路由与页面、README 与发布文档、现行 PRD、历史记录、未合并分支。未合并或未提交内容不计为当前产品能力。

## 2. Current Product Form

### 2.1 形态结论

知返当前是“Windows Desktop 为主要交付形态、Web 为开发与调试入口、本地 FastAPI 为共同业务后端”的混合本地应用。

- Desktop 使用 Tauri 2，生产构建加载随包构建的 `frontend/dist`，不依赖 Vite 的 5173 端口。
- Desktop 启动本地 Python/FastAPI 后端，默认端口为 8010；portable 包含本地 Python 运行时与后端代码。
- Web 开发入口需要分别启动 Vite 前端与 FastAPI 后端，不是面向终端用户的独立云服务。
- 当前没有 PWA manifest、Service Worker 或离线 Web 安装链路，因此不应称为 PWA。

### 2.2 产品入口与独立运行

公开版本的默认用户入口应理解为 Windows Desktop 可执行程序。启动后先看到 Desktop 启动器；已配置 API Key 时会自动准备本地后端并进入主应用，未配置时默认进入 AI 配置视图。

portable 形态可以在不启动 5173 的情况下运行，但仍依赖系统 WebView2 环境。源码开发形态不属于“下载即用”。

### 2.3 数据、账号与配置

| 问题 | 当前事实 |
| --- | --- |
| 学习数据存在哪里 | 后端运行目录下的 `data/index/zhifan.sqlite3` |
| 原始资料存在哪里 | 后端运行目录下的 `data/documents/{documentId}/source.{ext}` |
| 是否需要账号 | 不需要；代码中没有登录、账户、租户或权限隔离主链 |
| 是否云同步 | 不支持 |
| Desktop API Key 存在哪里 | 当前用户目录的 `.zhifan/config.json`，以本地 JSON 保存 |
| API 是否回传明文 Key | 不回传；公开响应只提供 `has_api_key`、`masked_api_key` 等脱敏状态 |
| 是否是系统级密钥保险箱 | 不是；发布文档明确不承诺生产级密钥管理 |

### 2.4 无 LLM 使用边界

后端具备无 API Key 时使用规则法生成 LearningUnit、Question 与答案判定的能力，因此核心数据链不必依赖 LLM。

但 Desktop 默认体验与这项能力存在冲突：未配置 API Key 时 Rust 启动逻辑不会自动启动后端，启动器也把主操作收敛为“配置 AI”。用户无法沿默认路径直接进入规则法流程。准确结论是：

> 无 LLM 的业务能力存在，但 Desktop 的默认入口尚未把它产品化为顺畅路径。

## 3. Current User Journey

### 3.1 当前真实主路径

```text
启动 Desktop
→ 检查 AI 配置与本地后端
→ 进入资料中心
→ 上传单个 PDF / DOCX / Markdown / PPTX
→ 同步解析并保存 Document / Page / Chunk
→ 查看学习地图
→ 选择一个 LearningUnit
→ 进入学习工作台
→ 生成或读取 Question
→ 提交 AnswerAttempt
→ 查看规则反馈与 source_refs
→ 错误、部分正确或“我不会”时形成 WeaknessItem
→ 在复习队列查看基础排序与详情
```

### 3.2 已走通与未走通

| 环节 | 当前状态 | 说明 |
| --- | --- | --- |
| 启动与本地服务 | 已走通但依赖配置分支 | 已配置 Key 时自动进入；无 Key 默认路径受阻 |
| 上传与解析 | 已走通 | 单次上传一个文件，格式为 PDF、DOCX、Markdown、PPTX |
| 学习结构 | 已走通 | LearningUnit 列表、摘要、要点、难点和来源可展示 |
| 学习工作台 | 已走通 | 支持结构化题型与文本题型、作答、反馈、出处 |
| 薄弱点沉淀 | 已走通 | AnswerAttempt 可创建或更新 WeaknessItem |
| 复习队列查看 | 已走通的基础入口 | 前端按已有字段推断标签并做简单排序 |
| 回到知识内容重学 | 未形成明确动作 | 详情页只能查看文字和出处，没有回到 LearningUnit 内容的主操作 |
| 重新练习 | 未形成明确动作 | 复习队列没有直达对应单元训练的可执行入口 |
| 完成复习并更新状态 | 未走通 | 没有 ReviewLog、调度状态更新或完成复习 API |
| 全资料完成页 | 未落地 | “完成本轮”当前返回学习地图 |

### 3.3 路由与页面事实

| 路由 | 当前页面 | 实际职责 | 事实缺口 |
| --- | --- | --- | --- |
| `/` | 资料中心 | 上传、最近资料、解析状态、进入地图或学习 | 当前只能按单资料进入学习链 |
| `/analysis/:documentId` | 学习地图 | LearningUnit 路径、摘要、要点、难点、来源、未掌握点数 | 搜索只是展示；“已标记”恒为 0；状态部分为前端推断 |
| `/study/:documentId` | 学习工作台 | 选定单元的一轮出题、作答、反馈、出处与未掌握点 | “加入复习队列”按钮只改变前端显示，WeaknessItem 实际已在提交时写入 |
| `/weakness/document/:documentId` | 复习队列 | WeaknessItem 筛选、简单排序、详情入口 | 没有重学、重练、完成复习等动作 |
| `/weakness/detail/:id` | 复习详情 | 遗漏点、错误原因、状态和原文依据 | 仍是只读详情，不是可执行复习任务 |
| `/settings` | 设置 | Desktop provider、模型、API Key 与连接测试 | 页面文案把 AI 配置放在较中心位置 |

代码中还保留 `/documents/{documentId}/ask`、mock API 和未路由的旧 QA/Quiz/WrongQuestion 页面组件。这些是历史或辅助能力，不属于当前导航主路径。

## 4. Current Product Objects

| 技术对象 | 当前职责 | 产品语言建议 | 是否已落地 |
| --- | --- | --- | --- |
| Document | 保存单份资料的标题、文件名、源文件路径、页数、状态与时间 | 学习资料 | SHIPPED |
| Page | 保存解析后的页级文本 | 原文页 | SHIPPED，但不作为主要用户对象 |
| Chunk | 保存可检索、可追溯的资料片段，并进入 FTS 索引 | 原文片段 / 出处 | SHIPPED |
| LearningUnit | 保存标题、摘要、要点、难点、来源和基础状态，是地图与训练的锚点 | 学习单元；未来可呈现为知识页 | SHIPPED |
| Question | 保存题型、交互模式、题干、答案、选项、评价信息与出处 | 练习题 | SHIPPED |
| AnswerAttempt | 保存一次作答、结构化载荷、规则结果、缺失点与出处 | 作答记录 | SHIPPED |
| WeaknessItem | 保存题目维度的未掌握点、错误原因、来源与待复习状态 | 薄弱点 / 待处理项 | SHIPPED |
| ReviewCard | 长期复习状态载体 | 复习卡片 | origin/main 不存在；仅文档候选，PLANNED |
| ReviewLog | 复习事件记录 | 复习记录 | origin/main 不存在；仅文档候选，PLANNED |

## 5. Current Capability Matrix

状态定义：SHIPPED 为公开 `v0.1-alpha` 已有；MAIN 为 `origin/main` 已有但未确认公开发布；EXPERIMENTAL 为仅未合并实现；PLANNED 为仅文档讨论或候选，且不代表路线承诺。

| 能力 | 状态 | 当前边界与证据 |
| --- | --- | --- |
| PDF | SHIPPED | 单文件文本型 PDF；无 OCR |
| DOCX | SHIPPED | OOXML 文本、标题与表格基础提取；不支持旧 `.doc` |
| Markdown | SHIPPED | `.md` / `.markdown`，按单页资料处理 |
| PPTX | SHIPPED | 幻灯片文本提取；不支持旧 `.ppt` |
| OCR | PLANNED | 仅被讨论并明确排除当前阶段，没有实现或承诺 |
| 多文档联学 | PLANNED | 可保存多条 Document，但一次学习链绑定一个 documentId，不等于多文档知识项目 |
| LearningUnit | SHIPPED | 规则法生成并持久化，前端展示为学习地图节点 |
| 多题型 | SHIPPED | 判断、单选、多选、概念理解/短答、应用迁移、依据追溯；alpha 质量 |
| 规则法题目 | SHIPPED | 无 LLM 时最多生成 6 题，含结构化交互与文本题 |
| LLM 题目 | SHIPPED | OpenAI-compatible 路径与规则 fallback 已接线；不能表述为稳定高质量出题 |
| Weakness | SHIPPED | 错误、部分正确或跳过后形成 WeaknessItem |
| Review Queue | SHIPPED | 仅 WeaknessItem 基础入口与前端字段排序，不是完整调度器 |
| FSRS | PLANNED | origin/main 无依赖、表、服务或 API；未合并文档仅提出评估 |
| Tauri | SHIPPED | Windows Desktop、内嵌前端、本地后端、不依赖 5173 |
| API Key 设置页 | SHIPPED | Desktop 设置页、本机 JSON 持久化、响应脱敏 |
| RAG | PLANNED | 当前有 FTS5 本地检索与文档问答 API，但没有向量检索或 RAG 产品主路径 |
| 知识图谱 | PLANNED | 没有 Concept / ConceptRelation 数据模型或图谱页面 |
| Wiki / Knowledge Page | PLANNED | LearningUnit 是基础对象，但没有独立知识页、自由编辑、跨资料融合或双向链接 |
| ReviewCard / ReviewLog | PLANNED | origin/main 不存在；未合并跟踪文档也只描述未来设计 |

没有发现可可靠归类为 EXPERIMENTAL 的已提交产品能力。未合并材料中的 FSRS 内容仅为规划，不属于当前产品事实，本审计不据此声明能力。

## 6. Documentation Contradictions

| 文档位置 | 原文含义 | 代码 / 高优先级事实 | 冲突类型 | 建议处理 |
| --- | --- | --- | --- | --- |
| `docs/PRD.md` §3.1、§7.2、§12 | 当前输入为 PDF / Markdown / PPTX | 公开版与 main 都支持 DOCX | 版本事实过期 | 在 canonical PRD 迁移时改为 Current Scope，不继续散落多处 |
| `docs/PRD.md` §6.2、§10.2 | 完整多题型仍属后续，需要 schema 扩展 | schema、规则生成、API、前端交互与公开版测试已包含六类正式题型及短答 | 实现状态过期 | 以发布范围文档承载当前题型；PRD 只描述用户价值与质量边界 |
| `docs/PRD.md` §4、§9 | LLM 配置仍仅开发者环境变量，不是产品设置页 | Desktop 已有设置页、本地配置 API、脱敏响应和连接测试 | 产品形态过期 | 更新为 Desktop 已有、Web 开发仍用环境变量 |
| `docs/PRD.md` 全文 | 以 Web 页面与 P1/P2 计划为主，未定义 Desktop 为当前首要形态 | README、Tauri 配置、portable 打包与公开发布都以 Windows Desktop 为主要交付 | 产品形态缺失 | PRD v2 把 Desktop / local-first 放进 Product Summary 与 Primary Scenario |
| `docs/PRD.md` §7.8、§12 | 最后单元后进入全资料完成页 | 当前没有完成页路由；完成本轮后返回学习地图 | 计划误写成成功标准 | 改为 Near-Term，并记录当前失败状态 |
| `docs/PRD.md` §7.6 | 复习队列是可执行学习修复任务队列 | 当前只读 WeaknessItem、前端推断标签和简单排序，无重学/重练/完成动作 | 产品能力夸大 | Current 写“基础入口”，可执行动作列为 P0 产品缺口 |
| `README.md` 当前支持 vs `docs/PRD.md` | README 声明 DOCX、多题型、Desktop 设置已支持 | README 与 `v0.1-alpha` 代码一致，PRD 落后 | 文档互相冲突 | 保留 README 版本事实，重写 PRD 的产品层口径 |
| `AGENTS.md` 当前范围 | 仍称只支持单 PDF、LLM 未接入、Markdown 不做 | 公开版已支持四格式、LLM 出题与 Desktop 设置 | 工作指引过期 | 后续单独更新治理文档，不在本任务修改 |
| `docs/HANDOFF.md` | 基线、输入格式与 LLM 状态停留在早期阶段 | 已被后续多个合并与公开发布取代 | 历史交接过期 | 归档或重写为当前 handoff；不要继续当产品事实来源 |
| `docs/API_CONTRACT.md` | 除两个新接口外，主体仍写“当前只做 mock API” | main 已有真实上传、列表、详情、学习单元、题目、作答和 Weakness API | API 文档结构过期 | 将 mock 章节归档，另行重建当前 API 契约 |
| `docs/DECISIONS.md` 多个 2026-06-11 条目 | LLM 与多题型不进入当前阶段 | 后续实现已合入公开版，但旧决策没有 superseded 标记 | 决策记录缺少状态 | 保留历史，给被替代决策增加 superseded 链接 |
| `frontend/src/pages/SettingsPage.tsx` | “当前能力”只列单 PDF 等早期口径 | 上传页和后端支持四格式、多题型 | UI 文案内部过期 | 另行 UI 任务统一能力说明 |

## 7. Product Shape Conflicts

| 产品形态 | 仓库信号 | 应有角色 |
| --- | --- | --- |
| 单文档主动学习工具 | 当前最完整的上传、地图、训练、Weakness 主链 | 当前产品能力的最强证据，不单独定义产品类别 |
| AI 出题工具 | LLM / 规则出题代码多、设置页突出 AI | 子能力；不能取代学习闭环 |
| 知识图谱工具 | 旧 PRD 有 P2/P3 规划，main 无模型与页面 | 暂停，不进入近期范围 |
| 复习调度器 | 名称和文档承诺较强，实际只有基础队列 | 核心子系统方向；先补最小动作，再谈算法 |
| 个人学习 Wiki | LearningUnit、来源与导航提供基础，但没有完整知识页 | 产品方向与长期形态，不是当前已实现能力 |
| 考试冲刺工具 | 题目与复习可支持此场景 | 可服务的场景，不作为唯一定位 |
| 通用学习 Agent | 无 Agent 任务编排与自治工作流 | 暂停 / Non-Goal |
| PDF Chat / RAG 工具 | 有 ask API、FTS 与旧 QA 组件，但不在当前路由主线 | 辅助能力或历史遗留，不得回到首页主线 |

已收敛的产品决策是：当前产品类别为“本地优先的个人主动学习工作台”，首要用户是拥有课程讲义、教材或考试资料、需要在有限时间内完成系统学习和复习的大学生，核心循环为“组织 → 理解 → 训练 → 复习”；AI 出题、问答和未来调度算法只为主循环服务。个人学习 Wiki 是长期内容形态，不是当前已完成的产品形态。

## 8. Product Findings

### P0：已由产品草案收敛、仍待实现验证

1. **复习闭环目前停在“看见薄弱点”。** 第一版复习任务的产品动作已确定为回看对应学习单元、重新练习、纠正误区和标记暂不处理；复习后要再次验证。具体状态、交互和算法仍需后续设计。
2. **“AI 是辅助”与 Desktop 强制配置体验冲突。** 产品已确定无 API Key 用户仍可进入基础主链；当前 Desktop 默认入口尚未满足该要求。
3. **当前产品与长期 Wiki 愿景已分层。** 当前类别是本地优先的个人主动学习工作台；个人学习 Wiki 是长期内容形态，当前不具备编辑、页面历史、双向链接、跨资料融合、协作或完整知识图谱。

### P1：会导致范围继续失控

1. 旧 PRD 同时承载产品定位、当前实现、技术参数、测试门禁和合并记录，导致每次实现变化都让产品定义漂移。
2. `LearningUnit`、学习单元、知识页三个词的层级已收敛：`LearningUnit` 是内部技术对象，“学习单元”是当前用户主术语，“知识页”是未来呈现形态；当前一个 `LearningUnit` 约等于一个未来知识页的内容边界。
3. 学习地图展示搜索、标记数和推断状态，却没有完整数据与行为，容易制造“知识管理能力已成熟”的错觉。
4. 文档问答 API、旧 mock 页面和高级检索设置残留会持续把产品拉回 RAG Chat，需要明确降级为辅助或历史表面。
5. 全资料完成页、复习任务类型与弱调度规则在文档中比实现更成熟，后续优先级应围绕真实用户动作而不是继续扩展名词。
6. LLM 多题型路径并不等于所有题型质量稳定；应把“交互已支持”和“生成质量可靠”分开验收。

### P2：文档或命名层问题

1. `AGENTS.md`、`HANDOFF.md`、`API_CONTRACT.md` 与当前 main 明显脱节。
2. 设置页“当前能力”仍使用单 PDF 旧文案。
3. 后端 FastAPI 描述仍含历史名称 “Local Knowledge Studio”。
4. PRD 的 P1/P2/P3 同时表示版本、优先级与愿景层级，应迁移为 Current / Near-Term / Future / Non-Goal。

## 9. Audit Conclusion

当前真实能力不是完整 Wiki、知识图谱或复习调度器，而是已公开验证的 Windows 本地单资料学习训练链：它能把资料变成 `LearningUnit`，支持多题型训练、作答反馈、出处追溯和 `WeaknessItem` 沉淀。与此事实分层的当前产品类别是“本地优先的个人主动学习工作台”，Windows Desktop 是主要产品交付形态。

下一阶段产品工作应围绕“组织 → 理解 → 训练 → 复习”补齐四项：复习任务可执行、复习后再次验证、学习单元可读、无 Key 基础模式产品化。个人学习 Wiki 继续作为长期愿景，不得在这些缺口闭合前写成当前能力。
