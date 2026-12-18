# 练习、主动回忆与校验

## Drive entry

- `entry_linux`: `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`
- `verify_case`: `.claude/skills/verify/scripts/lib/journey.mjs#10c-recall-self-checked`
- `entry_wsl`: `bash desktop/scripts/verify-windows.sh acceptance`
- `entry_windows`: `pwsh -NoProfile -File desktop/scripts/verify-windows.ps1 -Journey acceptance`
- `desktop_case`: `desktop/scripts/verify-windows.ps1#acceptance-practice-manual-verdict`

Linux 通过同一份双章资料验证首次作答、自主核对、重启后历史回读和沿用冻结快照再次回忆。检查 `10c-recall-self-checked.png`、`10d-history-restored.png`、`10e-frozen-review-skip.png` 与两阶段 JSON。明确跳过保留为未评价。该路径不请求模型。

用户对绑定资料做主动回忆、手动演练、已存题目练习或复习，并保存原始答案、提示、核对结论和下次检查安排。

## Sub-features

- `F-04-recall-basic`：`/recall/:documentId/:unitId` 的主动回忆与主观自检。页面只有一条主线；
  任务来自 AI 或来自资料本身只影响生成方式，不是两种学习模式（#278）。
- `F-04-recall-ai`：`?mode=ai` 的 AI 学习任务生成/缓存。
- `F-04-thread-manual`：线程「独立检验与复查」的手动出题、提示和保存作答。
- `F-04-thread-standard`：绑定单元的已存标准题校验。
- `F-04-practice-pack`：已存题包作答、判分、解释和记入笔记。错答后可继续未作答题；同组已展示提示或已答完时，可显式换组。
- `F-04-practice-pack-short-answer`：同一题包里的简答题（`kind: short_answer`）。它只存档学员原文并给冻结参考要点，**不做判定**：回执 `judged=false`、`result=unknown`。题型组成与回执形状见下面的「简答题回执」。
- `F-04-practice-generate`：模型生成/刷新 practice pack。
- `F-04-study-answer`：`/study/:documentId` 对已存题目提交答案、查看依据和再次作答。
- `F-04-review-session`：`/review` 的提示、回答、反馈、自评排期和关闭（旧路径现重定向到 `/`；入口保留在今日学习台的会话列表）。
- `F-04-today-due-card`：从今日学习台的限量队列进入 `/review/due/:cardId`，选择既有正式题、生成换境题或闭卷自查。保存后重读队列。
- `F-04-openui-answer`：工作区已存 OpenUI 练习卡提交。
- `F-04-legacy-task`：旧 ReviewTask 只读兼容与停止推进。

- `F-04-timed-self-test`：练习页资料卡片「定时自测」创建 `?selfTest=<id>` 练习页内自测；服务端计时续答、草稿/标疑/跳过与幂等交卷，不写 Weakness/FSRS/Evidence（#872）。`NOT RUN`（只有组件/后端测试）。
- `F-04-coach-correction`：题包/挑战答错后展示纠正与迁移练习提示，只读既有判定与提示，不新增正式判定或排期（#709）。`NOT RUN`。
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
- **简答题回执。** 前置：线程已有一份**含 `short_answer` 题**的已存题包。生成题包要模型，所以默认隔离环境拿不到（见下面「简答题回执」）；本步骤在默认环境是 `NOT RUN`，不得用单元测试或源码存在冒充浏览器验证。
  - 在「练习」找到简答题，用它的文本控件写入合成作答，提交。
  - 断言 `data-testid="practice-verdict-banner"` 的 `data-tone="unjudged"`、标题是「参考要点」而不是「回答正确 / 参考答案」，且 `data-testid="practice-not-judged"` 说的是「只保存你的作答，没有自动判定」。
  - 断言**没有** `data-testid="practice-review-receipt"`（那是 `wrongOrHint` 才有的排期回执），并刷新后从 `GET /api/study-threads/:id/practice-pack` 重读同一回执：`judged=false`、`result=unknown`、`answerText` 等于原作答。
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
- W4 在隔离环境预置含 `short_answer` 的题包后，浏览器提交与刷新回读 `VERIFIED`。Playwright `20261211-203643` 共 35/35，回执保留原文且 `judged=false`、`result=unknown`，无弱点、FSRS 卡或学习观察写入。证据在 W4 工作树 `.logs/w4-sa-accept/run-20261211-203643/`，Provider 生成 `NOT RUN`。其他 F-04 子路径的状态以 `features/README.md` 汇总行分别记录；源码 `IMPLEMENTED` 不等于运行 `VERIFIED`。

## 简答题回执（`judged=false`）

简答题需要一份含 `short_answer` 题目的已存题包，这就是它在默认隔离环境里跑不了的原因。契约本身是硬的，不属于模型质量：

- **提交回执**：`status=applied`、`result="unknown"`、`judged=false`、`answerText` 等于学员原文（只去首尾空白，服务层不截断、不回退成选项标签；长度上限见下一条）、`expectedAnswer`/`correctExplanation` 等于冻结参考要点、`selectedKeys`/`correctKeys` 为空数组、`wrongOrHint=false`、`weaknessItemId=null`、`review=null`。
- **长度上限**：`answerText` **不是无界的**——请求体字段受 `MAX_ANSWER_LENGTH`（20,000 字符，`backend/app/services/study_thread_common.py`）约束，超过上限由 API 返回 **422** 校验错误：不静默截断，也不会落库一条被砍过的作答。界面上就是一次失败的提交（`practice-submit-failure`）。
- **写进去的**：一条 `result=unknown` 的 AnswerAttempt，学员文本在 `answerText` 与 Attempt 的 `user_answer` 里落库；题包回执本身供刷新后回显。
- **不写的**：没有 `weakness_items` 行，没有 `fsrs_cards` 行，没有复查排期（`review` 为 `null`）；题目存为 `open_discussion` 题型，不计入复查证据。提示（`hintUsed`）只被记录，不产生 hint dependency 证据——没有任何标准跑过，就不存在「被辅助的表现」。
- **一致性**：同一题同时给 `selectedKeys` 与 `text` 是 422；同一 item 换新幂等键再提交被拒（回执就是重试边界）；同键重放读回同一份已提交回执，不写第二行。
- **前端**：横幅为中性色（`data-tone="unjudged"`）、不显示对错、不显示「已按服务端回执排入下次复查」；只有选择/判断/多选回到服务端判定的那套文案。
- **谁证明过它**：W4 的服务层与 API 证据在 `backend/tests/test_practice_pack_composition.py`（TestClient 直接打 `POST /api/study-threads/:id/practice-pack/items/:itemId/submit` 的文本形状与回读，以及「不产生 weakness / FSRS 卡」的库内断言）；前端的渲染契约在 `frontend/src/components/study-thread/ThreadPracticePackPane.test.tsx`（中性横幅、`data-tone="unjudged"`、无叉号、无排期回执）。浏览器提交仍是 `NOT RUN`：它需要已有 pack 或 Provider，本轮没有那两样东西。
- **跑它需要的前置**：一份已存 pack（可真模型生成，或用外部夹具写入后仅做本地路径验证）→ 然后从线程「练习」进入、用文本控件提交、按上面的断言核对。不得为了凑状态系数直接 insert 题包。
