---
name: zhifan-delivery
description: 交付一段改动时的三段检查：收工核对（Herdr/工作树/证据）、独立审查（只读 reviewer）、合并裁决（CI/范围/证据）。在收取子代理交付、准备 PR、派审查或处理开放 PR 时使用。
---

# 交付

一次交付只有三个动作：**收**（这棵树能不能收）、**审**（这段改动会不会给假绿）、**合**（能不能合）。
每段都给可复制的命令；判断标准只在 `docs/REVIEW_POLICY.md`、`docs/TEST_GATE.md`、`docs/GIT_WORKFLOW.md`，这里不复述。

## 一、收：交付核对

```bash
scripts/agent-handoff.sh <terminal>          # 终端或 wsl/<terminal>
```

先看最后一行 `结论`。`有脏文件不能收` 时核对 `脏文件` 清单；`没有提交不能收` 时请 Owner 核对交付分支；
两者同时出现时先报脏文件。`可以收` 表示工作树干净且有相对本地 `main` 的提交。

接着核对四样：`终端` 行的 `state`/`status`、`HEAD`、`tree`、`最近验证日志`。
最新日志按修改时间选择，复用前确认它覆盖交付的 tree（`head_tree=` 等于 `git rev-parse 'HEAD^{tree}'`）。
证据复用规则见 `docs/GIT_WORKFLOW.md#evidence-reuse`。

开 PR 描述用 `scripts/pr-body.sh <type> <issue>`，在候选 worktree 里执行：先核对 `候选范围` 两端、
`提交列表`、`Diff 统计`，再填改动意图、`验证证据`（命令/用例数/耗时/退出码/日志路径）、`已知缺口`、
`需要主代理决策的事`（没有就写「无」）。

派发前查已有实现用 `scripts/task-brief.sh --issue <N> <paths...>`：主线提交、未合入候选、Issue 关联 PR
（`gh pr list --state all --search "<N> in:title,body"`）。候选有重叠时，把可沿用的代码与剩余行为写进任务包。

## 二、审：独立审查

按 `docs/REVIEW_POLICY.md` §2 决定是否需要独立审查。常规自审由当前代理核对需求和代码规范。通用技能的两条检查线不增加审查人数。

自动派发用本机 `zf-dispatch` 管理并发、模型白名单和 Issue 认领。下例在任务 worktree 执行，`ISSUE` 为编号，`TASK` 为包含证据路径的完整任务包。只读能力由 Pi 启动参数限制，不依赖角色文案。

```bash
model=$(jq -er '[.layers.L1.models[] | select(.state=="available")][0].id' ~/.pi/agent/model-allowlist.json) || exit 1
zf-dispatch --repo "$PWD" --issue "${ISSUE:?}" --kind review:1 --role review \
  --model "$model" --effort high --name "review-$ISSUE-$$" -- \
  pi --model "$model" --thinking high \
  --tools read,grep,find,ls --no-extensions --no-mcp "${TASK:?}"
```

人工操作前用 `hc templates --json` 检查本机模板与工具限制。收取用 `hc read <terminal>`，复核实际输出与候选提交。

**看不到它真的在审（只有回声、空屏、报错或压根没起来）就停，报 `BLOCKED`——不许自己单干却宣称审查已完成。**

纯 Linux 主机下 Herdr 全在本机运行，用 `hc read` / `hc wait <terminal>` 收取（无 `hc.exe` 或 `wsl/` 前缀）。
WSL 调 Windows Core 时才用 `hc.exe --on wsl run ...`；`--on` 只属于 `run`/`exec`/`file`，
`hc.exe --on wsl read` 是 usage error（另一个机器的终端用 `hc ls --all` 里的 `machine/t7` 地址）。

派工消息里给四样：审查范围（分支/commit + `.logs/` 里 diff 或快照路径）、行为合同、已真实执行的命令与结果
（含证据路径）、明确要求（只判会不会破坏合同或重要不变量，没有可行触发路径的猜测归 `DISMISSED`）。

**报告是输入，不是事实。** 逐条自核：阻断项要么能复现，要么能指出确定的反例；否则退回补证据或判不成立。

边界：子代理不提交、不推送、不合并、不改 Issue；审查期间不起真实桌面端（8010/5173/3199 独占）；
共享 `backend/.venv` / `frontend/node_modules` 只有一份，缺了报 `BLOCKED` 不要装。

## 三、合：合并裁决

「可合」须同时满足三项且无交回项；执行合并还要按 `docs/GIT_WORKFLOW.md` 取得明确授权，
默认普通 merge commit，禁止 `--admin`、绕过 required checks、改分支保护、合并自己参与的 PR、关闭他人 Issue。

1. **CI 合格**：当前候选的全部检查 `SUCCESS` 或 `SKIPPED`。跳过项须符合测试门禁选面规则；
   零检查、缺失必需检查、无法核实的结论都不算通过。
2. **范围一致**：核对目标分支与完整 diff，每个路径及其实际行为都落在声明与授权内。
   看完整 patch，路径列表看不到契约与断言变化。
3. **证据有效、门禁未弱化**：运行记录可追溯到候选 SHA/同一 tree/同一环境；按 `docs/TEST_GATE.md` 的选面规则
   核对改动面所需验证；记录命令、实际状态、用例数、耗时、退出码。检查测试、检测器与基线的 diff：
   断言没被弱化，基线没新增豁免或提高上限；G7 看私有符号与星号导入，G11 看行数上限与初始快照。

交回主代理的情形：触及产品定义或范围（DEF/PRD/DECISIONS 中此类变更）；跨模块契约变化；
同一 workflow 同一 job 两次结论不同；PR 描述与 diff 不符；测试有「为让 CI 变绿而迁就输出」的迹象
（删断言、放宽匹配、改期望值却无行为依据）；CI 失败、零检查记录、必需证据缺失、基线扩大、
或存在 Git 工作流列出的未解决阻断项。

逐个核对开放 PR：`gh pr list --state open` 覆盖整份列表；对每个 PR 先跑
`bash scripts/pr-health.sh <n>` 与 `bash scripts/pr-merge-gate.sh <n>`，再
`gh pr view <n> --json body,headRefOid,baseRefName,isDraft,mergeable,reviewDecision`、`gh pr checks <n>`、
`gh pr diff <n> --name-only`，按需读关联任务与 Actions 运行/attempt。合并门禁返回 `BLOCKED` 时逐条读完
点名项，不要用人工比对替代。`CONFLICTING` 或 `no checks reported` 记「交回」；
满足全部条件记「可合」。每个 PR 一段：

```text
PR #<n> | 结论(可合/交回/等待) | CI 事实 | 范围核对 | 证据核对 | 阻断项
```

批量（≥3 个同时通过 CI 且各自满足条件）：`bash scripts/integrate-batch.sh --dry-run 123 124 125` 核对 CI、
合并结果与文件重叠，任一拒绝即整批停止；`bash scripts/integrate-batch.sh 123 124 125` 在集成分支逐个 merge commit
后跑一次 `bash scripts/verify.sh full`；通过后复核 `origin/main` 与各 head 未漂移，再按上面三项交付。
获准清理后先回任务分支，`--clean <branch>`；明确放弃时用 `--abandon`。

合并后看 `main` CI；删除分支或 worktree 需另行明确授权。
