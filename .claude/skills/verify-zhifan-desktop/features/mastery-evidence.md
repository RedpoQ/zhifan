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

## Driving it（MyGo 宿主 / mygo-automation）

状态：`NOT RUN`。原 `free-journey`（14 项）随 WebDriver 通道退役删除；MyGo 窗口里页面自己的传输还没接通
（[`../../../../docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §13.1），
能力目标区点不动，所以这轮没有任何页面级结论。逐条对照见 [`driver-mapping.md`](./driver-mapping.md) §4。

传输层替身（`business` 旅程，本轮 `VERIFIED`）：创建一条自由学习线程（`title`「极限与连续」、`source` 为空），
`GET /api/study-threads/<id>` 回读到同一条，重启后仍在，`provider_calls=0`。它证明线程与账本的后端可用，
**不证明**密封目标、仪器与证据账本的页面路径。

迁移时句柄照用（`#objective-action`、`#objective-content`、`#objective-criterion-1/2`、
`#objective-seal`、`#objective-instrument-generate`、`#objective-instrument-refusal`、
`#objective-answer-input`、`#objective-answer-submit`、`#objective-evidence-record`），
取值改成 `eval`：`value` 用原生 setter 写、再派发 `input`；目标元素用 `querySelector` 重查，不留句柄。

结束状态：证据账本两条且覆盖两种 contribution；`answer_attempts` 增长、`provider_calls` 为 0、
`documents` 与 `learning_units` 不变。

## Gotchas

- 拒绝条件是「两条并列判据无法由一件仪器判定」，不是「文本越长越容易被拒」；换可执行目标时表单保留旧判据行，要像用户一样删掉多出来的那条。
- 点击前要等这一屏稳定（密封后证据区还在读）；驱动里用「等待目标元素出现」而不是固定 sleep。
- 作答输入是 textarea，`clear` 后再 `sendKeys`；直接赋值绕过了真实输入路径。
