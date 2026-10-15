# V02_BACKEND_GAPS.md

## 基线、方法、范围与声明

| 项目 | 本报告口径 |
| --- | --- |
| 主线审查基线 M | `origin/main@ebc55b6c394b1c8d517de8de2170b46b793a9e0b`；当前审查工作树 HEAD 与本地 `origin/main` 均为该提交 |
| 旧已提交基线 O | `6717e73a497862ef41e3e9eb84d8cd4e55efeac8`；原工作树 HEAD 仍为该提交 |
| 冻结工作区 F | 原工作树中实际存在的 24 个已修改跟踪文件，以及未跟踪的 `backend/tests/no_key_fixtures.py` |
| 候选上下文 | `fix/phase4c-prompt-contract@b443274223192e5349cb745616262cdb8807533b`，不作为主线实现事实 |
| 远端核对边界 | 主 Agent 提供本轮实时 fetch / ls-remote 核对结果；本子审查核对了本地提交、引用和源码，没有自行执行远端核对或 GitHub 状态检查 |
| 方法 | 完整阅读指定 canonical 文档；阅读相关合同与历史报告；通过原工作树 `git diff`、`git show O:路径`、当前源码及只读内容比较，核对三方差异；静态追踪前端 → API → Service → 持久化链路 |
| 范围 | 领域 A：N1–N3 后端剩余差异、正式与兼容入口、评分和 Evidence 边界、Parser / Chunk / LU 保真、Windows E2E 阻塞 |
| 测试 | **NOT RUN** |
| 验收声明 | 本报告不构成工程验收、Phase 4 正式验收、发布就绪或产品决策；建议须由主 Agent 和用户按授权边界处理 |

本轮未修改文件、提交、推送、运行测试、构建、安装工具、调用业务 AI 或付费模型，也未启动子代理。未处理或合并 PR #55，不声明任何 PR 的最新状态。

证据中的路径均相对于仓库。未加前缀的 `文件:行号` 指 M；`O / F` 前缀分别指旧已提交版本和冻结工作区。同名文件在三方中的行号可能不同。

本报告区分：

- **事实**：提交图、文件内容、已注册接口及源码中可直接核对的行为。
- **静态推断**：由调用链或分支条件推导，未实际运行。
- **待复现**：需要明确输入、隔离数据或 Windows 候选包确认实际影响。
- **设计建议**：可选修复方向，不是最终产品决策。

## 1. 审查结论

1. **N1–N3 不能整体移植。** 主线已通过 Phase 3A–3D 选择性吸收章节分组、来源保留等方案，并新增可靠阅读、独立无 Key 主动回忆、自评修订、只读历史、主动复习和 AI 任务路径。冻结候选仍建立在 O 上，缺少这些后续合同与实现。

2. **正式新路径已静态接通，并明确绕过旧关键词评分。** `source_bound_recall_v1` 和 `grounded_ai_learning_v1` 的回答结果为 unknown；自评单独保存，不产生 WeaknessItem，也不自动成为能力 Evidence。

3. **旧评分入口仍然用户可达。** 学习地图进入工作台会读取或自动生成旧训练题；薄弱点复习链接会调用同一旧评分服务。新路径的隔离不能解释为旧路径已经退出产品，也不能解释为 P0-07 已全面满足。

4. **DOCX / Markdown 正文保真已有实质替代实现，但 LU 派生文本仍有旧缺陷。** 主线已使用 SourceBlock、精确来源位置和完整阅读；规则要点、难点仍按英文句点拆分，仍可能截断技术标识符和限定条件。

5. **Parser / Chunk 仍有需要明确处理的边界。** 静态反例包括 Markdown 图片目标地址被有效正文省略，以及 PDF / PPTX 固定字符分块可能切断长行或标识符。PAGE_SCOPE 与精确字符来源必须继续区别。

6. **Windows E2E 及正式 AI 验收尚不能据本报告判定完成。** 用户提供的 Phase 4C 11/12 候选准入结果属于用户输入，本轮未核对到对应逐题运行记录；不能换算成主线正式验收通过。

本次 P0 应继续围绕 Materials-first：可靠资料、完整阅读、任务与反馈、unknown、自评、历史和基础复习。完整 Goal / Policy / Today-first 用户集成、通用 AI 自动评分和 Formal Verification 不应升级为 v0.2 P0。

## 2. 提交图与历史审计核对

### 2.1 当前实现身份

本地提交图显示以下内容已进入 M：

| 阶段 | 实现提交 | 主线整合提交 |
| --- | --- | --- |
| Phase 3A：来源保真与追溯 | `c16b1e0` | `5a65d5e5b28727e369fa4ea6d4a4a7f6aca92039` |
| Phase 3B：Revision 范围完整阅读 | `e9a01f6` | `242eb1beb7fe5d488bfc49cba722ccdc6b8009ea` |
| Phase 3C：无 Key 回忆、自评、历史、主动复习 | `70854c8` | `63bd8280d97955679c7e926a7a46520e09e96401` |
| Phase 3D：有来源 AI 任务与冻结反馈 | `94b10bc` | `ebc55b6c394b1c8d517de8de2170b46b793a9e0b` |

这是本地提交图事实，不是本轮 GitHub 状态声明，也不代表上述能力已完成真实业务验收。

`docs/CURRENT_PRODUCT_SCOPE.md:5`、`:18` 仍将 3D / 3C 写作未提交候选；`:39` 仍以 O 为审计基线。`docs/ACTIVE_DEVELOPMENT_ROADMAP.md:9` 保留 3D 候选授权记录，`:44` 的阶段表仍保留更早状态。这些文档可以用于历史追溯，不能覆盖当前提交图和源码事实。

**设计建议：** 后续文档收口应保留历史身份，并增加 M 的当前实现及验证边界，避免直接删除旧记录或把历史授权文字当作当前实现状态。

### 2.2 已找到的相关历史报告

本轮阅读并核对了：

| 文档 | 报告自身基线 | 可使用的范围 |
| --- | --- | --- |
| `docs/CURRENT_PRODUCT_SCOPE.md:35` | O，2026-10-09 Phase 0-A 静态审计 | 确认当时 24+1 候选、旧用户入口和内部服务边界 |
| `docs/reports/PHASE_3B_READING_REPORT.md` | `5a65d5e…` | 阅读实现及限制；原工作树保留检查的历史说明 |
| `docs/PHASE_3C_REVIEW_REPORT.md` | `242eb1b…` | 新回忆、自评、历史、复习合同；24+1 内容保留的历史说明 |
| `docs/reports/PHASE_3D_AI_TASKS_REPORT.md` | `63bd828…` | AI 任务候选合同、旧路径未整体替换、历史快照兼容限制 |
| `docs/product/PRODUCT_FACT_AUDIT.md:10` | `af4d306c8d58994f77376dc013a5b7727c8cd731`，2026-07-20 | 更早产品事实背景；不能作为 M 的入口或评分现状 |

**未找到可独立核对的“N1–N3 Git 审计完整原报告”。** 在当前 docs 及本地历史引用所显示的相关文档中，未找到包含完整三方逐文件结论的对应原报告。因此，本报告不声称已读过该报告，也不继承未见原文的结论。

能够复核的历史结论是：

- `docs/CURRENT_PRODUCT_SCOPE.md:110` 记录 24 个修改文件和 1 个未跟踪文件。
- 3C / 3D 报告记录原工作树保留检查。
- 本轮实际状态仍为同一 24+1 文件集合，原 HEAD 仍为 O。

这只能证明本轮观察及与已有文字记录的一致性，不能补造此前冻结全过程的证据。

### 2.3 本轮冻结内容身份

本轮读取的跟踪文件完整 binary diff：

```text
SHA-256:
aa1d71b72b4c3be424687df148a978e3a4a5e11088eff9207b8f7f032840684b
```

未跟踪辅助文件：

```text
backend/tests/no_key_fixtures.py
SHA-256:
b8776b9f21d049a7f42390bfd04bb3ec693c4d5f5a0ffbe1713c5f336629afeb
```

审查开始和结束时上述两个哈希一致；当前审查工作树没有文件修改。该身份用于本轮只读比较，不代表 F 已通过验证。

## 3. 25 文件逐项三方比较

下表中：

- `M=O`：本轮内容比较确认主线文件与旧基线字节相同。
- `M≠O`：主线已有后续变化。
- 24 个跟踪文件均为 `F≠O` 且 `F≠M`。
- 第 25 项在 O / M 中均不存在。

`DO_NOT_PORT` 表示不要原样移植该冻结文件或补丁；不表示其中所有问题都可忽略。需要处理的剩余问题由后文分类表单独定义。

| # | 文件 | 三方差异及可定位证据 | 处置分类 |
| --- | --- | --- | --- |
| 1 | `backend/app/api/documents.py` | `M≠O`。F 将旧生成失败码改为 `NO_GROUNDED_MATERIAL`；M 保留旧 `generate_questions()` 的 `NO_KEY_POINTS`，另有阅读及新 recall/AI API。M `:792`、`:820` | **DO_NOT_PORT**；旧失败原因表达应随实际生成边界修正 |
| 2 | `backend/app/services/answer_service.py` | `M≠O`。F 整体收窄评分为有来源二值判断或 exact typed retrieval；M 只为新两条路径增加 unknown bypass。M `_judge_persisted_text_answer():165`；F 同函数 `:164` | **DO_NOT_PORT**；用户可达旧评分另列必须处理项 |
| 3 | `backend/app/services/learning_unit_service.py` | `M≠O`。F 改完整片段摘要、要点、难点及章节分组；M 已吸收 chunk 去重和章节 gate，未吸收派生文本修复。M `:135`、`:204`、`:268` | **DO_NOT_PORT**；保真剩余项应选择性修复 |
| 4 | `backend/app/services/question_service.py` | `M=O`。F 删除旧多模板生成，改成一个 `no_key_open_recall`；M 另建 3C / 3D 服务，旧生成器保持不变。M `_build_rule_based_questions():969`；F `:714` | **DO_NOT_PORT**；不以旧生成器整体替换正式新路径 |
| 5 | `backend/app/services/text_chunker.py` | `M≠O`。F 改标题偏移和完整行分块，但继续 strip 行；M 增加保留 SourceBlock 的原子分块，page-only 分支仍旧。M `:19`、`:148`；F `chunk_pages()` | **DO_NOT_PORT**；覆盖会破坏 SourceBlock / sourceSegments 合同 |
| 6 | `backend/app/storage/history.py` | `M≠O`。F 新增旧候选 generation version；M 已支持新路径身份、冻结 AI context 和 retained revision 作答。M `:48`、`:53`、`:262`；F `instrument_snapshot()` | **DO_NOT_PORT**；保留主线不可变快照与历史执行边界 |
| 7 | `backend/tests/test_answer_service.py` | `M=O`。F 将开放题评分断言改为 unknown，另外构造有来源二值题验证 Weakness。M `test_judge_answer_correct():105` | **DO_NOT_PORT**；按最终兼容评分合同择取反例 |
| 8 | `backend/tests/test_answer_weakness_api.py` | `M=O`。F 用二值题替代开放题失败样例。M `test_answer_wrong_creates_weakness():133` | **DO_NOT_PORT**；不能直接改期望而免除旧入口风险 |
| 9 | `backend/tests/test_document_parsers.py` | `M≠O`。F 增加 DOCX 原字符偏移和重复标题 page-only 测试；M Parser 已改为 SourceBlock，正文不依赖该旧分块入口 | **DO_NOT_PORT**；优先扩展 `test_source_fidelity.py:48` 的正式调用覆盖 |
| 10 | `backend/tests/test_document_reprocess_api.py` | `M=O`。F 用历史失败辅助构造替换真实评分，再增加三主题 DOCX 开放回忆流程。M `test_reprocess_preserves_markdown_identity_and_regenerates_learning_units():243` | **DO_NOT_PORT**；历史保留断言与真实评分断言应分开 |
| 11 | `backend/tests/test_evidence_aggregation.py` | `M=O`。F 改 historical scorer 为新的 exact 结果；M 特意保留旧评分与派生 Evidence 不一致案例。M `test_old_scorer_cannot_determine_support_or_contestation():206` | **DO_NOT_PORT**；不能丢失 scorer / Evidence 分离覆盖 |
| 12 | `backend/tests/test_evidence_history.py` | `M=O`。F 构造独立二值 Instrument，并调整批次及 context 期望。M `test_snapshot_and_context_remain_interpretable_without_old_chunks():124` | **DO_NOT_PORT**；保留旧 history 回归，新增合同另测 |
| 13 | `backend/tests/test_evidence_interpretation.py` | `M=O`。F 新增 exact alias / 评分适用性断言，并替换旧否定评分案例。M `:187`、`:196` | **DO_NOT_PORT**；新增内部 scorer 不是 alpha 前提 |
| 14 | `backend/tests/test_goal_objective_model.py` | `M=O`。F 将新开放活动改为 unknown，另 seed 历史失败。M `test_real_reprocess_preserves_grounding_membership_and_unbound_evidence():470` | **DO_NOT_PORT**；内部模型保留测试不等于正式学习路径 |
| 15 | `backend/tests/test_idempotent_generation.py` | `M=O`。F 调整为一个 unknown Attempt 加一个 seeded 历史失败。M `test_generate_questions_after_answer_attempt():146` | **DO_NOT_PORT**；新旧生成幂等合同分别验证 |
| 16 | `backend/tests/test_instrument_objective.py` | `M=O`。F 将非 typed bound Instrument 作答改为 unknown，并 seed 旧复习链。M `:258`、`:280` | **DO_NOT_PORT**；Objective-bound 语义扩展 **DEFER** |
| 17 | `backend/tests/test_learning_unit_service.py` | `M=O`。F 增加标识符、完整片段、无虚构难点和同页来源断言；M 仍要求摘要硬截断。M `test_extract_summary_long_truncates():141` | **DO_NOT_PORT**；其中保真断言适合随最小修复选择性重建 |
| 18 | `backend/tests/test_multi_question_flow.py` | `M=O`。F 删除旧六题生成 / shuffle 断言，改为单任务及人工历史题。M `test_rule_generation_creates_real_multi_question_metadata():134` | **DO_NOT_PORT**；不能整体删除旧兼容交付覆盖 |
| 19 | `backend/tests/test_observation_semantics.py` | `M=O`。F 改 scorer、observation kind 及二值复习期望。M `test_free_text_is_not_self_report():128` | **DO_NOT_PORT**；skip / unknown / replay 现有回归须保留 |
| 20 | `backend/tests/test_question_service.py` | `M=O`。F 删除概念猜测和模板 helper 测试，新增完整来源开放任务。M `test_generate_questions_result_falls_back_when_llm_not_configured():629` | **DO_NOT_PORT**；正式无 Key 合同由 3C 服务承担 |
| 21 | `backend/tests/test_questions_api.py` | `M≠O`。F 改类型、失败码及 unknown 期望；M 已有后续安全交付变化，旧生成接口仍在。M `test_rule_judgment_delivery_is_answerable_by_visible_text_only():161` | **DO_NOT_PORT**；避免覆盖后续 API 回归 |
| 22 | `backend/tests/test_review_tasks.py` | `M=O`。F 为 latest-evidence 场景构造二值题和冻结来源。M `test_repeated_wrong_answer_keeps_task_on_latest_weakness_evidence():340` | **DO_NOT_PORT**；旧 ReviewTask 当前行为不能仅靠换 fixture 隐去 |
| 23 | `backend/tests/test_review_validation.py` | `M=O`。F 大量将开放答案替换成“正确 / 错误”，保留事务、关联和 replay 检查。M `:223`、`:1094` | **DO_NOT_PORT**；旧开放复习风险必须另留回归 |
| 24 | `backend/tests/test_text_chunker.py` | `M=O`。F 改 page-only 长行分块期望、增加 remap / overlap；M SourceBlock 正式覆盖另在 `test_source_fidelity.py:135` | **DO_NOT_PORT**；page-only 行为调整须独立评价 |
| 25 | `backend/tests/no_key_fixtures.py` | O / M 不存在，F 未跟踪。`seed_historical_failure():7` 直接插入 wrong Attempt 和 WeaknessItem，服务于历史保留测试 | **DO_NOT_PORT**；可借鉴 fixture 思路，不能当作生产评分修复或 E2E 证据 |

**事实：** 该候选涉及 6 个生产文件、18 个测试文件和 1 个未跟踪测试辅助文件。没有前端自主核对或完整历史 UI 改动，也没有正式新路径所需的持久化结构扩展。

**静态判断：** F 即使原样移植，也不能替代 M 的 3C / 3D 最低闭环；反而会覆盖后续 SourceBlock、generation identity、原始回答保留或 retained revision 合同。

所有上述测试：**NOT RUN**。

## 4. N1–N3 与 Phase 3A–3D 替代矩阵

以下按候选内容将 N1–N3 分为资料组织、无 Key 生成、评分适用性三组；这是本报告的工作映射，不补造未找到的独立编号合同。

| 旧候选方案 | Phase 3A | Phase 3B | Phase 3C | Phase 3D | 当前剩余与处置 |
| --- | --- | --- | --- | --- | --- |
| N1：DOCX 标题 offset 修正 | SourceBlock 和 occurrence position 替代原始 offset → 归一化字符串映射 | 阅读直接使用来源块 | 使用可靠阅读准入 | 使用可靠阅读及实际正文 | 旧 page-only remap **DO_NOT_PORT** |
| N1：章节边界分块 | 主线按 SourceBlock.section 分组 | 阅读保留原块身份 | 引用冻结完整阅读 | AI 材料绑定选定 chunk / reading | DOCX / MD 方案已替代；PDF / PPTX 边界 **FIX_IF_REPRODUCED** |
| N1：LU 不跨章节、同页不丢来源 | 主线已吸收章节 gate 和按 chunk 去重 | 所有选定来源可进入正文 | 来源冻结 | 来源 allowlist | 已吸收部分 **DO_NOT_PORT** |
| N1：摘要、要点、难点完整片段 | 未整体吸收 | 完整阅读绕过摘要截断 | 无 Key 不使用规则要点作参考 | AI 不用摘要 / 要点作正文 | 派生文本保真仍有缺口，见 G02 |
| N2：一个有来源开放回忆 | 未承担任务生成 | 提供可靠正文 | 独立 `source_bound_recall_v1` 正式替代 | AI 入口与基础路径独立 | `no_key_open_recall` 整体替换 **DO_NOT_PORT** |
| N2：无法核验来源时拒绝生成 | 来源 resolver | UNLOCATABLE | `NO_RELIABLE_TASK` | 原文 / DB / Revision 校验 | 新路径已实现；旧生成状态另处理 |
| N2：generation provenance | 来源 / Revision 身份 | 阅读身份 | 插入时冻结基础路径身份 | 冻结 Provider / Model / Prompt / batch 等 | 旧 generation version 补丁 **DO_NOT_PORT** |
| N3：所有开放题 unknown | 未承担 | 未承担 | 对新基础 Instrument bypass | 对新 AI Instrument bypass | 正式新路径已替代；旧可达入口仍须处理 |
| N3：有来源二值判断 | 未吸收 | 未吸收 | 不需要 | 不需要 | 作为未来窄评分合同 **DEFER**，非 alpha 必需 |
| N3：exact Objective retrieval scorer | 既有内部模型继续保留 | 不影响阅读 | 新基础任务无 Objective target | 新 AI 任务无 Objective target | 改写内部历史 scorer **DEFER / DO_NOT_PORT** |
| N3：unknown 不生成错误薄弱点 | 既有观察语义 | 不改变 | 新路径保持 unknown | 新路径保持 unknown | 旧开放题仍可能先被误判，见 G01 |
| F 未覆盖：自评追加修订、全部历史、主动复习 | 不承担 | 提供历史正文 | 新表 / API / UI / 手动 ReviewTask | 复用 3C | 不应继续登记为“尚未实现”；实际验收 **NOT RUN** |

“已替代”表示当前源码存在相应实现，不表示本轮验证通过。

## 5. 正式新路径与旧兼容入口的可达性

### 5.1 正式无 Key 路径

**事实：**

```text
ReadingPage / 工作台链接
→ /recall/{documentId}/{unitId}
→ RecallPage.start()
→ POST /api/documents/{doc}/learning-units/{unit}/recall
→ recall_service.create_recall()
→ document_reading.read_learning_unit()
→ 插入 Question + 冻结 Snapshot
→ submitRecall()
→ submit_recall()
→ submit_answer_in_connection()
→ 保存 unknown Attempt
→ 自评 / 历史 / 显式再次复习
```

可定位证据：

- 路由：`frontend/src/routes/index.tsx:26`、`:27`。
- 阅读入口：`frontend/src/pages/ReadingPage.tsx:47`。
- 显式创建：`frontend/src/pages/RecallPage.tsx:35`。
- API：`backend/app/api/recall.py:39`、`:54`。
- 可靠正文准入及插入：`backend/app/services/recall_service.py:90`。
- scorer bypass：`backend/app/services/answer_service.py:171`。
- 提交事务及复习绑定：`backend/app/services/recall_service.py:183`。

`create_recall()` 没有模型调用；参考来自持久化 reading blocks，不来自 LU 摘要或猜测概念。该路径的静态接通不能由旧模板测试代替验证。

### 5.2 正式 AI 路径

**事实：**

```text
/read 或工作台的 AI 学习任务链接
→ /recall/{doc}/{unit}?mode=ai
→ 显式生成
→ POST /api/documents/{doc}/learning-units/{unit}/ai-tasks
→ ai_learning_service.generate_ai_tasks()
→ 来源范围 + 完整阅读 + 实际正文校验
→ Provider 请求
→ 候选结构 / 身份 / 引用准入
→ 冻结 generation provenance 与参考
→ 共用提交、自评、历史、复习
```

证据：

- `frontend/src/pages/ReadingPage.tsx:48`。
- `frontend/src/pages/RecallPage.tsx:38`。
- `backend/app/api/recall.py:80`。
- `backend/app/services/ai_learning_service.py:120`、`:134`、`:176`、`:205`。
- 新 AI 任务与基础回忆共同进入 `is_self_checked_task()`，见 `backend/app/storage/history.py:48`。

该 API 没有调用旧规则 fallback。保存的任务身份来自原生成事实，复用历史任务先于当前配置检查，见 `ai_learning_service.py:125`。

### 5.3 旧工作台训练仍可达

**事实：**

```text
学习地图“进入工作台”
→ /study/{documentId}
→ StudyWorkbenchPage.loadQuestions()
→ getQuestions()
→ 没有题目时 generateQuestions()
→ POST /api/learning-units/{unit}/generate-questions
→ question_service.generate_questions_for_learning_unit()
→ 旧 LLM / 规则模板
→ submitAnswer()
→ POST /api/questions/{question}/answer
→ answer_service.submit_answer()
→ 旧关键词 scorer
```

证据：

- `frontend/src/pages/AnalysisPage.tsx:411`、`:727`。
- `frontend/src/pages/StudyWorkbenchPage.tsx:374`、`:378`、`:488`。
- `frontend/src/lib/api.ts:357`、`:405`。
- `backend/app/api/documents.py:792`、`:947`。
- `backend/app/services/question_service.py:969`。
- `backend/app/services/answer_service.py:179`。

**静态推断：** 对没有新回忆 / AI Instrument 的当前 LU，用户从地图进入工作台，可以自动生成旧题并提交旧评分。该路径没有成为“只存在于内部的死代码”。

工作台新增了三条新导航链接，但正文仍展示“当前阶段：主动回忆”，见 `StudyWorkbenchPage.tsx:887`、`:895`。因此，不能仅凭存在新链接就认定用户能够明确区分正式新合同与旧模板训练。

另一个连接点是新记录的“继续学习”仍回到 `/study/{doc}`，见 `frontend/src/components/study/LearningRecordView.tsx:94`。具体会选中新 Instrument 还是旧 Instrument，取决于该 LU 的持久化题目及 next-practice 选择，不应作统一运行断言。

### 5.4 旧薄弱点复习及深链接仍可达

**事实：**

```text
WeaknessPage
→ /study/{doc}?reviewTaskId=...
→ 开始 / 完成回看
→ validation-question
→ submitReviewValidation()
→ POST /api/review-tasks/{review}/validate
→ review_validation_service.submit_review_validation()
→ submit_answer_in_connection()
→ 与普通作答共用评分
```

证据：

- `frontend/src/pages/WeaknessPage.tsx:100`、`:107`。
- `frontend/src/pages/StudyWorkbenchPage.tsx:1540`。
- `frontend/src/lib/api.ts:535`、`:552`。
- `backend/app/api/review_tasks.py:299`、`:320`。
- `backend/app/services/review_validation_service.py:246`。

旧复习链要求 WeaknessItem 及关联完整，并保留 current-revision gate，见 `review_validation_service.py:114`、`:241`。所以不是所有旧历史题都可执行；但仍为当前 revision 的旧题和复习任务有明确可达入口。

新手动复习采用 null WeaknessItem，经 recall API 执行；旧队列 SQL 使用 WeaknessItem inner join，见 `backend/app/storage/repositories.py:517`。两条复习链不能混为一条。

## 6. 旧关键词误判入口与静态反例

### 6.1 主线算法仍与 O 相同

`backend/app/services/answer_service.py:56` 的 `_judge_answer()`：

1. 完整字符串相等即 correct。
2. 以中文逗号、句号、分号、顿号和换行拆参考答案。
3. 每个片段只取前最多 15 个字符。
4. 检查这些字符是否出现在回答中。
5. 匹配比例达到 0.5 即 correct。

它没有否定识别、语义同义关系或开放答案适用性证明。新路径在调用前 bypass；旧路径继续使用它。

### 6.2 静态构造反例

以下均为 **SYNTHETIC_REGRESSION 静态构造**，测试 **NOT RUN**。

| 反例 | 输入构造 | 按源码推导 | 风险 |
| --- | --- | --- | --- |
| 否定含关键词 | 参考：`内在认知负荷来自知识元素的相互依赖关系`；回答：`“内在认知负荷来自知识元素的相互依赖关系”这一说法并不成立。` | 参考片段的前 15 字仍在回答中，达到匹配门槛，返回 correct | 否定被包装为正确 |
| 同义改写 | 参考：`主动回忆要求学习者在没有提示的情况下尝试提取知识`；回答：`先遮住材料，凭记忆写出所学内容，再打开资料检查遗漏。` | 无对应 literal snippet 时返回 wrong | 合理改写可能生成错误薄弱点 |
| 缺一半关键条件 | 参考包含两个长度合格、分隔开的必要要点；回答仅逐字包含其中一个 | 1/2 匹配即 correct | partial 内容可能被判为完整正确 |
| 短判断答案附解释 | 标准为“正确”，回答为“正确，因为……” | 不等于标准；短标准进入相应 wrong 分支 | 有解释的答案不能由语义评价处理 |

主线测试文件本身也保留旧 scorer 与 Evidence 解释不一致的样例：

- `backend/tests/test_evidence_interpretation.py:196`：否定文本的旧评分期望为 correct，派生 criterion 期望为 not_met。
- `backend/tests/test_evidence_aggregation.py:206`：同义 alias 的历史 scorer 与派生支持不同。

这些是**测试源码中的断言事实**，本报告没有执行它们，测试状态仍为 **NOT RUN**。

### 6.3 后果必须分层

旧 wrong / partial 可以创建或更新 WeaknessItem，见 `answer_service.py:300`。旧复习 correct 可以转为 `validated`，见 `review_validation_service.py:107`、`:286`。

但不能进一步笼统声称：

> 所有旧关键词误判都会直接污染正式能力 Evidence。

generic / unbound Question 在 Evidence interpreter 中被排除，见 `backend/app/services/evidence_interpretation_service.py:86`。typed 内部 Instrument 则使用独立 criterion 重新解释，不由旧 scorer result 决定贡献，见同文件 `:183`、`:197`。

因此：

- 用户反馈、WeaknessItem、ReviewTask 仍可受旧误判影响。
- 正式能力 Evidence 是否受影响，要检查 exact target、Snapshot、observation、condition 和 criterion。
- WeaknessItem 或 `validated` 本身不是 Formal Verification。

### 6.4 建议边界

**MUST_FIX_BEFORE_E2E：** 在正式验收候选中明确处理旧可达开放题的评价边界。

可选设计方向是：

- 对新提交的高风险旧开放回答弃判，同时保留旧历史评价；或
- 将旧训练入口明确收束为兼容表面，引导到正式新路径，并审查仍可达的复习及深链接。

具体选择不是本报告的最终产品决策。仅添加新入口文案，不能阻止旧 API 继续产生新误判；仅替换旧生成器，也不能解决已保存旧题的再次回答。

不建议为 alpha 引入通用 AI 语义评分，也不建议直接移植 F 的整套二值 / Objective scorer。

## 7. unknown、自评、历史与 Evidence 的 P0 边界

| 对象 / 事件 | M 的实现事实 | P0 边界 |
| --- | --- | --- |
| 新基础回忆 / AI 回答 | `is_self_checked_task()` → unknown，不调用旧文本 scorer | unknown 是未评价，不表示错误或掌握 |
| 明确 skip | 拒绝同时带回答；保存 skip observation；无错误薄弱点 | 保留活动事实，不能伪装失败 |
| 空答 | 422，要求使用明确 skip | 不创建伪失败 Attempt |
| 四档自评 | 单独 append 到 `attempt_self_assessments` | 主观记录，不覆盖系统评价或原始回答 |
| 自评修订 | 保留每次身份和时间，有禁止 update/delete 的 trigger | 不静默替换旧事实 |
| 历史 GET | SQLite `mode=ro`；从原 Question / Snapshot / Attempt 读取 | 不生成题、不补来源、不重评分、不懒创建 ReviewTask |
| 新手动复习 | 原 Question / Snapshot，加独立 Attempt；unknown 后保持 awaiting_validation | 完成本次行为不等于能力验证 |
| 旧评价 | 历史页标为“当时评价” | 不用新规则改写旧 result |
| 能力 Evidence | exact Objective-bound 的内部派生服务 | 新 generic 回忆 / AI 任务不自动建立目标绑定或能力贡献 |

证据：

- `backend/app/services/answer_service.py:215`、`:222`、`:265`、`:279`。
- `backend/app/services/recall_service.py:43`、`:117`、`:169`、`:222`、`:241`。
- `backend/app/storage/schema.sql:130`、`:139`。
- `frontend/src/components/study/LearningRecordView.tsx:28`、`:58`、`:87`。
- `backend/app/services/evidence_interpretation_service.py:86`、`:141`。
- `backend/app/services/evidence_aggregation_service.py:39`。

### 7.1 新路径已实现，不能继续写成“完全缺失”

自评保存、修订、资料历史和显式再次复习已经有 API、持久化和 UI。其真实闭环验收仍为 **NOT RUN**，但“未实现”与“未验收”必须分开。

### 7.2 历史身份与 retained revision

新回忆 / AI Instrument 在冻结参考一致时可以对 retained revision 作答，见 `backend/app/storage/history.py:53`。旧题仍要求 current revision，不能为了便利统一放开所有旧题 gate。

历史页允许缺完整来源时准确显示限制，见 `recall_service.py:137`；阅读器可以返回 UNLOCATABLE 而不替换成新正文，见 `document_reading.py:152`。

**设计建议：** 保留该边界，避免把“旧历史可读”升级为“所有旧题都必须重新执行”。完整旧题迁移或重评分不是 alpha 最低历史要求。

### 7.3 待复现的历史异常形状

`recall_service._detail():125` 对 JSON 顶层及嵌套对象没有全面类型检查。例如 Snapshot 为合法 JSON 数组，或 `evaluationCriterion` 为数组时，后续 `.get()` 会异常；`list_history():179` 对全部记录调用 `_detail()`，单条异常可能影响整份列表。

3D 的 `_existing():105` 已防御这些异常形状，但防御只用于 AI 历史复用，不自动覆盖 history detail。

分类：**FIX_IF_REPRODUCED**。

这是可静态构造的容错风险；本轮没有确认正常旧库或实际历史数据存在这种形状。应使用隔离旧库样例复现，不读取或改写真实用户数据库。若正式升级样例出现该问题，则升级为历史 P0 阻塞。

## 8. Parser / Chunk / LU 保真：已解决项与剩余反例

### 8.1 旧 DOCX 标题错位方案已被正式替代

O / F 的方案围绕原始字符串 offset 与归一化文本处理：

- O `_build_text_stream()` 先归一化，再直接复用原 offset。
- F 按 offset 区间分别归一化，但完整行仍 strip。

M 的正式 DOCX / Markdown 导入使用 `parsed_doc.blocks`：

- `backend/app/services/document_ingestion.py:123` 将 blocks 交给 chunker。
- `backend/app/services/text_chunker.py:165` 进入 SourceBlock 分支。
- `backend/app/services/document_parsers.py:51` 用完整 heading path 和 source position 区别重复标题。
- `_chunk_source_blocks():19` 不 strip 原块、不跨 section overlap。

**静态结论：** 原 DOCX offset 问题不应原封不动继续登记为 M 的正式导入缺口。保留的 page-only helper 不是 DOCX 正式主链证据。

M 也已有固定来源资产和断言，见：

- `backend/tests/fixtures/source-fidelity/README.md`。
- `backend/tests/test_source_fidelity.py:48`、`:89`、`:135`。

这些是三个冻结合成样例，不是完整真实四格式验收集。测试 **NOT RUN**。

### 8.2 同页来源与章节聚合已吸收

O 按 page 去重 SourceRef；F 按 chunk 去重。M 已采用按 chunk 去重，见 `learning_unit_service.py:204`。

M 还拒绝非正聚合因子，并在 section 改变时开启新 LU，见 `:268`、`:271`。

**静态结论：** 同页多 chunk 引用丢失和不同 section 强制合并这两项已存在主线修复，不需要整体移植 F。

### 8.3 LU 规则要点仍会拆坏技术标识符

**事实：** `learning_unit_service.py:152`、`:175` 仍以 `[。；.;\n]+` 分句；要点超 100 字和难点超 80 字仍截断。没有难点标记时仍取中间句作为可能难点，见 `:184`。

静态反例：

```text
请按照教程中的完整流程调用 matplotlib.pyplot 并将图像保存到 lesson_chart.png。
```

按英文句点拆分后，候选片段含 `matplotlib`、`pyplot … lesson_chart`，而 `.png` 片段过短可能被丢弃。被保存和展示的要点不再是完整标识符。

再如长句尾部含“仅在……条件下”时，97 字截断可能留下没有限定条件的派生要点。

**边界：**

- 这不意味着完整正文已经丢失：3B 正文使用来源块。
- 3C / 3D 不把这些规则要点当作参考正文，见 `recall_service.py:107`、`ai_learning_service.py:134`。
- 但地图和旧工作台仍展示、使用这些派生字段。地图称其“核心要点”，见 `frontend/src/pages/AnalysisPage.tsx:780`；补充提示使用 difficulties，见 `:795`。

分类：**MUST_FIX_BEFORE_E2E**，针对用户可见的关键标识符破坏和派生性质表达作最小修复。规则摘要可继续是预览，不需要将全部摘要改成无限长度正文；高级语义摘要仍 **DEFER**。

### 8.4 Markdown 图片目标地址在有效正文中省略

**事实：** `document_parsers._inline_text():94` 对普通 link 输出目标地址；对 image 只输出子文本 / alt，没有输出 `src`，见 `:104`。

静态反例：

```markdown
# 文件定位

请检查 ![训练图示](lesson_chart.png) 对应的文件。
```

推导出的有效正文保留“训练图示”，省略 `lesson_chart.png`。原始 source quote 仍可保留该地址，但阅读有效正文及 AI `context` 采用转换后的 text：

- 派生来源 relation：`document_parsers.py:74`。
- reading 有效正文：`document_reading.py:109`。
- AI context：`ai_learning_service.py:151`。

来源 resolver 对派生文本验证 display hash，见 `source_traceability.py:134`；它证明派生结果与当时捕获一致，**不证明转换保留了全部学习事实**。

分类：**MUST_FIX_BEFORE_E2E**，应保留这类已有文字目标地址，或明确拒绝 / 限制可能损坏关键事实的转换。这不要求图片 OCR、图片理解或复杂版面恢复。

运行及实际样例影响：**NOT RUN / 待复现**。

### 8.5 PDF / PPTX page-only 分块仍可切断长行

**事实：**

- `_normalize_page_text():69` strip 每行。
- `chunk_pages():168` 为 PDF / PPTX 保留 page-only 分支。
- `:180` 仍直接按字符窗口截取。

静态反例是一个长度跨越 chunk 边界的代码行或技术标识符：一部分进入前 chunk，另一部分进入后 chunk；overlap 不能保证完整原子进入某个任务材料。

3B 阅读返回完整保留页 / 幻灯片，见 `document_reading.py:126`。所以不能把 chunk 截断直接说成阅读器只展示截断片段。

但 3D `_material():92` 在页文本中找到唯一 normalized chunk 后映射回原文 span；它检查唯一定位，不检查所选 span 是否为完整句、完整标识符或完整代码单元。

分类：**FIX_IF_REPRODUCED**。

若正式固定样例的关键项跨边界并进入不完整任务 context，应最小修复或拒绝该任务；不能仅以 PAGE_SCOPE 文案免除关键资料完整性。暂不据此整体替换 PDF Parser 或移植 F 的全局分块方案。

### 8.6 PDF 首尾 whitespace 与 PPTX 空幻灯片

- PDF `parse_pdf():32` 对每页提取结果 `.strip()`，页首 / 页尾代码 whitespace 可能被删。分类：**FIX_IF_REPRODUCED**；需真实提取输出确认，不能声称 PyMuPDF 已复现该事故。
- PPTX `parse_pptx():346` 不保存空白幻灯片，但保留原 slide number。
- 当选定 chunk 覆盖的编号区间含缺失空幻灯片时，reading 返回 UNLOCATABLE，见 `document_reading.py:141`。

PPTX 空幻灯片情形目前是明确拒绝，不是假成功。是否需要对受支持固定样例调整页范围，应 **FIX_IF_REPRODUCED**；全面幻灯片布局、图表、备注和 OCR 为 **DEFER**。

### 8.7 不应新增的解析 P0

以下不因本次审查升级为 P0：

- 全面 OCR、复杂扫描件恢复。
- PDF 多栏视觉版面重建。
- PPTX 图表、组合对象、动画、备注完整还原。
- 通用 rich document viewer。
- 全面替换为新的解析框架。

已有不支持结构应继续明确失败。DOCX 对修订、字段、绘图、公式、合并 / 嵌套表格的拒绝见 `document_parsers.py:182`、`:264`、`:280`。不能将这种诚实失败等同于静默正文损坏。

## 9. 剩余工作分类与建议

以下是审查建议，不是最终产品决策。

| ID | 剩余工作 | 分类 | 原因与证据 |
| --- | --- | --- | --- |
| G01 | 收束用户可达旧开放题的新提交评分及复习评价边界 | **MUST_FIX_BEFORE_E2E** | 地图、工作台、复习及深链接均可到达旧 scorer；否定、同义改写和半覆盖误判具有明确静态机制。`answer_service.py:56`；`StudyWorkbenchPage.tsx:378`；`review_validation_service.py:246` |
| G02 | 修复 LU 派生要点的标识符 / 关键条件破坏，并明确规则派生性质 | **MUST_FIX_BEFORE_E2E** | 英文句点拆分与硬截断仍存在，用户可见。`learning_unit_service.py:149`、`:169`；`AnalysisPage.tsx:780` |
| G03 | 保留 Markdown 图片等文字目标地址，或明确限制该转换 | **MUST_FIX_BEFORE_E2E** | image src 被有效正文及 AI context 省略；来源存在不能证明事实完整。`document_parsers.py:104`；`ai_learning_service.py:151` |
| G04 | 将验收候选、当前实现文档和正式路径清单绑定同一身份 | **MUST_FIX_BEFORE_E2E** | 当前文档仍把已提交实现写为候选，阶段表保留旧状态。`CURRENT_PRODUCT_SCOPE.md:5`、`:39`；`ACTIVE_DEVELOPMENT_ROADMAP.md:44` |
| G05 | PDF / PPTX 长行、标识符及关键限定条件跨 chunk 边界 | **FIX_IF_REPRODUCED** | page-only 字符切块仍在；reading 完整不保证 AI selected span 完整。`text_chunker.py:179`；`ai_learning_service.py:92` |
| G06 | PDF 页首 / 页尾代码 whitespace | **FIX_IF_REPRODUCED** | `.strip()` 机制明确；真实固定样例影响未确认。`pdf_parser.py:32` |
| G07 | PPTX 空幻灯片导致范围阅读拒绝 | **FIX_IF_REPRODUCED** | 目前 fail closed；如果固定受支持样例受阻，应最小处理范围。`document_parsers.py:346`；`document_reading.py:141` |
| G08 | 异常历史 Snapshot / nested JSON 使整个历史列表不可读 | **FIX_IF_REPRODUCED** | `_detail()` 的对象类型假设可能传播到全部列表；没有实际旧库事故证据。`recall_service.py:125`、`:179` |
| G09 | 旧生成 API 的原因与 fallback 状态表达 | **MUST_FIX_BEFORE_E2E**，随 G01 收束 | 仍只返回 `NO_KEY_POINTS`；没有新 AI API 的路径状态表达。`documents.py:820`；`question_service.py:1168`。若保留为可用入口，应准确表达真实失败及生成身份 |
| G10 | F 的整套 `no_key_open_recall` 生成替换与 generation version | **DO_NOT_PORT** | 3C 已有独立正式合同，F 缺自评 / 历史 / 手动复习完整持久化，不应覆盖主线 |
| G11 | F 全局 chunker、history、answer 文件覆盖 | **DO_NOT_PORT** | 会覆盖 SourceBlock / sourceSegments、原始 whitespace、retained revision 和新 generation identity 合同 |
| G12 | F 的测试期望整体迁移及测试辅助文件直接纳入 | **DO_NOT_PORT** | 依赖 F 行为，部分用 seed 替代实际评分。应择取反例并绑定最终实现，不能只改断言消除风险 |
| G13 | exact Objective retrieval scorer、统一二值评分框架 | **DEFER** | 现有 Evidence 服务可独立解释；正式新路径不用该能力，不是完成 P0 的必要前提 |
| G14 | Goal / Policy / Today-first、自动调度、正式能力认证 | **DEFER** | PRD 明确延期；内部服务存在不等于此次需要用户集成 |
| G15 | 通用开放回答 AI 自动评分、高级语义 LU、独立历史中心 | **DEFER** | 分别属于批准的 DEFER 或 P1，不能因旧评分风险隐式扩范围 |

G01 / G09 可以通过一个明确的兼容入口方案共同收束。这里要求解决真实评价与入口边界，不要求保留或移植 F 的实现方式。

## 10. Windows E2E 阻塞与正式 AI 验收边界

### 10.1 当前是验收证据缺口，不是已确认 Windows 运行失败

本轮没有运行 Windows、native Tauri、portable package 或升级流程。因此不能写成：

- Windows 已启动失败；
- Windows Parser 已崩溃；
- portable 已遗漏某个依赖；
- 原生桌面流程已走通。

历史 3B / 3C / 3D 报告中的浏览器集成使用开发服务和共享 React 路由。`docs/READING_API_CONTRACT.md:68` 明确其不是 native IPC、启动、打包或 Windows E2E。

### 10.2 正式验收前需要形成的证据

| 项目 | 本轮状态 | 分类及说明 |
| --- | --- | --- |
| 明确 Windows 候选代码与包身份 | **NOT RUN** | **MUST_FIX_BEFORE_E2E**：准备可归属的候选，而非使用版本名称代替 SHA / 包身份 |
| 新解析依赖在 portable runtime 中实际存在并可导入 | **NOT RUN** | **MUST_FIX_BEFORE_E2E** 的准备核对；不能推断漏包。主线新增 `python-docx` / `markdown-it-py`，见 `backend/pyproject.toml:16` |
| 无 Key 原生启动及资料入口 | **NOT RUN** | 必须在 Windows 候选包验证，不以浏览器路由覆盖替代 |
| 四格式导入、正文、位置表达和失败路径 | **NOT RUN** | 绑定实际样例、标注和输出；合成 MD / DOCX 资产不能代表全部真实四格式 |
| 新回忆 → 提交 → 自评修订 → 重开历史 → 再次复习 | **NOT RUN** | 需实际持久化及重启观察，不能只看 API / UI 静态连通 |
| 旧库升级、Snapshot / Attempt / Review 保留 | **NOT RUN** | 3C 放宽 WeaknessItem FK 涉及表重建。`backend/app/storage/database.py:148` |
| 旧入口、复习及深链接的评分边界 | **NOT RUN** | G01 应先收束，避免正式测试绕过仍可达风险 |
| 真实 AI 固定 12 任务的逐题人工核验 | **NOT RUN** | 不能用结构准入数量、Mock 或连接测试代替 |
| 原生启动、关闭、重开及脱离开发服务器运行 | **NOT RUN** | 应覆盖 Tauri / 本地后端 / portable 组合 |

portable 脚本复制实际环境的 site-packages，见 `scripts/package_windows_portable.ps1:455`、`:468`，runtime builder 则复制该目录。由此可知包内容取决于构建环境；本轮没有证据证明新依赖缺失，也没有证据证明依赖完整。

“必须处理后才能作为正式验收候选”不禁止以后进行探索性试跑；但探索性试跑或部分成功不能成为 Phase 4 全面通过声明。

### 10.3 Phase 4C 候选只能作为上下文

本地候选引用确认为：

```text
b443274223192e5349cb745616262cdb8807533b
```

相对于 M，候选仅修改：

- `backend/app/services/ai_learning_service.py`
- `backend/tests/test_ai_learning_tasks.py`

候选将 Prompt 中 `correct_answers` 的要求明确为 JSON 单元素数组，并增加结构示例。M 的原文字较含糊，见 `ai_learning_service.py:143`。

**静态判断：** Prompt 合同澄清可能减少格式错误；候选没有取消结构校验，也不证明语义正确性、四格式完整质量或 Windows 运行成功。

用户提供的“Phase 4C 11/12 候选准入”：

- 属于**用户输入**。
- 本轮未找到相应逐题实际输出、Provider / Model、Prompt 身份及人工结论记录。
- 不能认定其发生在 M。
- 候选准入数量不能代替 PRD 所要求的每题关键项目人工核验。
- 整体未正式验收通过这一边界保持不变。

本报告不对 PR #55 执行操作，也不声明该 PR 最新状态。

## 11. 后续验证建议与本轮状态

若后续另获最小修复授权，应遵守 `docs/TEST_GATE.md:5`，将验证绑定最终候选，而不是把 O、F、M 或 Phase 4C 候选结果互相套用。

| 验证类别 | 后续关注点 | 本轮状态 |
| --- | --- | --- |
| Backend 全套 | 评分适用性、旧 ReviewTask、历史 / migration、来源、Revision、幂等与事务 | **NOT RUN** |
| Frontend tests / lint / build | 正式新入口与旧兼容入口、自评 / unknown / 历史显示、失败状态 | **NOT RUN** |
| 跨前后端集成 | 新两条路径、普通 answer API bypass、旧复习及深链接、重处理后的历史 | **NOT RUN** |
| Parser 固定回归 | B01 / B02 标识符、缩进、长行、章节归属、图片目标地址 | **NOT RUN** |
| C01 回归 | 否定、同义、部分正确、skip、空答、不可评分；同时检查状态副作用 | **NOT RUN** |
| 真实 AI | 四格式固定 12 个实际任务、运行身份、实际输出及逐题人工质量结论 | **NOT RUN** |
| Rust / Tauri / Windows package | 原生启动、本地后端、依赖、升级、完整业务与失败流程 | **NOT RUN** |
| 发布 gate | 用户保留发布决策；不得由本审查推导 GO | **NOT RUN** |

回归不能只观察返回 `result`。至少同时检查原始回答、ObservationContext、Snapshot / Revision、WeaknessItem、ReviewTask、历史读取是否写入，以及 self-assessment 是否仍为独立追加事实。

本轮完成的是三方只读比较与静态领域审查。原冻结工作区的 24+1 内容在本轮检查期间保持一致；没有移植 N1–N3，也没有执行任何验收或产品发布动作。
