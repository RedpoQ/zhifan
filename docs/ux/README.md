# UX 设计文档索引

本目录是 **2026-11-12 / 11-13 的设计输入与静态证据**，不是当前产品规范。当前目标交互以
[UX_BASELINE](../UX_BASELINE.md) 与 [PRD](../PRD.md) §5–§6 为准；产品定位见
[PRODUCT_CHARTER](../PRODUCT_CHARTER.md)；已实现事实见 [CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md)。

> **适用期提示**：本目录多数文件以「一级导航冻结为四项（概览 / 笔记 / 目标 / 复习）」为前提。
> 该前提已于 2026-11-24 裁决取消：一级入口只有一个（「开始新学习」→ `/`，见 CURRENT_PRODUCT_SCOPE §3），
> 且 `/` 现在是「今日学习台」，问题表单在 `/threads`、资料导入一步直达工作台（#223 合并后）。
> 因此：本目录的导航/IA 结论只能按原提交解释，不得当作当前实现或现行约束。
> 仍开放的是交互基准（`#133` 三栏定版 ↔ PR #135 按内容自由开窗，见文档地图 §7.2），与导航数量无关。

## 文件与状态

| 文件 | 用途 | 状态 | 静态核对基线 |
| --- | --- | --- | --- |
| [COMPETITOR_UX_RESEARCH.md](COMPETITOR_UX_RESEARCH.md) | 竞品机制逆向研究（E-* 证据编号） | 研究输入 `DRAFT`：不改变产品行为，不复制界面素材 | 2026-11-12 抓取 |
| [UX_PATTERN_MATRIX.md](UX_PATTERN_MATRIX.md) | 模式取舍矩阵（每行回指 E-* 证据） | 研究输入 `DRAFT`；「四导航已覆盖」等前提已过时 | 2026-11-12 |
| [USER_TASK_MAP.md](USER_TASK_MAP.md) | 六场景用户任务 + `文件:行号` 代码证据 | 历史快照 `SUPERSEDED`（证据可复用，行号会漂） | `feat/ux-arch-20261113@463d9bd2` |
| [INFORMATION_ARCHITECTURE.md](INFORMATION_ARCHITECTURE.md) | 信息架构提案（四导航） | 历史快照 `SUPERSEDED` | 同上 |
| [OBJECT_MODEL.md](OBJECT_MODEL.md) | 对象、关系、基数、删除规则 | 历史快照 `SUPERSEDED`（对象清单以 `ARCHITECTURE_CONTRACT` §2 为准） | 同上 |
| [STATE_MATRIX.md](STATE_MATRIX.md) | 对象×状态×转换×所有者 | 历史快照 `SUPERSEDED` | 同上 |
| [DESIGN_A_CONTENT_FIRST.md](DESIGN_A_CONTENT_FIRST.md) | 设计 A：内容优先中央工作区 | 设计提案 `SUPERSEDED`（部分思路已被工作台实现吸收） | `feat/ux-product-20261113` |
| [DESIGN_A_TRADEOFFS.md](DESIGN_A_TRADEOFFS.md) | 设计 A 的反方论据（steel-man） | 论据文件 `SUPERSEDED` | 同上 |
| [DESIGN_B_TASK_FIRST.md](DESIGN_B_TASK_FIRST.md) | 设计 B：任务优先首屏 | 设计提案 `SUPERSEDED` | `feat/ux-product-20261113@57dc5257` |
| [DESIGN_B_TRADEOFFS.md](DESIGN_B_TRADEOFFS.md) | 设计 B 的反方论据 | 论据文件 `SUPERSEDED` | 同上 |
| [DECISION_UX_DIRECTION.md](DECISION_UX_DIRECTION.md) | 阶段三→四的 UX 方向裁决记录 | 决策记录，`ARCHIVED`：记录当时的裁决依据，不改写 | 2026-11-13 |
| [AFFORDANCE_AUDIT.md](AFFORDANCE_AUDIT.md) | 界面承诺审计：控件暗示的 vs 实际发生的（逐面 + 定级 + 已修证据） | 审计记录 `ACTIVE`（#439）：描述实现事实，不是交互提案；实现变了就重审 | 本文件所在提交 |
| [LEARNING_EXPERIENCE_NOTES.md](LEARNING_EXPERIENCE_NOTES.md) | 学习体验、认知碰撞、心理阻力、Harness 调教与产品推进讨论纪要 | 讨论草案 `DRAFT`（2026-12-11）：不作为现行验收合同或已实现事实 | 2026-12-11 |

## 使用规则

1. 需要**当前**交互目标 → 读 [UX_BASELINE](../UX_BASELINE.md)；需要**已实现**事实 → 读 [CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md)。
2. 引用本目录时带上文件与日期，不要写「按当前设计」。
3. 本目录已冻结：新的交互提案进入 `DRAFT` 新文件（例如开放 PR #135 的
   `LEARNING_WORKBENCH_INTERACTION_V0_1.md`），合并前不覆盖本目录的历史结论。
4. 文件里的 `文件:行号` 证据会随后续提交漂移；只作线索，验证时重新 grep。
