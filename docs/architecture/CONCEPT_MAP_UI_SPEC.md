# 学习地图（Concept Map）UI/UX 冻结规格

> 状态：**`ACTIVE`**（冻结：2026-12-23，对应 GitHub `#1206`；供 `#1207`、`#1208`、`#1209` 直接引用）。
> 边界：本规格只约束前端呈现、视觉编码、画布交互、响应式布局、键盘焦点与动效；不修改 `LearningWorkspaceProjection`、Agent workspace context、`Concept / Relation / sources[]` 合同、revision 规则或 Activity / Observation / Evidence 语义。地图保持只读，不新增领域事实写入路径。
>
> 相关规范：[UX_BASELINE.md](../UX_BASELINE.md) · [UI_DESIGN_SPEC.md](../UI_DESIGN_SPEC.md) · [ARCHITECTURE_CONTRACT.md](../ARCHITECTURE_CONTRACT.md) · [DESKTOP_VERIFICATION.md](../DESKTOP_VERIFICATION.md) · [zhifan-desktop-ui-motion](../../.claude/skills/zhifan-desktop-ui-motion/SKILL.md)

## 1. Neon 审查结论（#1206）

审查对象：`#1206`–`#1209` 范围与 `origin/main@284e947a` 现有学习地图源码（`ConceptMapPage.tsx`、`ConceptMapCanvas.tsx`、`ConceptMapDetail.tsx`、`ConceptOverlaySummary.tsx`、`ConceptOverlayDetail.tsx`、`concept-map-labels.ts`、`concept-map-focus.ts`、`concept-map.css`、`map-layout.ts`、`source-navigation.ts`）。

### BLOCKER（冻结前识别、由 `#1207` / `#1208` / `#1209` 落地消除）

1. **单击节点直接收束并保留未定义的「继续展开」**：当前 `ConceptMapPage.tsx` 在选中节点时立刻收束到 1-hop 视图，并提供 `继续展开`（`concept-map-focus-expand`）。违反 `#1208`「默认全图 → 单击原地 1-hop 高亮并开详情 → 显式点击『局部聚焦』进入收束视图 → 『返回全图』恢复全图，不实现未定义的『继续展开』」。
2. **SVG 非等比例拉伸且无缩放/平移/适应画布**：当前 `ConceptMapCanvas.tsx` 使用 `preserveAspectRatio="none"`，在宽屏与半屏下文字与曲线变形；缺少缩放、拖拽平移和适应画布控件。
3. **主界面暴露大量内部术语与竞态双主操作**：当前 `ConceptMapDetail.tsx` 直接展示 `Concept 候选`、`Relation 候选`、`StudyThread`、`ObjectiveVersion`、`Activity`、`Observation`、`Evidence`、`sourceType`、`learningUnitId`、`JSON.stringify(locator)`，并同时给出「进入下一步 Activity」与多个「进入 StudyThread」按钮，缺少唯一 Primary「继续学习」。
4. **学习状态使用红绿掌握度表达**：当前 `concept-map.css` 用 `--success-text`（绿）标 `touched`、用 `--error-text`（红）标 `difficulty`，易被误读为掌握/未掌握判定，违反 `#1207`。

### MAJOR

1. **来源分组未采用 `SURFACE_FLAT` 且存在 `11px` 小字**：当前 `ConceptMapDetail.tsx` 对来源组叠加 `border border-[var(--border-soft)]`，并有 `text-[11px]`，违反 `UI_DESIGN_SPEC.md` 的无嵌套边框原则与 `UI-GATE-003`（`12px` 最小字号底线）。
2. **关系标签永久全量叠加**：全图默认同时绘制每条关系的 `label` 与 `meta` 文本，高扇出时严重遮挡。
3. **四档视口与抽屉/焦点闭环缺失**：当前固定 `lg:grid-cols-[minmax(0,1fr)_320px]`，缺少 `>=1024px` 可收起右侧详情栏、`760px–1023px` 可关闭覆盖抽屉、`760px–1000px` 可折叠「聚焦问题」、`Esc` 逐层退出与焦点归还。

### MINOR

1. **`ConceptCandidateComposer.tsx` 的关系类型下拉与预览摘要仍直接显示英文枚举值**，统一经 presenter 映射为简体中文；技术标识仅在低频 Disclosure 中展示。
2. **投影限制与印章信息占据首屏过多纵向空间**，收敛进低频技术 Disclosure，首屏保留「聚焦问题」、画布、筛选与当前选择详情。
3. **动效缺口**：新增抽屉/面板展开与高亮过渡必须严格使用 `tokens.css` 与 `motion.ts` 变量，且覆盖 `prefers-reduced-motion: reduce`。

### PASS

1. **只读投影与无写库边界清晰**：页面只调用一次 `getLearningWorkspaceProjection`，候选预览只调用只读 `previewConceptCandidates`，`readOnly=true`、`writesFormalFacts=false` 不变。
2. **来源导航真话语义已复用**：`source-navigation.ts` 已按每条来源独立校验，失效修订复用 `note-excerpt.ts` 的 `STALE_REVISION_STATUS_LABEL` 与 `STALE_REVISION_NOT_LINKABLE`，不假跳转。
3. **缺失态诚实表达骨架已有**：`ABSENT_STATE_NOTE` 与 `unavailable` 均明确「不表示未掌握」，本次仅统一视觉编码与中文术语。
4. **领域边界不污染**：`Activity` / 挑战 / 断点不会被画成概念节点；聚焦问题编辑只改变前端视图状态，不写入后端事实。

### 最终结论

**可以冻结并进入实现**

## 2. 用户可见中文术语映射表

规则：

- 主界面、节点、关系、图例、详情区与空态**仅**使用「用户可见中文术语」列。
- 内部字段、ID、枚举名（`StudyThread`、`sourceType`、`model_inference`、`contentRevisionId`、`learningUnitId`、`locator`、`revision`、`stamp`、`ObjectiveVersion`、`Activity`、`Observation`、`Evidence` 等）默认隐藏，仅允许出现在默认折叠的低频 Disclosure「查看技术详情」内。
- 禁止使用「当前状态」作为用户可见文案；学习状态必须落为中性具体词。
- `Focus Question` 固定为「聚焦问题」；`1-hop` 固定为「局部聚焦」。
- 不与 `docs/UX_BASELINE.md` §用户可见术语 冲突（禁用「资料中心」「AI 学习助手」「AI 助手」）。

| 内部标识 / 概念 | 用户可见中文术语 | 补充说明 / 禁用旧写法 |
| --- | --- | --- |
| `Focus Question` | 聚焦问题 | 固定译法；编辑入口仅切换当前视角或前端视图文本，不写正式事实 |
| `1-hop` 视图 | 局部聚焦 | 固定译法；按钮文案「局部聚焦」「返回全图」；禁用「继续展开」 |
| `Concept` | 概念 | 空态/计数写作「N 个概念」 |
| `Relation` | 关系 | 空态/计数写作「N 条关系」 |
| `StudyThread` | 学习空间 | 唯一主动作按钮固定为「继续学习」 |
| `ObjectiveVersion` | 学习目标 | 仅在技术详情内展示目标版本 ID |
| `Activity` | 学习活动 | 禁用直出英文 `Activity` |
| `Observation` / `Evidence` | 学习记录 / 表现记录 | 副说明「只记录学习事实，不给出掌握结论」 |
| `overlay.state = untouched` | 未开始 | 中性词，禁用「当前状态」「未掌握」 |
| `overlay.state = touched` | 已接触 | 中性词 |
| `overlay.state = learning` | 学习中 | 中性词 |
| `overlay.state = difficulty` | 有困难信号 | 仅表达观察记录中存在提示或错误/部分正确信号，不判定掌握失败 |
| `overlay.state = unavailable` | 学习状态暂不可用 | 必须附说明「不表示未掌握」 |
| `confirmed = true` | 已确认 | 可信度层 |
| `uncertainty.state = unconfirmed` | 未确认 | 可信度层（候选） |
| `uncertainty.state = unknown` | 状态未知 | 必须附说明「不表示未掌握」 |
| `uncertainty.state = unavailable` | 状态不可用 | 必须附说明「不表示未掌握」 |
| `sourceType = learning_unit` | 资料原文 | 动作：「回到原文」（仅当修订核验通过） |
| `sourceType = note` | 我的笔记 | 动作：「打开笔记」（仅当 `noteId` 存在） |
| `sourceType = model_inference` | 系统推断 | 不可跳转；说明「仅作线索参考，不能直接跳转」 |
| `sourceType = checkpoint` | 学习记录 | 不可跳转；说明「记录摘要暂不支持直达跳转」 |
| `sourceType = study_thread` | 学习记录 | 不可跳转；说明「关联学习空间记录，可从下方继续学习进入」 |
| 未知 `sourceType` | 未知来源 | 不可跳转 |
| `status = stale-revision` | 来源已失效（修订已变化） | 复用 `note-excerpt.ts`；禁用假跳转 |
| `status = unavailable` | 来源暂不可用 | 禁用假跳转 |
| `status = unknown` | 修订未知 | 禁用假跳转 |
| `relationType = prerequisite_for` | 前置 | 关系类型短标签 |
| `relationType = contrasts_with` | 对比 | 关系类型短标签 |
| `relationType = related_to` | 相关 | 关系类型短标签 |
| `relationType = co_occurs_in_source` | 同源 | 关系类型短标签 |
| 未知 `relationType` | 关联 | 关系类型短标签 |
| `activityType = explanation` | 讲解 | 学习活动类型 |
| `activityType = diagram` | 图解 | 学习活动类型 |
| `activityType = question` | 练习 | 学习活动类型 |
| `activityType = review` | 复习 | 学习活动类型 |
| `activityType = external` | 外部学习 | 学习活动类型 |
| `activityType = other` | 其他 | 学习活动类型 |
| `activityStatus = planned / active / completed / abandoned` | 计划中 / 进行中 / 已完成 / 已放弃 | 学习活动状态 |
| `origin = derived / proposed / derived_and_proposed` | 来自当前学习记录 / 你或系统提出 / 记录与提议 | 候选来源 |
| `hintUsed = true / false / null` | 使用了提示 / 未使用提示 / 未记录提示使用 | 表现事实 |
| 技术字段区 | 查看技术详情 | 默认折叠的 Disclosure，内含 revision、印章、目标/活动/观察 ID、locator、`sourceType` |

## 3. 三层视觉编码表（学习状态 / 可信度 / 来源类型）

原则：

- **禁止红绿掌握度表达**：学习状态不得使用 `--error-text`（红）或 `--success-text`（绿）暗示掌握/失败。
- **色盲与深浅色冗余编码**：每层同时用文字标签 + 线型/几何标记/底色层次区分，不单靠颜色。
- **扁平无框套框**：详情区来源条目统一复用 `SURFACE_FLAT`（`rounded-card bg-[var(--surface-soft)]`），不额外叠加 1px 外框。
- **最小字号底线**：全部可见文案 `>= 12px`（不使用 `text-[11px]`）。
- **唯一 Primary 动作**：概念详情区仅「继续学习」使用 `Button variant="primary"`；来源动作（「回到原文」「打开笔记」）与「局部聚焦」均为次级或轻量动作。

### 3.1 第一层：学习状态（Overlay state，非掌握判定）

| 状态 | 中文文案 | 视觉编码（浅/深色统一语义 token） | 禁止表达 |
| --- | --- | --- | --- |
| `untouched` | 未开始 | `--surface-soft` 底 + `--secondary` 文字 + 空心圆点标记 `○` | 禁用红色/警示感 |
| `touched` | 已接触 | `--surface-container` 底 + `--ink` 文字 + 半实心标记 `◔` | 禁用绿色 `--success-text` |
| `learning` | 学习中 | `--info-bg` 底 + `--info-text` 文字 + 实心蓝灰圆点 `●` | 禁用「已掌握」暗示 |
| `difficulty` | 有困难信号 | `--warning-bg` 底 + `--warning-text` 文字 + 三角/菱形标记 `◆`（低饱和琥珀中性提示） | 禁用红色 `--error-text` |
| `unavailable` | 学习状态暂不可用 | 透明底 + `--border-strong` 点线描边 + `--secondary` 文字 + 短横 `–`，详情显式写「不表示未掌握」 | 禁用灰红/叉号暗示失败 |

### 3.2 第二层：可信度 / 候选确认层（Uncertainty & Confirmation）

| 状态 | 中文文案 | 节点/关系边框线型 | 附加说明 |
| --- | --- | --- | --- |
| `confirmed = true` | 已确认 | `solid` 实线边框（`--border-strong`） | 无 |
| `unconfirmed` | 未确认 | `dashed` 虚线边框（`--field-border`） | 「仅作候选线索，未确认为正式事实」 |
| `unknown` | 状态未知 | `dotted` 点线边框（`--border-strong`） | 「不表示未掌握」 |
| `unavailable` | 状态不可用 | `dotted` 点线边框（`--border-strong`） | 「不表示未掌握」 |

### 3.3 第三层：来源类型与可用性（`SURFACE_FLAT` 扁平条目）

| 来源类型 / 状态 | 中文标签 | 语义标记（无红绿掌握色） | 交互行为 |
| --- | --- | --- | --- |
| `learning_unit`（有效） | 资料原文 | 左色条/标记 `--primary`（稳重靛蓝）+ 文本标签 | 次级按钮/链接「回到原文」（`/read/:doc/:unit?chunkId=...`） |
| `note`（有效） | 我的笔记 | 左色条/标记 `--info-text`（蓝灰）+ 文本标签 | 次级按钮「打开笔记」（打开工作区笔记 tab 并带 revision） |
| `model_inference` | 系统推断 | 左色条/标记 `--warning-text`（低饱和琥珀）+ 虚线徽记 | 无跳转；显示「仅作线索参考，不自动跳转」 |
| `checkpoint` / `study_thread` | 学习记录 | 左色条/标记 `--secondary`（中性灰） | 无直达跳转；提示可从「继续学习」进入 |
| 失效 / 修订变化 / 缺少定位 | 来源已失效 / 来源暂不可用 | 左色条 `--border-strong` + 删除线或斜体提示 + 清晰原因文案 | **禁止渲染可点击链接/假按钮**，保留只读定位说明（技术详情内） |

## 4. 全图 / 选中 / 原地 1-hop 高亮 / 局部聚焦 / 返回全图 状态转换表

边界：所有状态转换均为前端只读视图状态；**不**改变候选、确认、学习状态或写入任何领域事实；**不**实现未定义的「继续展开」。

| 当前视图状态 | 触发动作 | 目标状态 | 画布行为 | 详情栏 / 抽屉行为 | 关系标签行为 | 焦点行为 |
| --- | --- | --- | --- | --- | --- | --- |
| 全图（未选中） | 打开页面 | 全图（未选中） | 展示全部已筛选概念与关系；SVG `preserveAspectRatio="xMidYMid meet"` 等比例缩放；支持缩放、拖拽平移、适应画布 | `>=1024px` 详情栏默认可收起（空态提示）；`760–1023px` 抽屉默认关闭 | 默认隐藏长元数据；仅 hover / 键盘聚焦关系时浮现短标签（`<=12` 字，高扇出时只显示当前悬停/选中关系及其关联边标签，避免遮挡） | 焦点保留在页面主流程，不抢焦点 |
| 全图（未选中） | 点击或按 Enter/Space 选中节点 A | 全图 + 原地 1-hop 高亮（选中 A） | **不收束画布**；A 与其 1-hop 直连节点及触达边保持高亮（`data-hop="focus" \| "neighbor"`），其余节点/边降低透明度（`data-hop="dimmed"`） | 打开详情栏/覆盖抽屉展示 A；显示唯一 Primary「继续学习」与次级按钮「局部聚焦」 | 仅高亮边在 hover/聚焦或选中时显示短标签；A 的直连边可选显示简洁关系词且防重叠 | 记住触发节点 A；`760–1023px` 打开抽屉时焦点移入抽屉首控件或关闭按钮 |
| 全图 + 原地 1-hop 高亮（选中 A） | 点击节点 B | 全图 + 原地 1-hop 高亮（选中 B） | 原地切换高亮中心至 B 及其 1-hop 邻域 | 更新详情为 B | 更新 hover/聚焦提示 | 保持当前触发节点语义 |
| 全图 + 原地 1-hop 高亮（选中 A） | 点击「局部聚焦」 | 局部聚焦视图（中心 A） | 显式切换到以 A 为中心的 1-hop 径向收束视图；显示「返回全图」按钮；不显示「继续展开」 | 保持展示 A（含「返回全图」与唯一 Primary「继续学习」） | 局部聚焦下关系较少，悬停/聚焦/选中边显示中文短标签，图例显示本局部视图关系类型 | 焦点落在「返回全图」或保持在视图栏，不丢失键盘可达性 |
| 任意视图 | 点击或按 Enter/Space 选中关系 R | 当前视图 + 选中关系 R | R 高亮（`data-selected="true"`），全图模式下关联两端节点保持可见高亮 | 详情栏/抽屉展示关系 R 详情、中文关系类型与来源列表 | R 的短标签保持可见 | 记住触发关系 R |
| 局部聚焦视图（中心 A） | 点击「返回全图」或按 `Esc`（先关技术详情/抽屉后） | 全图 + 原地 1-hop 高亮（选中 A）或全图（未选中） | 恢复全图节点与关系；若通过「返回全图」按钮触发，保留选中 A 的原地高亮并可继续查看；重置缩放适应视图 | 保留或按层级关闭 | 恢复全图按需标签预览策略 | 焦点归还至节点 A 或原触发控件 |
| 任意选中态 | 切换筛选（「只看困难信号」/「只看已确认来源」） | 筛选后的全图（未选中） | 清除选中与局部聚焦并重算视图 | 关闭覆盖抽屉 / 回到空态 | 恢复默认 | 保持焦点在筛选按钮 |
| 任意状态 | 点击「适应画布」/「放大」/「缩小」/ 拖拽空白处 | 同视图，仅更新视口变换 `panX, panY, zoom` | 只改 GPU 合成 `transform: translate(...) scale(...)`；`zoom` 钳制在 `[0.5, 2.5]`；点击节点不误触发拖拽 | 不变 | 标签按逆缩放或清晰可读字号渲染 | 按钮保持清晰 `focus-visible` |
| 聚焦问题区 | 点击切换「改用工作区标题」或提交自定义问题 | 同视图 | 仅更新前端 `focusOverride`，**不**写入后端事实 | 不变 | 不变 | 不变 |

## 5. 四档视口、键盘焦点、Esc 逐层退出与动效规则表

### 5.1 四档视口布局规则（`760px / 1000px / 1200px / 1440px`）

通用要求：

- 外壳保持无横向溢出、无双滚动条。
- 画布容器在所有宽度下保持可操作最小高度（`>= 360px`），SVG 使用 `preserveAspectRatio="xMidYMid meet"` 等比例缩放。
- 详情栏/抽屉内的长标识与来源路径允许断行（`break-words` / `break-all`），不得撑破视口。

| 视口档位 | 断点归类 | 聚焦问题区 | 地图与详情区布局 | 抽屉 / 侧栏行为 | 溢出与高度检查 |
| --- | --- | --- | --- | --- | --- |
| `760px` | 半屏窄档（`760px–1023px`） | **默认折叠**为单行摘要栏（可展开查看/编辑），把垂直空间留给地图 | 地图占满 100% 宽度；详情使用**可关闭覆盖抽屉**（`fixed`/容器内 `absolute` 右侧滑入，带半透明轻遮罩，点击遮罩或关闭按钮关闭） | 关闭抽屉时归还焦点至触发节点/关系；展开「聚焦问题」不引发双滚动条 | 无横向溢出，画布高度 `>= 360px` |
| `1000px` | 半屏宽档（`760px–1023px`） | **默认折叠**为单行摘要栏（可展开查看/编辑） | 地图占满 100% 宽度；详情使用**可关闭覆盖抽屉**（`width: min(360px, 92%)`） | 同 `760px`，抽屉内独立纵向滚动，背景画布不滚动穿透 | 无横向溢出，画布高度 `>= 360px` |
| `1200px` | 桌面标准档（`>=1024px`） | 默认展开紧凑摘要（可收起） | **可收起右侧详情栏**（默认 `320px`，收起后画布扩展占满 100%） | 顶部/详情栏提供「收起详情」/「展开详情」按钮，收起不丢失选中状态 | 无横向溢出，双栏无各自多余边框嵌套 |
| `1440px` | 桌面宽屏档（`>=1024px`） | 默认展开紧凑摘要（可收起） | **可收起右侧详情栏**（`360px`），其余空间全部分配给画布 | 同 `1200px` | 无横向溢出，SVG 等比例居中留白舒适 |

### 5.2 键盘焦点与 `Esc` 逐层退出顺序

| 元素 / 场景 | 键盘交互 | `focus-visible` 规则 | `Esc` 退出层序（每次只退一层） |
| --- | --- | --- | --- |
| 节点（`<button>`） | `Tab` 遍历；`Enter` / `Space` 选中并原地高亮 1-hop | `2px solid var(--ring)`，`outline-offset: 2px` | 第 1 层：若节点内 Disclosure 已展开 → 收起 Disclosure，焦点回到 Disclosure 触发按钮 |
| 关系边（`<g role="button" tabIndex={0}>`） | `Tab` 遍历；`Enter` / `Space` 选中；`focus` 时显示短标签预览 | 高亮描边 + 清晰可见焦点指示（不使用裸 `outline-none`） | 第 2 层：若创建候选面板或覆盖抽屉（`760–1023px`）已打开 → 关闭最上层，焦点归还触发控件 |
| 详情区 Disclosure（技术详情） | 原生 `<details>`/`<summary>` 或 `<button aria-expanded>`；`Enter`/`Space` 切换 | `2px solid var(--ring)` | 优先收起当前聚焦或打开的 Disclosure |
| 「聚焦问题」折叠/展开 | `<button aria-expanded>`；在 `760–1000px` 下默认折叠 | `2px solid var(--ring)` | 若展开编辑区内按 `Esc` 且无上层抽屉，收起编辑/折叠区并归还焦点至触发按钮 |
| 局部聚焦视图 | 通过显式按钮「局部聚焦」进入 | `2px solid var(--ring)` | 第 3 层：若在局部聚焦视图 → 返回全图并保持焦点在原中心节点或触发控件 |
| 全图选中态 | 点击空白或按 `Esc` | — | 第 4 层：若在全图选中态 → 清除选中，焦点归还至最后选中的节点/关系 |
| 覆盖抽屉（`760–1023px`） | 打开时把焦点移入关闭按钮/抽屉容器（`role="dialog" aria-modal="true"`） | `2px solid var(--ring)` | 关闭抽屉后，若原触发元素仍在文档内，必须把焦点归还原触发节点/关系 |

### 5.3 动效、Reduced Motion 与浅/深色主题约束

| 维度 | 规范要求 |
| --- | --- |
| 动效变量 | 仅使用 `tokens.css` 与 `motion.ts` 的 `--duration-micro`（`140ms`）、`--duration-panel`（`180ms`）、`--ease-desktop`；禁止 `transition-all` 与魔法时长数字 |
| 属性限制 | 仅过渡 `transform`、`opacity`、`color`、`background-color`、`border-color`、`stroke-opacity`；画布拖拽跟手 `0ms` |
| Reduced Motion | CSS `@media (prefers-reduced-motion: reduce)` 下所有过渡与抽屉动画降级为瞬切/静态，`motion.ts` 的 `prefersReducedMotion()` 同步生效 |
| 浅色 / 深色主题 | 所有画布底色、节点填充、描边、关系线、徽记与抽屉遮罩必须引用 `--paper`、`--panel-bg`、`--surface-soft`、`--ink`、`--secondary`、`--border`、`--primary`、`--info-*`、`--warning-*`、`--ring`；不得硬编码 Tailwind 原始色板 |
| 桌面验收边界 | `#1209` 在 Linux Omarchy 上用 Chromium（四档视口 + 键盘/Esc + reduced motion + 浅深主题）与 Linux 原生 MyGo / WebKitGTK 真实桌面窗口分别取证；Windows WebView2 真实窗口与安装包需在 Windows 环境执行 |
