# 审计与报告索引

本目录是**历史审计、阶段报告与经验记录**，不是当前规范，也不能当验收证据使用。
当前事实看 [CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md)，规则看
[ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) / [TEST_GATE](../TEST_GATE.md)。

> **适用期提醒**：报告里的 `PASS`/数字只对**它自己声明的候选 SHA、平台与场景**成立。
> 引用时请连 SHA 一起引；不要写成「本轮通过」。

## 当前仍被入口引用的

| 文件 | 用途 | 状态 |
| --- | --- | --- |
| [MAINLINE_ALIGNMENT_2026-11-06.md](MAINLINE_ALIGNMENT_2026-11-06.md) | 2026-11-06 主线产品/文档整理记录（分支与历史材料处理） | `SUPERSEDED`：早于 PR #125/#134，分支清单与「当前」结论已过期，只作历史 |

## 阶段性实现与审查报告（全部 `ARCHIVED`）

| 文件 | 内容 | 基线 |
| --- | --- | --- |
| [PHASE_3B_READING_REPORT.md](PHASE_3B_READING_REPORT.md) | 3B 可靠阅读候选 | 2026-10-10 |
| [PHASE_3D_AI_TASKS_REPORT.md](PHASE_3D_AI_TASKS_REPORT.md) | 3D AI 学习任务候选 | 2026-10-10 |
| [U2_REVIEW_2026-11-09.md](U2_REVIEW_2026-11-09.md) | U2（下一题失败）修复的独立复核 | 2026-11-09 |
| [V02_BACKEND_GAPS.md](V02_BACKEND_GAPS.md) | v0.2 后端缺口盘点 | `origin/main@ebc55b6c` |
| [V02_FRONTEND_DESIGN.md](V02_FRONTEND_DESIGN.md) | v0.2 前端字段/页面/布局审查 | 同上 |
| [V02_UI_COPY_AUDIT.md](V02_UI_COPY_AUDIT.md) | v0.2 UI 文案与可达性审查 | 同上 |
| [V02_PARALLEL_REVIEW_SUMMARY.md](V02_PARALLEL_REVIEW_SUMMARY.md) | v0.2 并行审查汇总 | 同上 |

## 设计交付物（点时间审计）

这类文档是某一票的设计交付物：内容是截止它自己声明的 base 的审计结论与后续计划，**不是当前规范**。
引用时必须连 base SHA 一起引。

| 文件 | 内容 | 基线 |
| --- | --- | --- |
| [143_LEARNING_TOOL_ACI_AUDIT.md](143_LEARNING_TOOL_ACI_AUDIT.md) | #143 学习工具目录（16 个工具）的清单、ACI 防呆评估、处置建议与防误用验证计划 | `12b77622` |

`V02_*` 三份引用了大量 v0.2 时代的页面/组件路径，那些文件多已删除；**引用失效是正常的**，
不要为了消除失效链接去改这份历史。

## 不在本目录的审计记录

- 2026-11-21 的遗留代码与架构审计（10 项优先问题 + 分批治理计划）与 2026-11-22 的两轮文档治理审计
  保存在本地 `.logs/`（git-ignored），**未入库**。需要长期保留时应按
  [GIT_WORKFLOW](../GIT_WORKFLOW.md) 导出为归档，而不是把整个 `.logs/` 搬进仓库。
- 可复用结论应沉淀到已有位置：[ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md)（所有权/债务）、
  [DECISIONS](../DECISIONS.md)（取舍）、[TEST_GATE](../TEST_GATE.md) 或架构门禁（可机检规则）。
  不要新建「经验汇总」长文档。
