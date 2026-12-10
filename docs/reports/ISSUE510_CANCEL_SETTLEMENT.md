# #510：取消或超时后，哪些写入还能生效？

回溯 [#510](https://github.com/RedpoQ/zhifan-learning/issues/510) 要求的方案比较；不是新协议。核对基线 `a12d78bf` (2026-12-10, WSL dev)。[#629](https://github.com/RedpoQ/zhifan-learning/pull/629) 已在 `9b174b45` 合入请求级标志方案；权威语义在 [IPC 协议 §4.5](../DESKTOP_IPC_PROTOCOL.md#45-cancel)。用户看不到成功和数据库没有提交是两件事。

## 入口与慢操作

统计方法：分别对 `5ea9f0d3`（#509 合入）和 `a12d78bf` 的 `backend/app/api/*.py` 读取顶层路由装饰器，按 POST/PUT/PATCH/DELETE 方法和路径去重。旧版 98 条（95 同步、3 异步）；本版 99 条（96 同步、3 异步），唯一新增 `POST /agent/runtime/retry`（路径不含统一 /api 前缀）。这不是 99 个长事务，也不是 99 个写入均有撤销保证。

| 有代表性的路径 | 可能在哪儿慢 | 对本票的意义 |
|---|---|---|
| 笔记更新 `api/notes.py` → `services/note_service.py:update_note` | 常规小写也可能被另一连接的 SQLite 写锁挡住。修订、关联和幂等回执在事务内 | 已真跑；不应只给看上去耗时的路由装检查点 |
| 资料上传、批量导入和重新处理（`api/documents.py:73,342,725`） | 文件复制、解析、按资料发布；慢请求不等于全程占有一个 SQLite 写事务 | 受保护连接只能约束各次尚未提交的库写。不能撤销文件副作用，不能撤销先提交的资料。未在本次逐入口做挂起实验 |
| 创建备份与在线恢复（`api/backups.py:33,48`） | 创建快照走 `storage/backup_repository.py:copy_database` 的 SQLite backup；在线恢复入口直接拒绝 | 备份副本不是受保护连接普通 COMMIT；拒绝入口也不能算长写事务 |
| 模型列表、连接测试（`api/desktop_config.py:176,197`） | 异步探测的主要等待不是业务库的 COMMIT | 停止库写不能撤回已发出的外部请求；本票不动 Provider，亦不据此推断所有模型入口是否写日志 |

只有给定数据、竞争者与测量边界才能报长事务数量。本次证实的锁等待路由为笔记更新 1 条，非“只有 1 条可能慢”。其余未逐路由做时延画像。不应用 HTTP 方法或 sync/async 修饰词推算事务时长。覆盖准则是**是否经该 IPC 请求作用域内的受保护 SQLite 提交**，而不是逐路由猜时长。

## 从调用到落盘的检查点

| 时点 | 事实与所有者 | 取消能做到什么 |
|---|---|---|
| 宿主尚未送出请求 | `desktop/internal/ipc/bridge.go:235–259,315–338` 按关联 ID 认领或记住早到取消 | 可不送 call；不意味着在途 call 也未执行 |
| 在途请求，宿主首次完成 | 同一文件 `261–279,322–329`；取消或超时先竞争本地终态，再排队通知 worker | “已停止等待”不是 worker 已收到；不对 pipe/调度窗口承诺一个固定毫秒上限 |
| worker 接到 call、cancel 或自身 deadline | `backend/app/ipc_worker.py:292–325,347–358,445–447`；按请求创建、绑定 scope；取消/超时先置位后给出 worker 的终态 | 不需要杀死同步线程；没有提前收到撤销的请求仍可能成功提交 |
| 执行 SQL、竞争写锁、尚未结算 | `backend/app/storage/database.py:298–316` 建立带 busy timeout 的受保护写连接；同步处理可继续运行 | 不是硬中断 SQL 或文件操作。待该事务走到下一次提交检查，再判定 |
| 显式 commit／正常退出 with connection | `backend/app/storage/write_scope.py:91–104,124–153` 核对 scope 与本事务未结算行，拒绝已放弃的写。异常退出由连接/事务回滚 | 检查已看见取消即拒绝；显式 commit 抛出，由调用方的事务/连接清理；上下文出口自身处理回滚。不能宣称 Python 检查与底层 SQLite COMMIT 是单一原子操作 |
| 提交已落盘或新请求重试 | 同文件 `128–153`，IPC 协议 §4.5 | 保留已落盘事实；有业务幂等键则重放，不带幂等键的路由不可盲目重试。一次请求有多次提交时逐事务判断，不回滚先前阶段 |

## 三个备选的最小版本

1. **转 async。** 最小实验是改一条路由，把阻塞数据库调用放在线程执行，比较 cancel 时的真实落盘。仅换 async 签名不能中断同步 sqlite3；若改为可取消的驱动，还要重审连接线程归属、事务和失败清理。没有为解决此票改写 95 条入口的依据。
2. **请求级放弃标志（保留现状）。** 只在 worker 绑定与置位，在受保护连接的提交出口检查；领域服务仍拥有事务/幂等。对原笔记反例是足够小而且实测有效的修复。回归面是所有经该连接的写事务（含已提交后再读、只读、无 scope）；不覆盖跨进程、裸线程、文件或外部请求。
3. **只改传输语义。** 最小版本是客户端说“已停止等待，结果未知”，以后读回业务事实；或者等 worker 返回结算回执再报告结果。前者对宿主窗口诚实但不会阻止原反例的写入；后者增加等待时间，进程退出时仍可能得不到答案。无需新调度器；也不建议为此引入第二个状态所有者或补偿已提交的事实。

## 证据与不作的承诺

在上述基线执行 `backend/tests/test_ipc_cancelled_write.py` 的真实 worker/临时 SQLite 测试及 `test_write_scope.py`、`test_ipc_worker.py` 中的定向测试：竞争锁、收到 499 或 IPC_TIMEOUT 后释放、原修订和回执不增长、重试只写一次、已经提交的保留，以及回答与置位的顺序都有各自断言。复现命令（从 backend 运行）：

```bash
python -m pytest tests/test_ipc_cancelled_write.py tests/test_write_scope.py tests/test_ipc_worker.py \
  -k 'cancel or timeout or abandoned or scope or killed_worker'
```

真实平台本轮是 WSL Python worker，不是 Windows 页面点击；未对每条路由注入长事务、未测 MyGo 通知延迟、未验证任何真实 Provider。桌面返回值不能当数据库收据。这些边界不因给 issue 补交方案而改变。

## 附：逐入口证据边界

下表每个方法＋完整路径恰好出现一次。以路由注册的前缀和方法枚举，旧 98 个键全部仍在，外加标记的新增键。入口栏是 `backend/app/api/<模块>.py:行`，机制栏以 `backend/app/` 为根（测试以 `backend/` 为根），省略 .py。分类是**证据强度**，不是时延排名；所有没有实测的入口，实际持锁时间均为未知。

- **V**：在写锁竞争下真跑，检查取消/超时与重试结算。
- **W**：源码存在一条可达数据库写/抢写锁路径。用 AST 从适配器沿模块函数、`_call`/`_run` 的目标参数查到字面 SQL，或依据入口注入的服务直接核对提交函数：BEGIN IMMEDIATE 或 INSERT/UPDATE/DELETE/REPLACE。这说明存在可能等待其它写者的分支，**不说明自己长时间持锁**。未执行这些路由的取消验收，也不保证各输入走同一分支。
- **H**：源码另外证实，拿到写锁之后、提交之前有按输入/库存规模增长的处理，故是**潜在长持锁**候选；未测持续时间。组织单元按资料块处理；合并单元读取本资料现有单元；计划、笔记标签及目标关联按集合迭代。有关联数上限也不等于观测到长事务。
- **I**：已识别文件处理、备份、外部进程终止或远端 I/O 等独立阶段，不要把整段耗时当成业务库持锁时间。`I+W` 表示另外找到写锁候选。`I` 不代表一定没有库写；例如资料重处理需沿处理器再区分阶段。
- **N**：该入口拒绝写入或仅解析，不是业务库长写事务。**?**：只确定入口和调用，静态遍历无法证明分类（可能有运行时分派、间接仓储、后台作业等），不是「安全／短事务」。每一行给的是已定位的一种主要机制，不是互斥业务属性；标 W 不排除也含慢计算或 I/O。已知 I/H 均不能自动覆盖文件副作用、所有业务分支或后台进程。

| 方法与路径 | API 入口 | 分类 | 机制或实验证据 |
|---|---|---|---|
| `POST /api/activities` | `activities:98` | W | `services/activity_service:503` |
| `POST /api/activities/{activity_id}/complete` | `activities:117` | W | `services/activity_service:536` |
| `POST /api/activities/{activity_id}/observations` | `activities:122` | W | `services/activity_service:580` |
| `POST /api/external-learning-records` | `activities:151` | W | `services/activity_service:660` |
| `POST /api/agent/runs` | `agent:545` | ? | 尚无已核实写锁/持锁/外部阶段；见入口 |
| `POST /api/agent/runs/{run_id}/cancel` | `agent:864` | I | `services/agent/run_service:443–464` |
| `POST /api/agent/actions/{action_id}/confirm` | `agent:874` | ? | 尚无已核实写锁/持锁/外部阶段；见入口 |
| `POST /api/agent/actions/{action_id}/reject` | `agent:891` | ? | 尚无已核实写锁/持锁/外部阶段；见入口 |
| `POST /api/agent/actions/dispatch` | `agent:906` | ? | 尚无已核实写锁/持锁/外部阶段；见入口 |
| `PUT /api/agent/active-provider` | `agent:962` | W | `services/agent/settings_service:221` |
| `POST /api/agent/providers` | `agent:979` | I+W | `services/agent/provider_service:840–846` |
| `PUT /api/agent/providers/{provider_id}` | `agent:1025` | I+W | `services/agent/provider_service:906–913` |
| `DELETE /api/agent/providers/{provider_id}` | `agent:1034` | I+W | `services/agent/provider_service:963–973` |
| `POST /api/agent/providers/{provider_id}/test` | `agent:1045` | I | `services/agent/provider_service:1107` |
| `POST /api/agent/providers/probe` | `agent:1065` | I | `services/agent/provider_service:1163` |
| `PUT /api/agent/providers/{provider_id}/prices` | `agent:1099` | W | `services/agent/provider_service:1002` |
| `DELETE /api/agent/providers/{provider_id}/prices` | `agent:1118` | W | `services/agent/provider_service:1032` |
| `POST /api/agent/runtime/retry`（新增） | `agent:1181` | ? | 尚无已核实写锁/持锁/外部阶段；见入口 |
| `POST /api/artifacts/explainers` | `artifacts:87` | W | `services/artifact_service:242` |
| `POST /api/artifacts/{artifact_id}/submissions` | `artifacts:119` | W | `services/activity_service:503` |
| `POST /api/backups` | `backups:34` | I+W | `storage/backup_repository:150`；写：`services/backup_service:590` |
| `POST /api/backups/{snapshot_id}/restore` | `backups:49` | N | `api/backups:49` |
| `POST /api/agent/coach-reviews` | `coach_reviews:144` | ? | 尚无已核实写锁/持锁/外部阶段；见入口 |
| `POST /api/study-threads/{thread_id}/coach-recommendations/{recommendation_id}/accept` | `coach_reviews:208` | W | `services/study_thread_coach_recommendation:571` |
| `POST /api/study-threads/{thread_id}/coach-recommendations/{recommendation_id}/explain-run` | `coach_reviews:228` | ? | 尚无已核实写锁/持锁/外部阶段；见入口 |
| `PUT /api/desktop/config` | `desktop_config:118` | I | `api/desktop_config:118` |
| `PUT /api/desktop/config/llm` | `desktop_config:158` | N | `api/desktop_config:159` |
| `POST /api/desktop/models/fetch` | `desktop_config:176` | I | `api/desktop_config:176` |
| `POST /api/desktop/config/test-connection` | `desktop_config:197` | I | `api/desktop_config:197` |
| `POST /api/documents/upload` | `documents:74` | I | `api/documents:119` |
| `POST /api/documents/import-batch` | `documents:343` | I | `api/documents:380` |
| `POST /api/documents/{document_id}/ask` | `documents:559` | I | `services/question_answering:123–129` |
| `POST /api/documents/{document_id}/reprocess` | `documents:726` | I | `api/documents:731` |
| `POST /api/goals` | `goals:238` | W | `services/goal_intent_service:692` |
| `POST /api/external-learning-reports/parse` | `goals:285` | N | `services/external_learning_service:217` |
| `POST /api/external-learning-reports` | `goals:298` | W | `services/activity_service:660` |
| `POST /api/goals/{goal_id}/intent` | `goals:333` | W | `services/goal_intent_service:771` |
| `POST /api/goals/{goal_id}/lifecycle` | `goals:346` | W | `services/goal_intent_service:875` |
| `POST /api/goals/{goal_id}/completion-confirmation` | `goals:357` | W | `services/goal_intent_service:974` |
| `POST /api/goals/{goal_id}/evidence-links` | `goals:372` | W | `storage/goal_objective_repository:17` |
| `POST /api/goals/{goal_id}/capabilities` | `goals:388` | W | `services/goal_intent_service:1091` |
| `POST /api/goals/{goal_id}/phases` | `goals:399` | W | `services/goal_intent_service:1135` |
| `POST /api/goals/{goal_id}/plans` | `goals:413` | H | `services/goal_intent_service:1211` |
| `POST /api/goals/{goal_id}/plans/{revision_id}/accept` | `goals:424` | W | `services/goal_intent_service:1272` |
| `POST /api/goals/{goal_id}/plan-tasks/{task_id}` | `goals:451` | W | `services/goal_intent_service:1349` |
| `POST /api/documents/{document_id}/generate-learning-units` | `learning_units:312` | H | `services/teaching_organization:491` |
| `POST /api/learning-units/{unit_id}/hide` | `learning_units:349` | W | `services/learning_unit_service:670` |
| `POST /api/learning-units/merge` | `learning_units:364` | H | `services/learning_unit_service:747` |
| `POST /api/notes/folders` | `notes:114` | W | `services/note_service:784` |
| `PUT /api/notes/folders/{folder_id}` | `notes:129` | W | `services/note_service:839` |
| `DELETE /api/notes/folders/{folder_id}` | `notes:134` | W | `services/note_service:874` |
| `POST /api/notes/tags` | `notes:139` | W | `services/note_service:933` |
| `DELETE /api/notes/tags/{tag_id}` | `notes:149` | W | `services/note_service:974` |
| `POST /api/notes` | `notes:159` | W | `services/note_service:511` |
| `PUT /api/notes/{note_id}` | `notes:194` | V | `tests/test_ipc_cancelled_write:91` |
| `DELETE /api/notes/{note_id}` | `notes:207` | W | `services/note_service:602` |
| `PUT /api/notes/{note_id}/folder` | `notes:212` | W | `services/note_service:909` |
| `PUT /api/notes/{note_id}/tags` | `notes:217` | H | `services/note_service:996` |
| `PUT /api/notes/{note_id}/goals` | `notes:222` | H | `services/note_service:1031` |
| `PUT /api/notes/{note_id}/external-sources/{record_id}` | `notes:227` | W | `services/note_service:1079` |
| `DELETE /api/notes/{note_id}/external-sources/{record_id}` | `notes:238` | W | `services/note_service:1079` |
| `POST /api/objectives` | `objectives:78` | W | `storage/goal_objective_repository:17` |
| `POST /api/objectives/{objective_version_id}/instruments` | `objectives:120` | W | `services/question_service:775` |
| `POST /api/learning-units/{learning_unit_id}/generate-questions` | `questions:184` | W | `services/question_service:775` |
| `POST /api/review/today/{card_id}/variant` | `questions:367` | W | `services/due_review_variant:204` |
| `POST /api/questions/{question_id}/answer` | `questions:510` | W | `services/answer_service:1131` |
| `POST /api/documents/{document_id}/learning-units/{unit_id}/recall` | `recall:49` | W | `services/recall_service:139` |
| `POST /api/review/today/{card_id}/recall` | `recall:54` | W | `services/recall_service:139` |
| `POST /api/recall/questions/{question_id}/answer` | `recall:69` | W | `services/recall_service:231` |
| `POST /api/documents/{document_id}/history/{attempt_id}/self-check` | `recall:88` | W | `services/recall_service:291` |
| `POST /api/documents/{document_id}/history/{attempt_id}/review` | `recall:93` | W | `services/recall_service:310` |
| `POST /api/documents/{document_id}/learning-units/{unit_id}/ai-tasks` | `recall:98` | I+W | `services/ai_learning_service:152,206` |
| `POST /api/review-sessions` | `review_sessions:154` | W | `services/review_session_service:780` |
| `POST /api/review-sessions/{session_id}/activate` | `review_sessions:190` | W | `services/review_session_service:847` |
| `POST /api/review-sessions/{session_id}/close` | `review_sessions:197` | W | `services/review_session_service:869` |
| `POST /api/review-sessions/{session_id}/prompts` | `review_sessions:207` | W | `services/review_session_service:940` |
| `POST /api/review-sessions/{session_id}/hints` | `review_sessions:220` | W | `services/review_session_service:997` |
| `POST /api/review-sessions/{session_id}/responses` | `review_sessions:233` | W | `services/review_session_service:1069` |
| `POST /api/review-sessions/{session_id}/responses/{response_id}/feedback` | `review_sessions:253` | W | `services/review_session_service:1167` |
| `POST /api/review-sessions/{session_id}/teaching-segments` | `review_sessions:268` | W | `services/review_session_service:1260` |
| `POST /api/review-sessions/{session_id}/teaching-segments/{segment_id}/close` | `review_sessions:281` | W | `services/review_session_service:1320` |
| `POST /api/review-sessions/{session_id}/schedules` | `review_sessions:298` | W | `services/review_session_service:1429` |
| `POST /api/review-schedules/{schedule_id}` | `review_sessions:333` | W | `services/review_session_service:1550` |
| `POST /api/review-schedules/{schedule_id}/defer` | `review_sessions:345` | W | `services/review_session_service:1550` |
| `POST /api/review-schedules/{schedule_id}/ignore` | `review_sessions:356` | W | `services/review_session_service:1550` |
| `POST /api/review-tasks/{review_task_id}/start` | `review_tasks:290` | W | `services/review_task_service:429` |
| `POST /api/review-tasks/{review_task_id}/complete` | `review_tasks:306` | W | `services/review_task_service:463` |
| `POST /api/review-tasks/{review_task_id}/validate` | `review_tasks:346` | W | `services/review_validation_service:190` |
| `POST /api/study-threads` | `study_threads:168` | W | `services/study_thread_service:314` |
| `POST /api/study-threads/open-unit` | `study_threads:183` | W | `services/study_thread_service:421` |
| `PATCH /api/study-threads/{thread_id}` | `study_threads:211` | W | `services/study_thread_service:550` |
| `POST /api/study-threads/{thread_id}/objectives` | `study_threads:236` | W | `services/study_thread_objective:107` |
| `POST /api/study-threads/{thread_id}/checkpoints` | `study_threads:286` | W | `services/study_thread_service:707` |
| `POST /api/study-threads/{thread_id}/challenges` | `study_threads:316` | W | `services/study_thread_challenge:365` |
| `POST /api/study-threads/{thread_id}/challenges/{prompt_id}/submit` | `study_threads:354` | W | `services/study_thread_challenge:563` |
| `POST /api/study-threads/{thread_id}/challenges/{prompt_id}/feedback` | `study_threads:369` | I+W | `services/study_thread_challenge_feedback:218`；写：`services/review_session_service:1167` |
| `POST /api/study-threads/{thread_id}/practice-pack` | `study_threads:379` | W | `services/study_thread_practice_pack:387` |
| `POST /api/study-threads/{thread_id}/practice-pack/items/{item_id}/submit` | `study_threads:408` | W | `services/study_thread_practice_pack:671` |
| `PUT /api/workspaces/{workspace_id}/snapshot` | `workspaces:52` | W | `services/workspace_snapshot_service:189` |

分桶计数：V 1，W 67，H 5，I 10，I+W 6，N 3，? 7；合计 99。
