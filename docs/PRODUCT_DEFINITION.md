# 产品定义（定义板）

状态：**ACTIVE** · 裁决日期 2026-11-25（产品负责人）· 基线：`main@340b2a64`

本页是**产品定义的唯一来源**。它只回答「是什么、给谁、边界、怎么算成」四件事，不回答怎么做。
其它文档、PRD 的 P0 编号、issue 与设计稿只能**链接**本页，不得复述定义；复述即缺陷，
按[文档地图](README.md) §7 同类规则处理。

条目 ID（`DEF-nn`）供 issue 的「依据:」字段引用。

---

## DEF-01 是什么（一句）

知返是一个本地优先的个人学习工作台：**一个学习教练（Agent）与用户直接操作共享同一份学习事实**，
帮助用户判断自己现在会什么、下一步最值得做什么。

## DEF-02 给谁

持续用 AI、教材、视频、IDE、题库学习的**大学生与个人自学者**：有明确考试目标的，以及从具体问题出发的。

## DEF-03 首期切入（v1 的唯一形状）

**两条入口，一个教练，一个工作台。**

| 入口 | 起点 | 不强制 |
| --- | --- | --- |
| 自由探索 | 一句问题或学习意图 | 不先建目标、不先诊断 |
| 教材陪学 | 导入资料 | 不先建目标、不先诊断 |

两条入口共享同一份领域事实：学习线程（工作台）、教练对话、工具、笔记、资料与单元、题目、作答、
复习安排。**不得因为入口不同而出现第二套事实**；也不得为每个入口各建一套页面栈。

## DEF-04 不做什么

- 不是通用 AI Chat、PDF 摘要器、题库、Anki 克隆、课程平台、知识图谱工具、学生监控系统
- 不做账号、云同步、教师/学校后台、多用户知识库
- AI 不拥有 learner-state truth 与 runtime policy；AI 输出先是候选

## DEF-05 成功判据（只写可判定的四条）

1. 一次真实旅程可跑通：问题或资料 → 理解 → 主动尝试 → 反馈 → 跨天恢复，且恢复不产生重复记录
2. 无 Key 时基础路径可用（阅读、笔记、回忆、作答），不伪造 AI
3. 系统能把「用户自评会」与「能做出来」区分开，并显示出区别
4. 用户回来时「现在该做什么」的决策负担下降（观察指标，不是 mastery 分数）

## DEF-06 变更权限

只有产品负责人裁决 + 一个 PR；该 PR 必须同时更新[文档地图](README.md)与被影响的 ADR。
`DEF-01`–`DEF-05` 的改动属于产品决定，不是实现细节，不得由 issue 或实现 PR 顺手修改。

---

## 分工（本页不覆盖的内容）

| 想知道 | 去哪 |
| --- | --- |
| Evidence / Interpretation / Policy 语义 | [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md) |
| 目标行为、旅程、验收场景 | [PRD.md](PRD.md) |
| 已实现 / 已验证事实 | [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md) |
| 优先级与授权边界 | [ACTIVE_DEVELOPMENT_ROADMAP.md](ACTIVE_DEVELOPMENT_ROADMAP.md) |
| 历史取舍 | [DECISIONS.md](DECISIONS.md)、[decisions/](decisions/) |

## 同步账单（本页生效后必须清理，`PENDING`）

| # | 冲突 | 现存载体 | 处置 | 状态 |
| --- | --- | --- | --- | --- |
| 1 | 同一件事三种状态：提案 / 已定 / 已分解 | [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) §1 称「提案」；[PRD.md](PRD.md) §2 复述定义 | charter 改链接；PRD §2 只留一句 + 链接 | `DONE`（本 PR） |
| 2 | 两个交互基准互斥 | `#133`「三栏定版…唯一基准」↔ PR #135（`DRAFT`，按内容自由开窗） | 已在[文档地图](README.md) §7.2 登记为未决；裁决前 `#133` 的「定版」不带结论进入实现 | `PENDING` |
| 3 | 两入口无定义可引 | `#153` 自写范围 | 合并后只引用 `DEF-03` | `PENDING` |
| 4 | 导航形态 | 已在 2026-11-24 裁决为单一学习线程入口 | 无需 ADR；剩余过时表述清理在 `#161` | `DONE`（2026-11-24） |
| 5 | P0-05 一行两件事导致 issue 撞号 | [PRD.md](PRD.md) §4 `#112`/`#114` | 拆 `P0-05a` / `P0-05b` | `DONE`（本 PR） |
| 6 | 成功判据两套 | [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) §12 六条 ↔ PRD 验收场景 | 本页只留 4 条可判定，其余留 charter | `PENDING` |
| 8 | Exam/Mastery 是否参与 Policy 选择 | [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) §7「不同之处主要在 Policy」↔ [DETERMINISTIC_POLICY_CONTRACT.md](DETERMINISTIC_POLICY_CONTRACT.md)「Goal mode (exam/mastery) … not selection-active」 | 已在[文档地图](README.md) §7.2 登记；裁决前以合同为准 | `PENDING` |
| 7 | issue 无定义锚点 | 开放 issue 全部缺「依据:」 | `.github/ISSUE_TEMPLATE/task.md` 增加必填字段 | `DONE`（本 PR） |

## 本页不构成什么

不授予实施、派工、合并、发布、改依赖或改数据库的权限。授权仍只来自产品负责人对具体任务的指令
与 [GIT_WORKFLOW.md](GIT_WORKFLOW.md)。
