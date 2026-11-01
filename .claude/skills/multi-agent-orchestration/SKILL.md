---
name: multi-agent-orchestration
description: 在本仓库按 implementer → tester → reviewer 流水线派发子代理完成任务，并验证角色与模型路由真的生效。当任务足够大、需要独立实现与独立审查分离时使用。
---

# 多 agent 编排

## 角色

定义在 `.claude/agents/`，分工写进 `AGENTS.md` 的 `## Multi-agent workflow`：

| 角色 | 档位别名 | 权限 |
|---|---|---|
| `implementer` | `haiku` | Read/Write/Edit/Glob/Grep/Bash，只改派工范围内文件 |
| `tester` | `haiku` | 同上，写入仅限测试文件 |
| `reviewer` | `sonnet` | **只读**（Read/Grep/Glob/Bash），输出 `文件:行号` + 触发条件 |

用档位别名而不是显式 model id：别名由 Magpie 的 `claude-desktop.tiers.json` 映射到具体模型，换模型只改那张表、不动角色文件。

**不要在文档里写死"实际落到哪个模型"。** 那张映射表一天之内改过三次，写下来必然过时。要确认当下跑的是什么，去看 `usage.jsonl` 的 `served`，判据见下一节。

## 流水线

```
主代理读需求与代码 → 定方案 → implementer 实现 → tester 补测试 → reviewer 只读审查
   → 主代理逐条判断意见是否成立 → 汇总证据 → 报告
```

主代理**必须自己核验**：直接看 `git diff`、自己跑一遍关键命令。子代理的报告是输入，不是事实。

## 关键坑：工作目录决定角色能否加载

`.claude/agents/` 是**项目级**配置，只有会话在该项目目录启动时才会加载。若会话启动在上级目录（例如 `D:\WorkSpace`），探针会报：

```
Agent type 'implementer' not found. Available agents: claude, claude-code-guide,
Explore, general-purpose, Plan, statusline-setup
```

中途 `cd` 到项目目录**不会**刷新 agent 注册表。检查顺序：

1. 先 `pwd` 确认启动目录就是项目根；
2. 再派一个「只回复 OK」的探针角色；
3. 探针失败就停，不要退回自己单干冒充编排成功。

**在第二台机器上同样成立。** 项目级意味着这些文件必须真的**存在于那台机器的检出里**：omarchy 上的副本如果停在 `.claude/` 尚未提交的旧版本，角色和 skill 一样加载不到。所以跨机器时先确认两件事——检出已 `git pull` 到包含 `.claude/` 的提交，且会话根目录就是仓库根。

## 验证模型路由（不要凭配置宣称生效）

配置写对 ≠ 实际按该模型运行。判定方法：派工后查本地路由记录里那次调用的 `served` 字段。

```bash
tail -40 ~/.config/magpie/usage.jsonl | grep -oE '"req":"[^"]*"|"served":"[^"]*"'
```

- `served` 与期望模型一致才算生效；
- **判据只能用 `served`，不要用 `req`**：子代理请求里的 `req` 记的是档位解析后的模型 id（如 `codex/gpt-6-luna`），不是角色文件里写的别名（`sonnet`），所以 `grep '"req":"sonnet"'` 永远是 0 条。主对话的 `req` 才是别名（`claude-sonnet-5`），两种流量语义不同；
- 还要看 routing 里有没有改写对象：出现 `"subagent":{"asked":…,"to":…}` 说明请求被 `subagent_model` 这个全局设置覆盖了——`asked` 是角色文件声明的，`to` 才是实际用的。2026-10-31 就踩过：reviewer 声明 v4-pro，被改写成 v4.1-flash，跑了 24 次全都是 flash；
- 清空 `subagent_model` 后该对象会消失，子代理按请求原样派发，此时才能按角色区分模型。

路由本身可用单独探测，不涉及业务代码：

```bash
curl -s -X POST http://127.0.0.1:3425/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"opencode-go/deepseek-v4-pro","messages":[{"role":"user","content":"ping"}],"max_tokens":8}'
```

响应里的 `model` 字段是实际服务的模型，`opencode.billing_source: "go"` 表示走 OpenCode Go 通道而非回退。

## 边界

- 子代理**不提交、不推送、不合并、不发布**，也不改 issue 正文。
- 并行受限于端口：本机 8010/5173/3199 是固定验收端口，任何要起真实桌面端的任务必须独占。
- 共享检出里 `node_modules` / `backend/.venv` 只有一份，多个 agent 同时安装会互相破坏。
