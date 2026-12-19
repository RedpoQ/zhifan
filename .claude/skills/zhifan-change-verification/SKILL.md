---
name: zhifan-change-verification
description: Worker 完成修改、准备提交或交付前使用。先用 verify.sh 的 changed 计划确定 TEST_GATE 范围，再执行验证；端到端与验收任务按需驱动真实软件，最后做架构自检并报告真实结果。
---

# 交付前验证

四段：**定面 → 按需实机 → 机械检查 → 架构自检**。第三段保证没越过硬约束；
第四段查前两段看不见的东西。政策来源：`docs/REVIEW_POLICY.md`。

## 1. 判定改动面与风险

按实际 diff 归类，先用 `scripts/verify.sh changed --base <base> --dry-run` 查看
`docs/TEST_GATE.md` 选出的验证范围，再去掉 `--dry-run` 执行。`<base>` 要用已 fetch 的 `origin/main`：
planner 报 `base is not an ancestor of HEAD` 并 `fallback=true` 时范围已经扩到 full，那行输出不能
当作选面结论，先 `git fetch origin` 再确认祖先关系。本地复验用
`bash scripts/verify.sh --reuse-local changed --base <base>`。升到全量时用
`bash scripts/verify.sh --reuse-local full`，日志会指向复用的原始记录，缺少匹配证据的阶段会实际运行。
不要手工缩小验证范围；无法确认影响面时让 planner 扩到 full。是否派独立审查只看
`docs/REVIEW_POLICY.md` §2（默认不派，按需触发）。

### 1.1 组件契约改动的补漏步骤

`scripts/plan-verification.py` 已从 diff 新增/删除的行提取旧/新 `data-testid`、`aria-label`、
非标准 `role` 字面量和导出声明名，并把包含这些标识符的前端测试并入 `frontend_tests`
（同时保留按模块 stem 的 companion test 选择）。先跑
`bash scripts/verify.sh changed --base <base> --dry-run`，核对 `frontend_tests` 覆盖了 diff 里的标识符。

planner 看不到的两类仍需人工补：

- DOM 顺序移动而没有单一标识符时，列出被移动节点及相邻节点的 testid、可访问名或 role；
- 可见文案改动（没有标识符）按文案做固定字符串搜索：

  ```bash
  rg -l -F -e '旧文案' -e '新文案' frontend/src --glob '*test*.{ts,tsx}' | sort -u
  ```

把命中文件与 dry-run 选中集合合并；只有 planner 漏选时才用 `--test` 显式补回，已选中的文件不要删。
合并后超过 30 个测试文件时按 `docs/TEST_GATE.md` 跑 full frontend。零命中不是安全证明：没有命中时
还要核对按组件名导入、渲染或复用的测试；无法界定就扩到 full。

## 2. 实际驱动软件（按需证据）

**测试通过不等于功能可用，但日常切片不强制实机驱动。** 只有端到端交付、联调或
验收任务按 `docs/REVIEW_POLICY.md` §1 运行真实软件自检。

| 改动面 | 驱动方式 |
| --- | --- |
| 后端行为 | 真实 `uvicorn` + 空数据目录 + 公开 HTTP 接口 |
| 前端行为 | 浏览器自动化驱动真实页面与路由 |
| Windows 桌面 | 真实 EXE + 真实 WebView2（纯 Linux 主机走 `bash scripts/verify-windows-vm.sh --doctor` / `--journey smoke|business|acceptance`） |

纯 Linux 主机的 Windows 验收边界：`smoke` 证明发布态无 automation socket 的真实窗口；`business` 证明 e2e 宿主 + WebView2 + IPC 导入/笔记 + 重启恢复；`acceptance` 在 VM 固定驱动中覆盖 18 项确定性验收；W3 人工发布清单另在修复后候选 `440908d9` 增量验证：W3-1 安装/卸载 PASS、W3-2 正式首次启动 PASS（无可见控制台窗口）、W3-3 便携 Python/DSH 与缺运行时按名失败 PASS（release 不回落 PATH）、W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`（`docs/DESKTOP_VERIFICATION.md` §4.3）。VM 生命周期、共享目录与证据路径见 `.claude/skills/verify-zhifan-desktop/SKILL.md` §4 与 `docs/DESKTOP_VERIFICATION.md` §4.2。Linux 原生 MyGo 窗口只证明开发态 WebKitGTK 历史回读。

入口与证据要求：

- **Launch**：从空数据目录到**可用**（`/health` 返回 ok 不算完，还要能真正完成一次业务操作）。
- **Doctor**：任何异常先做只读检查——进程、端口归属、健康响应、版本。
- **Drive**：走用户真实路径（上传 → 单元 → 阅读 → 刷新恢复），不用内部函数或测试专用端点。
- **Evidence**：同时记动作与结果状态；核对副作用（库里的行、磁盘上的文件），不只截图。
- **Cleanup**：只结束本次启动的进程与本次创建的数据；证据保留在脚本打印的位置。

边界：

- 数据库、文件系统、HTTP 契约、进程生命周期**不得 mock** 后宣称验证通过；只有已被生产代码隔离的
  外部系统（LLM Provider）可以用无 Key 或替代实现。
- Linux 上能用 Omarchy Windows VM 做 `smoke` / `business` / `acceptance` 的真实 Windows 验收；W3 发布清单另验（修复后候选 `440908d9`：W3-1/W3-2/W3-3 PASS、W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`），**不允许**用 Linux 浏览器或 dev 窗口代替。
- 一次只驱动一个实例；8010 / 5173 / 3199 留给验收任务。

## 3. 机械检查

命令和升级规则只在 `docs/TEST_GATE.md`。执行时守三条约束：

- 只用 `backend/.venv`；环境缺失报 `BLOCKED`，不换解释器、不装依赖；
- 架构门禁在定向 pytest 中只收集一次；全量 pytest 已包含门禁，不再单独重跑；
- 改到验证规则、planner 或门禁基线时，按 `TEST_GATE.md` 升级到 full。

门禁必须在**提交之后**跑，而且证据要绑在最终那棵树上：

```bash
bash scripts/verify.sh changed --base origin/main
grep -m1 '^head_tree=' "$(ls -t .logs/verify/changed-*.log | head -1)"
git rev-parse 'HEAD^{tree}'
```

两个值必须相同。提交后又改了文件、或用 `--amend` 改写了树，旧日志就作废，重跑。对不上的证据
等同于没跑：它验的是另一棵树，而你要合入的是这一棵。这是最容易重复犯的一条——先跑门禁、
后补一个提交，看起来全绿，实际没有任何一行是针对待合入代码的。

门禁语义与边界见 `docs/ARCHITECTURE_GATE.md`。

## 4. 高风险改动的性质检查

只有四条同时成立才做：有明确的高价值不变量；普通测试难以穷举（顺序、并发、重试、超时、崩溃恢复）；
能复用现有测试与状态模型；一条命令能在 CI 时间尺度内重跑。

候选：ReviewTask 状态转移、SQLite 并发事务与重试、幂等性、IPC 取消、Rust/Python 进程生命周期。

要求：**必须见过它失败**（在故意破坏的变体上跑一次）；报告写清性质、被验证的代码或模型、假设与边界、
可执行命令、未覆盖项、同步方式。模型检查通过 ≠ 整个程序的数学证明。

旧 `docs/REVIEW_POLICY.md` 的 §5（V1 Phase D）已随 V2 退出。本仓没有强制的形式化门禁，默认能复用普通测试与
`backend/tests/` 的状态模型；需要时可用外部 TLA+ / Lean 工具（例如 pstack 的 `statechart`），但那是可选路径，不是交付条件。

## 5. 架构自检（机器查不出）

按 `docs/ARCHITECTURE_CONTRACT.md` 的对应章节检查实际 diff：

1. 状态所有者与写入口（§2、§4.6.1）。
2. API 边界与登记例外（§3、§4.1、§4.2）。
3. 业务规则复用（§5）。
4. 跨领域影响（§7）。
5. 跨资源副作用顺序（§4.3、§6）。
6. 门禁基线（`docs/ARCHITECTURE_GATE.md`）。

只写 `diff` 能支撑的事实；不确定的写「待确认」。不在这里复制合同规则。

## 6. 报告

固定五项，缺一项视为未完成：

1. **行为合同**：本次要满足的可观察行为（一行到五行）。
2. **实际执行的命令**：逐条可复制。
3. **输出摘要**：dry-run 选择结果、用例数、失败用例名、门禁违规数、耗时；
   经验性验证的文档 ID、单元数、行数等关键证据。
4. **每条结论**：`PASS` / `FAIL` / `BLOCKED` / `NOT RUN`（`NOT RUN` 必须写原因）。
5. **未验证项与残留风险**，以及第 5 节六项检查逐条引用合同后的结论。

不要把 lint、类型检查、门禁能判定的事再做一遍人工判断；第 2 节被触发时，也不要因为测试绿了跳过实机证据。
