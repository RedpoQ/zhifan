# 当前阶段与任务入口

更新：2026-11-27（授权与规则收敛）；2026-11-28 修正 §1 首页表述（`/` 是今日学习台，issue #161）。
当前实现事实看 [CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md)，目标行为看 [PRD](PRD.md)，
本文件只回答「现在处于哪个阶段、下一步可选什么」，不复制实时 HEAD、Issue/PR 或终端状态。

> 本文件只给阶段与可选顺序，不授予执行权限。授权、风险边界与交付操作只按 [GIT_WORKFLOW](GIT_WORKFLOW.md)。

## 1. 当前阶段

- 统一学习 Agent + 可直接操作的工作台已经进入 `main`：`/` 是今日学习台（#223），线程工作台在 `/threads/:threadId`，笔记/目标/复习/资料/Agent
  面板共享同一套领域事实（明细见 Current Scope §3、§6）。
- 阶段目标：**先让真实用户旅程可用并可验收**（从一句问题或一次持续学习开始，能恢复、能练习、能跨天继续），
  再谈长周期目标/证据链的完整产品化。
- 明确不在本阶段：重新实施传输迁移、整条合入旧集成分支、把提案当成交付、自动宣布发布。

## 2. 已落 main 的里程碑（按时间，证据在 GitHub）

| 时间 | 里程碑 | 证据 |
| --- | --- | --- |
| 2026-11-04 | R1 所有权/IPC 迁移 | PR #103 |
| 2026-11-16 | 桌面工作台 UX 重构（三栏、页面层级、token 门禁） | PR #125 |
| 2026-11-19 | 学习工作台/模型设置/桌面运行时集成：#134 一次合入 547 文件 | PR #134 |
| 2026-11-19 | 学习线程工作台、独立笔记、目标、复习会话、FSRS 卡片、Agent 运行与工件、工作区快照、生成式讲解导出 | 同上；逐项状态见 Current Scope |

历史批次的 DONE/指标快照留在 [R1_BACKLOG](architecture/R1_BACKLOG.yaml) 与
[R1_QUALITY_METRICS](architecture/R1_QUALITY_METRICS.md)，只作证据，不是当前队列。

## 3. 范围边界

尚未实现、未验收或在途项只在 [CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md) 与 GitHub Issue/PR 维护。
本文件不复制分支、PR 或验收状态。需要当前事实时直接查 Git 和 GitHub。

## 4. 当前阻塞项

未决产品语义、未验收实现与发布门槛只在 [CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md) 维护；本文件不复制。

## 5. 下一阶段切片（建议顺序，不自动开工）

| 切片 | 最小用户价值 | 进入/退出条件 |
| --- | --- | --- |
| S1 事实与治理对齐 | 文档、Issue 与代码状态一致，冲突被明确标注 | 文档地图 §7 的两处冲突有裁决；Issue 描述与 main 事实一致 |
| S2 学习工作台闭环 | 从一句问题或一个线程开始，能练习、得到反馈、跨天恢复 | 真实用户旅程可跑通；草稿/提交/恢复无重复写入；确定性核心可用 |
| S3 复习与证据 | 手动复习、到期项、作答条件与提示记录可追溯 | 不把自评/点击当掌握；新旧 ReviewTask 展示不打架 |
| S4 有边界的 Agent 建议 | Agent 在授权上下文里解释与建议，可拒绝、可停止 | 工具读权限有边界；取消/超时/失败有明确降级 |
| S5 增强候选 | 交互式图解、双链/图谱、自动排期等 | 只在真实用户验证后按单场景收益决定 |

所有切片共享交付门槛：本地持久化与恢复、数据发送说明、来源与版本、历史兼容、领域状态所有权、
不依赖模型的确定性核心，以及模型不可用时的显式失败（[PRODUCT_DEFINITION](PRODUCT_DEFINITION.md) `DEF-07`）与对应的 [TEST_GATE](TEST_GATE.md)。

## 6. 授权与交接

只按 [GIT_WORKFLOW](GIT_WORKFLOW.md)。开工时核对实际 HEAD、worktree、未提交内容与开放 PR，不覆盖他人工作。

R1 历史证据留在 [R1_BACKLOG](architecture/R1_BACKLOG.yaml) 与 [质量快照](architecture/R1_QUALITY_METRICS.md)；
旧发布任务留在 [PRODUCT_EVOLUTION_PLAN](PRODUCT_EVOLUTION_PLAN.md)。它们不能覆盖本文件、当前任务或主线实际状态。
