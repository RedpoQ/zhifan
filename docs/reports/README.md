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
| [ISSUE122_LEARNING_MODEL_V2_CONTRACT.md](ISSUE122_LEARNING_MODEL_V2_CONTRACT.md) | 学习事实的对象映射、迁移边界与「合同不得包含的字段」；#122 交付物，`docs/DECISIONS.md` R1-005 条目引用 | 核对基线 `12b77622`，随权威合同漂移即过期 |
| [REVIEW_OWNERSHIP_2026-11-09.md](REVIEW_OWNERSHIP_2026-11-09.md) | 复习域三对象所有权、冲突清单与上下文预算现状；#123 交付物，`docs/DECISIONS.md` R1-005/R1-014 条目引用 | 核对基线 `12b77622`，随权威合同漂移即过期 |

这两份是**合同证据**而不是规范：规则本身在 `docs/ARCHITECTURE_CONTRACT.md`、
`docs/architecture/LEARNING_AGENT_CONTRACT.md`、`docs/ux/STATE_MATRIX.md`。两者不一致时以那三份为准。

## 阶段性实现与审查报告（全部 `ARCHIVED`）

| 文件 | 内容 | 基线 |
| --- | --- | --- |
| [ACCEPTANCE_1232_THREE_PATHS.md](ACCEPTANCE_1232_THREE_PATHS.md) | 三条学习路径最终验收（#1232）：#1225 基线复跑、首屏可见时间与请求数、取消/重试/旧版本/重启/并发、门禁；真实 Provider 与 Linux/Windows 桌面 `NOT RUN`，70% 请求目标未达标 | `d35f5853`（#1226 候选 `69db329e`） |
| [ASSISTANCE_POLICY_PROTOTYPE_2026-12-20.md](ASSISTANCE_POLICY_PROTOTYPE_2026-12-20.md) | 辅助困境原型：确定性证据→媒介/支架策略、预测/自我解释工件契约、离线多臂实验（L1/L2；L3/L4 `NOT RUN`） | `main@6b1fbd5c` |
| [VISUAL_CAPABILITY_ROUTING_PROTOTYPE_2026-12-20.md](VISUAL_CAPABILITY_ROUTING_PROTOTYPE_2026-12-20.md) | 可视化能力注册与内容协商路由原型：显式需求→既有渲染器/回退，OpenUI/HTML/CSS/JS 层级审计（L1/L2；L3/L4 `NOT RUN`） | `main@6b1fbd5c` |
| [HARNESS_CONTRACTION_1033.md](HARNESS_CONTRACTION_1033.md) | 旧教学决策链分批收缩：重复规则单一所有者、无调用方旧编译切片删除、离线输入差异与保留边界（#1033） | `03fbeb49` |
| [HARNESS_BENCHMARK_V1_2026-12-09.md](HARNESS_BENCHMARK_V1_2026-12-09.md) | 六场景 Harness 基线（只测量，不含优化）与优化候选 | `origin/main@13f31b0c` |
| [HARNESS_SEMANTIC_EVAL_MATRIX_2026-12-16.md](HARNESS_SEMANTIC_EVAL_MATRIX_2026-12-16.md) | 确定性 Mock 模型的 Harness 四维语义/行为评测矩阵、真实所有者覆盖与未覆盖缺口（B02 #882） | `main@63f985b1` |
| [B04_2D_SAMPLE_2026-12-17.md](B04_2D_SAMPLE_2026-12-17.md) | 受限模板 2D 固定小样、降级 reason 与修订/恢复复用证据（B04 #911） | `main@27973397` |
| [B04_100_SCENARIOS_BATCH1_2026-12-18.md](B04_100_SCENARIOS_BATCH1_2026-12-18.md) | 固定 100 场景清单、23 个新增 2D 固定 fixture、降级/覆盖与未覆盖差距（B04 #933） | `main@e712774a` |
| [PHASE_3B_READING_REPORT.md](PHASE_3B_READING_REPORT.md) | 3B 可靠阅读候选 | 2026-10-10 |
| [PHASE_3D_AI_TASKS_REPORT.md](PHASE_3D_AI_TASKS_REPORT.md) | 3D AI 学习任务候选 | 2026-10-10 |
| [U2_REVIEW_2026-11-09.md](U2_REVIEW_2026-11-09.md) | U2（下一题失败）修复的独立复核 | 2026-11-09 |
| [V02_BACKEND_GAPS.md](V02_BACKEND_GAPS.md) | v0.2 后端缺口盘点 | `origin/main@ebc55b6c` |
| [V02_FRONTEND_DESIGN.md](V02_FRONTEND_DESIGN.md) | v0.2 前端字段/页面/布局审查 | 同上 |
| [V02_UI_COPY_AUDIT.md](V02_UI_COPY_AUDIT.md) | v0.2 UI 文案与可达性审查 | 同上 |
| [V02_PARALLEL_REVIEW_SUMMARY.md](V02_PARALLEL_REVIEW_SUMMARY.md) | v0.2 并行审查汇总 | 同上 |

`V02_*` 三份引用了大量 v0.2 时代的页面/组件路径，那些文件多已删除；**引用失效是正常的**，
不要为了消除失效链接去改这份历史。

## 不在本目录的审计记录

- 2026-11-21 的遗留代码与架构审计（10 项优先问题 + 分批治理计划）与 2026-11-22 的两轮文档治理审计
  保存在本地 `.logs/`（git-ignored），**未入库**。需要长期保留时应按
  [GIT_WORKFLOW](../GIT_WORKFLOW.md) 导出为归档，而不是把整个 `.logs/` 搬进仓库。
- 可复用结论应沉淀到已有位置：[ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md)（所有权/债务）、
  [DECISIONS](../DECISIONS.md)（取舍）、[TEST_GATE](../TEST_GATE.md) 或架构门禁（可机检规则）。
  不要新建「经验汇总」长文档。
