# 知返离线学习成效试点协议（NOT RUN）

真实学习收益：NOT RUN。当前仅有冻结题卷、合成数据自检、离线评分工具与合成演练；尚未独立审题、尚未招募参与者、尚未收集真人数据。

## 正式使用前置（启动前清单，全部完成后才可招募）

- 正式招募前须由两名未参与出题的独立审题者逐题审题，检查范围、认知操作、题数、分值、rubric 与难度层级，并完成小样难度检查；两人对全部题目与难度层级判断一致才通过，任一项未完成或分歧即阻断发卷。
- 题卷、rubric、冻结版本标识与预注册分析计划须在招募前冻结；不得根据作答结果事后改题或改判。
- 采集前取得知情同意；参与者可随时无惩罚退出，停止采集并按选择删除或导出后删除，不追问原因、不回填、不把缺失填零。
- 记录只用化名或匿名编号；真实身份与联系方式单独保管，不进入产品库、CSV 或报告；仅保留匿名汇总时须在同意说明中预先说明。
- 评分者对组别盲评，评分冻结后才解除盲法；分歧复核，无法判定留空而不填零。
- 主持人的答案、评分依据与正式题卷不得进入教练上下文；不执行参与者输入的代码，不调用模型，不上传数据。
- 模拟时间戳只验证记录校验，不得当作真实保持；真实延迟保持须实际经过至少 168 小时并单独测量。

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
