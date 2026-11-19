# 文档与开发入口

更新：2026-11-06。实现静态核对基线：`main@0e24bb01d10f9db7f4e0b8205212460a49b16b1c`。

## 先读什么

| 要回答的问题 | 唯一维护位置 |
| --- | --- |
| 产品为什么做、服务谁、边界是什么 | [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) |
| 正在设计的产品行为、范围和验收 | [PRD.md](PRD.md) |
| 主线实际实现了什么、哪些没验收 | [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md) |
| 当前阶段、任务顺序与授权边界 | [ACTIVE_DEVELOPMENT_ROADMAP.md](ACTIVE_DEVELOPMENT_ROADMAP.md) |
| 目标界面与尚未决定的 UX | [UX_BASELINE.md](UX_BASELINE.md) |
| 竞品机制研究与可复用模式（**输入，不是规格**） | [ux/COMPETITOR_UX_RESEARCH.md](ux/COMPETITOR_UX_RESEARCH.md) / [ux/UX_PATTERN_MATRIX.md](ux/UX_PATTERN_MATRIX.md) |
| Evidence、Interpretation、Claim、Policy 的语义 | [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md) |
| 所有权、事务、依赖方向 | [ARCHITECTURE_CONTRACT.md](ARCHITECTURE_CONTRACT.md) |
| HTTP / 正式 Desktop IPC | [API_CONTRACT.md](API_CONTRACT.md) / [DESKTOP_IPC_PROTOCOL.md](DESKTOP_IPC_PROTOCOL.md)；接口清单仍须核对源码 |
| 改动需要跑哪些检查 | [TEST_GATE.md](TEST_GATE.md) |
| 桌面诊断日志在哪、怎么清、能不能分享 | [DIAGNOSTIC_LOGS.md](DIAGNOSTIC_LOGS.md) |
| 审查与阻断条件 | [REVIEW_POLICY.md](REVIEW_POLICY.md) |
| 分支、PR、合并与历史保护 | [GIT_WORKFLOW.md](GIT_WORKFLOW.md) |
| 历史决定与本次状态整理 | [DECISIONS.md](DECISIONS.md) / [MAINLINE_ALIGNMENT_2026-11-06.md](reports/MAINLINE_ALIGNMENT_2026-11-06.md) |
| 六场景用户任务、信息架构、对象关系、状态矩阵（附 `文件:行号` 实现证据） | [ux/USER_TASK_MAP.md](ux/USER_TASK_MAP.md)、[ux/INFORMATION_ARCHITECTURE.md](ux/INFORMATION_ARCHITECTURE.md)、[ux/OBJECT_MODEL.md](ux/OBJECT_MODEL.md)、[ux/STATE_MATRIX.md](ux/STATE_MATRIX.md) |

`docs/ux/` 是**静态阅读重建的提案与证据**（竞品研究、模式矩阵、用户任务、信息架构、对象关系、状态矩阵，以及两份设计取向与取舍）：它们记录当前代码事实和缺口，
不覆盖上表的产品、语义与架构合同。有冲突时以上表为准。

这张表是职责索引，不新增放行标准。用户对本任务的明确指令按 AGENTS 和 Git 工作流处理；历史任务授权不能套用于新任务。

## 状态要分开

- PRD 描述目标行为，不能作为“代码已存在”的证据。
- Current Scope 描述源码和集成事实，静态读取不等于运行通过。
- 路线图描述顺序，不自动授权发布、新依赖、数据库修改或未决产品语义。
- 测试／验收结果绑定当时的版本、平台和场景；历史数字不能当本轮 PASS。
- 市场和增长建议是待验证输入；不能因为写进调研报告就变成已批准功能或效果承诺。

## 已退出当前执行入口的材料

| 材料 | 如何使用 |
| --- | --- |
| [PRODUCT_EVOLUTION_PLAN.md](PRODUCT_EVOLUTION_PLAN.md) | 旧 alpha 的 A/B/C 任务快照，问题与证据可复用，排序不能直接恢复执行 |
| [DEV_PLAN.md](DEV_PLAN.md)、[FRONTEND_SPEC.md](FRONTEND_SPEC.md)、[DESIGN.md](DESIGN.md)、[REVIEW_GUIDE.md](REVIEW_GUIDE.md) | 保留历史；新产品按当前 PRD/UX，存量行为按源码和合同 |
| [R1_EXECUTION_CHARTER.md](architecture/R1_EXECUTION_CHARTER.md) | 旧批次执行历史；当前审查与 Git 规则使用上表对应合同 |
| [R1_BACKLOG.yaml](architecture/R1_BACKLOG.yaml)、[R1_QUALITY_METRICS.md](architecture/R1_QUALITY_METRICS.md) | 旧任务证据与测量快照，保留 DONE/BLOCKED 原始记录，不作为全产品队列或本轮验收 |
| [product/](product/README.md)、[archive/](archive/PRD_V0_1_ALPHA.md) | 历史产品研究与版本记录 |
| 分支与草稿 PR | 先核对与 main 的关系；不按名称推定已集成，不整条合入旧快照 |

旧记录继续保留在原路径和 Git 历史中。维护当前入口时不要改写历史测试结果。
