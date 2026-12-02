# 练习、主动回忆与校验

用户对绑定资料做主动回忆、手动演练、已存题目练习或复习，并保存原始答案、提示、核对结论和下次检查安排。

## Sub-features

- `F-04-recall-basic`：`/recall/:documentId/:unitId` 的主动回忆与主观自检。页面只有一条主线；
  任务来自 AI 或来自资料本身只影响生成方式，不是两种学习模式（#278）。
- `F-04-recall-ai`：`?mode=ai` 的 AI 学习任务生成/缓存。
- `F-04-thread-manual`：线程「独立检验与复查」的手动出题、提示和保存作答。
- `F-04-thread-standard`：绑定单元的已存标准题校验。
- `F-04-practice-pack`：已存题包作答、判分、解释和记入笔记。错答后可继续未作答题；同组已展示提示或已答完时，可显式换组。
- `F-04-practice-generate`：模型生成/刷新 practice pack。
- `F-04-study-answer`：`/study/:documentId` 对已存题目提交答案、查看依据和再次作答。
- `F-04-review-session`：`/review` 的提示、回答、反馈、自评排期和关闭（旧路径现重定向到 `/`；入口保留在今日学习台的会话列表）。
- `F-04-today-due-card`：从今日学习台的限量队列进入 `/review/due/:cardId`，选择既有正式题、生成换境题或闭卷自查。保存后重读队列。
- `F-04-openui-answer`：工作区已存 OpenUI 练习卡提交。
- `F-04-legacy-task`：旧 ReviewTask 只读兼容与停止推进。

## How to get to it (user POV)

- 学习单元页点击「主动回忆」或直接访问 `/recall/:documentId/:unitId`。
- 学习单元页点击「为这个单元开始复习」，会话入口回到今日学习台；今日学习台「今日到期卡」按单元名打开 `/review/due/:cardId`。
- 线程页打开「练习」，使用已存 pack 或「独立检验与复查」。
- 访问 `/study/:documentId`，加载当前单元已存题目。
- 在工作区打开已存 OpenUI artifact 练习卡。
- 旧 `/weakness` 入口只读查看历史，不再推进旧 ReviewTask。

## Driving it with Playwright

Preconditions:

- 已有 F-01 的真实资料与学习单元。
- 手动回忆/演练不需要 Provider；标准题和 pack 必须已有真实存储数据。
- 不得为绕过前置条件直接 insert 题目/pack；若缺数据，报告前置条件不满足。
- 需要模型生成时，必须另有授权环境与预算。

- **基础回忆。** 从单元进入 `/recall/:documentId/:unitId`，点击「开始回忆」，在 `#recall-answer` 输入合成答案，点击「提交回答」。断言进入冻结参考与自主核对，保存答案、reference、question ID。
- **持久化。** 刷新或访问 `/history/:documentId`，重读原答案与冻结参考；保存「保存自主核对」后的 revision/历史证据。明确标注自评是主观记录。
- **手动演练。** 在线程「独立检验与复查」点击「手动出题继续」，填写提示与答案；可选「查看提示（会记入记录）」，点击「保存本次作答」。断言 prompt、原答案、hint 和 snapshot 保存。
- **标准校验。** 绑定有已存题目的单元，点击「用本单元标准题检验」。提交后核对保存快照；只有存在冻结 standard 时才应有 app judgement。
- **Pack 作答。** 打开已有 active pack，展开提示后收起，再选择选项并提交。断言「回答正确」或「参考答案」、解释与「记入笔记」；核对 Attempt、`learning_observations.hint_used` 和必要的 weakness/FSRS schedule。错题或提示依赖应产生一条同线程待确认候选，不能直接写笔记；到「3. 坑点笔记」采纳或忽略后才核对笔记持久化。点击「回到 1. 建模理解」后返回练习，原题包与判定应仍在。独立答对应无候选；历史 submission 回显也不能产生新候选。
- **今日到期卡。** 在 `/` 同时确认 prepared/active 会话仍可点开到工作区；点「今日到期卡」的一条单元名进入 `/review/due/:cardId`。核对只读目标给出的题、用「你的答案」提交，服务端写 Attempt/release link/FSRS 后反馈并重读 `GET /api/review/today`，不显示逾期积压总量。另测同键重试、未来/超额/陈旧卡的 409 与无题不写库；普通复习会话入口与行为不受影响。
- **跨天释放。** 同一候选和隔离数据库内，导入资料、完成一次错题回炉与当堂独立通过。重启后从首页打开到期卡，用无模型闭卷自查保存回答并核对冻结参考。验证 FSRS 更新、Attempt 仍为 `unknown`，投影保持「巩固中」。用受控 Provider 返回的新情境题独立作答。首次独立答对后跨 UTC 午夜但不足 24 小时时，核对正式 Attempt 已保存、FSRS 已更新而状态仍为「巩固中」；满 24 小时后独立通过另一题，核对顶部与左栏的「已释放」。真实模型的出题质量另验。
- **复习会话。** 从单元创建会话，在 `/review` 点击「开始这回复习」，记录本机提示、回答、核对结论，选择「明天 / 3 天后 / 7 天后」并关闭。重读 response、feedback、schedule 和 session 状态。
- **生成路径。** 在授权 Provider 环境分别生成 AI 任务、pack、AI 点评或标准题，保存生成请求前后状态、存储 ID 与失败信息。默认环境此步 `NOT RUN`。

## Gotchas

- 基础回忆不做语义评分、不自动更新掌握度、不创建 weakness；不能把自检通过写成系统判定正确。
- practice pack 的已存作答路径不需要模型；首次生成需要模型，两者状态分开。
- 提示使用会产生 hint dependency 证据；必须作为副作用核对，不能只检查 UI。收起提示不会撤销已暴露事实；只有成功换题包才重置。
- 复查文案只依据提交响应的 `review.scheduled` 回执，不把 UI 候选或历史回显说成已排期。
- 旧复习会话的「换一种考法」仍未接线。今天的到期卡在 `/review/due/:cardId` 单独提供「生成换境题」。没有可用模型时可选择闭卷自查。
- 旧 ReviewTask start/complete/validate 写入已拒绝，UI 显示停止推进；旧路由可达不等于旧工作流已实现。
- 「在中央查看校验图解」当前只打开讲解 pane，没有校验专用图。
- 本文件所有条目尚未由默认浏览器驱动执行，状态均为 `NOT RUN`；源码 `IMPLEMENTED` 不等于运行 `VERIFIED`。
