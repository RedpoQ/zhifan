# 学习闭环（导入 → 学习线程 → 作答）

## Drive entry

- `entry_linux`: `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`
- `verify_case`: `.claude/skills/verify/scripts/lib/journey.mjs#10e-frozen-review-skip`
- `entry_wsl`: `bash desktop/scripts/verify-windows.sh business acceptance`
- `entry_windows`: `pwsh -NoProfile -ExecutionPolicy Bypass -Command desktop/scripts/verify-windows.ps1 -Journey business,acceptance`
- `desktop_case`: `desktop/scripts/verify-windows.ps1#acceptance-practice-manual-verdict`

Linux 通过同一份双章资料验证首次作答、自主核对、重启后历史回读和沿用冻结快照再次回忆。检查 `10c-recall-self-checked.png`、`10d-history-restored.png`、`10e-frozen-review-skip.png` 与两阶段 JSON。明确跳过保留为未评价。该路径不请求模型。

Windows 桌面旅程在同一个库上走完三段：Markdown 导入并创建学习线程（`business`）、保存无冻结评分标准的作答、草稿与计数在重启后仍是同一事实（`acceptance`）。两次 journey 在**一次驱动调用**里跑，所以共享一个 stage 目录、一个数据根和一个 app 进程；分成两次调用会得到两个互不相干的库，「同一份资料」这个前提就没了。

**这条线只到「无模型」为止。** 它建的是自由探索线程，`db-counts.json` 里 `learning_units` 仍是 0——不是从资料单元开始的线程。

**带模型的完整闭环另有旅程**：`-Journey practice`（真模型出题 → 作答 → 判定 → 进复习），它走的是 `POST /api/documents/{id}/generate-learning-units` 显式组织教学，并用两条断言把这一步钉住：

- `practice-import-writes-no-unit`：上传后该资料的 `learning_units` 必须是 **0**（导入只读，#387）
- `practice-unit-written-by-organize`：组织教学后该资料有单元，且 `unitId` 恰好一行、`status=active`

它需要 `-RuntimeFrom`（打包运行时）与真 provider，串行手跑，不进 `all`。

## Sub-features

- `F-02-import-then-thread`：导入后资料可读，再用快捷表单建一个自由探索线程；两步都不调用模型。
- `F-02-answer-on-same-document`：作答落在刚导入那份资料的学习单元上，不是空白库里的另一个线程。
- `F-02-organize-teaching-writes-unit`：组织教学是显式动作，上传本身不写单元；单元落库后属于同一份资料（`practice` 旅程）。
- `F-02-unjudged-answer`：Windows acceptance 检查答案落库与 checkpoint，结果为 `unknown/not_judged/no_frozen_rubric`。复习排期另验。
- `F-02-persistence-across-restart`：重启后资料、单元、线程与草稿仍在，计数不变。

## How to get to it (user POV)

- 主导航「资料库」`/upload`，选一份 Markdown，进入资料的学习地图。
- 点「组织教学」，再点单元上的「开始学习」，进入工作台。
- 在工作台作答一题，按规则判对/判错，看到它进入复习。
- 关掉窗口重开，确认同一线程、同一草稿、同一到期复习。

## Why this is its own map

其它地图各管一个功能（导入、作答、复习各一张）。这张管的是**它们之间的接缝**：同一份资料、同一个库、同一次运行里走完。阶段之间断掉（例如作答落到另一个线程、重启后计数变化）在单功能地图里都是绿的，只有连起来跑才红。

## Gotchas

- 一次驱动调用里 `-Journey` 只能给一个值：`-File` 模式把参数当字面量，逗号不会拆成数组，重复给 `-Journey` 会被判「多次指定」。所以 Windows 侧入口用 `-Command` 形式，WSL 侧用本脚本的多旅程语法（内部同样走 `-Command`）。
- 两段都断言 `provider_calls = 0`：本闭环不需要模型。要真模型的讲解/出题各有自己的旅程（`provider`、`explainer`、`practice`），不要在这里合并。
- 运行时总量别指望它省时间：两个 journey 各自构建一次 stage，整条比单跑 `acceptance` 慢一倍左右；它的价值是「连起来成立」，不是「更快」。
