---
name: zhifan-change-verification
description: Worker 完成修改、准备提交或交付前使用。按改动面选路径：能实际驱动软件的先用真实运行证明行为（Launch/Doctor/Drive/Evidence/Cleanup），再跑机械门禁，最后做机器查不出的架构自检；高风险改动另做性质检查。按固定格式报告真实结果，不把未执行的验证写成通过。
---

# 交付前验证

四段：**定面 → 实际驱动 → 机械检查 → 架构自检**。第二段是默认证据来源；第三段保证没越过硬约束；
第四段查前两段看不见的东西。政策来源：`docs/REVIEW_POLICY.md`。

## 1. 判定改动面与风险

按实际 diff 归类，按 `docs/TEST_GATE.md` 选最低验证；再按风险定审查动作：

| 风险 | 典型改动 | 审查动作 |
| --- | --- | --- |
| 低 | 文案、纯移动、注释、类型标注 | 不派审查；门禁 + 相关测试 + 自己逐行读 diff |
| 中 | 模块内功能、新只读接口、页面行为 | 默认不派；经验性验证 + 自检 |
| 高 | 权限、数据一致性、事务、状态机、文件副作用、IPC、安全边界、迁移 | 必须派一次风险聚焦审查（优先 `architecture-auditor`） |

不确定就按更高一级走。

## 2. 实际驱动软件（默认证据）

**测试通过不等于功能可用。** 能跑起来的改动都要走一遍：Launch → Doctor → Drive → Evidence → Cleanup。

| 改动面 | 驱动方式 | 入口 |
| --- | --- | --- |
| 后端行为 | 真实 `uvicorn` + 空数据目录 + 公开 HTTP 接口 | `bash scripts/verify-backend-flow.sh` |
| 前端行为 | 浏览器自动化驱动真实页面与路由 | `frontend` 的 Playwright；用可见元素与真实路由 |
| Windows 桌面 | 真实 EXE + 真实 WebView2 | `windows-tauri-acceptance` skill（本仓外） |

五段各做到什么：

- **Launch**：从空数据目录到**可用**（`/health` 返回 ok 不算完，还要能真正完成一次业务操作）。
- **Doctor**：任何异常先做只读检查——进程、端口归属、健康响应、版本。
- **Drive**：走用户真实路径（上传 → 单元 → 阅读 → 刷新恢复），不用内部函数或测试专用端点。
- **Evidence**：同时记动作与结果状态；核对副作用（库里的行、磁盘上的文件），不只截图。
- **Cleanup**：只结束本次启动的进程与本次创建的数据；证据保留在脚本打印的位置。

边界：

- 数据库、文件系统、HTTP 契约、进程生命周期**不得 mock** 后宣称验证通过；只有已被生产代码隔离的
  外部系统（LLM Provider）可以用无 Key 或替代实现。
- Linux 上不能做 Windows 原生桌面验收：标 `NOT RUN` 并写原因，**不允许**用浏览器测试代替。
- 一次只驱动一个实例；8010 / 5173 / 3199 留给验收任务。

## 3. 机械检查

```bash
bash scripts/backend-python.sh -m pytest \
  tests/test_architecture_gate_imports.py \
  tests/test_architecture_gate_review_sql.py \
  tests/test_architecture_gate_sqlite.py \
  tests/test_architecture_gate_frontend.py
bash scripts/backend-python.sh -m pytest            # 按风险决定是否全量
(cd frontend && npm test && npm run lint && npm run build)
(cd frontend/src-tauri && cargo test)
```

只用 `backend/.venv`；环境缺失报 `BLOCKED`，不换解释器、不装依赖。改到门禁规则或其基线时，
按 `TEST_GATE.md` 额外跑全量。门禁语义与边界见 `docs/ARCHITECTURE_GATE.md`。

## 4. 高风险改动的性质检查

只有四条同时成立才做：有明确的高价值不变量；普通测试难以穷举（顺序、并发、重试、超时、崩溃恢复）；
能复用现有测试与状态模型；一条命令能在 CI 时间尺度内重跑。

候选：ReviewTask 状态转移、SQLite 并发事务与重试、幂等性、IPC 取消、Rust/Python 进程生命周期。

要求：**必须见过它失败**（在故意破坏的变体上跑一次）；报告写清性质、被验证的代码或模型、假设与边界、
可执行命令、未覆盖项、同步方式。模型检查通过 ≠ 整个程序的数学证明。

规则与现状见 `docs/REVIEW_POLICY.md §5`；本仓目前没有专门的形式化工具，能复用普通测试与
`backend/tests/` 的状态模型。

## 5. 架构自检（机器查不出）

逐条回答，答不上来就是没做完：

1. **有没有绕开已有的状态所有者？** 写入是否并入了既有入口、是否在同一事务内先校验当前状态
   （判定标准见 `docs/ARCHITECTURE_CONTRACT.md §4.6.1`——写入口多本身不是缺陷）。
2. **有没有在 API 层开了不该开的事务？** API 层不应直连 `app.storage`、不写 SQL、不自持事务
   （`§3`）；登记例外与未清偿债务见 `§4.1`、`§4.2`，都不许复制。
3. **有没有复制已有业务规则？** ReviewTask 决策、资料身份判定、队列文案、只读连接、HTTP/桌面入口
   是否被复制成第二份（`§5`）。
4. **有没有跨到不相关领域？** 超出声明范围时，是否写清所有者、公共接口、受影响的持久化/API 形状（`§7`）。
5. **跨资源副作用顺序对不对？** SQLite + 文件是否「先 staging → 原子命名 → 再提交库，失败清理
   已命名产物」；没有复制 reprocess 的现状顺序（`§4.3`、`§6`）。
6. **门禁基线有没有被放宽？** 新增基线条目必须有评审理由；G10 的 14 条只许收缩。

只写 `diff` 能支撑的事实；不确定的写「待确认」。

## 6. 报告

固定五项，缺一项视为未完成：

1. **行为合同**：本次要满足的可观察行为（一行到五行）。
2. **实际执行的命令**：逐条可复制。
3. **输出摘要**：用例数、失败用例名、门禁违规数；经验性验证的文档 ID、单元数、行数等关键证据。
4. **每条结论**：`PASS` / `FAIL` / `BLOCKED` / `NOT RUN`（`NOT RUN` 必须写原因）。
5. **未验证项与残留风险**，以及第 5 节六问的逐条回答。

不要把 lint、类型检查、门禁能判定的事再做一遍人工判断；也不要因为测试绿了跳过第 2 节。
