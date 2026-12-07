---
name: independent-review
description: 由主代理完成实现与测试后，派只读 reviewer 子代理对真实 diff 做一次独立审查。当改动已完成、相关检查已真实跑过、准备交付前使用。
---

# 独立审查

## 为什么只有一个子代理

实现和测试由主代理自己做，只把**审查**这一步交出去。

多 agent 的正当理由只有三个：上下文污染、真正独立的并行任务、专业化改善工具选择。把「一个功能」的实现、测试、审查拆给不同子代理，三条都不成立——它们共享同一份上下文，还只能串行，等于花 3–10 倍 token 换三次上下文重建。

2026-11-01 之前本仓库配了 `implementer` / `tester` / `reviewer` 三段流水线，但从未真正跑通一次。三个角色里只有 `reviewer` 站得住，因为它提供的是**独立视角**，不是分担工作量。

## 什么时候派

只按 `docs/REVIEW_POLICY.md` §2。

派工消息里给四样：

- 审查范围：分支 / commit、`git diff` 范围，以及 Root 写到 `.logs/` 的 diff 或快照路径
- 行为合同：这次要满足的可观察行为与不变量
- 已真实执行过的命令与结果（含经验性验证的证据路径）
- 明确要求：只判「会不会破坏本次行为合同或重要不变量」，不重新设计系统；没有可行触发路径的猜测归 `DISMISSED`

同一批次不重复派：修复只落在审查点名的位置时，重跑失败验证与相关回归即可。

## 交付与判读

`reviewer` 只读，每条意见带 `文件:行号` + 触发条件 + 级别。只读由 Pi 启动时的工具名单强制执行，不只靠角色文案。

**报告是输入，不是事实。** 逐条自己核验：阻断项要么能复现，要么能指出确定的反例；否则退回让它补证据，或者自己判定不成立。不要因为写着「阻断」就直接照改。

## 派工方式（当前工具链）

使用现有 Pi 工具名单建立只读审查进程：

```bash
hc run --bg --name review --cwd <repo> pi -p --no-approve \
  --tools read,grep,find,ls --no-extensions --no-mcp "<契约>"
```

WSL 调用 Windows Herdr Core 时使用 `hc.exe --on wsl run`。不要用 pstack `readonly` 代替该 profile；它只排除 `edit`/`write`，仍保留 `bash`。

Root 已运行测试并把真实输出交给 reviewer。reviewer 不运行测试、不加载扩展或 MCP、不接触 provider 凭据。Root 同时把 diff 或完整快照写到 `.logs/` 并传入路径；reviewer 只用读取工具查看。派工后用 `hc read <t>`（Windows 侧 `hc.exe read <t>`；另一个机器的终端用 `hc ls --all` 里的机器前缀地址，如 `hc.exe read wsl/t1yy`）核对实际工具与行为。`--on` 只属于 `run`/`exec`/`file`，`hc.exe --on wsl read` 是 usage error。

**看不到它真的在审（只有回声、空屏、报错或压根没起来）就停，报 `BLOCKED`——不许自己单干却宣称审查已完成。**

## 边界

- 子代理**不提交、不推送、不合并、不发布**，也不改 issue 正文。
- 审查期间不要同时起真实桌面端：本机 8010/5173/3199 是固定验收端口，验收任务必须独占。
- 共享检出里 `node_modules` / `backend/.venv` 只有一份，重装会破坏其他会话正在用的环境。
