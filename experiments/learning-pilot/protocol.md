# 知返离线学习成效试点协议（NOT RUN）

真实学习收益：NOT RUN。当前仅有冻结题卷、合成数据自检、离线评分工具与合成演练；尚未独立审题、尚未获得研究授权、尚未招募参与者、尚未收集真人数据。

研究授权：NOT AUTHORIZED / NOT RUN。执行入口为隔离研究目录，禁止读取或写入正式学习数据库与真实用户数据。

## 终点、分母与报告口径

- 主要终点（逐人先报告，再组汇总）：独立即时后测收益 gain = post − pre；延迟保持 retained_gain = d7 − pre（d7 距 post 实际经过至少 168 小时才计入）；未见迁移题解决方案 fork_solution 与迁移题理由 fork_reason（分别计分）。
- 次要终点：change_since_post = d7 − post；每有效小时收益 gain_hour（仅 post 有效分钟 > 0 时计算）；有效学习分钟 minutes；退出、缺失、无效记录与排除计数。
- 有效终点分母：answer/reason 0/1 单元；资格为 first=1，post/d7/fork 的 unaided=1，d7/fork 另需 unseen=1；不合格单元按 not_first/assisted/exposed/invalid_score 分别计数并从得分分母排除，不记 0 分；缺口计入 missing，汇总 n 只计有效值。冻结题数 pre 5、post 5、d7 5、fork 3 题；对比率同时报告分子、分母、有效 n、缺失 n、未知 n、错误 n、未运行 n，分母为 0 时写“无有效分母”。
- 退出/缺失/无效记录：参与者可随时无惩罚退出并立即停止采集；退出后的阶段保持缺失（None），不追问、不回填、不插补、不填零；无法判定（含分歧复核留空）单列未知，不按 0 分计。
- 评分冻结后解盲：评分者只看到盲评表，组别对评分者隐藏；评分冻结后才解除盲法；分歧复核，无法判定留空而不填零。
- 模拟时间戳只验证记录校验，不等于真实延迟；真实保持须实际经过至少 168 小时并单独测量。
- 结果与 L3 模型教学行为评分严格分开报告：L3 模型评分、L1/L2 演练、CI 通过或 Agent 过程指标不得报告、换算或暗示为真人学习收益；本试点不调用模型、不读取产品数据。

## 参与者授权、隐私同意与匿名记录生命周期

- 当前状态 NOT AUTHORIZED / NOT RUN：没有真人研究授权、没有真实参与者，不得招募或采集真实数据。
- 采集前逐人取得知情同意；同意与撤回台账记录 consent_version（当前 learning-pilot-consent-1）、同意时间、撤回时间与撤回选择（delete 或 export_then_delete），字段为：consent_id、participant、consent_version、granted_at_utc、withdrawn_at_utc、withdrawal_choice、anonymous_summary_allowed、identity_mapping_ref。
- 记录只用化名或匿名编号；identity_mapping_ref 只指向协调者单独保管的身份映射，真实身份与联系方式不进入产品库、CSV、同意台账或报告；仅保留匿名汇总须在同意说明中预先说明并由 anonymous_summary_allowed 标记。
- 退出后按选择删除或导出后删除；匿名记录目录与正式学习数据库隔离，由 `python scripts/learning_pilot.py prepare <dir>` 创建并显式写入 NOT AUTHORIZED / NOT RUN；工具拒绝使用仓库 data/ 产品数据路径。

## 正式使用前置（启动前清单，全部完成后才可招募）

- 正式招募前须由两名未参与出题的独立审题者逐题审题，检查范围、认知操作、题数、分值、rubric 与难度层级，并完成小样难度检查；两人对全部题目与难度层级判断一致才通过，任一项未完成或分歧即阻断发卷。
- 题卷、rubric、冻结版本标识与预注册分析计划须在招募前冻结；不得根据作答结果事后改题或改判。
- 采集前取得知情同意；参与者可随时无惩罚退出，停止采集并按选择删除或导出后删除，不追问原因、不回填、不把缺失填零。
- 记录只用化名或匿名编号；真实身份与联系方式单独保管，不进入产品库、CSV 或报告；仅保留匿名汇总时须在同意说明中预先说明。
- 评分者对组别盲评，评分冻结后才解除盲法；分歧复核，无法判定留空而不填零。
- 主持人的答案、评分依据与正式题卷不得进入教练上下文；不执行参与者输入的代码，不调用模型，不上传数据。
- 模拟时间戳只验证记录校验，不得当作真实保持；真实延迟保持须实际经过至少 168 小时并单独测量。
- A/B 两组使用同资料、同模型与版本和同一 30 分钟时间预算；真实 Provider 若使用须另行授权，当前 provider_calls_authorized=0。

未完成正式前置：

- [ ] independent_item_review：两名未参与出题的独立审题者逐题审查范围、认知操作、题数、分值、rubric 与难度层级，全部一致通过（NOT RUN）
- [ ] small_sample_difficulty_check：招募前完成并记录小样难度检查；未完成或未通过不得发卷（NOT RUN）
- [ ] preregistered_freeze_signoff：题卷、rubric、freeze_version、协议与预注册分析计划在招募前由协调者与产品负责人确认并冻结（NOT RUN）
- [ ] consent_and_withdrawal：知情同意与无惩罚退出/删除流程获批并对参与者执行；退出后停止采集、不影响已同意的匿名汇总，且不回填缺失（NOT RUN）
- [ ] anonymous_record_lifecycle：匿名记录与身份映射分离；本机研究数据目录、导出与删除演练获批，不复用正式学习库（NOT RUN）
- [ ] blind_scoring_operations：确定盲评评分者、分歧复核者与评分冻结后解盲流程；评分前组别对评分者隐藏（NOT RUN）
- [ ] same_conditions_model_authorization：A/B 同资料、同模型与版本、同一 30 分钟时间预算；真实 Provider 若使用须另行授权账户、数据与上限（NOT RUN）
- [ ] real_delay_retention_window：真实延迟保持须实际经过至少 168 小时；模拟时间戳不计入真实保持（NOT RUN）
- [ ] human_learning_effect：真人学习效果须真实招募、采集与独立审阅；本轮为 NOT RUN（NOT RUN）

## 分组与评分

- A/B 两组使用同资料、同模型与版本和同一 30 分钟时间预算，记录实际有效主动分钟；真实 Provider 若使用须另行授权。
- 按前测分层随机分组，层内均分；组别对评分者隐藏，评分者对组别盲评。
- 每题先收首次原答再反馈；提示、参考或协助后作答的题目 unaided 记 0，按 assisted 排除，不计入独立后测；每题 answer 与 reason 分别计 0/1，迁移题分别评价解决方案和理由；分歧复核，无法判定留空而不填零。
- 去标识 CSV 每人每题一行：participant 用化名，arm 为 A/B，phase 为 pre/post/d7/fork，utc 为带时区时间，minutes 仅 post 填有效学习分钟，其他阶段填 0；first、unaided、unseen 仅在确认时填 1；answer、reason 填 0/1 或留空。
- 距后测至少 168 小时的延迟窗口才计入 d7/fork；缺失不填零，零有效分钟不计算每有效小时收益，少于 5 人不汇总中位数、不作因果结论。

## 运行

1. `python scripts/learning_pilot.py check` 验证 15 道固定代码题输出、延迟边界与合成拒绝路径。
2. `python scripts/learning_pilot.py freeze <dir>` 生成四套题、rubric、CSV 模板、协议、启动前清单与冻结 hash。
3. `python scripts/learning_pilot.py rehearse <dir>` 用合成记录演练分组、发卷、盲评、提示/退出/缺失处理与结果复算，写出报告和清单。
4. `python scripts/learning_pilot.py analyze <records.csv>` 输出逐人与分组统计 JSON。
5. `python scripts/learning_pilot.py prepare <dir>` 在隔离研究目录写出未授权研究清单、同意台账模板与授权记录（NOT AUTHORIZED / NOT RUN），拒绝仓库 data/ 产品数据路径。
6. `python scripts/learning_pilot.py validate-consent <consent.csv>` 校验同意/撤回台账；`analyze <records.csv> --consent <consent.csv>` 额外核对逐人同意覆盖与撤回后无采集记录。
