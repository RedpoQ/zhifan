# R1-005 实施计划：方案 D，停止弱点复习队列

- 状态：供实施者执行的计划；本文件不代表代码已改、产品已批准或 R1-005 已解锁。
- 核实基线：`77748b8b5d3a3297ecae8c9862ed8c7868fa0cb4`；行号均指该基线。
- 本次交付只新增本文；未来实施分为三个阶段，阶段 3 的产品选项不得自动执行。
- 目标：弱点直接展示 WeaknessItem；停止新增、重开和推进 legacy_weakness；legacy_recall 保持可用。
- 验证命令均供未来实施执行，本轮只做静态核实与文档检查，不跑测试、不启动服务。

## 1. 已逐项核实的现状

| # | 核实结果 | 文件:行号 |
| --- | --- | --- |
| F1 | 弱点任务插入携带非空 weakness_item_id；自主回忆插入显式 NULL，初始状态 in_progress | `backend/app/storage/repositories.py:520`、`:558`、`:576` |
| F2 | 旧表 weakness_item_id 可空且 UNIQUE，任务有 pending/in_progress/awaiting_validation/validated 四状态 | `backend/app/storage/schema.sql:185`、`:187`、`:193` |
| F3 | WeaknessPage import getReviewTasks/startReviewTask，列表读 response.tasks | `frontend/src/pages/WeaknessPage.tsx:7`、`:49` |
| F4 | 页面可见“复习队列”；路由标题实际为“旧复习队列”，两处必须一起改 | `frontend/src/pages/WeaknessPage.tsx:153`、`frontend/src/lib/routes.ts:167` |
| F5 | weakness_items 自有 review_status、review_count、last_reviewed_at | `backend/app/storage/schema.sql:158`、`:168`、`:169`、`:170` |
| F6 | 独立列表 API 已存在，返回当前 revision 弱点；前端已有 transport client | `backend/app/api/weakness.py:51`、`:65`、`frontend/src/lib/api.ts:443` |
| F7 | “独立 API 未被使用”不成立：AnalysisPage 已调用 getWeaknessItems | `frontend/src/pages/AnalysisPage.tsx:20`、`:373` |
| F8 | 联合投影声明纯 SELECT、保留旧身份、validated 仅代表本轮；不生成新任务 | `backend/app/services/legacy_review_adapter.py:1`、`:7`、`:17`、`:76` |
| F9 | RecallPage 通过 getRecallReview 恢复任务；recall_service 独立创建与完成 NULL 形态 | `frontend/src/pages/RecallPage.tsx:34`、`backend/app/services/recall_service.py:185`、`:251` |
| F10 | WeaknessItemResponse 仅暴露 reviewStatus，前后端均缺 reviewCount/lastReviewedAt | `backend/app/api/weakness.py:32`、`:42`、`frontend/src/lib/api-types.ts:379`、`:389` |
| F11 | validated_at/validation_result 是 review_tasks 列，weakness_items 没有这两列 | `backend/app/storage/schema.sql:158`、`:196`、`:199`、`:201` |
| F12 | “weakness_items.review_status 没有 validated”不成立：列为自由 TEXT，验证服务写入 next_status，correct 映射 validated | `backend/app/storage/schema.sql:168`、`backend/app/services/review_validation_service.py:103`、`:107`、`:296` |
| F13 | 弱点计数初始 0、时间 NULL；生产代码搜索只发现建表及插入，没有递增/更新时间的实现 | `backend/app/storage/repositories.py:444`、`:448`；复核命令见下 |
| F14 | 新失败会更新弱点并置 pending；另有同步任务调用，删除同步不能删除弱点写入 | `backend/app/services/answer_service.py:472`、`:487`、`:546` |
| F15 | 历史弱点任务仍能 start/complete/validate；只改页面不能使历史任务只读 | `backend/app/api/review_tasks.py:272`、`:286`、`:322` |
| F16 | 详情页额外查旧队列并展示其状态；学习工作台接受 reviewTaskId 深链 | `frontend/src/pages/WeaknessDetailPage.tsx:49`、`:166`、`frontend/src/pages/StudyWorkbenchPage.tsx:120` |
| F17 | 本基线无 WeaknessPage.test.tsx、WeaknessPage.completion-*.test.tsx；实际队列/完成测试在 review-flow | `frontend/src/pages/review-flow.test.tsx:658`、`:886`、`:994` |
| F18 | 学习地图已识别弱点 validated，不能把它变成未知状态或永久掌握 | `frontend/src/pages/review-flow.test.tsx:608`、`:619` |

静态复核（仓库根目录）：
```bash
rg -n 'review_count|last_reviewed_at' backend/app
rg -n 'ensure_review_task_for_weakness|get_or_create_review_task|reconcile_.*review_tasks' backend scripts
rg --files frontend/src/pages | rg 'Weakness|completion-'
```
用户实际数据中的状态分布、历史任务规模、真实使用频率均【未核实】；本文不读取正式数据库。

## 2. 实施起点与行为合同

1. 在实施任务自己的分支和独立 worktree 开工，先读 `docs/ARCHITECTURE_CONTRACT.md`、`docs/TEST_GATE.md`。
2. 第一批改动先落到 `backend/tests/test_review_tasks.py`：建“新弱点不产任务、历史任务不可推进”的回归场景。
3. `frontend/src/pages/WeaknessPage.tsx` 从当前资料列出弱点；保留 URL 优先于会话的资料身份规则。
4. 弱点卡片只提供查看详情、回看对应单元；点击回看不写 review_tasks，不附 reviewTaskId，不宣称验证或掌握。
5. 新失败仍保存 Attempt/WeaknessItem，幂等重放仍不重复事实；历史弱点任务的行、验证列及验证尝试保持原值。
6. `backend/app/services/recall_service.py` 继续拥有 NULL 形态；新复习会话不接管旧任务身份。
7. 未来实施先在 `docs/DECISIONS.md` 记录 D 的产品确认；在 `docs/ARCHITECTURE_CONTRACT.md` 更新停用边界。
8. 这两份文件的未来变更只描述具体产品/所有者事实，不修改测试门槛或风险分级；本轮不改它们。

## 3. 阶段 1：切换弱点视图并冻结旧弱点任务（不改表、不迁移）

### 1A / D1：改列表与相关入口

1. `frontend/src/pages/WeaknessPage.tsx`：改用 getWeaknessItems 和 WeaknessItemResponse[]，读取 response.items。
2. 同文件删除任务 action/start 状态、旧状态按钮和本轮验证卡片；以 WeaknessItem.id 作选择键和详情链接。
3. 同文件保留加载、空列表、错误重试、资料切换取消保护；状态文案只解释弱点已有 reviewStatus。
4. 同文件将标题、空态、错误及 aria 文案改为“弱点”；不要再承诺“自动创建回看任务”。
5. 同文件回看时调用 saveCurrentLearningUnit，再跳 `/study/{documentId}` 并传 unitId，不传 reviewTaskId。
6. 同文件不显示学习单元标题和题干的虚构替代值：WeaknessItem API 没有这两个字段，显示概念与来源即可。
7. `frontend/src/lib/routes.ts`：`/weakness` 标题改“弱点”；保留既有路由兼容与导航归属，不重排四导航。
8. `frontend/src/pages/ReviewPage.tsx:543`、`:803`：兼容入口文案改“弱点”，不改新会话状态与排期。
9. `frontend/src/pages/WeaknessDetailPage.tsx`：返回文案改“弱点”；历史任务查询暂保留为独立只读历史区。
10. 同文件将“下一步重新验证”等操作暗示改为“历史记录，已停止推进”；新弱点无历史任务不算异常。
11. `frontend/src/pages/StudyWorkbenchPage.tsx`：普通弱点回看走既有单元阅读；旧 reviewTaskId 深链显示历史只读提示。
12. 同文件隐藏旧弱点 start/complete/validation 提交控件，提供返回弱点和普通单元阅读链接；不自动写入或重定向提交。
13. `frontend/src/lib/api.ts`：为冻结写入错误增加“历史弱点任务已只读，请返回弱点”的映射；保留旧读取 client。
14. `frontend/src/lib/api-types.ts`、`backend/app/api/weakness.py`：阶段 1 不加计数和时间字段，理由见 §6。
15. 前端实际实施前读 `docs/FRONTEND_SPEC.md`、`docs/DESIGN.md` 与 UI skill，沿用 token/焦点/命中区规范。

### 1B / D2：封住所有任务生成来源

ensure 的全部直接调用点如下；不是仅删除一个函数或启动钩子：

| 当前调用点 | 处理方式与目标文件 |
| --- | --- |
| `backend/app/services/review_task_service.py:152`，sync_review_task_evidence_in_connection | 删除 ensure 调用及任务 source/status 更新；兼容入口只返回 applied=False、reason=legacy_weakness_retired，不修改旧行 |
| 同文件 `:344`，get_or_create_review_task | 改为只读查找已有任务；缺失返回 None，明确废弃“create”语义并更新 docstring，不开写事务 |
| 同文件 `:419`，reconcile_review_tasks_for_document | 停止创建，保留兼容返回结构 created=0；只读报告缺失候选，普通执行也不得写库 |
| `backend/tests/test_review_validation.py:1262`，对 ensure 的 monkeypatch | 去掉围绕自动建任务的注入，改为断言冻结写入零副作用，不将生产 helper 当种子工具 |
| 同测试文件 `:1383`，事务内直接 ensure | 改为测试 fixture 通过 storage.insert_review_task 显式种历史行 |

1. `backend/app/services/review_task_service.py:301`：ensure 本身改成只查已有行，不调用 `_insert_for_weakness`。
2. 同文件删除 `_insert_for_weakness` 的生产插入路径和对应 import；保留只读查询及历史响应转换。
3. `backend/app/services/answer_service.py:546`：移除同步旧任务调用与关联注释/import，保留作答事务、弱点生成和幂等重放。
4. `backend/app/services/action_session_service.py:155`：移除同步旧任务调用，保留 Attempt 与 action event 的同事务提交。
5. `backend/app/main.py:74`：移除启动 reconcile 调用及其专属日志；init_database、资料恢复、Agent/桌面初始化保持原顺序。
6. `backend/app/services/review_task_service.py:440`：全库 reconcile 兼容入口只能读，任何调用均 created=0。
7. `backend/app/storage/repositories.py:520`：保留 insert_review_task 作为历史 fixture 原语；生产服务不得再调用它。
8. 同文件 `:558` 的 insert_recall_review_task 与 `backend/app/services/recall_service.py:251` 保留，不能全表禁 INSERT。
9. 不把停用做成环境开关、隐藏迁移或读取时修复；以上改动作为同一批行为变更交付。

### 1C / D4：历史保留只读，堵住旧链接写入口

1. `backend/app/services/review_task_service.py`：start_review_task/complete_review_task_action 同事务读到非空 weakness_item_id 后拒绝。
2. 同文件定义可公开使用的冻结异常；`backend/app/api/review_tasks.py` 映射 409 / LEGACY_WEAKNESS_READ_ONLY。
3. `backend/app/services/review_validation_service.py`：已提交同键同载荷重放保留原结果；异载荷仍冲突。
4. 同文件在新验证提交写 Attempt 前，对非空 weakness_item_id 抛冻结异常；不得更新任务、弱点或 validation attempts。
5. `backend/app/api/review_tasks.py` 的 validate 捕获该异常；GET 列表、详情和既有历史读取不写库。
6. `backend/app/services/legacy_review_adapter.py`、`backend/app/storage/legacy_review_repository.py` 保持只读，不删模块或重写身份。
7. 自主回忆继续经 `backend/app/api/recall.py`、`backend/app/services/recall_service.py`；冻结不以表名或通用 status 判定。
8. 历史的 validated/validation_result/validated_at 原样保存；不把 completed、pending 或普通回看当验证通过。

### 1D：实际测试改动面（逐文件落地）

| 文件 | 必须更新或增加的断言 |
| --- | --- |
| `frontend/src/pages/review-flow.test.tsx` | 队列段改弱点数据；详情段显示历史只读；完成/验证段改冻结提示；资料切换仍 URL 优先 |
| `frontend/src/pages/PageLandmark.test.tsx` | /weakness 标题、加载与空态使用弱点 mock，不依赖旧队列 |
| `frontend/src/pages/ReviewPage.test.tsx` | “打开旧复习队列”改弱点链接文案；会话测试保留 |
| `frontend/src/pages/StudyWorkbenchPage.truthfulness.test.tsx` | 普通回看不承诺入队；旧任务深链无写控件 |
| `frontend/src/pages/RecallPage.test.tsx` | 原样执行，证明 getRecallReview/提交/刷新恢复仍工作 |
| `backend/tests/test_review_tasks.py` | 新弱点不建任务、ensure 不创建、reconcile created=0、start/complete 拒绝且行完全不变 |
| `backend/tests/test_reconcile_stabilization.py` | 启动不回补；显式兼容扫描不写，保留旧行、superseded 和只读连接断言 |
| `backend/tests/test_review_validation.py` | 历史 fixture 显式插入；新键拒绝、同键重放不写、异载荷冲突，验证列保持不变 |
| `backend/tests/test_answer_weakness_api.py` | 失败作答仍生成弱点，任务数不增长，列表/详情返回一致 |
| `backend/tests/test_action_session.py` | 移除“同步旧任务”spy；用 action event 写失败证明 Attempt/WeaknessItem 整体回滚 |
| `backend/tests/test_answer_service.py`、`backend/tests/test_answer_attempt_idempotency.py` | 保留失败作答、弱点更新、重试不重复事实，去掉自动产任务前提 |
| `backend/tests/test_legacy_review_projection.py`、`backend/tests/test_review_task_detail_readonly.py` | fixture 改显式历史种子；旧身份、验证字段、读取零写入不变 |
| `backend/tests/test_evidence_history.py`、`backend/tests/test_document_reprocess_api.py` | 创建历史行不再调用 get_or_create；保留 revision/追溯断言 |
| `backend/tests/test_instrument_objective.py`、`backend/tests/test_evidence_interpretation.py` | 改历史种子，不弱化 Instrument/Interpretation 断言 |
| `backend/tests/test_evidence_aggregation.py`、`backend/tests/test_database_connection.py` | 改历史种子，保留聚合语义和连接释放断言 |
| `backend/tests/test_document_recovery.py`、`backend/tests/test_desktop_config_read_side_effects.py` | 移除对启动 reconcile 的 monkeypatch 假设，保留真正的恢复与配置无副作用检查 |
| `backend/tests/test_no_key_recall.py` | 原样执行，NULL 形态创建/完成不受冻结影响 |

不新造不存在的 WeaknessPage.completion 测试文件；在上表真实用例里改行为预期，不能删除整类回归来换取全绿。

### 阶段 1 验证命令与回滚

命令在仓库根执行；前端命令在 frontend 执行，最低门禁来源仍为 `docs/TEST_GATE.md`：
```bash
rg -n 'getReviewTasks|startReviewTask|ReviewTaskResponse' frontend/src/pages/WeaknessPage.tsx
rg -n 'ensure_review_task_for_weakness|insert_review_task\(' backend/app/services
bash scripts/backend-python.sh -m pytest tests/test_review_tasks.py tests/test_review_validation.py tests/test_answer_weakness_api.py tests/test_action_session.py tests/test_no_key_recall.py tests/test_legacy_review_projection.py
bash scripts/backend-python.sh -m pytest
```
```bash
npm test
npm run lint
npm run build
```
第一条应无匹配、退出 1；第二条仅允许保留 ensure 定义，无服务插入及调用；测试退出 0，lint/build 退出 0。
后端环境缺失或版本不符即 BLOCKED；不安装/升级依赖，不替换解释器；无 Key 场景必须可验证。
未来实施在 `scripts/verify-r1005-retirement.sh` 新建专项真实 HTTP 驱动，不声称现有上传脚本已覆盖本任务。
该脚本复用 `scripts/verify-backend-flow.sh` 的隔离副本/清理方式，端口取空闲 3187，不使用 18xxx 手动环境。
脚本在 `.logs/r1005/` 留对象 ID、请求、响应及只读数据库快照；启动前确认端口归属，结束只停自己的 PID。
Drive：生成可确定判错的题并提交错误答案 → 弱点 API → 页面回看 → 重启 → 旧任务写入拒绝 → recall 创建与提交。
以测试隔离 fixture 提供旧任务；真实驱动的库只能是隔离副本，禁止向正式库灌种子。
```bash
bash scripts/verify-r1005-retirement.sh
```
期望脚本退出 0 并逐对象断言：非空形态新增 0、旧行及验证历史不变、弱点可读、NULL 形态正常增写。
`scripts/verify-r1005-retirement.sh` 的 SQL 断言必须按本次 documentId 绑定参数，分别记录两类计数：
```sql
SELECT count(*) FROM review_tasks WHERE document_id = ? AND weakness_item_id IS NOT NULL;
SELECT count(*) FROM review_tasks WHERE document_id = ? AND weakness_item_id IS NULL;
SELECT * FROM review_tasks WHERE document_id = ? AND weakness_item_id IS NOT NULL ORDER BY id;
SELECT * FROM review_validation_attempts WHERE review_task_id = ? ORDER BY answer_attempt_id;
```
脚本在首次 Drive 前、失败作答后、拒绝写入后、重启后执行这些只读查询；前一类计数与旧行快照必须完全相等。
recall 完成前后只允许被驱动的 NULL 形态及其 validation attempt 变化，断言绑定返回的 taskId/attemptId。
未来在 `frontend/scripts/verify-r1005-weakness.mjs` 新建浏览器驱动，使用已有 Playwright，不安装包。
命令在 frontend 执行：`node scripts/verify-r1005-weakness.mjs`；退出 0，逐场景输出 PASS 后才算页面验收。
页面通过真实浏览器走 `/weakness`、详情、普通回看与旧深链；截图和网络证据存 `.logs/r1005/`，记录刷新恢复。
实施是跨层持久化语义变更，按 `docs/REVIEW_POLICY.md` 做一次聚焦真实 diff 的独立审查，不替换必要测试。
回滚：在阶段 1 提交前记录基线与候选 SHA；测试失败先修对应文件，不进入观察期。
上线候选异常则回退到阶段 1 前已验证版本；经该任务明确授权后用 `git revert <阶段1提交SHA>`，不 reset 历史。
无 schema/data 回滚；冻结期间产生的新弱点仍保留。旧版本重启会回补任务，这是回滚恢复旧行为的已知后果。

## 4. 阶段 2：观察期与进入条件

- 时长：阶段 1 候选投入使用后至少 7 个连续自然日，且覆盖两次独立冷启动；这是本计划的实施提案。
- 若期间没有失败作答、历史深链和自主回忆样本，不以日历到期放行，补齐样本后再判定。
- 记录文件：未来实施在 `.logs/r1005/observation.md` 记录候选 SHA、起止日、平台、场景、对象 ID 和结果。
- `scripts/verify-r1005-retirement.sh` 在观察首日、末日及候选变化后执行；SQL 只读核对，不能补任务修复数字。
- 每次记录当前资料非空形态任务数、新弱点 ID、历史任务整行快照及 validation attempts；核对与首日基线一致。
- NULL 形态单列统计：允许增长，必须证明来源 Attempt 与新任务关联、完成 unknown/awaiting_validation 保持。
- `frontend/src/pages/WeaknessPage.tsx` 的真实页面观察：资料切换不串数据、空/错误态正确、回看刷新恢复到目标单元。
- `frontend/src/pages/WeaknessDetailPage.tsx` 的历史区核对 validated 不被解释为永久掌握，且没有继续旧流程的暗示。
- `frontend/src/pages/AnalysisPage.tsx` 现有 validated 过滤不改；观察失败作答后重新 pending 的一致性。
- 本阶段不加遥测平台；`backend/app/main.py` 启动日志中不再出现旧 reconcile 新增任务日志。
- 验证命令：`bash scripts/verify-r1005-retirement.sh`；期望退出 0，证据覆盖首末日、两次冷启动及上述场景。
- 进入阶段 3：全部样本通过、非空形态零增长/零更新、recall 无回归、无已确认阻断项，并有产品负责人选择记录。
- 选择记录未来写入 `docs/DECISIONS.md`，不是在本文勾选后自动迁移；未决定就继续阶段 2 的冻结状态。
- 回滚：出现真实增长先定位 `review_task_service.py`/`main.py`/两个作答服务的漏口；恢复阶段 1 已验证候选。
- 若阶段 1 候选本身破坏学习链路，按阶段 1 回滚流程退旧版本；保留 `.logs/r1005/` 证据供复现。

## 5. 阶段 3：validated 的去向（需要产品决定）

| 选项 | 具体文件与动作 | 代价与边界 |
| --- | --- | --- |
| V1：弱点列表不展示历史验证 | `frontend/src/pages/WeaknessPage.tsx` 维持弱点展示；`WeaknessDetailPage.tsx` 继续独立历史只读区 | 无迁移，历史仍可查；列表无法回答“哪次验证通过”，需要进入详情 |
| V2：跨表只读查询历史验证 | 新建 `backend/app/services/weakness_query_service.py`，复用 `legacy_review_adapter.py` 公开只读函数；`api/weakness.py` 适配；`api-types.ts`/`WeaknessDetailPage.tsx` 独立 history 字段 | API 契约扩展、关联与性能测试；旧结论与当前弱点状态分开展示，不能覆盖 reviewStatus |
| V3：把历史结论回填到弱点状态 | 另案修改 `backend/app/storage/migrations/`、`repositories.py`，并更新 `docs/LEARNING_MODEL_V1.md` 与 `docs/DECISIONS.md` | 现已存在 validated 文本，回填会覆盖后续失败置 pending 的事实；无法装下时间/结果，明确不在本计划执行范围 |

- V1/V2 的决定不授权 V3；V3 必须另立产品/架构决定和迁移任务，定义冲突优先级与不可逆边界。
- 产品决定前保持阶段 1 的历史只读区，不丢旧任务、不解锁 review.record_attempt、不把旧任务并入 review_sessions。
- V1 验证：执行 `frontend` 中 `npm test`/lint/build；详情仍可读取原 validated 与时间、列表不做历史验证承诺。
- V2 验证：新增 `backend/tests/test_weakness_query_service.py`，覆盖无任务、多次验证、重开、superseded 与读取不写。
- V2 同时扩展 `backend/tests/test_answer_weakness_api.py` 和 `frontend/src/pages/review-flow.test.tsx` 的 history 契约测试。
- V2 命令：先 `bash scripts/backend-python.sh -m pytest tests/test_weakness_query_service.py`，再阶段 1 全量后端/前端门禁。
- V3 验证与回滚【未制定】：它需要另案，不给出未经决策的映射或伪造可逆保证。
- V1/V2 回滚：恢复上一阶段前后端配套候选；无 schema 改动、无数据撤销，重跑专项驱动证明 recall 与历史可读。
- 阶段 3 验收：`docs/DECISIONS.md` 有明确选择、实现与测试对应同一候选；未选项不实施，V3 未另案不启动。

## 6. 两个待定问题的处理建议

1. reviewCount/lastReviewedAt：阶段 1 弱点页不要这两列，`api/weakness.py` 与 `api-types.ts` 不扩字段。
   理由是仓库只有 0/NULL 初始化，没有真实更新事件；暴露它们会把“未实现的计数”展示成用户没复习过。
   若产品要求真实计数，先决定“回看”还是“验证”算一次，再另改 `repositories.py` 与所属服务并补原子性测试。
2. 历史 validated：阶段 1 不回填、不把它当当前弱点结论，`WeaknessDetailPage.tsx` 历史区独立保留。
   长期从 V1/V2/V3 中由产品决定；优先提交 V2 给产品选择，因为它保留身份/时间/结果，且不覆盖新的失败证据。
   review_status 已能含 validated；给它再写一次既不能补齐 validation_result/validated_at，也不能代表历史迁移完成。

## 7. 不做的事

- 阶段 1/2 及阶段 3 的 V1/V2 不改 schema、不迁移/删除数据；V3 只列代价，另案授权后才谈实现。
- 不改 `frontend/src/pages/RecallPage.tsx`，不封 `recall_service.py` 的 NULL 形态，不全表冻结 review_tasks。
- 不删 `legacy_review_adapter.py`、旧读取 API、历史 task ID、validation attempts 或外键关联。
- 不合并旧任务与新 review_sessions，不重解释 completed=validated，不启动 FSRS 或通用 RAG 功能。
- 不推进 R1-014，不改 failed 资料接管会话语义，不替换 useCurrentDocumentId/useDocument 的现有规则。
- 不变更门禁、风险分类、豁免或授权边界；不因本计划提交就更新 R1_BACKLOG 的 BLOCKED 状态。

## 8. 风险 → 发现方式 → 回滚

| 风险 | 怎么发现 | 怎么回滚 |
| --- | --- | --- |
| 启动或隐藏 helper 继续补任务 | `test_reconcile_stabilization.py` 与两次冷启动前后对象行对账 | 回退该候选，修 `main.py`/`review_task_service.py` 漏口后重验 |
| 旧深链继续完成/验证 | `review-flow.test.tsx` 与直接 POST start/complete/validate，断言 409 且库不变 | 恢复上一配套前后端候选，补服务层冻结守卫 |
| 冻结误伤自主回忆 | `test_no_key_recall.py`、`RecallPage.test.tsx` 与真实创建/完成 | 回退冻结提交，按 weakness_item_id 区分形态 |
| 停同步时破坏作答事务 | `test_action_session.py` 故障注入与失败作答/幂等测试 | 回退两个作答服务的改动，保留原事务结构再修 |
| 假计数或错误掌握暗示 | 页面检查无次数/时间列；validated 混合样本与学习地图回归 | 回退对应页面文案/数据投影，不改历史状态 |
| 资料切换串弱点或丢单元 | `review-flow.test.tsx` URL/会话切换与真实刷新 | 回退 `WeaknessPage.tsx` 的加载/导航改动 |
| 历史 fixture 迁移掩盖原断言 | 全量后端、投影只读与 revision 测试逐项核对 | 恢复被弱化的断言，改 fixture 而非删除测试类别 |
| 阶段 3 覆盖了后续 pending | V2 查询测试对同一弱点构造“曾通过→新失败” | 回退跨表展示候选；不执行 V3，不需数据恢复 |

本文交付验收：文件总长 200–300 行、仅新增本文件、diff 无空白错误、引用路径与现状一致；应用测试本轮 NOT RUN。
