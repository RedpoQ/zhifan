# 真模型练习闭环（出题 → 作答 → 判定 → 进复习）

## Drive entry

- `entry_linux`: `none`
- `entry_linux_reason`: `需要 Windows MyGo 桌面 + 打包 runtime + Provider；Linux 浏览器旅程不调用模型（provider_calls=0），见 desktop/scripts/verify-windows.ps1 -Journey practice。`
- `entry_wsl`: `bash desktop/scripts/verify-windows.sh practice -RuntimeFrom $ZHIFAN_RUNTIME_FROM`
- `entry_windows`: `pwsh -NoProfile -ExecutionPolicy Bypass -File desktop/scripts/verify-windows.ps1 -Journey practice -RuntimeFrom $env:ZHIFAN_RUNTIME_FROM`
- `verify_case`: `desktop/scripts/verify-windows.ps1#practice-wrong-answer-is-judged`

`ZHIFAN_RUNTIME_FROM` 指向安装版打包的运行时目录（`<安装位置>\runtime`，里面有 `dsh\node_modules`）。在 WSL/Windows 上 `drive launch practice-journey` 会展开它；没设置就报名字，不猜路径。纯 Linux 会在选择入口前报 `BLOCKED` 并给出原因。

一条旅程证明：真模型出一道题 → 题面在库里恰好一行且属同一单元 → 答错得到判定（不停在 `pending_judgement`）→ 判定排进复习 → 拿掉 provider 后按名字失败且不写作答记录。

## Sub-features

- `F-05-runtime-ready`：装配探针 `ready`，且选中的就是种子 provider。
- `F-05-organize-then-pack`：导入只读（`learning_units=0`），显式组织教学才写单元，单元归属同一资料。
- `F-05-question-is-one-stem`：题包每题带 `questionId`，`questions` 表里该 id 恰好一行，`learning_unit_id` 等于本次单元。
- `F-05-wrong-answer-is-judged`：答错返回 `judged=true`、`result=wrong`、带正确键，不是 pending。
- `F-05-judgement-enters-review`：判定后 `fsrs_cards` 该卡 `due_at` 有值。
- `F-05-refuses-without-model`：清掉 provider 后同一动作 503 `MODEL_NOT_CONFIGURED`，且不新增 `answer_attempts`。

## How to get to it (user POV)

- 打开安装版（或挂了运行时的舞台），选中一个 provider。
- 导入一份 Markdown，点「组织教学」，点单元上的「开始学习」。
- 在工作台开始这次练习，答一道题（答错）。
- 看到判定结果，并在复习列表里看到这张卡到期。

## Gotchas

- **需要 `-RuntimeFrom`**：没有打包运行时，装配探针永远报「缺运行时」，模型请求会在装配阶段失败——那会伪装成「没配 provider」，是 #704 那个 P0 的形状。
- **不进 `all`**：其余旅程都断言 `provider_calls = 0`，模型只在该出现时出现。
- **需要真 provider 与凭据**（`-SeedProviderDb` / `-SeedProviderConfig` 默认从本机安装版只读复制）。没有凭据时报 503，而不是失败在出题阶段。
- 题包可能把简答题排在前面，旅程会自己挑第一个可判定的闭合题型，不要把「第一个 item」当契约。
- 一次只跑一个桌面实例；`practice` 与 `explainer`/`provider` 共用同一个端口与 stage 命名规则，串行跑。
