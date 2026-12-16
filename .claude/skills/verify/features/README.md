# 知返功能验证地图

本目录是用户可见行为的维护索引。状态来自当前源码与真实运行证据，不以历史文档中的目标能力作为实现事实。

代码事实以待验证提交 SHA 为准；PR 证据应记录实际提交、环境和运行场景，不能用历史分支名代替源码基线。历史演进见 [F-06](./free-journey.md)。
最近真实浏览器验证：以本分支 PR 的证据目录为准；该证据覆盖 Markdown 导入到学习地图、显式组织教学、显式开始学习、草稿持久化、刷新恢复、后端重启恢复与无 Provider 边界，不代表所有条目已运行。F-06 另有自己的驱动脚本，见其功能文件。

以下为 W4 历史验收记录，仅适用于当时的候选。
最近真实浏览器验证：本分支运行 `20261211-152701-2885554`（Playwright；新建非持久化 context，运行记录 `browser_profile_isolated=NO`，不构成 Ego profile 证据）。**primary 阶段 56/0/0** 覆盖 Markdown 导入、显式学习、`/coach/now` 快速跳转/计划/同线程回跳，以及草稿刷新恢复；**restart 阶段 16/0/0 只覆盖线程与草稿的后端重启恢复**，它不进 `/coach/now`，不能算作 Coach Now 的证据。这组结果仅覆盖该浏览器旅程。F-04 简答提交另见表中 `20261211-203643`；Windows MyGo 真机的部分学习路径另由 `.logs/verify-desktop/20261211-203821-7476/` 验证。F-06 另有自己的驱动脚本，见其功能文件。

## 状态含义

| 状态 | 判定 |
| --- | --- |
| `IMPLEMENTED` | 当前源码有接通的生产用户路径；未单独运行时仍标 `NOT RUN` |
| `PARTIAL` | 只有部分子路径实现，或入口/结果与当前能力不一致 |
| `NOT IMPLEMENTED` | 当前源码明确拒绝、禁用或没有生产调用链 |
| `UNVERIFIABLE WITHOUT PROVIDER` | 需要真实模型运行时/Provider；默认隔离环境不能验证结果 |
| `VERIFIED` | 绑定候选 SHA、环境、场景和证据目录的真实运行通过 |

## 基线前置条件

- 在任务 worktree 执行 `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`。
- 后端 `127.0.0.1:3187`，Vite `127.0.0.1:4173`，使用本次 scratch 数据和 HOME。
- 浏览器：纯 Linux 用 Playwright 无头 Chromium（每次新 context）；有 ego 的 Windows/WSL 机器默认 ego lite，每个阶段新建并删掉专用 profile；`VERIFY_DRIVER=playwright` 固定走 Playwright。
- 默认样本是一份小型 Markdown；导入后生成真实学习单元。
- 无 Agent 运行时、Provider 或凭据。Coach 只验证真实不可用状态，不发送付费请求。
- 一次只运行一个实例；端口冲突时停止并报告 `BLOCKED`，不要结束他人进程。

## 驱动约定

- 用户动作经真实页面，读取事实经公开 API 或只读数据库。
- 优先 ARIA 名称、路由和 `data-*` 状态；不用内部 setter 或直接写库造状态。
- 每个持久化结论都要刷新或从第二入口重读，并核对数据库 revision。
- 保留动作日志、截图、ARIA 快照、响应/能力状态和副作用证据。
- 前置数据不足时报告失败原因，不弱化步骤迁就测试。
- 两条旅程各有一个可独立运行的驱动：资料旅程走 `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`；
  自由探索旅程走 `node frontend/scripts/check-free-journey-browser.mjs`（见 [F-06](./free-journey.md)）。
  桌面 IPC 传输另有一个不依赖 GUI 的驱动，见 [F-07](./ipc-journey.md)。
- 两个驱动都包含一次后端进程重启恢复：同一隔离数据根与端口上停掉并重启后端，再用新浏览器会话
  从正常入口重开原线程，核对同一资源 ID、同一 revision，且线程与记录数不增。资料驱动还要求两阶段
  的后端 PID 与浏览器 profile 都不同（`evidence-path.txt`、`ego-profile-<phase>.json`）。

## Drive 元数据

每张功能地图声明 `entry_linux`（纯 Linux 可执行的仓库命令，或 `none` + `entry_linux_reason`）和对应的 `verify_case`（入口驱动的断言锚点）。`entry_linux` 可执行时，`verify_case` 必须落在同一入口启动的驱动里（`verify-backend-flow.sh` → `.claude/skills/verify/scripts/`；其它入口 → 它直接启动的脚本），且不得再声明 `entry_wsl`/`entry_windows` 或指向 `desktop/`。只有 `entry_linux: none` 的功能才允许成对的 `entry_wsl`/`entry_windows` 与 `desktop/` 锚点；Windows 桌面旅程规则在 `verify-zhifan-desktop`。运行 `scripts/drive features` 查看索引，`scripts/drive launch <name> --dry-run` 预览本机命令（无 Linux 入口时以 `BLOCKED` 报原因）；`scripts/check_verify_skill.py` 校验入口脚本、驱动归属和断言锚点。

## 功能索引

| ID | 功能 | 源码状态 | 默认验证状态 |
| --- | --- | --- | --- |
| F-01 | [资料中心导入与继续学习](./material-import.md) | `IMPLEMENTED`：导入只产生可读资料，教学组织与开始学习都是显式动作 | Markdown 导入→组织教学→开始学习→工作台 `VERIFIED`；PDF/DOCX/PPTX `NOT RUN` |
| F-02 | [教练对话与教学工作台](./coach-workbench.md) | 本地工作台 `IMPLEMENTED`；`/coach/now` 只读 30 分钟计划 `IMPLEMENTED`；对话/生成 `UNVERIFIABLE WITHOUT PROVIDER` | 本地线程/草稿 `VERIFIED`；无 Provider 提示 `VERIFIED`；`/coach/now` 快速跳转、计划与同线程回跳 `VERIFIED`（Playwright primary 56/0/0）；模型回复 `NOT RUN`；Windows MyGo `NOT RUN` |
| F-03 | [学习状态持久化](./learning-state-persistence.md) | 线程草稿 `IMPLEMENTED`；其他草稿 `PARTIAL` | 线程草稿刷新、列表重开与后端重启恢复 `VERIFIED`（同一运行的 restart 16/0/0 只覆盖这一项）；布局/Coach 历史 `NOT RUN` |
| F-04 | [练习、主动回忆与校验](./practice-recall.md) | 手动/已存题目 `IMPLEMENTED`；生成与旧推进 `PARTIAL`/`NOT IMPLEMENTED`；短答回执 `IMPLEMENTED`（`judged=false`、`result=unknown`） | 已存 pack 提示/错题候选/建模回跳 `VERIFIED`；浏览器短答提交与刷新回读 `VERIFIED`（隔离的预置题包，Playwright `20261211-203643`，35/35）；Provider 生成 `NOT RUN` |
| F-05 | [学习历史与学习证据](./learning-evidence.md) | 历史/证据投影 `IMPLEMENTED`；部分工作台只读 | `NOT RUN` |
| F-06 | [自由探索旅程](./free-journey.md) | 无来源线程的能力目标 → 仪器 → 证据 `IMPLEMENTED`；不创建资料与单元、不调用模型 | 专用驱动 `VERIFIED`（增量 documents/learning_units/provider_calls = 0；含后端重启恢复） |
| F-07 | [桌面 IPC 旅程](./ipc-journey.md) | 同一 FastAPI 应用经 NDJSON 帧服务桌面端 `IMPLEMENTED` | 专用驱动 `VERIFIED`（9/9 步、49/49 断言；含 worker 重启恢复与反向证据）；GUI/Windows 原生包 `NOT RUN` |
| F-08 | [全路由控件巡检](./ui-sweep.md) | 逐控件点击并分类 `IMPLEMENTED`；不判断业务正确性、不修问题 | `NOT RUN`；首次全量巡检通过后再绑定 PR 引用的 `.logs/ui-sweep/<run-id>/` 证据目录 |

## 证据命名

每次运行使用脚本打印的 `.logs/verify-backend-flow/<run-id>/`。功能报告引用具体子路径，例如 `03-thread-created.png`、`05-draft-restored.png`、`counts.json`，不只写“截图已保存”。清理不删除证据。
