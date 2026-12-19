# 知返学习效果评测协议（L1–L4）

> 状态：`ACTIVE`（证据分层、终点、分母与缺失口径已冻结）。
> 执行状态：L1 `PASS`、L2 `PASS`（仅合成夹具）、L3 真实模型教学行为 `NOT RUN`、
> L4 真人学习效果 `NOT RUN`。尚无真实模型输出、尚无真人数据、无组间排名或学习收益结论。

本文件是知返评测的**证据等级、主要/次要终点、分母与缺失处理**的唯一权威。两种运行工具
各管自己的运行细则，本文件只定口径并索引它们：

- 离线评测与受控回放：`backend/evals/README.md`
- 真人学习成效试点的运行细则与冻结产物：`experiments/learning-pilot/protocol.md`
  （由 `scripts/learning_pilot.py` 生成并冻结，数值与冻结产物以该工具为准）

口径与工具不一致即视为缺陷，由 `backend/tests/test_learning_evaluation_protocol.py`
在本地拦截。

## 1. 四层证据等级

| 层 | 名称 | 允许的运行方式 | 可支持的结论 | 明确不能支持的结论 | 当前状态 |
| --- | --- | --- | --- | --- | --- |
| L1 | 程序确定性 | 纯本地确定性断言与静态检查；零模型、零网络、零端口 | 实现规则、冻结产物、提示词与决策入口符合声明 | 模型教学质量、真实教学行为、真人学习收益 | `PASS` |
| L2 | 受控运行时/回放 | 受控夹具、脚本化运行时或真实生产入口上的合成输入；零模型、零网络 | 入口接线、策略分支、检测器在合成输入上的正反例、拒绝路径、完整性与盲法、预算登记 | 真实模型输出质量、真人学习收益；合成夹具回复不是模型输出 | `PASS`（仅合成） |
| L3 | 真实模型教学行为 | 经单独授权的真实 Provider 调用与预算，冻结样本上同条件分组（含四组对照） | 冻结 rubric 下可见回复的教学行为判定与版本/提示词差异 | 真人学习收益、保持、迁移或因果结论 | `NOT RUN` |
| L4 | 真人学习效果 | 真实招募与采集：独立前测、即时后测、≥168 小时间隔保持、迁移题、盲评 | 真人独立表现变化、保持与迁移（受样本量与设计限制） | 未达启动前置时的任何效果结论；把 L1–L3 结果当学习收益 | `NOT RUN` |

层级只能向下引用：L3 的真实模型结论不得升格为 L4 真人学习效果；L1/L2 的 `PASS`
不得写成 L3/L4 的通过。四层在每份报告、每个报告字段（`evidenceLevels`）中分别标注。

## 2. 终点

### 2.1 L3：真实模型教学行为（`NOT RUN`）

- **主要终点**：冻结样本集上每项可见回复判定标准的合格情况，分别报告
  `spoiler`（作答前泄露答案）、`forced_follow_up`（强制追问）、`misattribution`（误归因）、
  `overreach`（越界）与 `false_independence`（虚假独立）；口径来自
  `backend/evals/four_group_comparison.py` 的冻结样本与判据。
- **次要终点**：无法判定样本比例、缺失 arm 数、可用时的回复延迟与用量、模型/提示词/版本差异。
- 端点不得换算成学习收益、掌握度或复习调度写入。

### 2.2 L4：真人学习效果（`NOT RUN`）

- **主要终点**（逐人先报告，再组汇总）：独立即时后测收益 `gain = post − pre`；
  延迟保持 `retained_gain = d7 − pre`（`d7` 距 `post` 实际 ≥168 小时才计入）；
  迁移题解决方案 `fork_solution` 与迁移题理由 `fork_reason`（分别计分）。
- **次要终点**：`change_since_post = d7 − post`；每有效小时收益 `gain_hour`
  （仅 `post` 有效分钟 > 0 时计算）；有效学习分钟 `minutes`；不完整参与者与排除计数。
- 样本与设计限制：少于 5 名有效参与者不汇总中位数/四分位距；不作因果结论；
  A/B 同资料、同模型与版本、同一 30 分钟时间预算、分层随机、盲评、独立审题与
  168 小时真实保持窗口等运行细则见 `experiments/learning-pilot/protocol.md`。
- 未完成 `scripts/learning_pilot.py` 的启动前门禁清单时，报告必须保持
  `real_learning_effect=NOT RUN`。

### 2.3 L1/L2 不产生效果终点

L1/L2 只报告确定性检查项与合成正反例的通过/失败计数，不产生教学分数或学习收益。

## 3. 分母

每个比例或得分同时报告：分子、分母、有效 n、缺失 n、未知 n、错误 n、未运行 n。
分母为 0 时输出“无有效分母”，不得写成 0% 或 100%。

- **L1**：分母是冻结规则/断言总数；未执行的检查记为 `NOT RUN`，不计入通过数。
- **L2**：分母是冻结样本数 × 臂数 × 检查项；缺失臂、拒绝路径与正反例控制项单列。
- **L3**：分母是冻结样本在每项判定标准上被判定为合格或不合格的样本数之和；
  无法判定（undetermined）保留在分母中单列，不从分母删除；缺失臂与失败条目单列；
  不得只报已完成样本的分母。
- **L4**：分母按去标识 CSV 每人每题一行。题目得分分母是**符合资格且值为 0/1** 的
  `answer`/`reason` 单元；资格为 `first=1`，独立后测/保持/迁移题 `unaided=1`，
  `d7`/`fork` 另有 `unseen=1`。不合格单元按原因分别计数
  （`not_first` / `assisted` / `exposed` / `invalid_score`）并从得分分母排除，不得记 0 分。
  冻结表单每人题数：`pre` 5、`post` 5、`d7` 5、`fork` 3。
  阶段缺失计入 `missing`，汇总统计的 `n` 只计有效值。

## 4. 缺失、未知、错误与未运行

四类分别计数、分别报告，缺失不插补：

| 类别 | 定义 | 计入方式 | 禁止 |
| --- | --- | --- | --- |
| 缺失 missing | 无记录、空单元格、阶段未完成、退出 | 计入 `missing`，保持未知值（`None`） | 填 0、回填、插补、按 0 分参与得分 |
| 未知 unknown | 有记录但判为不可判（如 `insufficient_information`、分歧复核留空） | 排除出正确率分子与分母，单列 `unknown` 比例 | 当作 `incorrect`，或从报告删除 |
| 错误 error | 无效输入、参考点缺失/非法、异常 | 单列 `error`，排除出正确率分子与分母 | 记为 `incorrect` 或丢弃不报 |
| 未运行 NOT RUN | 未授权、未招募、未调用模型、未执行 | 报告 `NOT RUN`，不进入任何分母 | 写成 0、`PASS`，或折算成效果数据 |

- 结构性输入错误（重复行、无时区时间戳、越界分值、CSV 头与模板不符等）整次拒绝并非零退出，
  不得产出一份看似有效的分数。
- 模拟时间戳只校验记录逻辑，不计入真实保持；真实保持须实际经过至少 168 小时。
- 证据不足时写“样本不足”/“不足以下结论”，不得由缺失或未知推出方向。

## 5. 不得报告为真人学习收益

以下均不得报告、换算或暗示为真人学习收益，只能作为过程指标单列且不进入学习效果分子/分母：

- L3 模型教学分数与四组对照判定；
- L2 受控运行时/合成回放结果与合成夹具回复；
- L1 代码测试通过或架构门禁 `PASS`；
- Agent 对话轮数、满意度/推荐评分、自报理解或信心、点赞/收藏、停留时长、
  完成任务数或计划完成率、提示点击次数。

## 6. 可复跑入口（纯本地，零模型、零网络）

在仓库根目录：

```bash
python scripts/learning_pilot.py check
python scripts/learning_pilot.py rehearse <dir>
python scripts/learning_pilot.py prepare <dir>
python scripts/learning_pilot.py validate-consent <consent.csv>
python scripts/learning_pilot.py analyze <records.csv> --consent <consent.csv>
bash scripts/backend-python.sh -m evals.tutor_baseline_replay
bash scripts/backend-python.sh -m evals.socratic_tutor_replay
bash scripts/backend-python.sh -m evals.same_thread_resume_replay --out report.json
bash scripts/backend-python.sh -m evals.four_group_comparison --out report.json
bash scripts/backend-python.sh -m evals.harness_input_diff --out report.json --markdown report.md
bash scripts/backend-python.sh -m evals.teaching_behavior_eval --validate
bash scripts/backend-python.sh -m evals.teaching_behavior_scorer --calibrate
bash scripts/backend-python.sh ../scripts/ci/offline-teaching-eval.py --out-dir backend/evals/out/offline-teaching-eval
bash scripts/verify.sh backend --test tests/test_learning_evaluation_protocol.py
```

离线评测（在 `backend/` 下）：

```bash
python -m evals.runner --arm offline --dataset generation
python -m evals.runner --arm offline --dataset grading
```

以上命令只产生 L1/L2 证据。L3 需要单独授权与预算，L4 需要完成启动前清单并真实招募；
两者当前均为 `NOT RUN`。`prepare <dir>` 只写隔离研究目录并保持
`NOT AUTHORIZED`/`NOT RUN`，拒绝仓库 `data/` 产品数据路径；同意与撤回台账字段与
隐私同意口径见 `experiments/learning-pilot/protocol.md` 与冻结的
`consent-records.csv`/`authorization.json`。
