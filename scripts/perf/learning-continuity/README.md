# 学习连续性校准（LC-01 / LC-04）

`scripts/perf/learning-continuity/` 校准学习连续性的真实旅程计时与阻塞口径。

- LC-01（Issue #1241）：「资料 → 开始学习 → 原文对照」。
- LC-04（Issue #1244）：「巩固测验：点击生成 → 首道完整题可思考 → 首次可输入 → 首次正式可答 →
  提交回执 → 可回读」，以及只读预览、规则重试、预览撤回、失败、取消、无模型和旧题包场景。

下面保留 LC-01 的既有定义，再给出 LC-04 的旅程、场景矩阵、标记与证据。它**不**替换 #1226 的请求数/标题代理口径：
`scripts/perf/study-thread-bootstrap/` 的 `visibleMs`、`clickToUsableMs` 保持历史含义与数值，
其中 `clickToUsableMs` 只是「按下开始学习 → `h1[data-thread-revision]` 出现在 DOM」的标题
DOM 代理，不是有效正文可读时间；本目录的 `activationToSatisfiedMs` 与各项 `marks` 才是
LC-01 口径。

## AI 讲解旅程（LC-03）

LC-03 在 LC-01 的观测与阻塞口径上测量「从请求 AI 讲解到有效内容和正式发布」的全过程：
激活生成、即时反馈、首个有效新段落（实时预览）、完整新正文、交互可操作、正式回读。
它**不**修改讲解生产逻辑、缓存、发布或沙箱协议，只做旅程、测量适配、确定性用例和证据；
真实 Provider 预算为零，也不读取正式数据、配置或凭据。

### 新增入口与文件

- `explainer.mjs`：LC-03 判决器（无浏览器依赖）。`EXPLAINER_SCENARIOS` 是场景台账，
  `buildExplainerReport()` 逐帧判定预览/正文/交互/回读，产出与 LC-01 同名的 `marks`、
  `account`、`outcome`、`capabilities`、`diagnostics`，并追加 `parallel` 与检查项 `checks`。
- `explainer.test.mjs`：确定性用例，先于真实回放钉住「旧版本不算新预览」「迟到预览不计数」
  「静态内容交互不适用」「无模型有明确原因」「并行阅读/笔记时任务与工作台阻塞分开」
  以及会话/来源/版本/回读/调用/重试校验。
- `explainer-journey.mjs`：真实 Chromium 驱动，一次只跑一个 `--scenario`。它只做真实按键
  （生成/重新生成/取消、切原文对照、切坑点笔记、切回讲解）并回读 `probe.mjs` 快照；
  判决交给 `explainer.mjs`。
- `fake_model_backend.py`：在隔离 uvicorn 中只替换 `model_access.resolve` 这一处模型缝，
  用 `explainer-fixture.json` 的合成回答回放；`/__fake/config` 配置队列，
  `/__fake/state` 返回调用次数与 token 可得性。没有 Provider、没有密钥、没有外部请求。
- `explainer-summarise.mjs`：汇总各场景 `report.json`，缺场景即 `gatePassed=false`。
- `bench-explainer.sh`：隔离后端 + 静态前端 + 合成 fixture + 真实 Chromium 的运行入口，
  生成 `run.txt`、`summary.json`、各场景 `snapshot.json`/`report.json`/`meta.json`/`identity.json`
  及日志。`meta.json` 记录 `head`、`head_tree`、Chromium 版本、viewport、场景、
  `controlledReplay=true`、`realProviderCalls=0` 与验证快照。

```bash
# 确定性用例（纯 node，无浏览器）
bash .logs/taskpack/isolated.sh \
  bash scripts/frontend-node.sh node --test \
    ../scripts/perf/learning-continuity/observe.test.mjs \
    ../scripts/perf/learning-continuity/timeline.test.mjs \
    ../scripts/perf/learning-continuity/replay.test.mjs \
    ../scripts/perf/learning-continuity/probe.test.mjs \
    ../scripts/perf/learning-continuity/explainer.test.mjs

# 受控回放（共享端口锁 4173/3187；全部场景较久，可先用 --scenarios 单独跑）
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/bench-explainer.sh \
    --out .logs/lc-1243/replay-1 \
    --scenarios first-generation,regenerate,cache-hit,retry,static,blank-preview,failure,cancel,no-model,parallel-reading,parallel-note
```

### 观测语义

- **激活**：`isTrusted` 的真实按下。生成/重新生成落在「生成本节讲解」或「重新生成」上；
  取消落在取消控件上；缓存命中/重新打开落在 `workbench-view-model` 标签上。
- **即时反馈**：激活后首个能证明页面已响应的帧（生成/重新生成/取消态、失败或模型阻塞标记；
  缓存命中为正文或预览已出现）。
- **首个有效新段落**：`explainer-live-preview` 可见，文本包含本次新版本的已知首句。
  旧版本的正文、隐藏样式、未完成句子或空预览都不算；失败/取消后的迟到预览只进
  `diagnostics.latePreviews`，绝不计入 `firstParagraphMs`。
- **完整新正文**：`explainer-reading-body` 可见，文本包含本次新版本的全部预期段落；
  旧版本文本、部分正文或仅预览都不算。
- **交互可操作**：`explainer-frame` 可见、`srcdoc` 非空、iframe 自己的脚本上报了
  `zhifan:explainer-height` 与 `zhifan:explainer:state`（按当前 `srcdoc` 签名绑定）。
  静态讲解 `interactionApplicability = "not_applicable"`，`interactionMs = null`，不算阻塞。
- **正式回读**：生成完成后一次可信重新打开讲解标签后正文再次可读的时间；
  缓存命中场景以打开讲解标签的激活为起点。正式回读不走预览、不改版本。
- **旧版本保留**：失败/取消场景要求旧正文在终止后仍可读且未被新版本覆盖；报告的
  `oldVersionKept` 检查项证明这一点。

`marks.generate` 字段：

| 字段 | 含义 |
| --- | --- |
| `feedbackMs` | 激活 → 首个响应帧 |
| `firstParagraphMs` | 激活 → 首个有效新预览段落 |
| `completeBodyMs` | 激活 → 完整新正文可读 |
| `interactionMs` | 激活 → 交互 iframe 可操作；静态为 `null` 且不适用 |
| `officialReadbackMs` | 激活 → 正式回读可读（或缓存命中打开可读） |

`marks.openExplainer` 为缓存命中场景对应的打开/重新打开标记；`marks.reopen` 记录
重新打开的激活与再次可读耗时；`marks.cancel` 记录取消按下。

### 分开统计：任务阻塞 vs 整个工作台阻塞

沿用 LC-01 的区间并集 `account`：`account.task` 只由当前讲解目标是否达决定，
`account.workbench` 是在当前讲解任务未完成时整个工作台是否还有可执行学习动作。
`parallel` 额外单列并行可用性：

- `parallel.reading`：讲解生成期间原文对照面板可读的帧数与时长（数量、毫秒）。
- `parallel.noteEditing`：讲解生成期间坑点笔记编辑区（`#artifact-note-body`）可用的帧数与时长。

因此并行读原文/编辑笔记时，`taskBlockedMs` 继续累加，而 `workbenchBlockedMs` 只累加
没有任何可用学习动作的区间；两者不会混为一个数。

### 场景台账与受控回放

`EXPLAINER_SCENARIOS` 固定每个场景的期望结果、是否要求会话、会话终态、期望模型调用数、
是否需要旧版本保留、是否默认交互以及是否要求阻塞原因：

| 场景 | 激活 | 期望结果 | 调用/重试 | 说明 |
| --- | --- | --- | --- | --- |
| `first-generation` | 生成 | `SATISFIED` | 1 / 0 | 首次生成，五段标记与回读 |
| `regenerate` | 重新生成 | `SATISFIED` | 1 / 0 | 旧版本可见但不计新预览；新版本修订递增 |
| `cache-hit` | 打开讲解 | `SATISFIED` | 0 / 0 | 已发布版本打开回读，无模型调用 |
| `parallel-reading` | 生成 | `SATISFIED` | 1 / 0 | 生成中打开原文对照可读 |
| `parallel-note` | 生成 | `SATISFIED` | 1 / 0 | 生成中切到坑点笔记可编辑 |
| `retry` | 生成 | `SATISFIED` | 2 / 1 | 首次无效 JSON 触发一次产品重试 |
| `static` | 生成 | `SATISFIED` | 1 / 0 | `static_card`，交互记不适用 |
| `blank-preview` | 生成 | `SATISFIED` | 1 / 0 | 预览前有空白窗口，仍能到完整正文 |
| `failure` | 重新生成 | `FAILED` | 1 / 0 | 模型请求失败，旧版本保留，不写新修订 |
| `cancel` | 重新生成 | `CANCELLED` | 1 / 0 | 取消后延迟响应不成为预览/正文，旧版本保留 |
| `no-model` | 无 | `UNOBSERVED` | 0 / 0 | 显式 `model-blocked:<reason>`，无产物发布 |

回放报告还校验：

- 会话 `sessionId`、终态、绑定的 `artifactId`/`artifactRevision`（失败/取消要求空且
  旧修订不变；重新生成要求修订递增）。
- 线程 `sourceRef` 绑定到本次 fixture 的 `documentId` 与 `learningUnitId`。
- 正式回读的 HTTP 状态、`cache_hit` 信封、产物 id/修订与预期旧/新正文。
- 模型调用次数与重试次数符合台账；`tokenAvailability` 必须显式说明不可得原因。
- `summary.json` 的 `performanceClaim` 只在全部运行属于 `performance` 家族且结果为
  `SATISFIED`、全部检查通过时为 `true`；失败/取消/无模型回放保留原始样本但不冒充性能结论。
  `gatePassed` 要求每个场景期望终态和检查均通过且无缺场景。

### 测量边界

- 回放是**受控假模型**，不是真实 Provider 的生成时延、token 用量或网络行为；它的价值是
  可重复地校验观测含义、契约失败/取消/重试路径与证据绑定。真实 Provider 预算为零，未执行项记 `NOT RUN`。
- 只覆盖本机 Linux Chromium 与隔离 uvicorn；不代表 Windows WebView2、桌面 IPC、冷启动或其它机器。
- 预览可见时间受前端轮询间隔（1000ms）与帧采样量化影响；报告保留原始帧与 `coverage.quantumMs`，
  不把驱动等待或延迟响应算成学习者等待。
- 取消场景的延迟模型响应在测试中继续走完后端收尾；它不得产生新修订或显示为预览。
- `no-model` 场景的显式原因来自页面 `data-model-reason`，不是超时或假装失败。

## 真实旅程

每个样本都在隔离 uvicorn（空 Provider 集合、隔离 data root）、隔离 Chromium（
`--force-prefers-reduced-motion`）和由本脚本写出的合成 fixture 上跑：

1. 打开 `/analysis/{documentId}`，等「开始学习」可见后**故意空等** `--press-delay-ms`（默认 300ms），
   再让 `page.mouse` 产生真实鼠标点击。驱动等待不计入任何被测时间。
2. 落到学习线程工作台，按「原文对照」打开原文面板。
3. 等 fixture 已知正文段落出现在面板里并且真可见（见下），或到 `--timeout-ms`。
4. 可选（默认开）收起原文对照再打开一次：第二次等待证明「后续再次阻塞」会被单独计入区间并集。
5. 结束：读回页面快照，离线判决并写证据。

脚本不写 `data/`、不配置 Provider、不调用模型。应用在这一条旅程里只有一次意图内写：
按下开始学习触发的 `POST /api/study-threads/open-unit`；其它写、或任何离开被测 origin 的请求
都会记入诊断并让该次运行 `FAILED`。

```bash
# 隔离重验（共享端口锁 4173/3187）
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/bench.sh --runs 5 --out .logs/lc-1241/run-1

# 确定性用例（纯 node，无浏览器）
bash .logs/taskpack/isolated.sh \
  bash scripts/frontend-node.sh \
  node --test ../scripts/perf/learning-continuity/observe.test.mjs \
    ../scripts/perf/learning-continuity/timeline.test.mjs \
    ../scripts/perf/learning-continuity/replay.test.mjs \
    ../scripts/perf/learning-continuity/practice-observe.test.mjs \
    ../scripts/perf/learning-continuity/practice-replay.test.mjs \
    ../scripts/perf/learning-continuity/probe.test.mjs
```

`bench.sh` 的证据落在 `--out`：`run-N/snapshot.json`（全部探针帧与激活事件，未过滤）、
`run-N/report.json`（判决后的区间与标记）、`run-N/meta.json`（提交、tree、Chromium 版本、
viewport、延时）、`identity.json`（回读线程 `sourceRef` 绑定到该单元）、`thread.json`、
`reading.json`、`expected.txt`、`summary.json` 及构建/后端日志。

## 观测语义

| 概念 | 定义 | 反例（不算） |
| --- | --- | --- |
| 激活 | 页面内 `isTrusted === true` 的 `pointerdown`/`click`/`keydown` 落在目标控件上，取当时 `performance.now()` | 驱动等待、合成事件、`page.evaluate` 伪造事件 |
| 反馈 | 激活后首个能证明页面已响应的帧：开始学习按钮进入忙态/切到线程路由，或原文对照面板出现 | 页面尚可点击但无任何响应 |
| 标题 | 首个含 `h1[data-thread-revision]` 的帧 | 导航后标题尚未渲染 |
| 容器 | 首个含 `[data-testid="workbench-view-body"]` 的帧 | 只有壳或标签条 |
| 有效正文可见 | `原文对照` 面板已打开，`[data-testid="reading-source-text"]` 的文本（空白归一后）包含本次 fixture 已知段落，`data-reading-body-status` 为 `loaded`、不在 `reading-skeleton` 内、横纵两轴完整落在视口内、`document.elementFromPoint` 命中该块或其子节点 | DOM 存在、容器/标题、骨架、摘要、说明文案、空态、光是传输结束、被遮挡或被横向裁切 |
| 动作生效 | 学习操作确实可执行：阅读原文（有效正文可读）或资料页「开始学习」控件可用 | 只能点标签页、空态、仅容器 |

- 正文匹配刻意**不用**长度阈值或文案黑名单：判据是本次上传的 fixture 段落本身，所以短句也可以，
  摘要/标题/占位即使页面有文字也不能冒充。
- 当前查看的页面/视图决定可观测能力集合：`analysis` 页观测 `studyAction`，工作台默认视图观测
  `reading`（原文正文）与 `explainer`（讲解），`practice` 只在切到巩固视图才是 `not_applicable`
  之外的观测项。一次运行的 `capabilities` 按它实际看过的全部帧汇总（不是只看最后一帧）：
  `decided` 是至少有一帧给过 `available` 或 `blocked` 的能力，`undecided` 是其余从未判定的能力；
  每个动作带 `observedStates` 与选中的状态。没看过的能力记 `unobserved`，看了但不能判定记
  `unknown`，当前视图不提供的记 `not_applicable`；三者都不会被算作 `blocked`。
  `summary.json` 的 `decidedCapabilities`/`capabilityStates` 与 `measurementBoundary` 写明这套
  观测集合与缺测边界。
- 无模型时页面给出 `data-model-reason`（实测为 `no_runtime` 或 `no_profile`），记为 `explainer_generation` 的
  `blocked:no_profile`，不影响 `source_reading` 的 `available`；讲解失败不会冒充原文不可用。

### 时间与精度

- 全部延迟/区间都用页面 `performance.now()`（单一时钟域），驱动只记录一次 `Date.now()` 做关联，
  不做差值；`timeline.mjs` 的 `markDurationMs` 遇到跨时钟域会返回 `null` 并标 `mixedClock`。
- 探针按动画帧采样，去重帧只存时间戳；`coverage.quantumMs` 给出该次实际最大采样间隔，
  区间端点因此最多有该量级帧量化误差；`coverage.gapBeforeMs` 是首个帧相对激活的间距，不填补。
- 激活之前的等待归 `driverIdleMs`（例如 `--press-delay-ms`），不计入任何区间。

### 两类阻塞与结果

`report.json` 的 `account` 从「开始学习」激活起算；每类等待按其可信按下开始、到达成结束：

- `account.task`：每次目标等待（开始学习、原文对照、再次打开）从该次可信按下到首次读到有效正文
  的区间并集；按下前、读到后的满意停留与两次按下之间的驱动延迟不计入。`--press-delay-ms`
  产生的驱动空等候计入 `driverIdleMs`，不进任何阻塞区间。`byCause` 列出
  `workbench-not-open`、`source-body-source-panel-absent`、`source-body-no-body-block` 等
  原因在区间内的时长（重叠等待不重复计）。
- `account.workbench`：从开始学习激活到运行结束之间没有可执行学习动作的区间并集；`unknownMs`
  是其中由未决能力造成的部分，单列而不伪装成产品阻塞。
- 其他能力可用（例如标题、容器先出现）**不**终止等待：区间只由当前任务是否满足决定。
- `outcome.kind` 是五类互斥结果：`SATISFIED` / `UNOBSERVED`（没有可信激活）/
  `FAILED`（页面错误、驱动错误、非预期写、外部请求）/ `CANCELLED` / `TIMEOUT`。
- `satisfiedSpans`/`reblockCount` 记录正文可读出现过的每一段；后续再次打开时，等待从那次重开的
  可信按下重新起算并另成一段区间；
  `activationToSatisfiedMs` 从「开始学习」激活到首次正文可读，`marks.openSource` 单独计
  「原文对照」激活到正文可读（原文触发与开始学习分别记时）。
- `summariseReports` 只在所有运行都 `SATISFIED` 时给 `performanceClaim: true`，否则仍保留
  `byOutcome` 与原始样本，但不把混合结果当作通过；`summarise.mjs` 在缺测、`FAILED` 或
  `performanceClaim` 为假时以非零退出，避免隔离门禁把它当作成功。

## LC-02：开始学习、重开线程与恢复学习（#1242）

`bench-start.sh` 在 LC-01 的观测契约上分别量出三类开始学习与两个主动旅程，
初始数据条件各不相同，并逐轮核对回执、回读与版本：

| 场景（`--scenario`） | 初始数据条件 | 真实激活起点 | 目标（达标才算 `SATISFIED`） |
| --- | --- | --- | --- |
| `first-create` | 每个样本一份**全新**资料/单元，**不预建**目标线程 | 资料页「开始学习」 | 回执为创建（`applied`/201）、单元恰有一条线程、原文对照正文可读 |
| `reopen` | 单元已有线程（setup 经公开 API 创建并记录） | 资料页「开始学习」 | 回执为复用（`reused`/200）且还是那一条线程、原文对照正文可读 |
| `resume` | 线程已有一条此前保存的笔记正文（setup 经 `PUT /api/notes/{id}` 写入标记） | `/threads` 列表上的线程链接 | 落点线程正确、保存的笔记正文回到编辑器；暖样本还恢复上次工作台视图；随后原文对照正文可读 |
| `source-reading` | 单元已有线程；`--entry direct` 直达线程页，`--entry click` 从资料页按「开始学习」 | 「原文对照」 | 原文对照面板里 fixture 正文可读（同 LC-01 的判据） |
| `note-edit` | 单元已有线程、笔记为空 | 「3. 坑点笔记」 | 真实键盘输入后应用自动保存，且 `GET /api/notes/{id}` 回读到同一文本、revision 前进 |

`source-reading` 的 `direct` 与 `click` 两种入口都测，分别记在
`source-reading-direct` / `source-reading-click` 下，保留 #1226 的直达与完整点击统计，
但两者的计时口径都是 LC-01/LC-02 的真实激活与有效正文可读，不是 `clickToUsableMs`。

### 冷/暖样本

- `cold`：全新浏览器上下文里的第一次进入。
- `warm`：同一上下文里先做一次预热访问（只加载应用壳或已打开的线程页；`resume` 的预热
  还会把上次视图设为「3. 坑点笔记」），再测第二次进入。`first-create` 的预热只打开 `/`，
  不得创建目标线程。
- 两者分开汇总，从不混算；默认 `--runs 1`，样本数不足时不编造百分位。

### 判决与证据字段

`report.json` 保留 LC-01 的同名同义字段（`marks`、`account`、`outcome`、
`capabilities`、`diagnostics`、`activationToSatisfiedMs`、`satisfiedSpans` 等），并追加
本场景自己的字段。所有判决由纯模块 `continuity.mjs` 完成，确定性用例在
`continuity.test.mjs`：

- `receipt`：`POST /api/study-threads/open-unit` 的真实响应体与 HTTP 状态一起分类为
  `created`（`applied`/201）、`reused`（`reused`/200）或 `replayed`
  （`already_applied`/200）；状态与 HTTP 码不一致即 `receipt-http-mismatch`。
  页面每次按下都用新的幂等键，所以真实旅程落在 `created` 或 `reused`；`replayed`
  是重试回执，由同一分类函数区分并用 `continuity.test.mjs` 的确定性用例钉住。
- `identity`：回执与 `GET /api/study-threads/{id}` 回读必须指向同一线程、同一
  `thread.revision`、同一 `sourceRef`（含冻结的 `contentRevisionId`）；该单元的线程列表
  必须恰好一条。`first-create` 在按下前列表必须为空（`target-thread-preexisting`），
  `reopen` 在按下前必须已有那一条（`existing-thread-not-found-before-press`）。
- `writes`：只允许该场景意图内的写：`open-unit` 恰一次（仅按下「开始学习」的场景），
  以及指向该线程笔记的自动保存 `PUT`；其他写、第二次 `open-unit`
  （`duplicate-open-unit-write`）或任何离开被测 origin 的请求都让该轮 `FAILED`。
- `note`：`judgeNoteEdit` 要求真实输入文本出现在编辑器、API 回读正文里，笔记 revision
  前进，且 `draft-save-status` 显示「已自动保存」；缺一项都记为不可编辑并让该轮 `FAILED`。
- `resume`：`judgeResumeState` 要求落点线程正确、保存的笔记正文回到编辑器；
  `viewRestored` 只在暖样本（有上次视图）时断言，冷样本为 `null`，不伪造通过。
- `choiceTiming`：`beforeChoiceMs` 是遍历起点（探针安装）到真实激活，`afterChoiceMs`
  是激活到目标达标；全部来自页面 `performance.now()`，缺标记时为 `null`，不跨时钟相减。
  `noteTimings.inputToSavedMs` 另记「真实键盘输入起点 → 保存并回读确认」。
- `account`（阻塞区间并集）只对以原文正文为目标的场景（`first-create` / `reopen` /
  `source-reading`）给出：LC-01 的能力集合不含笔记编辑，把 `note-edit` / `resume` 的
  工作台按原文不可读记成「完全阻塞」会错报，因此两者 `account` 为 `null`，只报自己的
  目标、`marks` 与 `capabilities`。
- `verificationProblems`：任何身份/版本/写/笔记/恢复检查失败都会把 `outcome` 变成
  `FAILED`（原因在 `reason`），即使页面当时看起来可读也不报就绪；延迟辅助数据、无模型时
  `capabilities` 如实分别记（无模型只让 `explainer_generation` blocked，不影响
  `source_reading` available）。

### 命令

```bash
# 隔离重验（共享端口锁 4173/3187）
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/bench-start.sh --out .logs/lc-1242/run-1

# 确定性用例（纯 node，无浏览器；run-tests.sh 已包含 continuity.test.mjs）
bash .logs/taskpack/isolated.sh bash scripts/perf/learning-continuity/run-tests.sh
```

`bench-start.sh` 的证据：`run.txt`、`setup.json`（各场景的文档/单元/线程/笔记 id 与
`contentRevisionId`）、`fixture.md`、`expected.txt`、`plan.json`、
`scenarios/<场景>/<温度>/run-N/{snapshot.json,report.json,meta.json,network.json,readback.json,stdout.json,stderr.log,exit.txt}`
与 `summary.json`。`network.json` 记录该轮全部网络请求（方法、路径、状态、请求与响应字节、
失败）与离开 origin 的请求；`readback.json` 保留线程、单元线程列表、笔记的真实回读。
一轮失败（非 `SATISFIED` 或检查失败）不中止后续样本，`summarise-start.mjs` 在缺测、
失败或任何检查不通过时以非零退出，性能结论只给 `performanceClaim`。

### 测量边界（LC-02）

- 冷/暖只是「同一浏览器上下文内首次/第二次进入」的定义，不代表 OS 文件缓存冷启动或
  重启后的数据库冷读；`note-edit` 的保存时刻按 100ms 轮询确认，区间端点有该量级误差。
- 「恢复状态」的已保存状态是经公开 API 预置的笔记正文与（暖样本）上次工作台视图；
  不代表跨设备、桌面 IPC、WebView2 或真实 Provider 场景。
- 只覆盖本机 Linux Chromium 与隔离无模型路径；版本变化/延迟辅助数据/无模型的就绪拒绝
  由 `continuity.test.mjs` 的确定性用例证明，真实旅程不重做资料重处理。

## 给 LC-02–05 的复用接口

本目录的纯模块不依赖浏览器，后续旅程脚本直接 import：

- `observe.mjs`：`evaluateSourceCandidate` / `describeSourceBody`（有效正文）、
  `describeLearningAction`（可用学习动作与能力边界）、`normaliseBodyText`。
- `timeline.mjs`：`mergeIntervals` / `unionTotalMs` / `blockedSpans` / `buildBlockingAccount` /
  `classifyOutcome` / `markDurationMs` / `observationQuantumMs` / `CLOCKS`。
- `probe.mjs`：`probeSource()` 返回可注入的探针文本，采集页面事实（不判决、不写入页面）；
  复用同一事实形状即可换旅程。
- `replay.mjs`：`framesToSamples` / `pressMarks` / `pickActivation`（含 LC-02 的 `workbenchView` /
  `resumeLink` / `noteBody`）/ `aggregateCapabilities` / `buildJourneyReport` / `summariseReports`。
- `continuity.mjs`（LC-02 起）：`classifyOpenReceipt` / `verifyThreadIdentity` / `judgeNoteEdit` /
  `judgeResumeState` / `classifyWrites` / `choiceTiming` / `buildStartLearningReport` /
  `summariseStartLearning`。开始学习与恢复类旅程的判决、版本核对与前后分列都在这里，
  旅程脚本只做真实按键与回读。LC-02–05 换 fixture 与旅程步骤时保留同样字段（`marks`、`account`、
  `outcome`、`capabilities`、`diagnostics`），只新增自己的场景字段，就能沿用同一套
  「激活→标记→区间并集→能力边界→缺失/失败分列」报告。

新增旅程的推荐写法：在 `bench.sh` 里准备隔离后端与自己的 fixture（复用
`scripts/perf/study-thread-bootstrap/serve.mjs` 与 `scripts/with-accept-port.sh` 端口锁），
在页面里注入 `probeSource()`，自己的 `journey.mjs` 只负责真实按键并回读 `snapshot`，
判决统一交给 `replay.mjs`。新增语义先写成 `observe.test.mjs`/`timeline.test.mjs`/`replay.test.mjs`
风格的确定性用例，再让真实 Chromium 运行。

```js
// LC-02..05 的旅程脚本只做「真实按键 + 回读快照」，报告复用同一判决：
import { probeSource } from './probe.mjs'
import { buildJourneyReport, summariseReports } from './replay.mjs'

await page.addInitScript({ content: probeSource() })
// ...点击本场景自己的真实控件，等到 fixture 的已知内容或截止时间...
const deadlineMs = await page.evaluate(() => performance.now())
const snapshot = await page.evaluate(() => {
  window.__zhifanLearningContinuityStop()
  return window.__zhifanLearningContinuitySnapshot()
})
const report = buildJourneyReport({
  snapshot, // 原样保留全部帧与激活事件
  expected, // 本次 fixture 的已知正文段落
  pressKind: 'startStudy',
  deadlineMs,
  pageErrors,
  networkErrors,
  httpErrors,
})
const summary = summariseReports([report])
```

`report.json` 的 `marks`、`account`、`outcome`、`capabilities`、`diagnostics`
字段保持同名同义；新增旅程只追加自己场景的字段（如其它能力或步骤），
再用 `summarise.mjs` 同样的方式写回 `--out` 即可得到同一套汇总。

## 测量边界

- 只覆盖本机 Linux Chromium 驱动、隔离 uvicorn、空 Provider 的无模型路径；不代表真实 Provider
  生成、Windows WebView2 或桌面 IPC、冷启动或其它机器。
- 默认工作台视图下 `practice_generation` 不可见，记为未决能力并在 `summary.json` 与
  `measurementBoundary.undecided` 里列出；LC-04 从切入巩固视图起测，LC-02/03/05 仍由各自 Issue 覆盖。
- 页面可被点击但未在快照里出现可判定结果时记 `unknown`，不当作可用或阻塞。
- LC-04 的真实 Provider 生成路径为 `NOT RUN`：任务要求真实 Provider 预算为零，测量只在
  隔离数据与模型所有者接缝的确定性假模型上完成；结果不能外推为线上模型时延。

## LC-04：巩固测验从生成到首次正式作答

`practice-bench.sh` 把每个场景放在独立隔离 uvicorn、独立 data root 和全新 Chromium
（reduced motion）里，使用本脚本写出的合成 fixture。它先上传 fixture、生成学习单元并打开
学习线程，再进入工作台，闭环一次巩固测验旅程：

1. 点 `2. 巩固测验` 视图，等「生成本节练习」（或旧题包场景里的「换一组练习」）可见，
   **故意空等** `--press-delay-ms`（默认 300ms）后用真实点击触发激活。
2. 等待页面的只读预览（`practice-first-question`，无控件、无题目身份）或正式题包；
   再等正式题的输入控件真实可用，做真实选择（`A,B`）或键盘输入，并点「提交答案」。
3. 等提交回执（`practice-verdict-banner`）出现，随后通过
   `GET /api/study-threads/{id}/practice-pack` 回读正式记录，校验题目身份、选项键、
   辅助条件（本题未看提示）与唯一正式记录。

受控场景只在模型所有者接缝（`model_access.require_client` / `client_for_attempt` 与
`study_thread_coaching` 的对应入口）替换为进程内确定性假模型；不修改题包生成、判定或
服务逻辑，不配置 Provider、不读真实数据、不调用付费模型。`no_model` 场景启动普通后端并
保留空 Provider 集合。

### 场景矩阵

| 场景 | 受控生成行为 | 预期结果 | 模型调用 |
| --- | --- | --- | --- |
| `success` | 预览流式 hold（默认 2.2s）后完成正式题包 | `SATISFIED`，六个阶段全部观测，回读校验通过 | 1 |
| `rule_retry` | 首次规则拒绝并流式预览，第二次成功 | `SATISFIED`，两次预览文案不同且中间重置，调用 2 次 | 2 |
| `preview_withdraw` | 流式预览后生成失败并撤回预览 | `TIMEOUT`+`generation-failed`，正式可答/提交/回读明确缺失，无提交写 | 1 |
| `failure` | 无预览立即失败 | `TIMEOUT`+`generation-failed`，预览、可思考、正式可答均明确缺失 | 1 |
| `cancel_old_pack` | 旧题包已存在，重新生成时用户点「取消」 | `CANCELLED`，预览撤回、旧题包恢复可输入（未提交前不升为正式可答）、无新提交 | 1 + 1 次旧包种子 |
| `old_pack_failure` | 旧题包已存在，重新生成预览后失败 | 失败可观测，用户对旧题包正式作答并回读成功，题包身份仍为旧包 | 1 + 1 次旧包种子 |
| `no_model` | 不替换模型，后端空 Provider | `model-blocked`（`data-model-reason`），零模型调用，无正式阶段 | 0 |

### 标记与判决语义

`practice-observe.mjs` 定义并单测只读预览与正式题的区别，`practice-replay.mjs` 从可信激活帧起算：

| 标记/阶段 | 判定 | 未观测时 |
| --- | --- | --- |
| `click` | 可信按下「生成本节练习」/「换一组练习」的激活时间 | 标 `driver-unobserved` 或 `model-blocked:<reason>` |
| `thinkable`（首道完整题可思考） | 只读预览或正式题至少一块完整中考量文本真实可见（不被遮挡、在视口内） | 标具体缺失原因；只读预览绝不升级为可输入/可答 |
| `inputtable`（首次可输入） | 正式题包正文 + active item + 未禁用选项或可编辑输入框 | 预览、警告、旧题包只读状态都不算 |
| `formallyAnswerable`（首次正式可答） | 正式题身份存在、可输入且提交控件可用；预览没有 itemId/questionId/答案键 | 预览、模型阻塞、生成失败、只读旧包都不算 |
| `submitReceipt`（提交回执） | 真实提交后 `practice-verdict-banner` 出现 | 标缺失，不补零 |
| `readback`（可回读） | 提交后 API 回读 `verified === true`（题项/题目身份、选项键、未看提示、唯一正式记录一致） | 标缺失，不补零 |

- `missingStages` 为每个未观测阶段保留明确原因（如 `model-blocked:no_profile`、
  `generation-failed`、`driver-unobserved`、`before-deadline`），从不把缺失写成 0ms。
- 回执前任何答案/解析文本出现在题面即记 `answerLeaksBeforeReceipt` 并判 `FAILED`；回执后的
  解析是允许的回执内容。
- 提交前用 `GET /practice-pack` 确认正式提交记录数为 0（`pack-pre-submit.json`），提交回读只在
  唯一正式记录出现后判 `verified`；受控模型就绪时页面首次读讲解缓存返回的 404 是预期的读未命中
  （`explainerCacheMissHttp`），不冒充请求错误。
- `formalIdentity` 区分题项身份（`itemId`/`questionId`）、选项键、辅助条件（`hintUsed`/是否看过提示）
  与题包版本（旧题包/新题包 `packId`），只把真实提交形成的唯一记录算作正式记录。
- `account.task` 是「点击 → 回读」目标等待在截止时间内（缺失终点按截止时间封口）的区间并集；
  `account.workbench` 是无可执行巩固测验动作的时间并集，`unknownMs` 单列。`byCause` 按阶段缺失或
  阻塞原因拆分；`driverIdleMs` 记录故意空等，不计入任何区间。
- 模型调用数从假模型的 `calls.jsonl` 统计（旧包种子单列 `seedCalls`），不靠页面估算。
- 任何非预期 API 写（只允许 `sessions`、`cancel`、`submit` 三类 POST）、HTTP 错误、外部请求、
  页面错误或驱动错误都判 `FAILED`，并保留已产生的区间与证据。

### 运行与证据

```bash
# 隔离重验（共享端口锁 4173/3187；不使用 8010/5173/3199）
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/practice-bench.sh \
    --runs 1 --out .logs/lc-1244/run-1

# 只跑确定性用例（纯 node，无浏览器）
bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/run-tests.sh
```

证据目录 `--out` 下：`run.txt`（命令、commit/tree、环境）、`build.log`、`serve.log`、
`fixture.md`、`expected.txt`；每个场景目录包含 `plan.json`（受控回复与禁止泄漏文本）、
`calls.jsonl`（模型调用原始记录）、`old_pack.json`（旧题包场景）、`backend.log`、
`run-N/snapshot.json`（全部探针帧与激活）、`run-N/report.json`（判决）、`run-N/meta.json`
（环境、回读、会话、API 写清单）、`pack-before.json` / `pack-pre-submit.json` / `pack-after.json`
（旧题包、提交前正式记录为空与提交后回读记录）、
`resources.json`（时长、CPU、可用内存、调用数）与 `summary.json`；顶层 `summary.json` 汇总各场景
判决、标记、两类阻塞时间、调用数、错误、资源与 `measurementBoundary`。

`practice-summarise.mjs` 在场景预期不符、缺跑次、驱动/页面/网络/HTTP 错误、非预期写、
答案提前泄漏或回读未验证时以非零退出并保留全部样本；失败不会写成 `PASS`。

### LC-04 模块接口

- `practice-observe.mjs`：`PRACTICE_STAGES` / `describePracticePreview` / `evaluatePracticeScene`
  （预览可思考、正式题可输入、正式可答、泄漏、提示曝光、提交回执的纯语义）。
- `practice-replay.mjs`：`pickPracticeActivation` / `buildPracticeReport` /
  `summarisePracticeReports`（复用 `timeline.mjs` 的区间并集与时钟边界）。
- `probe.mjs`：新增 `practiceScene` 与练习点击/选择/提交/取消/提示事实；仍只读页面、不写页面。
- `controlled_backend.py`：隔离启动真实 FastAPI 应用，仅在模型所有者接缝注入确定性假模型，
  记录 plan 与调用日志。
- `practice-journey.mjs` / `practice-summarise.mjs` / `practice-bench.sh`：真实按键与回读、
  场景判决与隔离运行编排。
## 工作台切换与学习状态恢复基线（LC-05 / #1245）

本目录新增 `switch-bench.sh`、`switch-journey.mjs`、`state-probe.mjs`、`restore.mjs`、
`restore-summarise.mjs` 及确定性用例 `restore.test.mjs`、`state-probe.test.mjs`，
建立「原文 · 讲解 · 坑点笔记 · 已发布练习 · 另一个学习线程」往返的实测基线。
它**不**实现恢复机制，也不常驻隐藏全部视图：只记录产品**现有**状态所有者
（`workbenchViewStore`、`studyThreadDraftStore`、练习草稿、阅读面板的组件内滚动）
在真实往返后的行为，未恢复项保留为基线结果。

```bash
# 隔离重验（共享端口锁 4173/3187）；先看内存余量，重型验证由协调者串行安排
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/switch-bench.sh --runs 2 --out .logs/lc-1245/switch-1

# 单轮冒烟（验证驱动与产物；证据目录必须是绝对路径或从仓库根直挂）
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/switch-bench.sh --runs 1 --cycles 2 \
    --out .logs/lc-1245/switch-7

# 确定性用例（纯 node，无浏览器）
bash .logs/taskpack/isolated.sh \
  bash scripts/frontend-node.sh node --test \
    ../scripts/perf/learning-continuity/restore.test.mjs \
    ../scripts/perf/learning-continuity/state-probe.test.mjs

# 本目录全部确定性用例
bash .logs/taskpack/isolated.sh bash scripts/perf/learning-continuity/run-tests.sh
```

### 真实旅程

每个样本都在隔离 uvicorn（空 Provider 集合、隔离 data root）、隔离 Chromium（
`--force-prefers-reduced-motion`）与每轮新上传的两章合成 fixture 上跑，两个单元各开
一条线程 A / B：

1. 从 `/threads` 真实点击线程 A，进入工作台（1. 讲解视图）。
2. 点「原文对照」打开面板，该面板是产品自己的 `StepCard`（每步一段、`上一步/下一步`），
   用真实点击走到「第 4 / 9 步」并滚动工作台视图容器，记录顶部可见段落、步骤号与
   `[data-testid="workbench-view-body"]` 的 `scrollTop`。
3. 切到「3. 坑点笔记」，在 `#artifact-note-body` 输入合成草稿，等「已自动保存」，把光标移到
   末尾并选中最后一行，记录焦点与光标选区。
4. 切到「2. 巩固测验」记录练习面（默认无 Provider 路径，无可作答题包）。
5. 离开 A 到线程 B（`/threads` 列表点击），在 B 写自己的坑点草稿；第 1 轮还在 B 停留期间
   通过公开 API `PUT /api/notes/{noteA}` 换版 A 的笔记（受控内容换版），并在返回前拦一次
   `GET .../entry-extras`（受控后台迟到）。
6. 从 `/threads` 点击返回 A：记录视图、草稿正文与 revision、焦点、选区、原文面板、练习面
   的恢复结果与恢复耗时；第 1 轮在坑点笔记追加一段文字后用真实输入观察被拦的
   `entry-extras` 迟到到达（比较到达前后的视图、焦点、选区、草稿与布局位移），释放后再切到
   讲解打开原文对照做「原文恢复尝试」。
7. 第 2 轮在离开前重新建立同一基线（原文对照第 4 步 + 滚动、坑点笔记焦点与选区），做一次
   A→B→A 的反复切换（不再换版、不再拦请求），返回后同样观察并打开原文对照复测。
8. 结束时读回隔离库只读计数：`provider_calls = 0`、`answer_attempts = 0`。

### 观测事实与恢复口径

`state-probe.mjs` 每帧只读页面事实，不写页面（无 fetch、无存储 setter）。字段：

| 维度 | 事实 | 恢复判据 |
| --- | --- | --- |
| `view` | `[data-testid="workbench-view-body"][data-view]` | 往返前后视图 id 相同 |
| `sourceAnchor` | `原文对照` 面板打开、`data-reading-body-status`、`scrollTop`、视口顶部 `[data-reading-block]` 的 `blockId` 与文本前缀、`StepCard` 的「第 N / M 步」（`stepCurrent`/`stepTotal`） | 面板仍打开、锚定段落与步骤号相同且 `scrollTop` 在容差（默认 4px）内 |
| `noteDraft` | `#artifact-note-body` 值、保存状态与 `title` 里的 `rev.N`、localStorage 中 `zhifan.study-thread.draft:v1:*` 条目 | 正文相同即 `restored`；正文被清空记 `lost`；新旧 revision 不同且正文等于外部版本记 `content-revised`（同时记 `overwritten`）；其它正文变化记 `overwritten` |
| `focus` | `document.activeElement` 的 tag/id/testId/aria-label/role（不记文本内容） | 描述完全相同 |
| `selection` | 文本框的 `selectionStart/End/Direction` 或文档选区 | 同一目标且起止与方向相同 |
| `practice` | `[data-testid="practice-pack-pane"]`、题号导航 `aria-current="step"` 的题号、选项 `mc-checkbox-*`/`sc-radio-*` 的 key/label/picked、`提示：` 块可见性、`查看提示/收起提示` 按钮、`zhifan.study-thread.practice-draft:v1:*` 的 `hintExposed` | 题号、选项与已选键、提示暴露一起相同；未生成题包时记为**不可观测**（带阻塞原因，排除出成功率分母），不冒充恢复成功 |
| `explainer` | 讲解面状态（`explainer-model-blocked`/`explainer-reading-body`）、`data-model-reason`、`explainer-step-readout` 的步骤文本前缀 | 讲解正文与步骤在无 Provider 时不可观测（记阻塞原因）；有内容时随帧记录，不冒充恢复成功 |

`practice` 的题号、选项与提示暴露在无 Provider 基线下由确定性用例
（`restore.test.mjs`）证明判读含义，真实旅程记录为不可观测及其原因；有题包的场景需
受控回放 Provider，本轮记 `NOT RUN`，不与真实 Provider 结果混算。

### 三类原因分开记

`restore.mjs` 的事件时间线把每段变化归到明确原因，归不到的不并入期望原因：

| 事件 | 来源 | 报告字段 |
| --- | --- | --- |
| 主动导航 | 页面内 `isTrusted === true` 的视图标签、线程链接、原文开合点击（或 `Ctrl+1/2/3`） | `active-navigation` |
| 主动输入 | 文本框内的可信按键/点击 | `active-input` |
| 后台迟到 | 受控拦放：驱动用 Playwright route 门控 `GET .../entry-extras`，在用户返回输入后释放；到达窗口内无可信输入 | `background-late`；`judgeBackgroundArrival` 判 `inert` / 违例（抢焦点、改视图、改/清草稿、丢选区、布局位移超 8px） |
| 内容换版 | 受控：在 B 上用公开 API 改 A 的笔记，revision 增加并写入标记 | `content-revision` |
| 无法归因 | 窗口内没有以上任何事件 | `unexplained`（单独暴露，不算入任何预期原因） |

「受控后台迟到」与「受控内容换版」在 `report.json` 的 `measurementBoundary.controlled`
与 `summary.json` 中独立标注，不和自然发生的产品行为混为一谈。

### 结果与分母

- 每轮的 `outcome` 只由**可观测**维度决定：全部恢复记 `restored`，部分恢复记 `partial`，
  均未恢复记 `not-restored`；不可观测维度列在 `unobservable` 并附原因。
- `restoreMs` 以可信激活（线程链接点击、视图标签点击、原文开关点击）为起点，到首个满足
  基线状态的帧，报**相对起点的毫秒差**；未在观测窗口内出现记 `null`，不写 0。
- 每轮还记录返回前后（同为坑点笔记视图）的 `layoutShiftPx`：视图容器、标签条、原文面板、
  笔记框与焦点元素的 `getBoundingClientRect` 最大位移（默认容差 8px），与后台迟到到达一次的
  布局位移分列统计。
- `summary.json` 的 `dimensions.<dim>` 同时给出 `observations`、`observableAttempts`、
  `restored`、`successRate`（分母为 `observableAttempts`，可观测次数为 0 时为 `null`）、
  `unobservable` 与 `notObservableReasons`；`notObservable` 列出本轮无法观测的维度。
- 旅程基线**不**因「某项没有恢复」而失败：这正是要保留的现状。驱动层失败（页面错误、
  非预期写、模型调用、跨源请求、快照缺失）才让该次 `FAILED` 并使汇总非零退出。
- 请求审计把 `PUT /api/notes/*` 视为本轮唯一预期写；`POST .../practice-pack`、
  `POST /api/artifacts/explainers`、`POST /api/agent/runs` 等模型调用路由单独记入
  `modelCalls`；隔离库只读计数核对 `provider_calls = 0`、`answer_attempts = 0`。

证据落在 `--out`：`run-N/identity.json`（文档、两个单元、两条线程与笔记 id）、
`run-N/thread-a.json`/`thread-b.json`、`run-N/snapshot.json`（全部探针帧、激活与标记，未过滤）、
`run-N/report.json`、`run-N/meta.json`、`run-N/stdout.json`、`run-N/stderr.log`、
`db-check.json`、`summary.json`、构建/后端日志与 `units.json`。

### 测量边界与缺口

- 只覆盖本机 Linux Chromium 驱动、隔离 uvicorn、空 Provider 的无模型路径；不代表 Windows
  WebView2 或桌面 IPC、配置了 Provider 的生成、冷启动或其它机器。
- 无 Provider 时讲解与练习没有正文/题包，`sourceAnchor` 只按「面板是否重开、`scrollTop`
  与顶部段落」观测；讲解阅读位置与练习题号/选项/提示暴露在真实旅程里是不可观测项
  （确定性用例覆盖判读），真实 Provider 预算为零，受控回放 Provider 记 `NOT RUN`。
- `entry-extras` 的迟到由 Playwright route 门控产生，是受控的确定性构造，不代表真实网络
  时序分布；真实慢网下的迟到表现不在本基线内。
- 状态恢复只证明现有行为，不声称任何未恢复项应当恢复；也不是 WCAG/视觉回归结论。
