# R1 EXECUTION CHARTER

> 状态：**HISTORICAL / 已被当前入口替代（2026-11-06）**。本文件定义 R1 重构的授权范围、角色、执行链路、停止条件与恢复方式。
> 它不重复定义测试要求、Git 规则或架构门禁——那些分别以
> [`TEST_GATE.md`](../TEST_GATE.md)、[`GIT_WORKFLOW.md`](../GIT_WORKFLOW.md)、
> [`ARCHITECTURE_GATE.md`](../ARCHITECTURE_GATE.md) 为唯一来源。
> 日期：2026-11-02。

## 0. 当前适用性

下文保存 11-02 批次原文；旧集成分支、角色流水线、模型别名、每任务全量测试和一律审计均不自动适用于新任务。
当前任务从 [路线图](../ACTIVE_DEVELOPMENT_ROADMAP.md) 进入，Git 操作遵守 [GIT_WORKFLOW](../GIT_WORKFLOW.md)，检查与审查分别遵守 [TEST_GATE](../TEST_GATE.md) 和 [REVIEW_POLICY](../REVIEW_POLICY.md)。不因本文件的历史授权增加权限，也不削弱现行门禁或高风险独立审查。
R1_BACKLOG 的 DONE/BLOCKED 是历史记录；R1-005/R1-014 未决语义继续保留。主线已合入部分 R1/IPC 不能反写成所有任务已完成。

## 1. 目的与边界

目标是让 R1 重构**可以重复执行、可以中断恢复、可以独立审计**，而不是把一次性的
规划写进文档。三条硬要求：

1. 任务状态只信仓库。`docs/architecture/R1_BACKLOG.yaml` 是唯一任务队列，
   会话上下文、聊天记录、口述都不构成状态。
2. 每个结论都有代码或命令证据。门禁通过、审计通过、测试通过都必须是本轮真实执行过的。
3. 语义问题停在人这里。涉及产品语义、数据所有权取舍、ADR 选择的，标 `BLOCKED`，
   不自行决定。

**不在本宪章授权范围内**：新功能、产品语义变更、依赖增删、发布、合并、推送到远端。

## 2. 授权矩阵

| 动作 | 授权 | 依据 |
| --- | --- | --- |
| 在隔离分支/worktree 创建本地提交 | 允许 | 本宪章；`GIT_WORKFLOW.md` |
| 新分支、新 worktree | 允许 | 同上 |
| 修改 `backend/`、`frontend/` 业务代码 | 仅在 BACKLOG 任务声明的 `scope.allowed` 内 | 见各任务 |
| 新增/修改测试与门禁 | 允许（任务范围内） | `TEST_GATE.md` |
| 修改 `docs/` 规范与架构文档 | 允许（本宪章维护的文件） | 本宪章 |
| push、merge、rebase、release | **禁止** | 用户保留 |
| `reset --hard`、`clean`、`stash`、`commit --amend`、强删分支/worktree | **禁止**，除非用户对具体目标单独授权 | `GIT_WORKFLOW.md` §Destructive |
| 修改正式数据库、执行启动 reconcile | **禁止** | 项目长期约束 |
| 安装/升级依赖、引入编排框架 | **禁止** | 用户约束 |
| 触碰 main 上的未提交改动 | **禁止** | 本宪章 |

当前已存在、必须原样保留的未提交/未推送工作：

- 本地 main 上 `.claude/agents/reviewer.md` 的模型配置改动（未提交）；
- `chore/r1-arch-gate-v1`（含 `chore/r1-w1b-integration` 的 W1b 四个历史提交）；
- `chore/r1-workflow-v1`（本分支）。

新任务一律从 `chore/r1-workflow-v1` 派生 worktree，不基于 main，也不合并上述分支。

## 3. 角色

| 角色 | 职责 | 独立性要求 |
| --- | --- | --- |
| 主控（Claude Desktop） | 读 BACKLOG、拆分任务、分派、集成、跑门禁、调度审计、更新状态 | 不得独自认定任务完成；不得承担 Worker 的实现工作 |
| Worker（Pi / Herdr） | 在独立 worktree 实现单个任务 | 一个 worktree 一个写入者 |
| Architecture Auditor | 对完整集成结果做架构审计 | 只读；证据来自 diff 与代码，不接受编码方自述 |

**Worker 与 Auditor 不共享上下文**。Auditor 拿到的必须是集成后的 diff 与代码快照，
不是 Worker 的说明。

### 3.1 模型路由

不根据 `auto` / `fable` / `sonnet` / `opus` 的名字推断背后模型。派工前以实际配置和
served 日志为准；映射不明时按"低风险用默认档、高风险人工指定"处理，不因此阻塞工作流。

- 默认 Worker：Herdr 上已配置的编码 agent。
- 默认 Auditor：`sonnet` 档（当前映射为 GPT-6-Luna）。
- 升级到 GPT-6.1 Sol：仅在架构取舍存在争议、或同一问题两轮未收敛时，按任务单独指定。

### 3.2 编排纪律

主控是编排者，不是第二个编码 Worker。下面这张表是硬边界，下一轮不得重新越界。

| 只由主控做 | 只由 Worker 做 |
| --- | --- |
| 选取任务、判断依赖、拆切片、定义 `scope.allowed` | 在 worktree 内定位具体代码位置 |
| 架构决策、共享合同定义（如连接上下文管理器、门禁基线格式） | 准备该 worktree 的依赖环境（`backend/.venv`、`npm ci`） |
| 审核最终 diff、决定是否集成 | 编辑源码、写测试 |
| 在集成分支上跑门禁与全量回归 | 在自己 worktree 内跑定向测试 |
| 调用独立 Auditor、更新 BACKLOG 与质量指标 | 在自己分支上创建本地提交 |
| 记录并监控 Herdr 会话状态 | 报告真实命令输出与提交 SHA |

推论：

- **主控不得在等待 Worker 期间自己实现同一批文件。** 等待窗口只用于拆解下一批任务、
  准备审计合同、或对已完成的切片做集成与审查。
- **独立任务不排队。** 已确认 `scope.allowed` 不相交、无 `depends_on` 指向关系的两个任务，
  应同时派给两个 Worker；主控不需要等前一个结束，也不因"一次只推进一个主任务"而拖延。
- **一个 worktree 一个写入者。** 同一 Worker 接第二切片时，用新 worktree 或顺序追加提交，
  但不能让两个 Worker 同时写同一目录。
- **"双 Worker 并行"要有证据。** 报告里必须给出 Herdr 的实际状态：两个会话的 name、pane、
  cwd 与 `agent_status` 同为 working。只有一个在跑，就写只有一个在跑。

## 4. 任务状态机

```
BLOCKED ──(解除依赖/决策)──> READY ──(被选中)──> IN_PROGRESS ──> DONE
                                              └──(无法安全推进)──> BLOCKED
```

| 状态 | 含义 | 写入者 |
| --- | --- | --- |
| `BLOCKED` | 缺用户决策、缺前置任务、或环境不可用；`blocked_reason` 必填 | 主控 |
| `READY` | 依赖全部 `DONE`，范围明确，可立即分派 | 主控 |
| `IN_PROGRESS` | 已有 worktree 与分支，或正在审计 | 主控 |
| `DONE` | 集成完成、门禁通过、审计无阻断、已提交；`evidence` 必填 | 主控 |

**DONE 的判定不接受"测试看起来没问题"**。必须写入：
`tests`（实际执行的命令与结果）、`audit`（审计结论与阻断数）、`commit`（提交 SHA）。

## 5. 单任务执行链路

1. **选取**：从 BACKLOG 取依赖满足的 `READY` 任务；一次推进一个主任务，但相互独立的切片按 §6 并行派发，不相互等待。
2. **冻结基线**：记录分支、`git rev-parse HEAD`、干净工作区。
3. **分派**：创建独立 worktree；给 Worker 明确的目标、范围、验收方式与禁止事项。
4. **实现**：Worker 只改 `scope.allowed` 内文件；不 push、不合并。
5. **集成**：主控把结果落到集成 worktree，冲突或越界即停止并回报。
6. **门禁**：按 `TEST_GATE.md` 对应行执行；门禁测试 + 全量后端套件为最低要求。
7. **审计**：把完整 diff 与代码快照交给 Architecture Auditor；阻断项必须修复后重跑。
8. **提交与登记**：本地提交；把 SHA、命令输出、审计结论写回 BACKLOG；再选下一项。

任何一步失败都回到 4 或 3，**不得跳过审计直接标 DONE**。

**环境按固定版本创建**。每个 worktree 的 `backend/.venv` 必须用 `backend/.python-version`
指定的解释器创建（本机是 mise 的 3.12.14），不能用系统 `python3`。用错解释器跑出的通过数字
只能当参考，不能记为 PASS——第一次做这件事时，系统 python 是 3.14.7，审计拒绝采信那组结果。

**范围的连带改动要在派工前写清**。移动或重命名模块时，调用方的 import 路径、
包重导出、基线条目都是必然要动的地方；如果 `scope.allowed` 没预先列出它们，
审计会（正确地）判为越界。第一次试运行就是这样被拦下的——问题在任务单，不在实现。

## 6. 并行判定

默认单 Worker；一旦同时满足下列全部条件，就并行派发，不因等待前一个切片而串行：

- 两个任务的 `scope.allowed` 文件集合**不相交**；
- 任务之间没有 `depends_on` 关系；
- 并行节省的时间大于多一轮审计与集成的成本；
- 当前额度允许，且不会因此中断已在进行的工作。

派发时每个 Worker 只拿到自己那条切片的目标、范围、验收命令与禁止事项；不得把另一条切片的上下文塞进去，避免两个 Worker 互相改对方的文件。

只读审计可以与编码并行；**最终审查必须针对完整集成结果**，不能只审单个分支。

## 7. 停止条件

遇到以下任一情况立即停止并回报，不自行绕过：

1. 需要修改正式数据库、凭据、发布配置或依赖。
2. 需要 `reset` / `clean` / `stash` / `amend` / 强删，或需要改写已推送历史。
3. 任务范围与 BACKLOG 声明不一致，或需要扩大 `scope.allowed`。
4. 门禁与测试结论冲突，或测试覆盖不到改动的主要失败路径。
5. 审计阻断项无法在不改变产品语义的前提下修复。
6. 同一问题两轮修复仍未收敛。
7. 需要同时写同一文件的并行任务。

## 8. 进度恢复

新会话接手时按此顺序恢复，不重新规划：

1. 读本宪章、`R1_BACKLOG.yaml`、`R1_QUALITY_METRICS.md`。
2. `git worktree list` + `git branch -vv` 确认实际分支与 worktree，不信任任何记忆中的分支名。
3. 对 `IN_PROGRESS` 任务，检查其 worktree 的 `git status`、`git log`，判断是"已实现未提交"
   还是"已提交未审计"。
4. 门禁与测试**重新执行**，不引用历史结果当作当前证据（`TEST_GATE.md` §Validation evidence）。
5. 从第一个 `READY` 任务继续。

BACKLOG 里任何 `commit` 字段都应该是可 `git show` 验证的 SHA；指向不存在提交的条目视为
损坏，必须修正后才能使用。

## 9. 与 Architecture Gate 的关系

- 门禁测试与基线属于 `TEST_GATE.md` 的 "Architecture gate tests" 行，改门禁必须跑
  门禁自身测试 + 全量后端套件。
- 现有规则 G1/G2/G3/G6 直接复用，不在本工作流里重新实现。
- 静态检查的能力边界写在 `ARCHITECTURE_GATE.md`；本宪章不重复，也不得据此宣称
  动态导入、运行时拼接 SQL 或业务架构问题已被覆盖。
- CI 接入见 `.github/workflows/architecture-gate.yml`；**该文件尚未在真实 CI 上运行过**。
