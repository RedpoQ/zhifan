# ADR：模型是硬要求（删除规则机械题 + 收拢「没有可用模型」的引导）

- **状态：已接受（ACCEPTED）**，产品负责人 2026-11 决定
- 基线：`f4dd117c`；实施：`feat/model-required`
- **产品定位补充（2026-11-30）**：本文的**技术决定不变**（出题只来自模型、无模型时明确失败）。
  「基础主动回忆」作为产品能力的保留/合并/退役，改由
  [`ADR-ai-native-single-track.md`](ADR-ai-native-single-track.md) 与 `#278` 判定；本文 §4 描述的是
  当时的代码行为事实，不构成持续维护无模型学习模式的承诺。
- 取代：`docs/DECISIONS.md`「2026-06-06：规则法先落地，LLM 后接入」中**关于 Question 的那一半**
  （LearningUnit 结构生成与 AnswerAttempt 判定的规则法保留，见「不做什么」）
- 相关：[`ADR-provider-config-source-of-truth.md`](ADR-provider-config-source-of-truth.md)（Provider 单一事实源，本 ADR 顺带完成其第二阶段的一小步，见 §3）

## 1. 决定

**知返必须配置模型才算能出题。** 因此：

1. 删除 `question_service` 的本地规则题生成（`_build_rule_based_questions` 及其专用辅助函数、
   `fallback_rule_only` 策略值）。题目只来自模型。
2. 「没有可用模型」只有一个所有者与一句可执行引导；码值只有一个（`MODEL_NOT_CONFIGURED`），
   细分原因用 `reason` 词表表达。
3. 没有模型时**明确失败**（503 + `code`/`reason`/`message`/`settingsPath`），失败不写库；
   模型给了不合格候选时保持 `llm_rejected` 语义（`422 CANDIDATES_REJECTED`），同样不写库。

## 2. 为什么删除规则题

旧规则生成器产出的是**假题**：

- 题干写「请用自己的话说明「X」的含义、作用或成立条件。」，交互却是单选/多选，
  标准答案就是概念词 `X` 本身（`_build_rule_based_questions` 的 `q-0002` / `q-0003`）。
  学习者点中概念词即被判为「答对」，而实际上没有发生任何提取与复述。
- 判断题只在资料里存在完整命题时才生成；单选题的干扰项是固定话术（「仅按材料出现顺序整理信息」），
  多选题的「正确项」直接用 key point 原文拼接——这些都不是对理解的测量。
- 更糟的是它**掩盖了配置缺失**：设置页什么都没配时，用户仍然拿到一批题、仍然可以「练习」，
  产品的 AI 能力与本地近似产物在界面上不可区分。

`LEARNING_MODEL_V1` 的底线是「证据必须来自学习者真正的提取」。一个能靠选词得分的题目不是证据。
与其保留一个看起来成功的降级路径，不如让缺失可见。

## 3. 为什么「有没有模型」只留一个所有者

改造前同一个事实散在四处、码值与大写不一：

| 位置 | 旧表现 |
| --- | --- |
| `services/ai_learning_service.py` | `AI_DISABLED` / `API_KEY_MISSING` / `PROVIDER_NOT_CONFIGURED`（422） |
| `services/question_service.py` 规则兜底 | 无模型时**静默造题**（无码值） |
| `api/documents.py`（资料问答） | `LLM_NOT_CONFIGURED`（503） |
| `api/agent.py` + `services/agent/settings_service.py` | `no_runtime` / `no_profile` / `no_active_provider` / `no_credential` |

用户可能因此收到四句不同的话，其中三句指向的动作都不是真正能修好它的那一步
（最典型：让人去「配置 Key」，而实际是「有两个 provider，没有选中一个」）。

现在的所有者：

- `app/services/agent/settings_service.py`：`REASONS` 词表与 `resolve_reason` **顺序**（唯一来源）。
- `app/services/model_access.py`：唯一判断「现在能不能调用模型、用哪个、为什么不能」，并给出
  `message` + `settingsPath`。判据是**持久化的 provider 行**（`providers.list()` 读数据库，
  不是进程内 registry 快照——后者只是缓存，陈旧时不得改变凭据来源），选谁仍由
  `settings_service.resolve_selection` 决定。它只在该数据库**完全没有 provider 行**时才回落到
  环境变量客户端（迁移前安装 / 开发与 CI）；存在 provider 但不能发送时如实报原因，不静默改用
  环境变量里的 Key。
- **keyless 是一种配置，不是缺口**：`credential_ref IS NULL` 的 provider（本地网关）可用——这些
  功能发送与 Agent run 路径相同的固定非密占位符
  （`run_credential_delivery.KEYLESS_AUTH_PLACEHOLDER`），所以「没存 Key」不会变成「去填一个你
  不需要的 Key」。只有「引用存在但文件缺失/不可读」才是 `no_credential`。
- `app/main.py`：一个异常处理器把该领域错误映射成 503 响应体（形状只有一处）。
- 前端 `src/lib/model-guidance.ts` + `src/components/model/ModelGuidance.tsx`：`reason` → 文案与入口
  （唯一一处），在学习工作台出题失败、回忆页 `?mode=ai`、Agent 面板三处复用；
  旧码值只在 `src/lib/api-errors.ts` 一处映射，新代码不再产生旧码值。

## 4. 无模型时的行为（可核对）

- `POST /api/learning-units/{id}/generate-questions` → `503 MODEL_NOT_CONFIGURED` + `reason` +
  设置入口；数据库题目数不变，不存在半批题目。
- `POST /api/documents/{id}/learning-units/{id}/ai-tasks` 与
  `POST /api/documents/{id}/ask` → 同一个响应体。
- 界面（**四处**，都复用同一个 `ModelGuidance`）：学习工作台出题失败、回忆页 `?mode=ai`、
  资料问答卡片（`QuestionAnswerCard`）、Agent 面板未就绪。显示的是引导（标题 + 一句原因 +
  「去设置…」入口），不是错误警报，也不出现「模型出错了」。
- 仍然可用、且**不受影响**：阅读、笔记、目标、资料解析、基础主动回忆（无 Key 合法能力）、
  复习会话与排期、已生成题目的读取与作答。

## 5. 不做什么

1. 不做「首次启动强制配置模型」的应用级引导页/门——需要单独设计。
2. 不动基础主动回忆与自评（无模型也合法）；不删 `recall_service` 的来源绑定任务。
3. 不删除 LearningUnit 的结构生成规则，也不改 AnswerAttempt 的确定性判定。
4. 不改 `agent_providers` / `agent_settings` 的写入语义；本 ADR 只读它们。
5. 不新增依赖，不改 `architecture_baseline.json`。

## 6. 已知边界与后续

- **模型来源的归属**：题目生成 / AI 任务 / 资料问答现在从「当前选中的 provider」取端点与凭据
  （`services.providers.list()` + `authentication_ready()` + `credential_value()`，端点绑定沿用
  provider 凭据的 `{provider, baseUrl}` target 规则），这正是
  [`ADR-provider-config-source-of-truth.md`](ADR-provider-config-source-of-truth.md) 第二阶段（A2）里
  「切统一 provider 路由」的一步。没有 provider **行**时的环境变量回落是为了不切断迁移前安装与 CI，
  属于仍有期限的兼容，不是第二事实源：一旦数据库里存在 provider，就不再读环境变量。
- **单候选自动选中**：只有一个 provider 且未显式选择时，`resolve_selection` 会用它（既有 Agent
  规则，见 ADR §4.2）。AI 功能沿用同一规则，因此第一次创建 provider 后就会开始使用它的凭据；
  多 provider 且未选中时仍是 `no_active_provider`，不猜。
- 旧 `~/.zhifan/config.json` 的 `llm` 段不再被这些功能直接读取（它在本 ADR 之前被
  `apply_saved_config_to_env()` 投影到环境变量）。
- `no_runtime` 对 AI 功能没有意义（调用模型端点不需要 Agent 运行时），因此
  `model_access` 只报 `no_profile` / `no_active_provider` / `no_credential` / `ai_disabled`。
