# 当前开发路线与任务入口

更新：2026-11-08（目标产品范围对齐；功能尚待验证）；当前产品仍是 Learning Agent 工作台，首期拟先验证跨工具学习连续性；旧 v0.2-alpha 发布推进已退出当前任务。
静态实现基线与未验证项见 [CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md)，行为范围见 [PRD](PRD.md)，UX 看 [UX_BASELINE](UX_BASELINE.md)。

## 1. 当前阶段

当前以已合入 R1/IPC 的 main 为正式基线，优先对齐四导航与学习连续性的最小用户旅程，再推进可解释的学习—复习闭环；不重新实施已存在的传输迁移，不把旧 alpha A/B/C 清单当新产品开发顺序。**本次仅调整产品任务建议顺序，未完成实施、未授权合并旧集成分支。**
本轮治理只把产品文档、实现事实和入口对齐，不标记新产品实现、真实模型质量或发布验收完成。

默认从核对后的 main 新建任务分支和独立 worktree。若有本机未提交工作或已开始的切片，先确认范围与基线；不覆盖，也不让旧 R1 宪章指定的集成分支自动成为新基线。

## 2. 后续切片顺序（产品验证建议，不自动开工）

P0 编号已在 [PRD §4](PRD.md) 中重排：新 P0-01–06 是用户能力；旧 11-06 P0-01–10 的映射见 [PRD §9](PRD.md)。旧任务与已有实现不因重排而自动改名或视为废弃。

| 切片 | 最小用户价值 | 进入 / 退出条件 |
| --- | --- | --- |
| R0 文档/四导航/所有权对齐 | 四导航、工作区、笔记、目标、复习和 Agent 指向同一用户旅程 | PRD/Charter/UX 及当前代码差异可追溯；核对 `chore/desktop-v1-integration` 已实现的工作区、Notes/Goal/Review 与历史材料路径，不直接整分支合入；原型通过不代表功能交付 |
| R1 跨工具内容连续性 | 用户主动保存 AI 学习对话选段，编辑/找回笔记并跨天继续 | 新 P0-01/02/03；原文/候选/用户确认边界，来源失效、无 Key、草稿恢复、基本搜索的真实场景通过；不自动同步第三方聊天 |
| R2 目标、学习与手动复习 | 从资料/笔记发起行动，形成真实表现、建议与再次尝试 | 新 P0-04/05；保存原始回答与协助条件；用户可安排复习并查看到期项；有 Key 语义质量与无 Key 手动路径分别验收 |
| R3 统一 Agent 的有边界建议 | Agent 在授权上下文里帮助找回内容、解释下一动作 | 新 P0-06；建议可接受/修改/拒绝；无 Key/授权失败/取消/中断明确降级；真实 Provider/权限门槛与 DSH 独立验证不互相替代 |
| R4 增强候选 | 仅在真实用户验证后增强教学、知识关系和扩展 | OpenUI、双链/图谱、自动排期或 Skills 按单场景收益与安全测试决定是否进入范围；MCP stdio 入口已于 2026-11-15 移除（`docs/DECISIONS.md`），重新引入需先做产品决定 |

**所有切片共享交付门槛**：本地持久化与恢复、数据发送说明、来源与版本、历史兼容、领域状态所有权、无 Key 基础路径以及相应 [TEST_GATE](TEST_GATE.md)。P0 需求写入不等于这些门槛已经通过。

**分支/PR 治理前置**：#108 的 v2 领域对象不得在笔记、目标、复习上建立第二套事实源；#109 的决策需审查其未合并的状态；#105/#106 基于集成分支，不能在不核对依赖的情况下直接合到 main；#107 仅服务层备份恢复，不代表产品级恢复已完成。

切片按已经存在的代码取最小增量；如调整 R1/R2 的实际顺序，应记录依赖和理由，不为重复实现而改写功能。旧 R1 批次与 Agent T01–T07 的任务编号仍归其原始报告所有，以上 R0–R4 为**产品验证路线**，不是替换历史任务编号。

### 产品 Epic 与现有工作入口

以下是**拟议产品能力**的追踪入口，不代表所有子任务已经裁定或授权实施。具体实现先查重、核对分支和源码，再由对应 Epic 拆出最小任务：

| 领域 | 产品 Epic | 已有相关工作，避免重复开单 |
| --- | --- | --- |
| 跨工具学习连续性 / 笔记 | [#111](https://github.com/RedpoQ/zhifan-learning/issues/111) | [#83](https://github.com/RedpoQ/zhifan-learning/issues/83) C04/C05 |
| 产品内学习与教学策略 | [#112](https://github.com/RedpoQ/zhifan-learning/issues/112) | #83 C06/C07/C08、[#82](https://github.com/RedpoQ/zhifan-learning/issues/82)、[#18](https://github.com/RedpoQ/zhifan-learning/issues/18)、[#75](https://github.com/RedpoQ/zhifan-learning/issues/75) |
| 目标与行动追踪 | [#113](https://github.com/RedpoQ/zhifan-learning/issues/113) | 未合入 [PR #108](https://github.com/RedpoQ/zhifan-learning/pull/108)；核对已有 Goal/Objective |
| 复习与再次验证 | [#114](https://github.com/RedpoQ/zhifan-learning/issues/114) | #83 C09、[#79](https://github.com/RedpoQ/zhifan-learning/issues/79)、未合入 [PR #109](https://github.com/RedpoQ/zhifan-learning/pull/109) |
| 统一 Agent / 权限 | [#115](https://github.com/RedpoQ/zhifan-learning/issues/115) | [#81](https://github.com/RedpoQ/zhifan-learning/issues/81)、[#80](https://github.com/RedpoQ/zhifan-learning/issues/80)、未合入 PR #105/#106 |

[#12](https://github.com/RedpoQ/zhifan-learning/issues/12) 与未合入 [PR #107](https://github.com/RedpoQ/zhifan-learning/pull/107) 负责备份/恢复；[#76](https://github.com/RedpoQ/zhifan-learning/issues/76) 负责 Windows 候选验收。二者是横切门槛/发布验证，不重复建产品 Epic。

## 3. 授权与未决语义

- 当前用户明确任务授权优先于旧批次说明；未授权的发布、依赖升级、数据库修改、破坏性清理仍按 [GIT_WORKFLOW](GIT_WORKFLOW.md) 和 AGENTS 执行。
- 审查动作与必需验证只由 [REVIEW_POLICY](REVIEW_POLICY.md) 和 [TEST_GATE](TEST_GATE.md) 定义；本文件不新增免审或豁免路径。
- R1-005 在 `main`（`0269d5e1`）仍是未决历史标记；在 `feat/ux-product-20261113` 上阶段 1 已实施（`bb152348`，2026-11-13）：弱点侧不再生成复习任务、历史 `legacy_weakness` 只读、`legacy_recall` 不变，现处观察期。R1-014 仍 BLOCKED。PR #109 包含待评审的产品语义处理，不得在合入前把它当成 main 已生效决策；依赖它的实现不得借 UI 改造绕过决定。
- 历史任务 DONE 与技术切片已实现，不代表整个产品、Windows 包或学习效果已通过。
- Agent 实现、工具、OpenUI、MCP 只能经拥有者写状态，不能绕过既有事务/历史边界。

## 4. 开工与交接

1. 读 [文档索引](README.md)、PRD（注意新 P0 与旧版本编号映射）、UX Baseline、Current Scope 和本文件。
2. 核对实际 HEAD、worktree、未提交内容及对应开放 PR；旧分支按 [主线盘点](reports/MAINLINE_ALIGNMENT_2026-11-06.md) 处理。
3. 按当前用户任务选择一个范围清楚的切片；实现与验证使用真实 diff，不重复建立全部治理流程。
4. 更新实现事实与实际证据；不把文档中的期望改成“已完成”。

R1 历史证据留在 [R1_BACKLOG](architecture/R1_BACKLOG.yaml) 和 [质量快照](architecture/R1_QUALITY_METRICS.md)。
旧发布任务留在 [PRODUCT_EVOLUTION_PLAN](PRODUCT_EVOLUTION_PLAN.md)。它们不能覆盖本路线、当前任务或主线实际状态。
