# DEVELOPMENT LOOP

## 目的

本流程把每次知返开发限制为可审计的单一目标，确保实现、测试、审查和合并都基于最新可验证事实。它适用于代码、文档、测试、配置和设计改动；具体产品边界仍以 canonical 产品文档为准。

## 必经流程

```text
Baseline
→ Ask audit
→ implementation plan
→ Code
→ targeted tests
→ regression
→ Draft PR
→ Fresh Reviewer
→ confirmed fixes
→ Fresh Reviewer
→ all-zero PASS
→ lock Head
→ normal merge commit
```

任何一步未满足、证据缺失或范围失控，必须停止并回到需要补足的步骤；不得用口头保证跳过门禁。

## 各步骤的最低要求

### 1. Baseline

确认任务授权的 worktree、仓库、分支和远端目标；核验工作树 clean、任务指定的基线、当前 `HEAD`、远端基线与 ahead/behind。基线不一致时不得写入。

### 2. Ask audit

记录单一任务目标、允许与禁止的文件范围、验收标准、风险和非目标。阅读关联的 canonical 文档与真实实现，先指出事实与文档的差异，再决定最小改动。

### 3. Implementation plan

把目标拆成最小可验证步骤，并为每步指定证据。计划不授权相邻功能、无关重构或 Future 工作。

### 4. Code

只修改已授权范围内、直接实现目标所需的内容。用户可见状态必须有持久化或可验证事实支持；不得引入假成功、假交互或演示数据冒充真实结果。

### 5. Targeted tests

按修改类型执行最贴近改动的测试或文档检查，并保存命令、结果和未覆盖边界。不得声称未运行的测试、构建、浏览器验证或发布验证。

### 6. Regression

执行 `docs/TEST_GATE.md` 所要求且与改动相关的回归门禁。若环境或范围使某项不适用，说明原因；若该项必须执行但无法执行，结果为 BLOCKED。

### 7. Draft PR

在完整自审、范围检查和验证完成后，创建 Draft PR。PR 说明目标、范围、验证事实、未运行项目和非目标；在 all-zero PASS 前始终保持 Draft。

### 8. Fresh Reviewer

Fresh Reviewer 必须未参与该 Head 的实现和修复，并以只读方式完整审查最新 Head 相对目标分支的全部变更文件。审查开始前必须确认远端 PR Head 等于待审查 Head；不一致时审查无效。

### 9. Confirmed fixes

只修复 Reviewer 已确认、可复现或有明确证据的 findings。初始实现阶段的直接验收阻断可在任务范围内处理，但 Reviewer 修复循环不得混入未经确认的建议、相邻功能或重构。

### 10. Fresh Reviewer（重新审查）

任何 confirmed fix 形成新 Head 后，必须换一名未参与该 Head 实现或修复的 Fresh Reviewer，重新审查最新 Head 的完整差异。上一轮 PASS 不可迁移到新 Head。

### 11. All-zero PASS

仅当 Fresh Reviewer 对最新 Head 给出 P0、P1、P2、P3 均为零的 PASS，且所有变更文件均已审查，才可进入 Head 锁定。

### 12. Lock Head

再次确认远端 PR Head 与通过审查的最新 Head 完全一致。锁定后不再写入；若发生新提交、远端变化或目标分支变化，解除锁定并重新执行所需审查。

### 13. Normal merge commit

只有用户明确批准 Ready 和合并后才可执行。合并使用普通 merge commit；合并前复核锁定 Head、审查 PASS、目标分支和 PR 状态。不得自动合并、squash、rebase merge、发布或启动下一阶段。

## Reviewer 最终输出

Reviewer 的最终输出必须包含以下字段，并说明结论基于最新 Head 的完整差异：

```text
P0: <count>
P1: <count>
P2: <count>
P3: <count>
PASS / FAIL / BLOCKED
reviewed files = N/N
unreviewed files = 0
```

只有 `P0: 0`、`P1: 0`、`P2: 0`、`P3: 0`、`PASS`、`reviewed files = N/N` 和 `unreviewed files = 0` 同时成立，才是 all-zero PASS。任何未审查文件、不可验证项、范围外变更或 Head 不一致均不得称为 PASS。

## 角色与证据

- 实现者负责目标、范围、实现、测试事实和 Draft PR。
- Fresh Reviewer 负责独立、只读、完整审查和明确分级；不实施修复。
- 用户决定是否 Ready、是否普通 merge commit，以及是否启动下一阶段。
- 每一项结论必须附可复核证据，区分当前运行证据、历史背景和未验证假设。
