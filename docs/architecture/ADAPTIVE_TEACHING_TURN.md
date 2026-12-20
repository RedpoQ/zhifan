# Adaptive 教学回合入口与 Legacy 回退（#1027）

> 状态：`ACTIVE`（#1027 交付的入口与轨迹合同）。
> 执行状态：可选 Adaptive 教学回合已静态接通 `start_conversation_run`，**生产默认仍是 Legacy**；
> 离线测试覆盖 Legacy / Adaptive 两条入口、事实信封、权限等价、回退与轨迹；真实模型教学行为 L3
> 与真人学习效果 L4 按 [学习效果评测协议](../LEARNING_EVALUATION_PROTOCOL.md) 仍为 `NOT RUN`。

本文件是 Adaptive 教学回合入口的唯一合同。事实分层、来源/时间窗/未知状态与权限不扩大边界仍归
[ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT](ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md)（#1024）；
模型显式可视化计划与静态 SVG 合同仍归 [EXPLAINER_SVG_VISUALIZATION](../EXPLAINER_SVG_VISUALIZATION.md)（#1026）；
模块所有权见 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) §2.4。

## 1. 入口与切换

- **默认 Legacy**：`start_conversation_run` 未显式选择、环境变量缺失或值无效时走 `legacy`。
  Legacy 的 run context（`teaching.mode` / `requestedMode` / `route`）、确定性
  `teaching_decision` 块与 `prompt.render_prompt` / `build_prompt` 输出保持不变。
- **可选 Adaptive**：调用 `start_conversation_run(..., teaching_harness="adaptive")`，或设置
  `ZHIFAN_TEACHING_HARNESS=adaptive`；`teaching_harness="legacy"` 或
  `ZHIFAN_TEACHING_HARNESS=legacy` 立即回退 Legacy。选择逻辑只在
  `app.services.agent.adaptive_teaching.resolve_teaching_harness` 一处。
- 配置入口只落在 `backend/app/services/agent`，不新增数据库 schema、API 请求字段或前端/桌面开关。

## 2. Adaptive 模型输入

`build_adaptive_turn` 只接线以下既有所有者输出，模型自主选择本轮方式：

| 输入 | 所有者 | Adaptive 处理 |
| --- | --- | --- |
| 当前请求 | `conversation_service` run 输入 | `request_fact` 信封；`【本次问题】` 只出现一次且在最后 |
| 学习事实 | `learning_context.resolve_learning_context` 与 `adaptive_harness_contract` 信封 | 复用 `learning_context_facts`；事实来源/时间窗/未知状态作为【数据】段投影，不重算判定 |
| 历史 | `conversation_service.history_for_prompt` | 保留既有有界、角色与截断标记；`history_facts` 信封标明省略/截断 |
| 能力与技能目录 | `teaching.CAPABILITY` 词表 + `skills.routing.route_skill(agent_selects=True)` | 能力词表列出回答/解释/提示/追问/练习/图解/暂停；候选集是全部内置技能，`selected=None`，DSH 运行按既有 `published_run_skill_ids` 发布目录 |
| 显式可视化合同 | `explainer_visualization_plan.VISUALIZATION_PROMPT` | 仅 Adaptive prompt 携带，不改变 Legacy prompt 字节 |
| 教练点评已保存作答 | `coach_review` 的 `coachReview.submissionText` + `prompt.SECTION_SUBMISSION` | 与 Legacy 一样作为点评依据进入 prompt，不因切换模式丢弃 |
| 工具权限 | `tools_for_turn` + `create_tool_policy_snapshot` | 与同 run Legacy 使用同一 `selected_tools`、runtime scope 与授权材料/线程；Adaptive 不新增工具、不扩大读取范围、不绕过 grant |

Adaptive **不**调用 `effective_teaching_mode` 或 `teaching_decision` 用自然语言关键词/正则改写教学模式；
用户选择的 `teachingMode` 只作为弱默认倾向写入 prompt 与轨迹。当前用户明确改口由模型按当前原话调整；
普通问答直接回答，不强制转为整课教学。权限侧原有的只读工具守卫仍由 `tools_for_turn` /
`ToolPolicySnapshot` 决定，不依赖模型文本。

## 3. 可审计运行轨迹

Adaptive 的 run context 写入 `adaptiveTrace`（持久化在既有 `agent_runs.context` JSON，无新表/迁移；
经既有 run 记录只读回查，不新增 API 字段）；`teaching.harness = "adaptive"` 作为 Legacy/Adaptive
标识，Legacy 不写该字段：

- `schema = adaptive-teaching-trace/v1`、`harness`、`legacyFallback`；
- 模式信息：`requestedMode`、`modeDefault = weak_default`、`modeSelection = model_autonomous`、`capabilities`、`route`；
- 输入来源与事实摘要：`inputSources`、`factSummary`（层/状态/域/来源/未知缺失列表）、`facts`（#1024 信封）；
- 策略与权限摘要：`policySource`、`toolPolicy`（owner、source、允许/拒绝工具与原因、读取范围、写入工具 grant/dispatch 摘要）；
- 模型输入证据：`digests` 记录 system prompt、Adaptive prompt core（含技能规程目录与教练点评提交块）、历史、学习上下文、事实、教学路由、工具策略、技能规程目录与提交块摘要，以及整体 `modelInputSha256`；`publishedSkills` 记录本轮实际目录 id；
- 不包含凭据、provider endpoint、密钥或正式学习证据；真实模型输入与结果仍为 `NOT RUN`。

## 4. 非范围

- 不修改正式学习记录、复习调度、工具授权规则、数据库 schema、前端/桌面、GitHub Issue 或其他 worktree；
- 不实现 #1028 评测集或 #1029 评分器；不调用真实 Provider、不写正式数据库；
- 合成离线测试不证明真实模型教学行为或真人学习效果，L3/L4 仍为 `NOT RUN`。

## 5. 验证

```bash
bash scripts/verify.sh changed --base f91ac610addd4b0cad733b7edbd4177a668929bd --dry-run
bash scripts/verify.sh changed --base f91ac610addd4b0cad733b7edbd4177a668929bd
bash scripts/backend-python.sh -m pytest tests/test_adaptive_teaching_entry.py tests/test_adaptive_harness_contract.py
```
