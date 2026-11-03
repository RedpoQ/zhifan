---
name: zhifan-change-verification
description: Worker 完成修改、准备提交或交付前使用。按改动面选 TEST_GATE 行、跑机械检查，再做一遍机器查不出的架构自检（多写者、事务越界、规则复制、跨领域、跨资源顺序），最后按固定格式报告真实结果。不用于替代独立审查。
---

# 交付前自检

分三段：**定面 → 跑机器能查的 → 查机器查不出的**。第三段是重点，测试全绿不能替代它。

## 1. 判定改动面

按实际 diff 归类，再按 `docs/TEST_GATE.md` 选行：

| 你动了什么 | 最低验证 |
| --- | --- |
| 只有文档/注释 | `git diff --check`；核对被改动的结论与链接 |
| 局部后端行为或测试 | 相关 pytest 文件 |
| 共享后端行为、持久化、迁移、状态转换、API 契约 | 全量后端套件 |
| 前端行为/测试/配置 | `npm test` + `npm run lint` + `npm run build` |
| Rust/Tauri 或桌面启动/打包 | `cargo test`（桌面另见 TEST_GATE 的桌面验收行） |
| 跨前后端契约或完整学习流程 | 两侧门禁 + 覆盖该流程的回归 |

不确定就按更高的那一行走。

## 2. 跑机械检查

```bash
bash scripts/backend-python.sh -m pytest \
  tests/test_architecture_gate_imports.py
  tests/test_architecture_gate_review_sql.py
  tests/test_architecture_gate_sqlite.py
  tests/test_architecture_gate_frontend.py
bash scripts/backend-python.sh -m pytest            # 按风险决定是否全量
(cd frontend && npm test && npm run lint && npm run build)
(cd frontend/src-tauri && cargo test)
```

只用 `backend/.venv`；环境缺失报 `BLOCKED`，不换解释器、不装依赖。新增门禁规则或被改到基线时，
按 TEST_GATE 的行额外跑全量套件。门禁语义与边界见 `docs/ARCHITECTURE_GATE.md`。

## 3. 架构自检（只有人能查）

逐条回答，答不上来就是没做完：

1. **有没有绕开已有的状态所有者？** 你写的状态是否已有所有者；`weakness_items`/`review_tasks`/`documents` 的写入是否并入了
   既有入口、是否仍在同一事务内先校验当前状态（判定标准见 `docs/ARCHITECTURE_CONTRACT.md §4.6.1`——写入口多本身不是缺陷）。
2. **有没有在 API 层或服务层开了不该开的事务？** API 层不应直连 `app.storage`、不写 SQL、不自持事务
   （`docs/ARCHITECTURE_CONTRACT.md §3`）；存量的登记例外与未清偿债务见 `§4.1`、`§4.2`，都不许复制。
   事务起止与回滚归属是否与 `docs/ARCHITECTURE_CONTRACT.md §6` 一致。
3. **有没有复制已有业务规则？** ReviewTask 状态决策、资料身份判定、队列文案、只读连接、HTTP/桌面入口是否被复制成第二份（`docs/ARCHITECTURE_CONTRACT.md §5`）。
4. **有没有跨到不相关领域？** 改动是否超出你声明的范围；跨领域时说明里是否写清所有者、公共接口、受影响的持久化/API 形状（`docs/ARCHITECTURE_CONTRACT.md §7`）。
5. **跨资源副作用顺序对不对？** SQLite + 文件的写入是否「先 staging → 原子命名 → 再提交库，失败清理已命名产物」；
   没有复制 reprocess 的现状顺序（`docs/ARCHITECTURE_CONTRACT.md §4.3`、`§6`）。
6. **门禁基线有没有被放宽？** 新增 `backend/tests/architecture_baseline.json` 条目必须有评审理由（`docs/ARCHITECTURE_GATE.md`）。
   G10 的 14 条是已登记的只读例外，**只许收缩**：迁移完一个模块就删掉它对应的条目。

只查 `diff` 能支撑的事实；不确定的写成「待确认」，不要写成结论。

## 4. 报告

固定四项，缺一项视为未完成：

1. 实际执行的命令（逐条，可复制）。
2. 输出摘要：通过的用例数、失败的用例名、门禁违规数。
3. 每条命令的结论：`PASS` / `FAIL` / `BLOCKED` / `NOT RUN`（`NOT RUN` 必须写原因）。
4. 未验证项与残留风险；第 3 段的六问逐条作答。

## 边界

- 不要把 lint / typecheck / 门禁已经能判定的事再做一遍人工判断——那是重复劳动；第 3 段问的是它们**看不见**的东西。
- 不要因为「测试绿了」就跳过第 3 段；也不要因为第 3 段自检通过就宣称已通过独立审查（那由
  `.claude/skills/independent-review/SKILL.md` 负责）。
