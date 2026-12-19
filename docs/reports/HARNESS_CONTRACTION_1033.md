# 旧教学决策链收缩记录（#1033）

基线：`03fbeb49e11712f2f2ce169982806ba83d524ab7`（堆叠于 #1032 交付分支）。
本报告只记录离线可复跑证据；L3 真实模型调用与 L4 真人试点均为 `NOT RUN`，无预算或授权调用真实 Provider。

## 1. 收缩范围

### 批次 1：行为等价的重复规则收敛

- `backend/app/services/agent/practice_subject_common.py` 统一持有 `text_value`、`truncate`、
  `normalize_version` / `versions_match`、`version_display` 与 `domain_for_project`。
- 删除 `practice_blockage.py`、`practice_excel_guidance.py`、`practice_math_guidance.py`、
  `practice_start.py`、`transfer_verification.py` 中相同实现的本地副本并改调共同所有者。
- `teaching_decision_signals.py` 的 `attempt_order_key` 成为唯一排序键，删除
  `teaching_decision_rules.py` 的复制键函数。
- 合并 `practice_blockage.py`、`teaching_decision_rules.py`、`teaching_decision.py` 的等价分支；
  `socratic_tutoring.py` 用统一构造器删除重复决策字面量。

### 批次 2：删除无调用方的旧编译切片

- `backend/app/services/agent/teaching.py` 删除生产无引用的 `TeachingPlan`、`TeachingPrompt`、
  `make_plan`、`MODE_INSTRUCTIONS`、`mode_instruction`、`teaching_system_text` 与 `compile_prompt`。
- 保留活所有者：`COMPATIBLE_SKILLS`、`effective_teaching_mode`、纠正讲法与技能枚举。
- 对应测试删除只断言已删切片的用例，保留并加强兼容表、常驻 system 前缀、路由与纠正讲法的活断言；
  生产提示仍只经过 `prompt.py` 与 `dsh_launch.py` 真实写出路径。

### 保留项（证据不足，不硬删）

- Legacy `run_command.py:124-129` 仍用 `detect_learner_control(user_input).practice_allowed`
  决定 `tools_for_turn(read_only=...)`。暂停/拒绝当前轮的只读保护有既有测试
  `test_coach_latest_request_teaching.py::test_l1_explicit_pause_keeps_the_read_only_permission_guard`。
  改为独立程序权限状态会改变 Legacy 授权来源并可能需要新会话/产品状态，超出本票授权，保留并待裁决。
- 正式证据与写事务不接受自然语言正则直接写入：`tools_for_turn` 只缩小工具集合，
  `ToolPolicySnapshot`、`AuthorizationService`、`ActionDispatcher` 及各域服务仍是权限与写所有者。

## 2. 离线证据

| 检查 | 命令 | 基线 | 收缩后 | 结论 |
| --- | --- | --- | --- | --- |
| 离线教学评测 | `bash scripts/backend-python.sh ../scripts/ci/offline-teaching-eval.py --out-dir <dir>` | `L1=PASS L2=PASS L3=NOT RUN L4=NOT RUN failures=0` | 同左，`report.json` / `report.md` 字节一致 | 无行为漂移；仅离线合成 |
| Legacy/Adaptive 输入差异 | `bash scripts/backend-python.sh -m evals.harness_input_diff --out <json> --markdown <md>` | `PASS scenarios=14/14 collapsed=1 permissionFailed=0 providerCalls=0` | 同左，JSON/Markdown 字节一致 | 输入与权限等价；零 Provider 调用 |
| 定向回归 | 34 个 teaching/practice/learner/coach/adaptive 测试文件 | — | `pytest_exit=0` | 回归通过 |
| 架构门禁 | `bash scripts/verify.sh changed --base 03fbeb49e11712f2f2ce169982806ba83d524ab7` | — | 见最终交付报告与本机 `.logs/` 日志 | 以最终提交后运行结果为准 |

## 3. 口径限制

- 本收缩只证明离线输入、权限快照与既有断言未漂移，不证明真实模型教学质量或学习成效。
- #1031 受控真实模型工作流尚未实际运行；L3/L4 结论仍未建立，不能把本报告当作删减后教学效果已验收。
