# 真模型教材问答（种子 provider → 真答案 → 拿掉后按名字拒绝）

## Drive entry

- `entry_linux`: `none`
- `entry_linux_reason`: `需要 Windows MyGo 桌面 + 打包 runtime + Provider；Linux 浏览器旅程不调用模型（provider_calls=0），见 desktop/scripts/verify-windows.ps1 -Journey provider。`
- `entry_wsl`: `bash desktop/scripts/verify-windows.sh provider -RuntimeFrom $ZHIFAN_RUNTIME_FROM`
- `entry_windows`: `pwsh -NoProfile -ExecutionPolicy Bypass -File desktop/scripts/verify-windows.ps1 -Journey provider -RuntimeFrom $env:ZHIFAN_RUNTIME_FROM`
- `verify_case`: `desktop/scripts/verify-windows.ps1#provider-ask-answered`

`ZHIFAN_RUNTIME_FROM` 指向安装版打包的运行时目录（`<安装位置>\runtime`，里面有 `dsh\node_modules`）。在 WSL/Windows 上 `drive launch provider-journey` 会展开它；没设置就按名字报错，不猜路径。纯 Linux 会在选择入口前报 `BLOCKED` 并给出原因。

一条旅程证明：装了真运行时的舞台 + 真 provider 行 + 真凭据 → 导入一份 Markdown → 对材料提一个**材料里出现过的短语** → 拿到 200 与模型正文（不是兜底文案）→ 删掉 provider 行后同一提问 503 且错误码在冻结词表里、`provider_calls` 不多一条 → 真用户数据根摘要不变。

## 种子参数与出处

参数不在文档里逐条写死，以 `desktop/scripts/verify-windows.ps1` 的 `param` 块与 `Invoke-ProviderJourney` 为准（下方行号针对本文件所在提交）。只有 `-RuntimeFrom` 进了入口环境变量，其余三项用 ps1 的默认值，因为它们默认就指向本机安装版：把它们也写进入口，等于要求每个运行者手工导出两条路径，而默认值本身才是「安装版那一份」。

| 参数 | 默认值 | 要它做什么 | 出处 |
| --- | --- | --- | --- |
| `-RuntimeFrom` | 空（必填） | 把安装版 `runtime` 用 `mklink /J` 挂进舞台的 `repo\runtime`；缺了它装配探针永远报「全新安装缺运行时」 | 声明 `desktop/scripts/verify-windows.ps1:79`；junction `desktop/scripts/verify-windows.ps1:263`；旅程自检 `desktop/scripts/verify-windows.ps1:1707` |
| `-SeedProviderDb` | `%APPDATA%\zhifan\data\index\zhifan.sqlite3` | **只读**（`mode=ro`）从安装版库搬一行 `agent_providers` 进舞台并设为 active | 默认值 `desktop/scripts/verify-windows.ps1:83`；搬行 `desktop/scripts/verify-windows.ps1:1632`；缺库即 throw `desktop/scripts/verify-windows.ps1:1710` |
| `-SeedProviderId` | `magpie-local` | 搬哪一行，并写进 `agent_settings.active_provider_id` | 默认值 `desktop/scripts/verify-windows.ps1:84`；写入 `desktop/scripts/verify-windows.ps1:1639` |
| `-SeedConfigFrom` | `~/.zhifan` | 复制 `config.json` / `secrets.json` / `agent-providers`；有 provider 行没凭据 = 同一个 503，会让「拿掉 provider」检查假绿 | 默认值 `desktop/scripts/verify-windows.ps1:89`；复制与只记文件/字节 `desktop/scripts/verify-windows.ps1:1658` |

`-SeedProviderDb` / `-SeedProviderId` / `-SeedConfigFrom` 要换目标，只能直接调 ps1 覆盖（入口只带 `-RuntimeFrom`）。权威说明另见 `docs/DESKTOP_VERIFICATION.md:527`（§17.1 逐项讲这三个开关为什么必须有）。

## Sub-features

- `provider-stage-has-runtime`：舞台里 `repo\runtime\dsh\node_modules` 存在——即「真运行时挂上了」，而不是「以为挂上了」。
- `provider-ask-answered`：`POST /api/documents/{id}/ask` 返回 200、`status=answered`、无 `errorMessage`、正文 ≥20 字，且正文含材料原文（`上确界` 或 `单调有界`）。空串与兜底文案都算失败。
- `provider-nomodel-fails-by-name`：前置必须是种子阶段真的答过（`200` + `answered`）；删行后同一提问 503、错误码在冻结词表里（实测 `MODEL_NOT_CONFIGURED`），且 `provider_calls` 不比答对时多。
- `repo-data-untouched`：真用户数据根摘要前后一致；旅程只许动 `%TEMP%` 舞台。

## How to get to it (user POV)

- 打开安装版（或挂了运行时的舞台），资料库里导入一份 Markdown。
- 在这份资料的问答里问材料里出现过的短语（驱动用的是「单调有界」），看到模型写出的回答与引用。
- 清掉 provider 后再问同一句，看到「模型未配置」这类按名字的拒绝，而不是一个语焉不详的失败。

页面侧的问答入口是 `frontend/src/lib/clients/documents.ts`；本旅程断言的是端点与数据库事实，页面观感不在断言范围内。

## Gotchas

- **不进 `all`**：`all` 只展开 `release` / `shell` / `business` / `acceptance` / `parallel` 这五项（`desktop/scripts/verify-windows.ps1:2468`），三个真模型旅程都不在里面，因为其余旅程都断言 `provider_calls = 0`。
- **问题必须是材料短语**，不能是整句：检索走 `chunks_fts` 短语匹配，长问句会 `no_context` 且**不消耗模型调用**（`desktop/scripts/verify-windows.ps1:1716` 的注释与 `docs/DESKTOP_VERIFICATION.md:555` §17.3 第 2 条）。
- **教材问答不写 `provider_calls`**：`/api/documents/{id}/ask` 经 `model_access` 直连模型，只有 agent run 记账。所以「真模型被调用」在这条路上没有数据库证据，只有响应正文；`provider_calls` 只用来证明「没多调一次」。这是记账缺口，不是断言（`docs/DESKTOP_VERIFICATION.md:565` §17.4 第 1 条）。
- **冷启动不能直接种**：舞台库由 worker 启动时迁移创建，所以旅程先暖启动一次、停掉、再写 provider 行、再起（`desktop/scripts/verify-windows.ps1:1721`）。
- **文档与代码有一处不一致**：`docs/DESKTOP_VERIFICATION.md:546` §17.2 说 `provider-ask-answered` 断言「至少 1 条引用」，但 `desktop/scripts/verify-windows.ps1:1758` 的断言式里没有 `citations` 这一项，只是把条数记进 detail。以代码为准：引用数为 0 时这条检查**不会**变红。
- **一次只跑一个桌面实例**：`provider` / `explainer` / `practice` 共用端口与 stage 命名规则，串行跑。
