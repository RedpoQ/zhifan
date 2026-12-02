# F-D04 掌握评估：能力目标 → 仪器 → 证据账本

不依赖资料与模型的一条评估闭环：密封能力目标、按判据生成一件仪器、作答后读回证据账本与结论。

## Sub-features

- `F-D04-seal`：能力目标区 `[data-testid="thread-objective-section"]` 填动作/目标/判据 → 「密封能力目标」（`objective-seal`），版本写进 `data-objective-version-id` 与 URL。
- `F-D04-refuse`：判据不可执行（两条并列判据）→ `objective-instrument-refusal`，理由码 `no_executable_instrument`，claim profile 同步记录。
- `F-D04-instrument`：单条可执行判据 → 「生成仪器」→ `objective-instrument-stem`。
- `F-D04-answer`：错答与对答各一次 → `objective-evidence-record` 出现 2 条，`data-contribution` 分别为 `counter` 与 `supporting`。
- `F-D04-bind`：线程绑定「最后密封」的版本；重启后从正常入口回到同一版本与同一账本。

## How to get to it (user POV)

- 今日学习台输入一句问题 → 开始学习 → 进入线程 → 视图 2「巩固测验」。
- 页面最上方就是能力目标区：填表 → 密封 → 生成仪器 → 作答 → 证据账本。

## Driving it with WebKitWebDriver

`node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs run free-journey --label free`

句柄：`#objective-action`、`#objective-content`、`#objective-criterion-1/2`、`objective-add-criterion`、
`objective-seal`、`objective-instrument-generate`、`objective-instrument-refusal`、`objective-answer-input`、
`objective-answer-submit`、`objective-evidence-record`、`objective-replace`。

结束状态：`evidence-contributions.json` 为两条且覆盖两种 contribution；`counts-after-answers.json` 的
`answer_attempts` 增长、`provider_calls` 为 0、`documents` 与 `learning_units` 不变。

## Gotchas

- 拒绝条件是「两条并列判据无法由一件仪器判定」，不是「文本越长越容易被拒」；换可执行目标时表单保留旧判据行，要像用户一样删掉多出来的那条。
- 点击前要等这一屏稳定（密封后证据区还在读）；驱动里用「等待目标元素出现」而不是固定 sleep。
- 作答输入是 textarea，`clear` 后再 `sendKeys`；直接赋值绕过了真实输入路径。
