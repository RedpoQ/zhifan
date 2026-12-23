# 业务闭环证据分层

> 状态：`ACTIVE`
> 裁决：2026-12-23，产品负责人提出并确认（[DECISIONS.md](DECISIONS.md) 同日条）。
> 唯一职责：回答「一项学习功能什么时候算业务闭环」。本文件只新增一条判定、一份逐路径记录格式
> 和一条报告纪律。产品语义看 [PRODUCT_DEFINITION.md](PRODUCT_DEFINITION.md)，验证选择与执行顺序看
> [TEST_GATE.md](TEST_GATE.md)，评测证据等级内核看 [LEARNING_EVALUATION_PROTOCOL.md](LEARNING_EVALUATION_PROTOCOL.md)。
> 上述三处的规则不在此复述。

背景：业务正确性此前只能靠产品负责人自己使用软件确认。分层证据的目的不是增加仪式，而是让
「这条学习路径成立」变成别人能复查的东西。Agent 可以生成场景、性质检查、测试数据和 trace 对比，
不能替代业务判断，也不能替代真人学习结果。

## 1. 判定

一项学习功能算「业务闭环」，只有下列四类事实各自有证据时成立：

1. **确定性业务规则**：规则有唯一所有者，且被不依赖模型、网络与端口的检查覆盖（§2 第 1–3 层）。
2. **跨模块事实一致性**：同一事实在各所有者与各只读投影上的结论一致（§2 第 3–4 层）。
3. **真实运行路径**：在真实软件上走通用户路径，证据绑定候选 SHA、环境与场景（§2 第 5–6 层）。
4. **学习结果**：学习者的表现变化有独立证据，而不是回复看起来对（§2 第 7 层）。

四条互不顶替。缺哪条就写哪条缺失，不得用另一层的 `PASS` 代替第 7 层，也不得把人工试用没发现问题
写成证据。判定结果的写法与状态词沿用 [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md) §5 末尾的定义，
其中 `VERIFIED` 缺 SHA、平台、场景之一即降级为 `INTEGRATED`。

## 2. 七层证据与唯一所有者

每层只有一个所有者。本表是索引，不是规范：规则的正文只在所有者文件里。

| 层 | 回答什么 | 唯一所有者 | 机器执行者 | 当前 |
| --- | --- | --- | --- | --- |
| 1 业务不变量 | 哪些规则永不成例 | [ARCHITECTURE_GATE.md](ARCHITECTURE_GATE.md) G1–G17；[LEARNING_FACT_OWNERSHIP_MATRIX.md](architecture/LEARNING_FACT_OWNERSHIP_MATRIX.md) 的归属、重放键与 FSRS 推进条件 | 25 个 `backend/tests/test_architecture_gate_` 开头的测试；`backend/tests/test_learning_fact_ownership_matrix.py` | 结构、依赖与状态治理类 `IMPLEMENTED`；学习语义类规则**没有登记表**，见 §5 缺口 1 |
| 2 状态转换 | 谁可以从哪个状态到哪个状态 | Agent run 见 [AGENT_RUN_LIFECYCLE.md](architecture/AGENT_RUN_LIFECYCLE.md)；学习实体（thread、Attempt、ReviewTask、release 队列）见归属矩阵 §2 各表的「何时可推进 FSRS」列 | `backend/tests/test_agent_run_state_machine.py`、`backend/tests/test_agent_run_lifecycle_properties.py` | Agent run `IMPLEMENTED`；学习实体只有文字规则，无转移表，见 §5 缺口 2 |
| 3 跨模块契约 | 同一事实由谁写、谁读、什么时候被拒绝 | [ARCHITECTURE_CONTRACT.md](ARCHITECTURE_CONTRACT.md) §4.6.1、§5、§6 | `backend/tests/test_architecture_gate_state_governance.py`（G15）与归属矩阵的重放回归 | `IMPLEMENTED` |
| 4 投影一致性 | 同一事实在各只读投影上是否得出同一结论 | 各投影契约：[LEARNING_LOOP_PRODUCT_PROJECTION_CONTRACT.md](LEARNING_LOOP_PRODUCT_PROJECTION_CONTRACT.md)、[EVIDENCE_INTERPRETATION_CONTRACT.md](EVIDENCE_INTERPRETATION_CONTRACT.md)、[EVIDENCE_AGGREGATION_CONTRACT.md](EVIDENCE_AGGREGATION_CONTRACT.md)；投影身份戳归 `backend/app/services/projection_identity.py` | `backend/tests/test_architecture_gate_learner_projection.py`、各投影的定向测试，以及三对跨投影检查：`test_projection_consistency.py`（证据账本↔声明画像）、`test_review_projection_consistency.py`（到期投影↔调度行与来源会话身份、今日队列↔三面身份）。续接目的地（`threadId` 指回拥有会话的线程）由 `test_review_sessions.py` 断言 | 单投影 `IMPLEMENTED`；三对已机检，其余仍缺，见 §5 缺口 3 |
| 5 端到端业务路径 | 用户路径在真实软件上是否走通 | [`.claude/skills/verify/features/`](../.claude/skills/verify/features/README.md) F-01–F-08 | `scripts/check_verify_skill.py` 与各张地图的 `verify_case` 驱动 | 地图里具名路径 `VERIFIED`（带 run-id）；没被地图覆盖的路径 `NOT RUN` |
| 6 真实运行环境 | 打包、平台与实际进程下是否仍成立 | [DESKTOP_VERIFICATION.md](DESKTOP_VERIFICATION.md) | `backend/tests/test_verify_desktop_cua_script.py`、`backend/tests/test_windows_portable_packaging_contract.py`、live-model 评测 workflow | 桌面 GUI 与 Windows 原生包 `NOT RUN` |
| 7 真人学习成效 | 学习者表现是否发生变化 | [LEARNING_EVALUATION_PROTOCOL.md](LEARNING_EVALUATION_PROTOCOL.md) L4 与 [experiments/learning-pilot/protocol.md](../experiments/learning-pilot/protocol.md) | `scripts/learning_pilot.py` 的启动前门禁 | `NOT RUN`（未授权、未招募） |

第 6 层的「真实模型」只影响模型相关路径：无模型路径在桌面上跑通，不足以说明带模型的路径成立，
反之亦然。这两类结果在报告里分开写（§4）。

## 3. 一条学习路径要记录什么

每条被验证的学习路径（地图里的一个 `verify_case`，或一次 Experiment 的一次运行）必须能回答下列六项。
缺任一项，这次运行只能记为 `PARTIAL`，不能记为 `VERIFIED`。

| 字段 | 必须写的内容 | 目前的来源 |
| --- | --- | --- |
| 输入身份 | 这条路径消费的资源标识：资料、学习单元、题面、线程、Attempt | 隔离库中的真实主键；驱动已按资源 ID 回读 |
| revision | 每个可变实体的版本号，以及运行前后是否变化 | 线程与笔记的 `revision`（迁移 m0876 规定只允许逐次 +1）、artifacts 的 `revision`；驱动已在动作日志里记录 |
| projection stamp | 该次读取所用投影的版本标识，加上输入 revision 集合的指纹 | 工作区族在投影载荷里带 `stamp`（`learning_workspace_projection.py` 等，消费方不得重算，`PROJECTION-STAMP` 门禁）；到期投影与今日队列现带 `identity`（`projection_identity.py` 的 `stamp` / `asOf` / `scope`），到期投影的指纹覆盖调度行**与它读到的来源会话 revision**；今日队列的指纹覆盖**截断前读到的全部到期行、保留材料行与待复查项**，并含决定切页位次的优先级（`scope` 声明有效容量与被读行数），所以一页被切掉的第六张卡、或名次变化换掉的一张卡，都会移动戳。**验证驱动尚未把它写进证据**，见 §5 缺口 4 |
| 领域状态变化 | 哪些领域事实因这次路径而改变，哪些明确没变 | 运行前后的计数与状态行（队列、到期、累计证据），以及「零写入」断言 |
| 失败语义 | 预期被拒绝、不可用或 `unknown` 的分支，必须与成功路径分开记录 | 各契约的拒绝码与 `NOT RUN` / `PARTIAL` 词表 |
| 最终可观察结果 | 用户能看到的结果，以及从第二入口回读到的同一事实 | 页面事实加 API／只读库回读 |

记录的存放位置沿用既有约定：验证地图的产物在 `.logs/<suite>/<run-id>/`，实验产物在
`experiments/<name>/`。本文件不新增第二条存放路径。

## 4. 结果分离报告

一份报告同时出现多类结果时，必须分节并各自标注来源，禁止合并成一句「已验证」：

- **确定性结果**：不依赖模型与网络的断言，可写 `PASS` / `FAIL`。
- **真实模型结果**：绑定 Provider、模型版本、样本集与预算，且报告字段带上
  [LEARNING_EVALUATION_PROTOCOL.md](LEARNING_EVALUATION_PROTOCOL.md) 的 `evidenceLevels`。
- **桌面结果**：绑定候选 SHA、平台、打包形态与场景。
- **真人学习结果**：绑定参与者数、分母与缺失口径。

四类结果的失效互不传播：真人结果缺失不改变确定性结果的有效性，确定性 `PASS` 也不提升任何一层的结论。

## 5. 当前缺口

四项都不是「已实现」，也不因为本文档存在而视为已经闭合。

1. **学习语义不变量没有登记表。** 现在的 G1–G17 管结构、依赖与数据治理。诸如「声明性跳过永不推进
   复习」「未评分 Attempt 不得进入证据聚合」这类规则只写在归属矩阵的表格列里，没有被单点机检，
   因此无法像门禁基线那样只许收缩。最短补齐：登记表加只许收缩的基线。
2. **学习实体没有状态转移表。** Agent run 有状态机与属性测试，线程、Attempt、ReviewTask 与 release
   队列只有文字规则。最短补齐：按 Agent run 的形状补一张表，并把现有断言指向它。
3. **跨投影一致性只补了三对。** 同一个已提交 Attempt 会同时出现在学习状态投影、近期事实、release 队列
   与证据账本里。已有三对机检：证据账本↔声明画像（分桶、不丢、不重复）；到期投影↔调度行（同一输入
   同一戳、分页不动戳、`unknown` 不当未到期、读取零写入）；今日队列↔三面身份（due、recoverable、
   needs-review 不被折叠、渲染文本不进指纹）。仍缺：学习状态投影↔证据账本、release 队列↔证据账本。
4. **projection stamp 有了，但没进证据。** 工作区族原本只把内容哈希当戳，无法区分「同输入不同输出」
   与「不同输入」；到期投影与今日队列原本没有任何戳。现在两者都有 `identity`（输入集合指纹，时钟、
   分页、排序、渲染文本都在哈希之外，`asOf` 与 `scope` 并列声明）。最短补齐：验证驱动把它写进
   `.logs/<suite>/<run-id>/`，并让 §3 六项都可从该次产物回读。

## 6. 边界

本文件不新增放行标准，不放宽 [TEST_GATE.md](TEST_GATE.md) 的任何选择规则，不改变
[REVIEW_POLICY.md](REVIEW_POLICY.md) 的审查触发，也不改变任何模块的所有权。第 1–3 层仍由架构门禁判定，
第 5–6 层仍由验证地图与桌面验证判定，第 7 层仍由评测协议判定。本文档只负责把这五处结果按 §1 汇总成
一句能复查的结论，并指出缺哪一层。
