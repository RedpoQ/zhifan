# 竞品 UX 逆向研究（阶段一）

状态：**研究交付物，不改变产品行为**。本文只描述他人产品的**机制**，不复制任何界面素材或代码。
抓取日期：**2026-11-12**（全部条目同一日抓取；原始响应存 `.logs/research-raw/`，git-ignored）。
配套矩阵：[`UX_PATTERN_MATRIX.md`](UX_PATTERN_MATRIX.md)。知返当前目标交互见 [`../UX_BASELINE.md`](../UX_BASELINE.md)，
产品定位见 [`../PRODUCT_CHARTER.md`](../PRODUCT_CHARTER.md)、学习语义见 [`../LEARNING_MODEL_V1.md`](../LEARNING_MODEL_V1.md)。

## 0. 方法与可信度边界

- 只用 `curl` 抓**公开**页面（帮助中心 / 官方 wiki / 官方文档 / 官方仓库 Markdown），不抓登录后页面、不抓截图推断交互。
- 每条结论后面挂证据编号（`E-OBS-1` 等）；证据表§7 给 **URL + 抓取日期 + 原文摘录（≤200 字符）**。
- 摘录一律**逐字**取自抓取结果，并可用脚本机械复核：
  ```bash
  python3 .logs/research-raw/verify_quotes.py docs/ux/COMPETITOR_UX_RESEARCH.md
  ```
- 官方文档没写、只靠"业界常识"的部分，一律标 `UNVERIFIED`（清单见§8），**不写进结论**。
- 命名说明：`support.google.com/notebooklm` 现在 301 到 `support.google.com/gemininotebook/`，帮助中心标题为 "Gemini Notebook Help"。
  本文仍沿用任务里的产品名 **NotebookLM**，但引用的是该改名后的官方帮助正文（E-NLM-*）。
- 组件库：本轮是纯文档研究，**未引入、也未评估任何新依赖**（见§9）。

### 知返场景代号（矩阵与本文共用）

| 代号 | 场景 |
| --- | --- |
| S1 首次学习 | 上传/粘贴资料 → 学习地图 → 学习工作台 |
| S2 长期目标 | 目标下的行动、资料、练习 |
| S3 复习 | 到期事项、手动安排、重新尝试与验证 |
| S4 恢复工作 | 重新打开后回到上次上下文（内容、草稿、下一步） |
| S5 AI 辅助 | Agent 面板给建议/回答，必须带依据 |
| S6 模型配置 | 设置里的模型/Key 与失败语义 |

---

## 1. Obsidian

### 1.1 代表性用户任务

**"我昨天把三篇笔记并排比对，今天打开要回到那个工作状态。"**
用户把笔记拖成左右两栏（`Split right`，E-OBS-3），把大纲/反链固定在侧栏并让它不跟随当前笔记（E-OBS-11、E-OBS-12），
关掉应用再打开时，标签与分栏布局仍在（E-OBS-2）。若想为"写作/日记/阅读"各存一套布局，
用命令面板（或 ribbon）执行 **Manage workspace layouts** 保存/加载/删除具名工作区（E-OBS-5、E-OBS-6）；
这些布局最终落在 `workspace.json` / `workspace-mobile.json`，随设置同步（E-OBS-4）。

第二个任务：**"我知道有这么个功能，但忘了在哪个菜单。"** 用户按 `Ctrl/Cmd+P` 打开命令面板，
靠模糊匹配（输 `scf` 命中 Save current file，E-OBS-7）找到命令；常驻命令可固定到列表顶部（E-OBS-8）；
命令面板同时是一个"快捷键索引"（E-OBS-13 → 设置里的 Hotkeys 页）。

第三个任务：**"当前这页能做什么？"** 笔记右上角 `More options` 菜单，条目随当前视图（笔记/画布）变化（E-OBS-14）。

### 1.2 可复用模式 → 知返场景

| 模式 | 机制要点 | 落到知返 |
| --- | --- | --- |
| 布局持久化 | 分栏/标签位置写在本地 JSON，重开即恢复（E-OBS-2、E-OBS-4） | **S4 恢复工作**：知返工作区（中央内容 + Agent 面板 + 侧栏）应记住折叠/宽度/视图，而不是每次回默认 |
| 具名工作区 | 布局可命名保存、加载、覆盖、删除（E-OBS-5、E-OBS-6） | **S2/S4**：暂不必要；先把"当前布局"存住即可 |
| 侧栏固定 pane | 固定的 pane 不跟随当前笔记（E-OBS-11、E-OBS-12） | **S4/S5**：知返的 Agent 面板、来源列表面板应能"钉住"在某条资料/笔记上，不被导航冲掉 |
| 命令面板 | 模糊匹配 + 最近使用置顶 + 固定命令（E-OBS-7、E-OBS-8） | **全场景**：知返是"直接操作 + Agent"双路径，命令面板是低频功能的收容所，避免侧栏膨胀 |
| 单一快捷键入口 | 命令即入口，快捷键在设置中集中管理（E-OBS-13） | **S6**：快捷键不与业务状态耦合，纯前端映射 |
| 设置的内部分栏 | 设置按 Options / Core plugins / Community plugins 分区，内部有自己的侧栏（E-OBS-9、E-OBS-10） | **S6 模型配置**：模型/Key/失败策略分组，不要一页到底 |

### 1.3 实现代价

- 布局持久化：**中**。需要新本地持久化（知返已有前端 session 兜底思路，见 `FRONTEND_SPEC.md §3`，
  但那是"最近资料"，不是布局）。无新后端能力、无新领域状态所有者；风险在"布局状态属于 UI，不属于业务实体"，
  必须明确写进 `ARCHITECTURE_CONTRACT.md` 的边界说明，不能顺手塞进 Document/LearningUnit。
- 命令面板：**中**。新前端组件 + 一份命令注册表（导航、Agent 动作、导出）。不新增路由、不新增后端接口；
  关键是命令注册表要由各入口自己贡献，避免又出现"文案/决策第二份"。
- 设置分栏：**小**。纯前端结构 + 已有路由 `/settings`，无状态所有权变化。
- 侧栏固定：**中**。需要把"当前上下文"和"面板显示什么"解耦；若 Agent 面板已经绑定当前 `documentId`，这里会碰
  "谁来判定当前上下文"的所有权问题，需先定所有者再动手。

### 1.4 不适合知返的部分

- **ribbon + 插件生态**：Obsidian 的一等公民是社区插件（E-OBS-9 的 Community plugins 分类），
  知返明确不做插件平台，照搬会引入权限/信任边界（`PRODUCT_CHARTER.md`、`AGENTS.md` 的产品边界）。
- **多窗口 pop-out**：Obsidian 允许把 tab 移到另一个窗口/独立窗口（E-OBS-15）。Tauri 下成本远高于价值，
  且知返的阶段目标是"工作区中央内容优先"，不是多窗口并行。
- **`workspace.json` 这类"随手改文件"的可配置面**：Obsidian 用户会手改配置；知返的本地数据有事务与迁移纪律
  （`ARCHITECTURE_CONTRACT.md §6`），不能把布局状态变成"用户可手改的隐式 schema"。

---

## 2. Readwise Reader

### 2.1 代表性用户任务

**"我在网上看到一篇长文，先存起来，读的时候划线，之后让标注回到我的笔记里。"**
存：浏览器扩展把"干净的正文"存进 Reader **inbox**（E-RW-6）。读：Reader web 是键盘驱动的阅读器，
上下键按段落移动焦点、`H` 划线、`T` 打标签、`N` 加注，标注显示在**右边距**（E-RW-1、E-RW-2）。
整理：标签分两级——文档标签与标注标签（E-RW-3），点标签得到过滤视图；复杂条件用查询语法保存成视图（E-RW-4）。
回流：在右侧 Notebook 面板底部导出，或直接连接 Readwise Highlights 同步到笔记工具；导出模板用 Jinja2，
可用变量含 `url`、`author`、`site_name`、`document_note`、`highlights`（E-RW-5）。
幂等语义很克制：**新标注追加到已导出笔记末尾**，而**对已导出标注的编辑不会回灌到笔记工具**（E-RW-7、E-RW-8）。

### 2.2 可复用模式 → 知返场景

| 模式 | 机制要点 | 落到知返 |
| --- | --- | --- |
| 键盘优先阅读 + 边距标注 | 段落级焦点、标注独立显示在右边距（E-RW-1、E-RW-2） | **S1/S5**：知返阅读资料时要能"只读、不动鼠标"，标注与 Agent 引用在边栏并列而不是弹窗打断 |
| 文档标签 / 标注标签二分 | 两级标签，各自有视图（E-RW-3） | **S1/S3**：资料级分类与"这句话为什么重要"必须分开，否则单个扁平标签很快失控 |
| 过滤视图（可保存） | 条件查询 → 存成命名视图（E-RW-4） | **S3 复习**：知返当前只有"资料维度队列"；可先做预设筛选（到期/失败/未掌握），不引入查询语言 |
| 导出模板变量 | 引用带上 url/author/site_name，模板用户可改（E-RW-5） | **S2/S4**：知返"笔记 + 来源引用"导出/复制时，来源字段必须在模板里显式可见，不能拼在正文里 |
| 导出不覆盖 | 只追加、不静默改写用户笔记（E-RW-7、E-RW-8） | **S4**：知返任何"回填/同步/重新导出"都必须遵守"不覆盖用户已改内容" |

### 2.3 实现代价

- 边距标注 + 键盘焦点：**中**。纯前端可做，但要求资料正文渲染与标注锚点稳定（知返已有 `sourceRefs` 的
  `chunkId/page/excerpt`，见 `FRONTEND_SPEC.md §5`）；不需要新后端表。
- 两级标签：**中**。知返目前没有标签实体；一旦加，就必须有唯一写入入口与状态所有者（`AGENTS.md` 不变量 1），
  不能前端本地数组。这是本次研究里最容易被低估的一项。
- 可保存过滤视图：**大**。需要新实体（视图定义）+ 序列化格式 + 迁移，属于"新状态所有权"，本轮不建议。
- 导出模板：**中**。后端已有来源字段，主要工作在"模板 → 渲染 → 不覆盖已存在内容"的失败语义。
- 键优先阅读：**小**（若只做已有交互的快捷键绑定）。

### 2.4 不适合知返的部分

- **Reader 自己不做多色高亮**，官方建议用标签替代颜色编码（E-RW-9）。知返若想用颜色表达"掌握程度"，
  会直接掉进同一个坑：颜色不是状态机。**结论：不做颜色即语义。**
- **订阅 + 云同步是前提**：Reader 的价值一半在"任何设备都在同一个库"（E-RW-6 的存库语义 + E-RW-7 的同步语义）。
  知返是 local-first，不能为了对齐体验引入云账号依赖。
- **对外部笔记工具的单向追加同步**：它解决的是"别人的库"，知返的笔记本来就是一等实体，照搬会制造第二份真相。

---

## 3. Heptabase

### 3.1 代表性用户任务

**"我要研究一个主题：把资料和我的想法摊在一个空间里，之后还能回到当时的思路。"**
入口是左栏顶部的 **Research a topic**：上传 PDF/YouTube/文档/图片（E-HB-10）→ 一键"在新的白板上开始研究"，
系统把内容变成卡片、建白板、并自动打开右侧 AI 聊天，按白板上的卡片给出建议问题（E-HB-1）。
组织：卡片是"笔记 + 知识容器"，白板**不拥有**卡片；同一张卡可同时出现在多块白板上，
卡片的 Info 面板会列出"出现在哪些白板"，点白板名会跳过去并聚焦到那张卡（E-HB-2、E-HB-3、E-HB-4）。
上下文：标签页系统区分普通页 / 网页页 / 固定页 / 标签文件夹 / 标签组（E-HB-5）；
右栏是"参考资料"面板，卡片库里的卡可点开成侧栏引用，"写着的时候把要引用的卡留在右边"（E-HB-6）。
检索：`Cmd+O` 全局搜索（卡片/白板/聊天/标签），`Cmd+K` 命令面板（E-HB-7）。
AI：聊天的上下文来自当前标签页，回答会标注"出自哪几段"（E-HB-8）。

### 3.2 可复用模式 → 知返场景

| 模式 | 机制要点 | 落到知返 |
| --- | --- | --- |
| 实体唯一拥有者 + 视图只引用 | 白板不拥有卡片，卡片永远在卡片库（E-HB-3） | **S2/S3**：目标/资料集是"视图"，笔记与复习事项是"实体"；视图不得持有第二份状态 |
| 反向定位（Info 面板） | 卡片显示"被哪些白板引用"，可跳回并聚焦（E-HB-4） | **S4 恢复工作**：知返要能回答"这条笔记/这次复习属于哪个目标、在哪次学习里用过"，并一键回去 |
| 右侧参考资料面板 | 当前标签页 + 右栏引用，写作时保持可见（E-HB-6） | **S1/S5**：中央内容优先，Agent/来源/引用在右栏**并列可见**，不抢焦点 |
| 标签组（情境分组） | 固定页 + 标签文件夹 + 标签组，按"工作/生活"切情境（E-HB-5） | **S4**：知返的"目标"天然是情境分组；不要把标签页系统也实现一遍 |
| 全局搜索 vs 命令面板分离 | `Cmd+O` 找东西，`Cmd+K` 做动作（E-HB-7） | **全场景**：两个心智分开，比一个"什么都能干"的框更好解释 |
| 引用出处到段落 | AI 回答标注来源段落（E-HB-8） | **S5**：与 NotebookLM 同一条证据要求，见 §5 |

### 3.3 实现代价

- 反向定位（"这条笔记出现在哪些目标/学习里"）：**中**。需要一次查询 + 索引，属于后端能力扩展（读路径），
  但不需要新实体；难点是"视图"在知返还没有正式身份，得先定"目标包含资料/笔记"的关系所有者。
- 右侧参考资料面板：**中**。工作区布局变更 + 上下文参数（当前 `documentId`/笔记 id）贯通；
  不新增路由，但要处理"面板内容与中央内容不同步"的陈旧状态。
- 标签页系统（普通/固定/文件夹/组）：**大**。四层结构是新路由层 + 新状态所有权 + 快捷键体系；
  知返的四导航（`UX_BASELINE.md`）还没稳定，现在叠加标签页会制造两套导航真相。
- Research a topic 一键成白板：**大**（且不适合，见 3.4）。

### 3.4 不适合知返的部分

- **白板/画布作为组织主入口**：Heptabase 的信息架构是"画布优先"（E-HB-2 白板是思考空间）。
  知返的目标是"组织 → 理解 → 训练 → 复习"（`PRODUCT_CHARTER.md`），画布不能承担复习语义；
  引入画布会新增一个既不是资料也不是笔记的实体。
- **"一键把资料变成白板 + 自动开 AI 聊天"**：这是把"生成"当成默认动作（E-HB-1）。知返的语义是
  "阅读、整理、自动总结不自动证明掌握"（`LEARNING_MODEL_V1.md`、`UX_BASELINE.md`），
  自动生成的内容必须与用户确认的笔记区别显示，不能一上传就变成"知识"。
- **网页标签页（把网站装进应用）**：桌面端 web tab 依赖内嵌浏览器与登录态（E-HB-5），
  与 local-first、无云账号的方向冲突。

---

## 4. RemNote

### 4.1 代表性用户任务

**"我在读教材，读到要点就想马上变成能复习的卡片，之后系统告诉我今天该练什么。"**
造卡：任何 bullet 都能变卡片，在正文里直接写 `==`/`>>`（概念卡 `::`、描述卡 `;;`、填空 `{{` 等）；
复习时卡片会带上**所在大纲的所有祖先**作为上下文（E-RN-1、E-RN-2）。
调度入口：侧栏 `Flashcards` 行显示到期数量，点进去练（E-RN-3）；文档内还有该文档的练习按钮（E-RN-4）。
判定：系统只在"有 10% 概率已忘记"时才安排（E-RN-5），答完用 Forgot/Hard/Good/Easy 四档评分改下次间隔（E-RN-6）。
读中取材：PDF 阅读器里划重点后，**引用自动进剪贴板**，粘进笔记是一段带下划线的链接，点回原文位置（E-RN-7）；
划重点旁的 AI Cards 直接给候选卡（E-RN-8）。
键盘：`Ctrl/Cmd+K` omnibar 是"动作入口"，全局搜索 `Ctrl+P` 是"去别处"；两者可互相切换，
每个动作都有短码（E-RN-9、E-RN-10）。

### 4.2 可复用模式 → 知返场景

| 模式 | 机制要点 | 落到知返 |
| --- | --- | --- |
| 来源引用可点击回原文 | 划重点 → 粘成带锚点的引用，点击跳回 PDF 位置（E-RN-7） | **S1/S5**：知返 `sourceRefs` 必须能在笔记里以"可点回原文"的形式出现，而不是纯文本摘录 |
| 上下文回显 | 出卡时回显祖先结构，避免每张卡重写背景（E-RN-2） | **S3**：复习时展示"这条未掌握点属于哪段资料/哪个目标"，但不能回显答案 |
| 动作入口唯一 | omnibar 覆盖 `/-` 菜单全部动作，菜单只作用于当前 bullet（E-RN-9、E-RN-10） | **全场景**：知返的命令注册表要能解释"为什么这个动作在这里不可用" |
| 到期数量可见 | 侧栏一行数字表示"今天到期"（E-RN-3） | **S3**：到期数量应作为导航上的事实展示，但不做打卡激励（见 4.4） |
| 评分即唯一决策 | 四档评分是同一次交互的输入，状态变更只有一处（E-RN-6） | **S3**：知返的验证结果写入必须走既有入口（`AGENTS.md` 不变量 1），不能前端先改 UI 再补写 |

### 4.3 实现代价

- 引用可点击回原文：**中**。需要笔记富文本里的"引用块"能解析到 `documentId + chunkId/page`，并在失效时显式降级；
  后端已有 `sourceRefs`，主要是前端渲染与跳转契约。
- 上下文回显：**小**（读路径拼装），前提是 LearningUnit/WeaknessItem 已能反查资料与目标。
- 到期数量：**小**（纯读）。
- 真正的间隔重复调度（E-RN-5 的 10% 语义）：**大**。新算法 + 新状态字段 + 新事务边界 + 迁移；
  且与 `R1-005`、`R1-014` 的 BLOCKED 产品语义纠缠，本轮不做。

### 4.4 不适合知返的部分

- **把"笔记条目"直接当卡片实体**：RemNote 的彻底同体（E-RN-1）会让"笔记编辑"顺手改掉复习实体。
  知返的 `ReviewTask` 存在双形状未定（`R1-005` 在 BACKLOG 中 BLOCKED），此时合并实体属于改事务语义，
  `AGENTS.md` 要求先停、写 ADR。
- **streak / 打卡式目标**：RemNote 用连续天数与每日目标驱动复习（E-RN-11）。知返明确"打卡与自评不自动证明掌握"
  （`LEARNING_MODEL_V1.md`、`UX_BASELINE.md`），照搬会直接违反学习模型。
- **生成式调度算法**：见 4.3，属于新增后端能力，且需要产品决策。
- **增量阅读（incremental reading）机制：`UNVERIFIED`**。见§8：RemNote 现行帮助中心与官方站点均未给出该机制原文。

---

## 5. NotebookLM（现 "Gemini Notebook"）

### 5.1 代表性用户任务

**"我把几份资料丢进去问问题，我要能立刻核对它的答案有没有出处。"**
上课：上传/选择 sources，并**逐条勾选**这次提问用哪些资料（E-NLM-3）。提问：回答用来源里的**直接引文/图**做引用，
悬停看引用全文、点击跳到原文位置（E-NLM-1）。边界：回答**只用**这些来源，答案外的问题会得到
"Gemini Notebook can't answer this question"（E-NLM-2）。沉淀：满意的回答"Save to note"，
笔记自动出现在 Sources 面板里，可被后续提问引用、回答带引用 chip（E-NLM-4、E-NLM-5）。
来源变化：删改 source **不会**改写已生成的 studio 产物（E-NLM-6）；失去访问权的 source 仍占额度但**不再被引用**（E-NLM-7）。
免费额度上限 50 个 source（E-NLM-8）。

### 5.2 可复用模式 → 知返场景

| 模式 | 机制要点 | 落到知返 |
| --- | --- | --- |
| 引用可核对 | 悬停看全文、点击回原文（E-NLM-1） | **S5**：Agent 每条结论必须能点到"哪份资料的哪一段" |
| 显式拒绝 | 越界问题给出固定拒绝文案（E-NLM-2） | **S5/S6**：无 Key、来源不足、检索为空时的失败文案必须显式，不能"编一个看起来对的答案" |
| 来源可勾选 | 单条 source 进入/退出上下文（E-NLM-3） | **S5**：知返多资料时，用户要能说"这次只看这几份" |
| 笔记即来源 | 用户笔记进入 Sources 面板并被引用（E-NLM-4、E-NLM-5） | **S5**：知返"用户确认的笔记"与"原始资料"必须区别显示，但都可以被 Agent 引用 |
| 快照语义 | 删改来源不影响已生成产物（E-NLM-6） | **S5**：产物必须记住"当时用了哪些来源"，事后改资料不改历史结论 |
| 失效来源不静默 | 不可访问的来源占额度但不被引用（E-NLM-7） | **S1/S5**：资料删除/解析失败时，引用要显示为失效而不是消失 |

### 5.3 实现代价

- 引用可核对：**中**。前端悬停/跳转 + 后端返回结构化引用；知返已有 `excerpt/page/chunkId`，缺的是"跳转 + 失效态"。
- 显式拒绝：**小**（文案与错误码映射），但**必须**由后端决定"答不了"，前端不能自己判。
- 来源勾选：**中**。选中集合是"询问上下文"，不写库；但要防它变成第二套"资料状态"。
- 笔记即来源：**中**。需要笔记被检索/拼装的契约（谁负责选片、谁负责拼 prompt）。
- 快照语义：**大**。要给产物记录来源集合，涉及新字段/新表与迁移；属于后端能力。
- source 上限与额度：**不适用**（本地无额度）。

### 5.4 不适合知返的部分

- **把资料复制到"notebook"里**：NotebookLM 的 source 是"导入副本/自动同步副本"（E-NLM-3 同节的 source 定义）。
  知返的资料就是本地原始文件，复制会制造两份真相并浪费磁盘。
- **云端 Studio 产物（Audio/Video Overview、Slide Deck 等）**：与本阶段范围无关，且成本/隐私模型不同。
- **50 条 source 的额度式约束**：知返不该用"额度"教育用户，容量问题应走工程解决。

---

## 6. Linear

### 6.1 代表性用户任务

**"我要在几百条条目里找到手头这一条，并且一眼看出它的状态和归属。"**
找：`/` 打开搜索（标题/描述/评论），`O` 再 `I` 打开"最近 + 按 ID/标题快速查"；结果按"最相关"排序，
未开始与进行中排在前，其次 backlog/completed/canceled/archived（E-LIN-1、E-LIN-2）。
动手：任意上下文里 `Cmd/Ctrl+K` 打开命令菜单（E-LIN-10），还能用 `i`+空格这类前缀把结果限定到 issue（E-LIN-1 同节）。
看密度：显示选项（`Shift+V`）控制分组/排序/显示字段，`Cmd/Ctrl+B` 在列表与看板间切换，
分组表头滚动时保持粘性（E-LIN-3、E-LIN-4）。
设置：点左上角工作区名进 Settings（E-LIN-9），普通成员看到"自己团队 + 个人偏好"，管理员额外看到 Administration（E-LIN-5）。
方法论文档另有一条产品哲学：写**短而具体的 issue**，标题要能在列表/看板里被扫读，描述可以省略（E-LIN-6、E-LIN-7）。

### 6.2 可复用模式 → 知返场景

| 模式 | 机制要点 | 落到知返 |
| --- | --- | --- |
| 搜索层级分离 | 全局 `/`、视图内 `Cmd/Ctrl+F`、最近项 `O+I`（E-LIN-1） | **S4**：知返至少要区分"找资料/找笔记"和"在当前列表里过滤" |
| 相关性排序有明确口径 | 按状态先后排序，不是玄学（E-LIN-2） | **S3**：复习队列排序规则要写在文档里，能被解释 |
| 显示选项 + 视图切换 | 分组/排序可存为个人偏好，也能设默认（E-LIN-3） | **S1/S3**：列表密度与分组是用户偏好，不是业务状态 |
| 粘性分组表头 | 滚动时保留分组语境（E-LIN-4） | **S3**：到期分组需要"我在哪一组"的持续可见性 |
| 设置入口在实体上 | 左上角实体名 → 设置；管理员区独立（E-LIN-5） | **S6**：知返无角色，但"设置分组 + 从上下文进入"可借 |
| 文案即扫描性 | 标题可扫读、描述可选（E-LIN-6、E-LIN-7） | **S2**：目标/行动的默认文案模板应鼓励一句话，而不是表单 |

### 6.3 实现代价

- 搜索分层：**中**。需要后端有可解释的检索入口（标题/正文/来源），前端两处入口复用同一 API。
- 显示选项：**小~中**。纯前端偏好持久化；一旦要"设为默认"就变成设置项，需要设置页承载。
- 粘性表头：**小**（纯 CSS/组件行为）。
- 相关性排序口径：**小**（后端排序规则 + 文档）。
- 设置分组：**小**。

### 6.4 不适合知返的部分

- **收藏 / 星标（Favorites）**：Linear 把 favorite 放进侧栏且是核心导航手段（E-LIN-8）。
  知返 P1 明确"不出现：收藏/星标"（`FRONTEND_SPEC.md §3`），且四导航已经承担"回到常用位置"。
- **多角色权限（Administration 区）**：知返是单人本地工作区，角色模型只会增加失败态。
- **Team/Workspace/Cycle 三层组织**：这是团队协作的形状，不是学习者的形状。
- **命令菜单的深层前缀语法（`i`+空格、`p`+空格…）**：可学习成本高，知返第一阶段只需要"能搜到、能执行"。

---

## 7. 证据表

> 全部行在 **2026-11-12** 用 `curl` 抓取；"原始文件"列对应 `.logs/research-raw/<file>`。
> 摘录为逐字截取（含原始 Markdown 语法），可用 `.logs/research-raw/verify_quotes.py` 复核。

| ID | URL | 抓取日期 | 原始文件 | 原文摘录 |
| --- | --- | --- | --- | --- |
| E-OBS-1 | https://help.obsidian.md/workspace | 2026-11-12 | obs-workspace.txt | The workspace is the main container for all the components that make up the Obsidian interface. |
| E-OBS-2 | https://help.obsidian.md/tabs | 2026-11-12 | obs-tabs.txt | You can also arrange tabs to create custom layouts that persist until the next time you open the app. |
| E-OBS-3 | https://help.obsidian.md/tabs | 2026-11-12 | obs-tabs.txt | Right-click a tab and select **Split right** or **Split down** to create a new tab group with that tab. |
| E-OBS-4 | https://help.obsidian.md/ribbon | 2026-11-12 | obs-ribbon.txt | It synchronizes with other devices and the mobile app when app settings (in the `workspace.json` and `workspace-mobile.json` files) are synchronized. |
| E-OBS-5 | https://help.obsidian.md/plugins/workspaces | 2026-11-12 | obs-workspaces.txt | A workspace contains information about open files and tabs, and the width and visibility of each sidebar. |
| E-OBS-6 | https://help.obsidian.md/plugins/workspaces | 2026-11-12 | obs-workspaces.txt | To update an existing workspace, save the workspace with the same name as the workspace you want to update. |
| E-OBS-7 | https://help.obsidian.md/plugins/command-palette | 2026-11-12 | obs-command-palette.txt | The Command palette supports _fuzzy matching_, allowing you to search for commands even if you don't know their exact names. |
| E-OBS-8 | https://help.obsidian.md/plugins/command-palette | 2026-11-12 | obs-command-palette.txt | You can pin frequently used commands at the top of the Command palette to quickly access them without having to type their name. |
| E-OBS-9 | https://help.obsidian.md/settings | 2026-11-12 | obs-settings.txt | **Options** — Core application settings including [[#General]], [[#Editor]], [[#Files and links]], [[#Appearance]], and [[#Hotkeys]]. |
| E-OBS-10 | https://help.obsidian.md/plugins/command-palette | 2026-11-12 | obs-command-palette.txt | In the sidebar, click **Command palette** under **Plugin options**. |
| E-OBS-11 | https://help.obsidian.md/sidebar | 2026-11-12 | obs-sidebar.txt | A pinned note or base tab stays in place. |
| E-OBS-12 | https://help.obsidian.md/sidebar | 2026-11-12 | obs-sidebar.txt | Selecting a different note does not update the pinned pane. |
| E-OBS-13 | https://help.obsidian.md/hotkeys | 2026-11-12 | obs-hotkeys.txt | Hotkeys are customizable keyboard shortcuts for Obsidian commands. |
| E-OBS-14 | https://help.obsidian.md/more-options-menu | 2026-11-12 | obs-more-options-menu.txt | The menu depends on the active view, such as a note or a canvas. |
| E-OBS-15 | https://help.obsidian.md/tabs | 2026-11-12 | obs-tabs.txt | To move a tab to another existing window, drag the tab to the window you want to move it to. |
| E-RW-1 | https://docs.readwise.io/reader/docs/faqs/highlights-tags-notes | 2026-11-12 | rw-faqs-highlights-tags-notes.txt | Reader on web is designed with a "keyboard-based reading experience", enabling you to read, navigate, highlight, tag, and annotate without using your mouse. |
| E-RW-2 | https://docs.readwise.io/reader/docs/faqs/highlights-tags-notes | 2026-11-12 | rw-faqs-highlights-tags-notes.txt | If you have a wide enough screen—or hide the sidebars using [ and ]—these annotations (notes and tags) will appear in the right margin. |
| E-RW-3 | https://docs.readwise.io/reader/docs/organizing-content | 2026-11-12 | rw-organizing-content.txt | Tags come in two flavors: document tags and highlight tags. |
| E-RW-4 | https://docs.readwise.io/reader/docs/organizing-content | 2026-11-12 | rw-organizing-content.txt | Filtered views allow you to organize the content in your library based on a multitude of parameters, such as the date saved, reading length, number of highlights, and more. |
| E-RW-5 | https://docs.readwise.io/reader/docs/faqs/exporting | 2026-11-12 | rw-faqs-exporting.txt | The following variables are available for use in the Markdown export template: url tags title author summary category image_url site_name document_note highlights |
| E-RW-6 | https://docs.readwise.io/reader/docs/saving-content | 2026-11-12 | rw-saving-content.txt | This will save a clean, readable version of the document to your Reader inbox. |
| E-RW-7 | https://docs.readwise.io/highlights/docs/exporting-highlights | 2026-11-12 | rw-hl-exporting.txt | the new highlights will be appended to the end of the note in your respective app. |
| E-RW-8 | https://docs.readwise.io/highlights/docs/exporting-highlights | 2026-11-12 | rw-hl-exporting.txt | If you edit already-exported highlights (or add notes/tags to them) in Readwise Highlights, those changes will not propagate to your note-taking app. |
| E-RW-9 | https://docs.readwise.io/reader/docs/faqs/highlights-tags-notes | 2026-11-12 | rw-faqs-highlights-tags-notes.txt | Reader doesn't support multitple colors of highlights. |
| E-HB-1 | https://wiki.heptabase.com/user-interface-logic | 2026-11-12 | hb-user-interface-logic.txt | Open the chat right sidebar and suggest questions based on all your cards on the whiteboard, so you can start asking the AI about this whiteboard. |
| E-HB-2 | https://wiki.heptabase.com/fundamental-elements | 2026-11-12 | hb-fundamental-elements.txt | A card is your note, as well as a container for knowledge and ideas. |
| E-HB-3 | https://wiki.heptabase.com/fundamental-elements | 2026-11-12 | hb-fundamental-elements.txt | Whiteboards do not own cards. |
| E-HB-4 | https://wiki.heptabase.com/fundamental-elements | 2026-11-12 | hb-fundamental-elements.txt | You can see in the card's Info section which whiteboards the card appears on. |
| E-HB-5 | https://wiki.heptabase.com/user-interface-logic | 2026-11-12 | hb-user-interface-logic.txt | Pinned Tab: You can pin frequently opened tabs, keeping them always open at the top of the left sidebar. |
| E-HB-6 | https://wiki.heptabase.com/user-interface-logic | 2026-11-12 | hb-user-interface-logic.txt | When you click a card, it opens in the side panel as a reference. |
| E-HB-7 | https://wiki.heptabase.com/user-interface-logic | 2026-11-12 | hb-user-interface-logic.txt | Use Cmd + O to open Global Search, where you can search all cards, whiteboards, chats, and tags in Heptabase. |
| E-HB-8 | https://wiki.heptabase.com/fundamental-elements | 2026-11-12 | hb-fundamental-elements.txt | AI will reference these materials when answering your questions, and provide citations showing which paragraphs the answer came from. |
| E-HB-9 | https://wiki.heptabase.com/pdf-annotation | 2026-11-12 | hb-pdf-annotation.txt | All your highlights will be stored in the card library as "Highlight Cards." |
| E-HB-10 | https://wiki.heptabase.com/user-interface-logic | 2026-11-12 | hb-user-interface-logic.txt | Clicking it opens an interface where you can upload various types of content, including PDFs, YouTube links, documents (.docx, .txt, .md), and images. |
| E-RN-1 | https://help.remnote.com/en/articles/8663109-flashcard-basics | 2026-11-12 | rn-flashcard-basics.txt | You can turn any bullet in your knowledge base into a flashcard to easily remember it forever. |
| E-RN-2 | https://help.remnote.com/en/articles/6025481-creating-flashcards | 2026-11-12 | rn-creating-flashcards.txt | When you study a flashcard in RemNote, it will show all of the ancestors of the bullet the card was generated from |
| E-RN-3 | https://help.remnote.com/en/articles/8663109-flashcard-basics | 2026-11-12 | rn-flashcard-basics.txt | When you have any flashcards due for review according to the spaced-repetition algorithm, a number will appear in the Flashcards row of the sidebar (in the upper-left corner of your screen). |
| E-RN-4 | https://help.remnote.com/en/articles/8663109-flashcard-basics | 2026-11-12 | rn-flashcard-basics.txt | If you want to focus your practice on a specific document, you can also open that document and use the practice button in the upper-right corner. |
| E-RN-5 | https://help.remnote.com/en/articles/6022755-getting-started-with-spaced-repetition | 2026-11-12 | rn-spaced-repetition.txt | A card is due for review when RemNote estimates that there is a 10% chance that you’ve forgotten the card. |
| E-RN-6 | https://help.remnote.com/en/articles/6022755-getting-started-with-spaced-repetition | 2026-11-12 | rn-spaced-repetition.txt | Once you reach the back of the card, you'll need to rate it (say how difficult it was to remember). |
| E-RN-7 | https://help.remnote.com/en/articles/6690975-learning-from-pdfs-and-files-with-the-remnote-reader | 2026-11-12 | rn-reader-pdf.txt | a reference to it is copied to your clipboard, and if the Notes pane is open, your cursor jumps into it. |
| E-RN-8 | https://help.remnote.com/en/articles/6690975-learning-from-pdfs-and-files-with-the-remnote-reader | 2026-11-12 | rn-reader-pdf.txt | AI Cards: The main ideas of the sentence or passage will be used to suggest several possible flashcards. |
| E-RN-9 | https://help.remnote.com/en/articles/7852647-using-the-omnibar | 2026-11-12 | rn-omnibar.txt | To open the omnibar, press Ctrl+K (Cmd+K on a Mac). |
| E-RN-10 | https://help.remnote.com/en/articles/7852647-using-the-omnibar | 2026-11-12 | rn-omnibar.txt | However, global search allows you to navigate to documents and other bullets in your knowledge base, rather than activating RemNote functions. |
| E-RN-11 | https://help.remnote.com/en/articles/6022755-getting-started-with-spaced-repetition | 2026-11-12 | rn-spaced-repetition.txt | RemNote keeps track of your streak (the number of consecutive days you've hit your streak goal) and shows a seven-day bar chart of your practice history in the Flashcard Home. |
| E-NLM-1 | https://support.google.com/gemininotebook/answer/16179559 | 2026-11-12 | nlm-chat.txt | To answer your questions and perform actions, Gemini Notebook uses direct quotes, text, and images from your sources as citations. |
| E-NLM-2 | https://support.google.com/gemininotebook/answer/16179559 | 2026-11-12 | nlm-chat.txt | Tip: Chat responses in Gemini Notebook only use data from your sources. |
| E-NLM-3 | https://support.google.com/gemininotebook/answer/16179559 | 2026-11-12 | nlm-chat.txt | Select which sources in your notebook the model should use to answer your questions. |
| E-NLM-4 | https://support.google.com/gemininotebook/answer/16262519 | 2026-11-12 | nlm-notes.txt | Created notes automatically appear in the Sources panel alongside your uploaded sources. |
| E-NLM-5 | https://support.google.com/gemininotebook/answer/16262519 | 2026-11-12 | nlm-notes.txt | Chat responses will include citation chips that link back to the specific passage in your note. |
| E-NLM-6 | https://support.google.com/gemininotebook/answer/16215270 | 2026-11-12 | nlm-sources.txt | When you update or delete a source, studio outputs generated with that source do not change. |
| E-NLM-7 | https://support.google.com/gemininotebook/answer/16215270 | 2026-11-12 | nlm-sources.txt | Inactive sources will count towards source limits but will not be referenced throughout your notebook. |
| E-NLM-8 | https://support.google.com/gemininotebook/answer/16215270 | 2026-11-12 | nlm-sources.txt | You can include up to 50 sources (for Free users). |
| E-LIN-1 | https://linear.app/docs/search | 2026-11-12 | lin-docs-search.txt | / to search all issues in workspace by title, description, comments |
| E-LIN-2 | https://linear.app/docs/search | 2026-11-12 | lin-docs-search.txt | We sort search results in what we assume is the most relevant order, showing unstarted and in progress issues first, then backlog, completed, canceled, and archived issues. |
| E-LIN-3 | https://linear.app/docs/display-options | 2026-11-12 | lin-docs-display-options.txt | On issue views, they allow you to order and group issues in various ways, switch between board and list layouts, and choose which information is displayed. |
| E-LIN-4 | https://linear.app/docs/display-options | 2026-11-12 | lin-docs-display-options.txt | The grouping header will remain sticky as you scroll down so it’s clear what grouping and sub-grouping you have in these views. |
| E-LIN-5 | https://linear.app/docs/workspaces | 2026-11-12 | lin-docs-workspaces.txt | Members will see settings related to their own team and personal preferences, while admins and owners also see an “Administration” section. |
| E-LIN-6 | https://linear.app/method/write-issues-not-user-stories | 2026-11-12 | lin-method-issues.txt | We write short and simple issues that describe the task in plain language instead. |
| E-LIN-7 | https://linear.app/method/write-issues-not-user-stories | 2026-11-12 | lin-method-issues.txt | The title should be easy to scan, since most people will read it on a list or board in the context of other issues. |
| E-LIN-8 | https://linear.app/docs/favorites | 2026-11-12 | lin-docs-favorites.txt | Access favorites⁠ Once you add your first favorite, the Favorites section appears in your sidebar above Your Teams. |
| E-LIN-9 | https://linear.app/docs/workspaces | 2026-11-12 | lin-docs-workspaces.txt | Click your workspace name in the upper-left corner and select Settings to navigate to your workspace settings. |
| E-LIN-10 | https://linear.app/docs/editor | 2026-11-12 | lin-docs-editor.txt | Copy the issue description in Markdown by opening the command menu (Cmd/Ctrl K) when viewing the issue and selecting the command copy issue in markdown |

## 8. UNVERIFIED 清单

| # | 想验证的东西 | 尝试过 | 结论 |
| --- | --- | --- | --- |
| U1 | RemNote **增量阅读（incremental reading）** 是否仍是现行功能、其调度与"读队列"机制原文 | `https://help.remnote.com/en/` 全站导航（无此专题）；`https://help.remnote.com/en/?q=incremental`（站内搜索无该主题结果）；`https://help.remnote.com/en/articles/6690975-...`（PDF Reader 全文无该词）；`https://www.remnote.com/features`（404）；`https://www.remnote.com/incremental-reading`（404） | `UNVERIFIED`。**只有**一篇 Todo 文章里出现 "incremental" 作为正文片段，不能作为机制证据。本文因此**不**把增量阅读写成 RemNote 模式 |
| U2 | Obsidian 是否**自动**恢复上次布局（而非仅"关闭后保留"） | `https://help.obsidian.md/tabs`（只说 persist until next open）；`https://help.obsidian.md/workspace`（只列组件） | 部分：**持久化**有原文（E-OBS-2、E-OBS-4）；"崩溃后恢复/多布局自动切换"**无原文**，不作结论 |
| U3 | Obsidian `workspace.json` 的**字段结构**（能否作为 schema 借鉴） | 官方 help 仅提及文件名（E-OBS-4）；未找到官方 schema 文档 | `UNVERIFIED`（也不需要——知返不该复制他人配置 schema） |
| U4 | Readwise Reader 的"引用格式"在**阅读界面内**如何呈现（作者/URL/日期的展示位置） | `https://docs.readwise.io/reader/docs/faqs/exporting`（只给导出模板变量）；`https://docs.readwise.io/reader/docs/faqs/highlights-tags-notes`（只说标注在右边距） | 部分：**导出侧**有原文（E-RW-5）；**界面内引用条**无原文 → 不作界面断言 |
| U5 | Linear 官方"键盘快捷键总表"页面 | `https://linear.app/docs/keyboard-shortcuts`（404）；改用 `https://linear.app/docs/search`、`/docs/display-options`、`/docs/favorites` 的 Inline 快捷键说明 | 404 已记录；本文只用各文档正文里的快捷键原文（E-LIN-1、E-LIN-2、E-LIN-3） |
| U6 | NotebookLM/Gemini Notebook 的**引用角标形状**（数字标号 vs 图标） | `https://support.google.com/gemininotebook/answer/16179559`、`.../16262519` | `UNVERIFIED`：原文只说 "citation"、"citation chips"、"hover"、"select"，**未描述角标样式**。本文只写"可悬停看全文、可点击回原文" |
| U7 | RemNote 卡片的**调度算法参数**（间隔曲线、优先级权重） | `.../6022755-getting-started-with-spaced-repetition`（只给 10% 目标与四档语义）、`.../8663109-flashcard-basics` | 部分：语义有原文（E-RN-5、E-RN-6）；**曲线与权重无原文** → 不作实现断言 |
| U8 | Heptabase 白板卡片的**数据结构**（能否当"视图"借鉴） | `https://wiki.heptabase.com/fundamental-elements`、`/user-interface-logic` | `UNVERIFIED`：官方 wiki 只讲交互，不给数据结构 |

## 9. 组件库评估（本轮为空）

本轮交付是纯文档，**未引入任何依赖，也未评估任何组件库**；因此没有"维护状态 / 许可证 / 与 React 19 + Vite + Tauri 兼容性"可写。

- 事实基线（用于后续评估）：前端为 React 19.2 / Vite 8 / Tauri 2 / Tailwind 4，见 `frontend/package.json`。
- 若后续采纳"命令面板"（矩阵 P-04）等模式，需要在**独立任务**里按 `AGENTS.md`（新增依赖需请示）另行评估，
  并补齐：最近提交/版本、许可证、`@tauri-apps` 运行环境的礼让（快捷键与系统级热键冲突）。
- 本文与矩阵中所有模式都**不要求**新增依赖即可先写规格。

## 10. 与知返合同的冲突点（写在这里，避免矩阵被当成"已批准"）

1. **收藏/星标**：Linear 的 Favorites 与 `FRONTEND_SPEC.md §3` 的 "P1 不出现：收藏/星标" 直接冲突 →
   矩阵结论为**不采纳**，需产品决策才能翻案。
2. **笔记与卡片同体**（RemNote）：触碰 `ReviewTask` 双形状（`R1-005`，BLOCKED）→ 矩阵结论**不采纳（当前不可做）**。
3. **标签实体**（Readwise 两级标签）：新增实体即新增状态所有者，必须先有唯一写入入口（`AGENTS.md` 不变量 1），
   矩阵结论为**试验**，且必须先做 ADR 级边界说明。
4. **可保存过滤视图 / 标签页系统 / 快照式产物**：都涉及新状态所有权或新后端能力 → 矩阵结论为**试验**或**不采纳**，
   不是本阶段默认动作。
