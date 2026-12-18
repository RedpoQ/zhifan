# 知返离线学习成效试点协议（NOT RUN）

真实学习收益：NOT RUN。当前仅有冻结题卷、合成数据自检与离线评分工具；尚未独立审题、尚未招募参与者、尚未收集真人数据。

## 正式使用前置

- 正式招募前须由两名未参与出题的独立审题者逐题审题，检查范围、认知操作、题数、分值、rubric 与难度层级，并完成小样难度检查。
- 题卷、rubric、冻结版本标识与预注册分析计划须在招募前冻结；不得根据作答结果事后改题或改判。
- 主持人的答案、评分依据与正式题卷不得进入教练上下文；不执行参与者输入的代码，不调用模型，不上传数据。

## 分组与评分

- A/B 两组使用同资料、同模型和同一 30 分钟时间预算，记录实际有效主动分钟。
- 按前测分层随机分组，层内均分；组别对评分者隐藏，评分者对组别盲评。
- 每题先收首次原答再反馈；每题 answer 与 reason 分别计 0/1，迁移题分别评价解决方案和理由；分歧复核，无法判定留空而不填零。
- 去标识 CSV 每人每题一行：participant 用化名，arm 为 A/B，phase 为 pre/post/d7/fork，utc 为带时区时间，minutes 仅 post 填有效学习分钟，其他阶段填 0；first、unaided、unseen 仅在确认时填 1；answer、reason 填 0/1 或留空。
- 距后测至少 168 小时的延迟窗口才计入 d7/fork；缺失不填零，零有效分钟不计算每有效小时收益，少于 5 人不汇总中位数、不作因果结论。

## 运行

1. `python scripts/learning_pilot.py check` 验证 15 道固定代码题输出、延迟边界与合成拒绝路径。
2. `python scripts/learning_pilot.py freeze <dir>` 生成四套题、rubric、CSV 模板、协议与冻结 hash。
3. `python scripts/learning_pilot.py analyze <records.csv>` 输出逐人与分组统计 JSON。
