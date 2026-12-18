# 真模型讲解（导入 → 组织教学 → 开工作台 → 讲解工件 → 无 provider 拒绝）

## Drive entry

- `entry_linux`: `none`
- `entry_linux_reason`: `需要 Windows MyGo 桌面 + 打包 runtime + Provider；Linux 浏览器旅程不调用模型（provider_calls=0），见 desktop/scripts/verify-windows.ps1 -Journey explainer。`
- `entry_wsl`: `bash desktop/scripts/verify-windows.sh explainer -RuntimeFrom $ZHIFAN_RUNTIME_FROM`
- `entry_windows`: `pwsh -NoProfile -ExecutionPolicy Bypass -File desktop/scripts/verify-windows.ps1 -Journey explainer -RuntimeFrom $env:ZHIFAN_RUNTIME_FROM`
- `verify_case`: `desktop/scripts/verify-windows.ps1#explainer-is-model-output`

`ZHIFAN_RUNTIME_FROM` 指向安装版打包的运行时目录（`<安装位置>\runtime`，里面有 `dsh\node_modules`）。在 WSL/Windows 上 `drive launch explainer-journey` 会展开它；没设置就按名字报错，不猜路径。纯 Linux 会在选择入口前报 `BLOCKED` 并给出原因。

一条旅程证明：真运行时 + 种子 provider → 导入只产可读资料（`learning_units=0`）→ 显式组织教学出单元 → 开单元工作台拿到线程 → 请求讲解得到 `provenance=model` 的工件且页面上状态位到 `ready` → 清空全部 provider 行后强制 `regenerate`，同一请求 503 `MODEL_NOT_CONFIGURED`，拒绝不写工件。

## 种子参数与出处

`explainer` 的开关**没有独立文档章节**：文档层面只有 `docs/DESKTOP_VERIFICATION.md:527` 一节讲 `provider`（2026-12-12 那一轮，没覆盖讲解），`.claude/skills/verify-zhifan-desktop/SKILL.md:74` 把 `provider` / `practice` / `explainer` 三个旅程合述成一句「必须同时给 `-RuntimeFrom` 与 provider 种子」。逐项结论是读 `Invoke-ExplainerJourney` 函数体核出来的（行号针对本文件所在提交）：

- `-RuntimeFrom`（**必填**）：`desktop/scripts/verify-windows.ps1:1812` 空值直接 throw，与 `provider` / `practice` 同一句文案。没有它舞台永远缺运行时。
- `-SeedConfigFrom`（默认 `~/.zhifan`）：函数第一件事就是 `Set-SeededConfig`（`desktop/scripts/verify-windows.ps1:1831`）。该函数在源目录不存在时 throw（`desktop/scripts/verify-windows.ps1:1659`），复制后还要求 `config.json` 在（`desktop/scripts/verify-windows.ps1:1669`）。只复制 `config.json` / `secrets.json` / `agent-providers`，只记文件与字节，不打印密钥内容。
- `-SeedProviderDb`（默认 `%APPDATA%\zhifan\data\index\zhifan.sqlite3`）+ `-SeedProviderId`（默认 `magpie-local`）：`Set-SeededProvider $true`（`desktop/scripts/verify-windows.ps1:1837`）在舞台库建好之后只读搬一行并设为 active；库不存在即 throw（`desktop/scripts/verify-windows.ps1:1635`）。
- `-SeedProviderId` 不是可有可无的：`explainer-provider-selected` 断言 `activeProviderId` **等于** `$SeedProviderId`（`desktop/scripts/verify-windows.ps1:1853`），安装版里 active 的是别的 id 时这条会红，要覆盖。
- 不需要任何额外开关：没有 `-Journey explainer` 之外的子参数，也没有 `-KeepStage` 之类的前置要求。

和 `provider` 的区别：`explainer` **不**调 `Set-SeededProvider $false` 收尾，而是自己写一个 `purge-providers.py` 把 `agent_providers` **整表清空**再把 active 置空（脚本定义 `desktop/scripts/verify-windows.ps1:1821`，落盘执行 `desktop/scripts/verify-windows.ps1:1952`）——只清 active 不够，遗留迁移还会留一行 `mimo` 被下次启动认成 active，学习者看到的是 502 而不是「模型未配置」。

## Sub-features

- `explainer-runtime-ready`：轮询 `GET /api/agent/capability` 直到不是 `assembling`（后台装配），断言 `runtime_state=ready`。
- `explainer-provider-selected`：同一响应里 `selectionReady=true` 且 `activeProviderId` 等于 `-SeedProviderId`；detail 记 `credential_configured` / `authStatus` 备查。
- `explainer-import-lands-unorganized`：上传 200、`documentId` 非空、`chunkCount ≥ 1`，且该资料的 `learning_units` 仍为 0（导入不偷偷组织）。
- `explainer-organize-creates-units`：`POST /api/documents/{id}/generate-learning-units` 返回 200、`generated ≥ 1`，拿到第一个单元 id。
- `explainer-unit-workbench-opens`：`POST /api/study-threads/open-unit` 返回 200/201 且线程 id 非空。
- `explainer-generated`：`POST /api/artifacts/explainers`（`studyThreadId` + `forceInteractive=false` + `regenerate=false`）返回 200、`status=generated`、`artifactId` 非空，并记录耗时。
- `explainer-is-model-output`：`provenance=model`——产品自己的归属声明，模型产物与规则降级必须分得开。detail 里同时记 `complexity` / `demoShape` / `demoFallbackReason`。
- `explainer-artifact-without-run-rows`：`artifacts` 里该 id 恰好一行，`agent_runs` 与 `provider_calls` 都为 0（直接模型调用没有 run）。
- `explainer-renders-in-page`：把 SPA 就地路由到 `/threads/{threadId}`，等 `[data-testid=workbench-view-status-model]` 的 `data-state=ready`。**取不到该元素时记 `BLOCKED` 而不是失败**，工件已由 API 与数据库断言。判据（DOM → `absent` / `pending` / `ready` / `failed` 的那一层）不在 `verify-windows.ps1` 里，在 `desktop/scripts/page-probe-criteria.js`；`backend/tests/test_verify_windows_page_probe.py` 用 node 执行同一个文件来守这个分界。
- `explainer-absence-refuses-by-name`：清空 provider 后 `POST /api/artifacts/explainers`（`learningUnitId` + `regenerate=true`）503、码为 `MODEL_NOT_CONFIGURED`，能力接口的 `reason` 在 `no_profile` / `no_active_provider` / `no_credential` 里，且拒绝体里的 `reason` 与能力接口报的**同一个**。
- `explainer-refusal-writes-nothing`：被拒绝前后该 `artifactId` 的行数不变。

- `explainer-b04-2d-samples`：受限 2D 模板样例（relation / vector / process / trace）与降级 reason 的自动化断言，以及既有修订/恢复链路（#911、#933）。真实模型 L3 与真实桌面/WebView2 仍未跑：`NOT RUN`。
## How to get to it (user POV)

- 打开安装版（或挂了运行时的舞台），导入一份 Markdown 教材。
- 点「组织教学」，看到单元；在单元上点「开始学习」，进入工作台。
- 等这一节的讲解出来（真模型约 17 秒），看到的是模型写的讲解、不是模板兜底。
- 清掉模型配置后重新生成，看到「模型未配置」这类按名字的拒绝。

讲解的页面入口在 `frontend/src/lib/clients/artifacts.ts`；本旅程断言 API + 数据库 + 一个 `data-state`，不判断讲解写得好不好。

## Gotchas

- **不进 `all`**：`all` 只展开 `release` / `shell` / `business` / `acceptance` / `parallel`（`desktop/scripts/verify-windows.ps1:2468`），`explainer` 要单独 `-Journey explainer`。
- **`cache_hit` 不是拒绝**：同一请求命中缓存时返回 `cache_hit`、完全不需要 provider，那是正确行为。所以拒绝那一步必须带 `regenerate=true`（`desktop/scripts/verify-windows.ps1:1962` 的注释就是这么写的）。
- **`provider_calls=0` 在这里是断言，不是缺口**：讲解走直接模型调用，没有 agent run，`explainer-artifact-without-run-rows` 要求两张 run 表都为 0。别把它和 `provider` 旅程「问答不记账」那个缺口混为一谈。
- **装配在后台**：启动后立即读能力接口会拿到 `assembling`，旅程自己轮询到 90 秒上限；手工核对时不要拿第一次响应当结论。
- **改了页面状态位名字就会 `BLOCKED`**：`explainer-renders-in-page` 依赖 `[data-testid=workbench-view-status-model]` 这一个 testid；改名不会失败，只会降级成 `BLOCKED`，别把它读成「页面渲染通过」。这个 testid 与四个状态词的映射写在 `desktop/scripts/page-probe-criteria.js`，改它就跑 `backend/tests/test_verify_windows_page_probe.py`（它用 node 执行那个文件，不靠搜字符串）。
- **一次只跑一个桌面实例**：`provider` / `explainer` / `practice` 共用端口与 stage 命名规则，串行跑。
