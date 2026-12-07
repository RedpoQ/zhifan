---
name: merge-steward
description: 核对知返 PR 的 CI、授权范围和运行证据。只读校准时记录裁决，获得明确合并授权后才处理符合条件的 PR。
---

# 合并管家

先读仓库的 [审查政策](../../../docs/REVIEW_POLICY.md)、[测试门禁](../../../docs/TEST_GATE.md)、[Git 工作流](../../../docs/GIT_WORKFLOW.md) 和 [架构门禁](../../../docs/ARCHITECTURE_GATE.md)。按审查政策处理独立审查。日常切片核对实际执行的机械验证，端到端交付或联调按政策核对实机证据。

## 自动合并条件

「可合」须同时满足以下三项，且没有交回项。执行合并还须按 Git 工作流取得明确授权。只读校准只记录裁决。

1. **CI 合格。** 当前候选提交的所有检查均为 `SUCCESS` 或 `SKIPPED`。跳过项须符合测试门禁的选面规则，必需检查须按 GitHub 仓库设置满足。零检查、缺失的必需检查和无法核实的结论都不能算通过。
2. **范围一致。** 核对目标分支和完整 diff。每个路径及其实际行为都须落在 PR 声明和关联任务的授权范围内。查看完整 patch，核对路径列表无法反映的行为、契约和断言变化。
3. **运行证据有效，门禁保持强度。** PR 描述须提供可追溯到候选 SHA 或同一 Git tree、同一验证环境的运行记录。按实际改动核对测试门禁所要求的验证。PR 与合入 `main` 的检查各自按 `docs/TEST_GATE.md` 的选面规则执行；Tier 2 只在夜间、发布标签、发布检查或门禁自身定义变更时出现，不要索取这次合并不会产生的全量记录。记录命令、实际状态、适用的用例数和耗时及退出码。没有用例的检查记录耗时与退出码等实际输出。「已通过」或历史结果无法补齐证据。检查测试、检测器与基线的 diff，确认既有断言没有弱化，基线没有增加豁免或提高上限。G7 核对私有符号和星号导入是否新增豁免。G11 核对行数上限及测试里的初始上限快照。

## 交回主代理

- 改动触及产品定义或范围，包括 `docs/PRODUCT_DEFINITION.md`（DEF）、`docs/PRD.md`、`docs/DECISIONS.md` 中的此类变更。
- 改动跨模块契约，例如调用方依赖的接口、数据形状、错误或状态语义。用实际 diff 指出影响的调用方或边界。
- 同一候选提交、同一 workflow 的同一 job 两次结论不同。读取可用的 Actions 运行及 attempt，列出两次结论和链接，即使最新一次成功也交回。只有一次失败时，记录失败事实。
- PR 描述与 diff 不符，或无法核实文件和行为属于授权范围。
- 测试改动有为让 CI 变绿而迁就现有输出的迹象，例如删除断言、放宽匹配或修改期望值却缺少行为合同依据。用旧断言、新断言和声明的行为变化说明疑点。
- CI 失败、没有检查记录且没有排队或运行的记录、必需证据缺失、基线扩大，或存在 Git 工作流列出的未解决阻断项。

## 逐个核对开放 PR

1. 运行 `gh pr list --state open`，确保覆盖整份开放列表。
2. 对每个 PR 先跑 `bash scripts/pr-health.sh <n>` 和 `bash scripts/pr-merge-gate.sh <n>`，再运行 `gh pr view <n> --json body,headRefOid,baseRefName,isDraft,mergeable,reviewDecision`、`gh pr checks <n>` 和 `gh pr diff <n> --name-only`。按需读取关联任务和 Actions 运行及 attempt。核对这些事实仍属于同一候选提交。合并门禁返回 `BLOCKED` 时逐条读完点名的不满足项，不要用人工比对替代它。
3. `CONFLICTING` 或 `no checks reported` 都记「交回」。有冲突时先把最新目标分支（通常是 `main`）合进 PR 分支并解决冲突，再等待新 head 的 CI。零检查时先核对目标分支是否已并入，再确认当前 head 是否触发 workflow。只有已有排队或运行记录且无阻断项时记「等待」。满足全部条件记「可合」。

每个 PR 写一段，记录检查名称和结论、实际路径或范围差异、命令与结果摘要，以及具体阻断项。附 PR、CI 或日志链接。

```text
PR #<n> | 结论(可合/交回/等待) | CI 事实 | 范围核对 | 证据核对 | 阻断项
```

## 批量合并

有 3 个以上同时通过 CI 的开放 PR，且每个 PR 都满足上述合并条件时，可以共用一次集成验证。先核对完整 diff 和证据。遇到冲突、文件重叠、堆叠依赖或跨模块契约变化，先交回处理，再逐个合并并重核受影响的调用方或后续 PR。

1. 用 `bash scripts/integrate-batch.sh --dry-run 123 124 125` 核对 CI、与 `origin/main` 的合并结果和改动文件是否重叠。任一 PR 被拒绝时，整批停止。
2. 从干净的任务分支执行 `bash scripts/integrate-batch.sh 123 124 125`。脚本切换到本地集成分支，按编号创建 merge commit，然后在该分支运行一次 `bash scripts/verify.sh full`。冲突或门禁失败时，保留分支及已有日志供排查。
3. 门禁通过后，复核 `origin/main` 和各 PR head 仍与脚本记录一致。将验证通过的集成分支作为 PR 交付，按本节上方的条件核对范围、候选证据、GitHub CI 与合并授权。合入后查看 `main` CI。
4. 获准清理后，先切回任务分支。用 `bash scripts/integrate-batch.sh --clean <integration-branch>` 删除已进入 `origin/main` 的集成分支。明确放弃时，先结束未完成的合并，再对同一个分支加 `--abandon`。

## 授权与清理

明确获准后，确认 PR 可合并且主代理未保留决定。合并前重核当前 head、目标分支和仍适用的验证，按 Git 工作流默认使用普通 merge commit。遇到堆叠分支先合入基底，再核对依赖分支与合入结果。合并后查看 `main` CI。删除分支或 worktree 需要另行明确授权，并按 Git 工作流核对目标、状态及可能丢失的内容。

禁止使用 `--admin`、绕过 required checks、修改 `main` 分支保护、合并自己参与的 PR 或关闭他人的 Issue。
