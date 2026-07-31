# AGENTS.md

## 执行标识

- 执行者必须在任务说明、提交或 PR 中标明：`codex`、`claude`、`mimo` 或 `human`。
- 每次工作必须标明修改范围：`docs`、`frontend`、`backend`、`tests`、`config` 或 `design`。
- 必须记录实际执行过的验证命令及其结果；不得把计划、推测或历史结果写成当前验证。

## 产品定位与边界

知返是**本地优先的个人主动学习工作台**，不是通用 RAG Chat 或资料摘要工具。它把已有学习资料整理成清晰、可追溯的学习单元，并通过理解、主动训练和复习行动帮助用户真正掌握。

核心循环固定为：

```text
组织 → 理解 → 训练 → 复习
```

AI 是可选增强，不是基础模式或基础学习流程的前提。任何新增能力都必须说明它如何直接改善核心循环；未经明确授权，不接入 OCR、多文档主路径、向量检索、通用 RAG Chat、复杂 FSRS、云同步、账号、团队或会员能力。

## Canonical 文档职责与冲突处理

| 文档 | Canonical 职责 |
| --- | --- |
| `docs/PRODUCT_CHARTER.md` | 长期产品定位、用户、原则、核心循环和长期边界 |
| `docs/PRD.md` | 当前产品流程、页面职责、需求、Near-Term 与产品风险 |
| `docs/CURRENT_PRODUCT_SCOPE.md` | 已实现代码能力、发布边界和已知缺口 |
| `docs/DECISIONS.md` | 已作出的产品或技术决策及其历史上下文 |
| `docs/TEST_GATE.md` | 按改动类型执行的测试门禁和阻断条件 |
| `docs/DEVELOPMENT_LOOP.md` | Agent 开发与审查流程门禁 |
| `docs/ACTIVE_DEVELOPMENT_ROADMAP.md` | 当前阶段顺序与阶段状态 |

实现、产品、治理文档相互冲突时，先停止扩展并报告冲突：代码事实以可复现实现、持久化数据和实际测试为准；产品目标以 Charter 和 PRD 为准；发布与测试门禁以 Current Product Scope 和 Test Gate 为准；流程门禁以 Development Loop 为准。不得用计划覆盖事实，也不得把历史决策解释为当前已完成能力。

## 单一目标、范围与工作区门禁

- 一个任务只服务一个明确目标、一个明确垂直切片；先写清目标、允许文件、禁止文件、验收证据和非目标。
- 只能在任务明确授权的 worktree、仓库和分支中工作；不得改用旧目录、主工作区或未授权 worktree。
- 写入前必须核验当前路径、分支、工作树状态、`HEAD`、远端基线和相对 ahead/behind；任务指定的基线、分支、同步状态或 clean 状态任一不满足即停止写入。
- 不得用相邻功能、便利重构或“顺手修复”扩大范围。初始实现阶段可修复任务范围内直接阻断验收的问题，但必须给出证据并保持在允许文件和目标内。
- 未经明确授权，禁止 `reset`、`clean`、`stash`、`rebase`、`commit --amend`、force push，以及任何改写已有历史的操作。

## Ask → Code → Test → Fresh Reviewer

每个交付必须遵循 [`docs/DEVELOPMENT_LOOP.md`](docs/DEVELOPMENT_LOOP.md)：

1. 先完成 Baseline 和 Ask audit，确认目标、授权范围、canonical 约束与验收标准。
2. 写出最小 implementation plan，再只实现该计划需要的改动。
3. 运行与改动类型匹配的 targeted tests 和必要 regression；失败或未运行必须如实报告。
4. 先创建并保持 Draft PR，再由未参与实现或修复的 Fresh Reviewer 对最新 Head 做完整、只读审查。
5. Reviewer 修复循环只处理 confirmed findings。非 confirmed 的意见、猜测和范围外建议不得混入修复。
6. 任何修复产生新 Head 后，旧审查即失效，必须由新的 Fresh Reviewer 重新审查最新 Head 的完整差异。
7. 最新 Head 只有在 Fresh Reviewer 报告 P0/P1/P2/P3 全部为零且 PASS 时，才能锁定 Head 等待用户决定是否 Ready 或合并。

## Draft PR、Head 锁定与合并

- PR 在独立审查完成前必须保持 Draft；不得自动 Ready、合并、发布或启动下一个产品阶段。
- Head 锁定前，确认被审查的最新提交与远端 PR 分支完全一致；锁定后不得再写入该分支。
- 合并只能在用户明确决定后进行，并使用普通 merge commit；不得使用 squash、rebase merge 或任何历史改写方式。
- 合并前再次确认锁定的最新 Head、审查结论和目标分支状态；任一不一致即回到审查流程。

## 真实状态与可验证交互

- 用户可见业务状态必须来自持久化数据或可验证事实，并能说明其来源。
- 禁止假按钮、假搜索、假指标、演示数据冒充真实结果，以及只在本地 UI 显示成功却未完成真实写入或操作的状态。
- 禁止虚构测试、浏览器验证、构建、发布、审查或合并结果。未运行的验证必须明确标为未运行。

## 公开仓库卫生

- 不提交凭据、访问材料、个人资料、机器专属绝对路径、私有恢复位置、日志、缓存、构建生成物或截图中的敏感内容。
- 公开文档不得包含内部模型路由、订阅或额度信息、当前会话编排、临时任务提交标识或私人路径。
- 提交前检查新增与修改内容，确保不把本机配置、调试输出或生成物带入仓库。

## 近期路线与非目标

Near-Term 严格只有四项：

1. P0：复习任务可执行；
2. P0：复习后再次验证；
3. P1：学习单元可读；
4. P1：无 Key 基础模式产品化。

Future 方向必须单独立项和证明价值；它们不是版本或交付承诺。Non-Goal 包括通用 RAG Chat、向量数据库作为当前必需能力、完整知识图谱或通用 Wiki 编辑器、云端多人协作、团队知识库、账号同步，以及通用 Agent 平台。不得把 Future 或 Non-Goal 写成已完成或自动纳入近期范围。
