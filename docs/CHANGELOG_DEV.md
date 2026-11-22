# 开发日志

> **状态：`ARCHIVED`（2026-11-22 冻结）。** 早期开发日志，**不再追加**；与 [AI_WORKLOG.md](AI_WORKLOG.md)
> 曾长期双份维护。变更历史以 Git commit 与 PR 为准。内容按当时提交与日期解释，不代表当前 `main`。

## 2026-07-23

### ReviewTask E2 接管审计：失败验证追溯一致性

- Executor: codex
- Scope: backend, frontend, tests, docs
- 保留并完整审计接管时已有的 `ab46e61`，未 amend、reset、rebase、stash 或重新实现。
- confirmed finding：判分为 `unknown` 时，新 AnswerAttempt 与 ReviewTask 已更新，但 WeaknessItem 仍保留上一轮 Attempt 和错误原因，导致队列证据与当前任务追溯不一致。
- 修复：所有未通过验证均在原事务内把 WeaknessItem 的 Attempt、缺失点、错误原因和来源同步到本轮新 Attempt；原始错误 Attempt 与验证历史继续保留。
- Reviewer round 1 为 `P1=2 / FAIL`：旧幂等键跨轮重放混合旧结果与当前状态；`validated` 后普通训练再次答错没有重开一对一 ReviewTask。
- 修复：重放返回原 Attempt 对应轮次状态；前端同时核对 Attempt 结果与任务状态；validated 后的新普通错误把任务和 WeaknessItem 重开为 `pending`，验证历史继续保留。
- Reviewer round 2 为 `P1=3 / P2=2 / P3=1 / FAIL`：历史 correct 重放仍可被前端当作当前通过、普通 `unknown` 不重开任务、重放与普通答题存在 SQLite 锁升级 500、validated 排序压过待验证任务、重开后最近验证记录在 UI 消失、契约文字歧义。
- 修复：重放时读取当前任务并隔离历史快照；已有 Weakness/Task 对所有非正确结果重开；普通答题预先取得写保留；validated 排到所有可执行状态之后；队列以历史语气显示最近验证次数/时间；同步 E2 契约和门禁文字。
- 新增反例回归测试；接管时记录的 E2 定向 `13 passed`、ReviewTask/AnswerAttempt 回归 `28 passed`、后端完整 `426 passed`，前端 `20 passed`，lint、TypeScript、build、`npm audit` 和 Git 检查通过；本次恢复验收会单独记录实际重跑结果，不把该历史 audit 当作新证据。
- Recovery Reviewer 新发现：validated 后过期的完成回看请求会无操作返回 200；历史重复 WeaknessItem 会让一个任务的验证串改另一任务。修复为仅允许 in_progress 完成，awaiting_validation 幂等，其他状态明确返回 transition error；验证判分只更新目标 ReviewTask 所属 WeaknessItem；并补齐本轮 Scope 中遗漏的 frontend 标记。
- 恢复修复回归：目标后端 `24 passed`、完整后端 `428 passed`（均仅 3 条既有弃用警告）；`npm audit --offline` 为 `0 vulnerabilities`。在线 audit 本轮未运行，未把既有记录当作新证据。
- 接管阶段的历史真实浏览器验证覆盖正确、错误、刷新、后端重启、错误后重新开始；无 API Key，未调用 LLM 或题目生成。本次恢复修复未重新执行浏览器验收。
- 未改 API shape、schema 或 E2 Non-goals；前端只收紧真实结果/历史文案、可执行队列排序和重开任务恢复。

## 2026-07-22

### ReviewTask E2：复习后再次验证

- Executor: codex
- Scope: backend, frontend, tests, docs, config
- `awaiting_validation` 任务现在可读取精确关联且不泄题的原始 Question，并提交新的 AnswerAttempt；不调用 LLM、不生成新题、无 API Key 可用。
- 新增 `validated` 本轮通过状态；错误、部分正确或无法明确判定回到 `pending`，可重新开始下一轮复习，任何文案均不宣称永久掌握。
- 新增最小验证历史关联和 ReviewTask 最新验证字段；相同幂等键重放不重复创建 Attempt 或增加次数，不同输入复用 key 返回 409。
- AnswerAttempt、验证历史、WeaknessItem 与 ReviewTask 在同一 `BEGIN IMMEDIATE` 事务内提交；状态更新失败时整笔回滚。
- 旧 E1 SQLite 表幂等升级并保留 `awaiting_validation`；资料重处理先清理验证关联，再清理 ReviewTask 与既有训练链。
- 复习队列新增“开始验证”“本轮验证通过”和错误后“仍需复习”状态；验证页 API 失败时保留输入，刷新从后端恢复结果。
- Non-goals: FSRS、间隔调度、掌握度评分、新题型、LLM 动态出题、更多 Provider、RAG、OCR、知识图谱和无关重构。

## 2026-07-21

### ReviewTask V1：可执行的学习单元回看任务

- Executor: codex
- Scope: backend, frontend, tests, docs
- 新增独立 `review_tasks` 表和旧库幂等初始化；一个 WeaknessItem 通过唯一约束只对应一个 V1 任务。
- 新增任务列表、详情、开始和完成动作 API；状态机固定为
  `pending → in_progress → awaiting_validation`，禁止跳过开始和非法倒退。
- 复习队列改为读取真实 ReviewTask；开始/继续入口进入对应学习单元的回看视图，完成后明确显示“等待再次验证”，不声称已掌握。
- `reviewTaskId` 保留在 URL 中，页面刷新可从后端恢复；资料重新解析时先安全清理 ReviewTask。
- ReviewTask V1 不依赖 API Key，不包含再次作答、掌握判断、FSRS、到期算法、ReviewLog 或其他复习动作。
- Reviewer round 1 修正详情页状态口径，并补足双单元精确恢复、开始失败、完成失败和详情页状态回归；前端 Vitest 增至 `10 passed`。
- Reviewer round 2 让重复错误尝试在同一事务内同步 ReviewTask 的 `sourceAttemptId`，避免旧 attempt 与新原因/出处失配；并补足完成后非法重新开始的 HTTP 409 契约测试。
- 验证：后端定向测试 `18 passed`；完整 pytest `411 passed`；前端 Vitest `10 passed`；lint、TypeScript/Vite build、`git diff --check`、`npm audit` 均通过。
- 浏览器真实路径通过：产生 WeaknessItem → 队列 pending → 开始后 in_progress → 刷新恢复 → 完成回看 → awaiting_validation → 后端重启后仍恢复。
- 未运行 Rust/Tauri 构建：本次未修改 Rust、Tauri 配置、启动器或 Desktop runtime 契约；前端生产构建已验证。

## 2026-06-25

## 2026-06-26

### TASK 077

- Executor: codex
- Scope: docs, frontend, tests, config
- 修复 v0.1-alpha 公开前 blocker：清理公开文档/portable zip 中的本机路径与 editable install 元数据泄露
- 更新：
  - `frontend/src-tauri/src/lib.rs`
    - `python_candidates(...)` 优先选择 `backend/.portable-python/python.exe`
    - portable 包不再依赖开发态 `.venv`
  - `scripts/portable_python_runtime.py`
    - 新增 portable Python runtime builder
    - 复制基础 Python runtime + venv `site-packages`
    - 剥离 `__editable__*`、`zhifan_backend-*.dist-info`、`direct_url.json`
    - base `Lib/site-packages` 与 venv `site-packages` 冲突时，以 venv 版本覆盖
  - `scripts/package_windows_portable.ps1`
    - `ReleaseRoot` 不再硬编码机器路径，默认从仓库父目录推导
    - portable 打包不再复制 `backend/.venv`
    - portable 打包不再包含 `backend/tests`、`backend/scripts`、`backend/README.md`、`backend/pyproject.toml`
    - 新增 staged 内容禁项检查：`direct_url.json`、`__editable__*`、`desktop-startup.log`、`source.*`、sqlite 数据库
  - `backend/tests/test_portable_python_runtime.py`
    - 新增 portable runtime 构建回归测试
    - 追加 base/venv `site-packages` 冲突覆盖测试
  - `docs/AI_WORKLOG.md` / `docs/CHANGELOG_DEV.md` / `AGENTS.md` / `docs/HANDOFF.md`
    - 真实 worktree / release / 个人文件路径改为占位符
- 验证：
  - `Get-Location` → `D:\zhifan`
  - `.\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_portable_python_runtime.py -q` → 先失败后通过
  - `cd frontend/src-tauri && cargo test portable_python_runtime_is_preferred_when_present --lib` → 先失败后通过
  - `cd frontend/src-tauri && cargo test --lib` → `6 passed`
  - `cd frontend && npm install` → passed
  - `cd frontend && npm run lint` → passed
  - `cd frontend && npm run build` → passed
  - `cd frontend && npx tauri build --no-bundle` → passed
  - `.\scripts\package_windows_portable.ps1` → passed
  - `.\scripts\package_windows_portable.ps1 -SkipBuild` → passed
  - fresh portable 启动后：
    - `MainWindowHandle = 6818504`
    - `MainWindowTitle = 知返`
    - `Responding = True`
    - `/api/version` 指向 `manual-close-test\portable-clean`
    - 正常关闭后 `8010` 无 `LISTEN`
  - 最终 zip：`zhifan-v0.1-alpha-windows-x64-portable.zip`
    - `Length = 69224013`
    - `SHA256 = 3934AA3464C115B99F322A86AE636E4DA3C5B06BDFD6C297A554AF887A12C7AA`
  - zip 解压扫描：未发现 `.env`、`direct_url.json`、`__editable__*`、`desktop-startup.log`、sqlite 数据库、用户上传文档、`node_modules`、`target`、`__pycache__`
  - zip 文本路径扫描：未命中本机用户目录、repo/worktree/release 绝对路径、真实个人 DOCX 文件名
  - 源码路径扫描：未命中本机用户目录、worktree/release 绝对路径、真实个人 DOCX 文件名

### TASK 076

- Executor: codex
- Scope: frontend, tests, docs
- 修复 Windows portable desktop 启动页卡死在“知返正在准备 / 正在检查本地服务状态”的最终 blocker
- 根因：
  - `frontend/src-tauri/src/lib.rs` 在后台线程启动后端时，拿着 `BackendState` 的 mutex 进入 `assign_child_to_job(...)`
  - `assign_child_to_job(...)` 内部又通过 `push_log(...)` 二次尝试拿同一把锁
  - 导致后台线程在 Windows Job Object 绑定路径上自锁，随后 `get_backend_status` 也会卡在同一个 mutex，启动器前端无法拿到状态更新
- 更新 `frontend/src-tauri/src/lib.rs`：
  - 新增 `backend_job_handle(...)`，先脱锁复制 Job Object handle
  - `spawn_backend(...)` 改为取出 handle 后再调用 `assign_child_to_job(...)`
  - 新增 Windows 回归测试，验证读取 handle 后仍可继续写日志并重新获取 state lock
- 文档：
  - 更新 `docs/AI_WORKLOG.md`
  - 更新 `docs/CHANGELOG_DEV.md`
- 验证：
  - `cd <worktree-root>\main-merge\frontend && npm run lint` → passed
  - `cd <worktree-root>\main-merge\frontend && npm run build` → passed
  - `cd <worktree-root>\main-merge\frontend\src-tauri && cargo test --lib` → `5 passed`
  - `cd <worktree-root>\main-merge\frontend && npx tauri build --no-bundle` → passed
  - `cd <worktree-root>\main-merge && .\scripts\package_windows_portable.ps1` → passed
  - fresh portable 启动后：
    - `MainWindowHandle = 32575654`
    - `MainWindowTitle = 知返`
    - `Responding = True`
    - `8010 Listen` 正常
    - `/api/version` 指向 `<release-dir>\v0.1-alpha\manual-close-test\portable-clean\backend`
    - `databasePath` 指向 `<release-dir>\v0.1-alpha\manual-close-test\portable-clean\data\index\zhifan.sqlite3`
  - fresh portable UI 已进入主应用 `资料中心`，不再停在启动器准备态
  - fresh portable DOCX 上传后，学习地图标题显示为语义标题而非裸数字，如 `2.3 数组操作基础`、`3.4 轮廓处理`、`5.1 机器学习基本概念`、`6.1 感知机与神经网络`、`6.5 正则化与优化技术`
  - 点窗口关闭后 3 秒内 `8010` 释放，无残留 portable `zhifan-desktop/python/uvicorn`
  - `Stop-Process -Force` 后 3 秒内 `8010` 释放，无残留 portable `python/uvicorn`

## 2026-06-24

### TASK 075

- Executor: codex
- Scope: backend, frontend, tests, config, docs
- 目标：把 DOCX/reprocess/runtime 修复从污染工作区最小迁移到 `<worktree-root>\main-merge`
- 后端：
  - `backend/app/services/document_ingestion.py`
    - 上传后把原始文件稳定保存到 `data/documents/{documentId}/source.{ext}`
    - `documents.file_path` 不再指向临时上传文件
    - 新增单资料内容替换逻辑，供 reprocess 复用
  - `backend/app/services/document_processor.py`
    - 新增 `reprocess_document()`
  - `backend/app/api/documents.py`
    - 新增 `POST /api/documents/{documentId}/reprocess`
    - 新增 `GET /api/version`
- 前端：
  - `frontend/src/lib/api-types.ts`
  - `frontend/src/lib/api.ts`
  - `frontend/src/pages/AnalysisPage.tsx`
  - 新增“重新解析资料”确认入口、成功/失败反馈与刷新
- 运行态：
  - 新增 `scripts/dev.ps1`
  - 新增 `scripts/launcher/processes.py`
  - `frontend/src-tauri/src/lib.rs` 启动 uvicorn 时显式追加 `--app-dir`
- 测试：
  - 新增 `backend/tests/test_document_reprocess_api.py`
  - 新增 `backend/tests/test_version_api.py`
  - 更新 `backend/tests/test_documents_upload_api.py`
- 文档：
  - 更新 `README.md`
  - 更新 `docs/API_CONTRACT.md`
  - 更新 `docs/AI_WORKLOG.md`
- 验证：
  - `cd <worktree-root>\main-merge && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_documents_upload_api.py backend/tests/test_document_reprocess_api.py backend/tests/test_version_api.py -q` → passed
- 本次未改：
  - 未改 OCR / 多文档 / 向量检索 / RAG
  - 未改题目生成主链路
  - 未改数据库 schema
  - 未移动 `v0.1-alpha` tag
  - 未创建 GitHub Release

## 2026-06-21

### TASK 074

- Executor: claude
- Scope: frontend, config, docs
- 修复本地开发端口漂移问题
- 更新 `frontend/vite.config.ts`：
  - 新增 `server.port: 5173` 配置
  - 新增 `server.strictPort: true` 配置
  - 端口被占用时 Vite 直接失败，不再自动递增到 5174
- 新增 `scripts/stop_zhifan_dev.ps1`：
  - 清理 5173、5174、8010、8011 端口上的开发进程
  - 没有进程时正常退出，不报错
  - 输出清理了哪些端口/进程
- 更新 `README.md`：
  - 端口说明从"默认"改为"固定"
  - 补充前端端口被占用时直接失败的行为说明
  - 补充清理脚本使用说明
- 本次未改：
  - backend
  - backend CORS 配置
  - frontend/src/lib/api.ts
  - integrated-runtime
  - 学习地图 UI
  - AnalysisPage.tsx
  - AppShell.tsx
  - LLM / DB / 多题型 / 学习单元生成逻辑
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` → 待验证
  - `cd D:\zhifan\frontend && npm run build` → 待验证

## 2026-06-20

### TASK 073

- Executor: codex
- Scope: frontend, docs
- 重新实现学习地图页面信息架构，目标是 8-20 个学习单元时保持可扫读密度
- 更新 `frontend/src/pages/AnalysisPage.tsx`：
  - 页面最终结构改为顶部资料区域、中间学习路径列表、右侧轻量详情
  - 删除 AnalysisPage 内部左侧资料/单元目录栏，不再出现四栏布局
  - 顶部资料区域展示资料名、搜索、已解析状态、学习单元数、核心概念数、未掌握点数和已标记数
  - 删除主学习路径外层居中限宽，AnalysisPage 主体占满 AppShell main 可用宽度并贴住左侧内容边界
  - 删除空状态外层居中限宽，避免同页状态容器回到中间
  - 中间学习单元改为紧凑路径项，展示序号、语义标题、一行摘要、来源、概念数、状态和进入工作台按钮
  - 学习路径项继续增强扫读性：展示前 2 个核心概念 chip 与 `+N`；当后端 `key_points` 是模板噪声时，前端回退到语义标题/摘要短语生成概念预览
  - 状态 chip 使用语义色，标题强于摘要，元信息单独弱化一行
  - 当前选中单元增加浅蓝底、左侧强调线和深蓝编号块；右侧详情核心概念改为 chip 展示
  - 新增 `displayTitle` 逻辑：通用标题时优先识别编号标题，再从 title 后缀、key_points、summary、source excerpt 中提取非模板化短标题
  - 右侧详情默认折叠重难点、易错点和原文片段，1366px 隐藏，1440px / 1600px 显示
- 更新 `frontend/src/components/layout/AppShell.tsx`：
  - 移除 `<main>` 上重复的 `md:ml-60`，因为 `Sidebar` 已在 flex 布局中占据 240px 宽度，避免 Sidebar 右侧再空出一栏
- 修正学习单元状态语义：后端生成态 `active` 不再视为真实学习进度，未作答学习单元 fallback 为 `待学习`
- 修正顶部统计：没有真实辅助标记字段时 `已标记` 显示 0，不再由学习单元状态推导
- 更新 `docs/AI_WORKLOG.md` 记录本次执行边界与验证结果
- 本次未改：
  - backend
  - `frontend/src/lib/api.ts`
  - scripts
  - integrated-runtime
  - learning_unit_service
  - QuestionLLMService / Answer API / WeaknessItem / DB schema / 多题型逻辑
- 验证：
  - `cd <worktree-root>\learning-map-codex\frontend && npm run lint` → passed
  - `cd <worktree-root>\learning-map-codex\frontend && npm run build` → passed
  - 临时 9 chunk Markdown 资料验证：1366x768 右侧隐藏、1440x900 和 1600x900 右侧显示、三种视口均无横向滚动

## 2026-06-11

### TASK 034

- 完成阶段同步型文档更新
- 将 `README.md`、`docs/PRD.md`、`docs/DEV_PLAN.md`、`docs/DESIGN.md`、`docs/FRONTEND_SPEC.md`、`docs/DECISIONS.md`、`docs/CHANGELOG_DEV.md` 改写为“当前真实状态”口径
- 更新 `AGENTS.md`，明确当前 v0.1-alpha 范围、禁止扩展项、测试命令、review 规则与“不闭门造车”原则
- 新增 `docs/REFERENCE_STACK.md`
- 新增 `docs/HANDOFF.md`
- 新增 `docs/REVIEW_GUIDE.md`
- 新增 `docs/TEST_GATE.md`
- 文档统一明确：当前真实能力为单个文本型 PDF → chunks → LearningUnit → Question → AnswerAttempt → WeaknessItem
- 文档统一明确：`source_refs` 当前包含 `chunkId` / `page` / `excerpt`
- 文档统一明确：document metadata API 已补齐，前端可通过 URL `documentId` 恢复资料上下文
- 文档统一明确：LearningUnit / Question / AnswerJudge 当前仍是规则法，不是 LLM
- 文档统一明确：DeepSeek、OCR、TXT、Markdown、多文档、复杂解析、向量检索不在当前版本范围
- 文档统一明确下一阶段优先级：
  - P1 学习工作台重构为训练流程
  - P2 DeepSeek 接入与规则法 fallback
  - P3 Provider / ReviewScheduler 抽象与后续候选评估
- 本次仅修改文档
- 未修改 `backend/app`
- 未修改 `frontend/src`
- 未修改数据库 schema
- 未新增依赖
- 未提交 commit

### TASK 035

- 新增和整理 agent 文档治理机制
- 更新 `AGENTS.md`，明确其作为通用 agent 工作规则来源
- 更新 `AGENTS.md`，要求开始工作前确认 `D:\zhifan`、执行 `Get-Location` 与 `git status`
- 更新 `AGENTS.md`，要求每次修改标注 `executor`、`scope`、验证命令与结果，并在修改后更新 `docs/AI_WORKLOG.md`
- 更新 `CLAUDE.md`，明确 Claude Code 的最小阅读顺序与 `AI_WORKLOG` 记录要求
- 新增 `docs/AI_WORKLOG.md`，作为 `codex` / `claude` / `mimo` / `human` 共用的变更审计日志
- 更新 `docs/HANDOFF.md`，补齐当前真实路径、P1 方向、学习地图、复习队列、`LearningUnit` 拆分与范围边界
- 本次仅修改文档
- 未修改 `frontend`
- 未修改 `backend`
- 未修改 `tests`
- 未提交 commit

### TASK 036

- 完成 P1 前端基础整理：先修 document context 稳定性，再统一导航命名
- `Sidebar` 导航改为：
  - 资料中心
  - 学习地图
  - 学习工作台
  - 复习队列
  - 设置
- `TopNav` 导航同步改为学习地图 / 学习工作台 / 复习队列 / 设置
- `AnalysisPage` 文案定位从“资料分析”调整为“学习地图”
- `WeaknessPage` 文案定位从“未掌握点”调整为“复习队列”
- `StudyWorkbenchPage` 修复：
  - `documentId` 变化时清空旧 `activeUnitId`
  - 重新绑定当前资料的首个可用 `LearningUnit`
  - 避免跨资料复用旧题目 / 旧单元
- `WeaknessPage` 修复：
  - 不再把 `documentId` 固定在初始化 state
  - 跟随 URL 或本地兜底上下文重新拉取文档与复习数据
- `WeaknessDetailPage` 修复：
  - 读取详情后把 `documentId` 写回当前资料上下文兜底
  - 返回入口统一回到复习队列
- 保留现有技术路由：
  - `/analysis/:documentId`
  - `/study/:documentId`
  - `/weakness/document/:documentId`
  - `/weakness/detail/:id`
- 本轮未改：
  - `StudyWorkbenchPage` 主结构
  - 多题型渲染
  - LLM / DeepSeek
  - schema
  - 复杂复习算法

### TASK 037

- 完成 P1 主动学习流产品决策文档同步
- 更新 `docs/PRD.md`：
  - 新增训练层级（Document → LearningUnit → Question → AnswerAttempt → WeaknessItem）
  - 新增题型边界（P1 短答 / 回忆题，后续多题型目标）
  - 新增 StudyWorkbenchPage 定位说明
  - 新增最后一题"完成本轮"逻辑
  - 新增复习队列生成逻辑
  - 新增学习记录 P1 隐藏说明
  - 更新成功标准（加入训练流程与最后一题验收）
- 更新 `docs/FRONTEND_SPEC.md`：
  - 重写 StudyWorkbenchPage 节：三种状态（答题前 / 提交后 / 最后一题提交后）
  - 新增按钮状态规则
  - 新增当前单元入口说明（"查看全部单元"vs"返回学习地图"）
  - 新增 QuestionRenderer 预留说明
  - 新增学习记录 P1 隐藏说明
- 更新 `docs/DESIGN.md`：
  - 新增训练状态视觉区分（三种状态）
  - 新增"不要 dashboard 化"约束
  - 新增"不要提前展示答案线索"约束
  - 新增 StudyWorkbenchPage 单元入口与返回学习地图职责分离
- 更新 `docs/DEV_PLAN.md`：
  - 重写 P1 任务拆解（StudyWorkbenchPage 主动学习流落地）
  - 明确不做项：LLM、多题型后端、schema、OCR、学习记录
- 更新 `docs/DECISIONS.md`：
  - 追加 6 条决策：训练层级与进度文案、最后一题完成本轮、学习记录 P1 隐藏、题型目标与真实链路分离、StudyWorkbenchPage 只负责当前训练
- 本次仅修改文档
- 未修改 `backend/app`
- 未修改 `frontend/src`
- 未修改数据库 schema
- 未新增依赖
- 未提交 commit

## 2026-06-11 — StudyWorkbenchPage P1 design assets

- Added Stitch design reference assets for the P1 StudyWorkbenchPage active learning flow.
- Stored three page states:
  - answering state
  - feedback state before final question
  - feedback state at final question
- Assets are documentation references only and must not be copied directly into production frontend code.

### TASK 038

- 实现 `frontend/src/pages/StudyWorkbenchPage.tsx` 的 P1 主动学习流
- 页面状态重构为真实训练流：
  - `loading`
  - `answering`
  - `submitted_not_final`
  - `submitted_final`
  - `completed`
- 绑定真实前端 API：
  - `getDocumentById`
  - `getLearningUnits`
  - `generateLearningUnits`
  - `getQuestions`
  - `generateQuestions`
  - `submitAnswer`
  - `getWeaknessDetail`
- 单元与题目行为调整：
  - 当前单元优先绑定当前 `documentId`
  - 单元无数据时自动尝试生成学习单元
  - 当前单元无题目时自动尝试生成检查题
  - 按当前单元题目列表推进本轮进度，不再只显示第一题
- 答题前状态：
  - 显示当前学习单元、本轮进度、题目、回答输入框、提交答案按钮
  - 未输入答案时主按钮禁用并给出提示
  - 不展示反馈、原文依据、未掌握点、下一题
- 提交后非最后一题状态：
  - 显示只读”你的回答”
  - 显示系统反馈
  - 显示 `source_refs` 的 `page / chunkId / excerpt`
  - 显示新增未掌握点或明确空状态
  - 主按钮为”下一题”
- 提交后最后一题状态：
  - 主按钮切换为”完成本轮”
  - 同时提供”返回学习地图””查看复习队列”入口
  - 点击”完成本轮”后回到 `/analysis/:documentId`
- 补齐边界与失败状态：
  - 没有学习单元
  - 没有题目
  - 学习单元加载失败
  - 题目加载失败
  - 提交失败
  - `source_refs` 为空
  - `weakness item` 为空或详情加载失败
- 本轮未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 DeepSeek / LLM / OCR / 向量搜索 / RAG / 多文档 / FSRS
  - 未新增学习记录页面

### TASK 039

- 完成 PRD 与学习流程文档同步（docs-only）
- 更新 `docs/PRD.md`：
  - 更新产品主流程：资料中心 → 学习地图 → 学习工作台 → 复习队列
  - 新增页面职责边界（资料中心、学习地图、学习工作台、复习队列、设置）
  - 新增资料中心职责说明
  - 新增学习地图职责说明（单元导学、重难点、易错点、原文范围）
  - 新增 StudyWorkbenchPage 聚焦与不展示内容说明
  - 新增未掌握点与复习队列生成条件
  - 新增单元完成逻辑（继续下一单元、查看未掌握点、返回学习地图）
  - 新增全资料完成逻辑（学习完成页、有无未掌握点的不同引导）
  - 更新页面定义（资料中心、学习地图、学习工作台、复习队列）
  - 更新下一阶段优先级任务顺序
  - 更新成功标准（加入页面职责边界、学习地图承载导学、全资料完成页）
- 更新 `docs/FRONTEND_SPEC.md`：
  - 更新路由说明（资料中心、学习地图、学习工作台、复习队列）
  - 更新页面要求（资料中心、学习地图、StudyWorkbenchPage）
  - 新增单元完成逻辑与全资料完成逻辑
  - 更新题型规划（四类题型目标，P1 真实链路以短答 / 回忆题为主）
  - 更新下一阶段前端任务顺序
- 更新 `docs/DESIGN.md`：
  - 更新页面结构（资料中心、学习地图、学习工作台、复习队列）
  - 新增页面视觉原则（资料中心不像后台、学习地图承载导学、学习工作台专注答题）
  - 新增页面职责层级
  - 更新 StudyWorkbenchPage 聚焦与不展示内容说明
- 更新 `docs/DEV_PLAN.md`：
  - 更新下一阶段优先级任务顺序（先修正 StudyWorkbenchPage → 完善学习地图 → 单元完成页 → 全资料完成页 → 多题型和 LLM）
  - 更新 P1 拆解任务（加入学习地图导学、单元完成页、全资料完成页、页面职责边界）
- 更新 `docs/DECISIONS.md`：
  - 追加决策：学习流程分为四个明确页面
  - 追加决策：单元导学属于学习地图，不属于学习工作台
  - 追加决策：最后单元完成后进入全资料完成页，不自动进入复习队列
  - 追加决策：四类题型是目标规划，P1 真实链路仍以短答 / 回忆题为主
- 本次仅修改文档
- 未修改 `backend/app`
- 未修改 `frontend/src`
- 未修改数据库 schema
- 未新增依赖
- 未提交 commit

### TASK 040

- 收紧 `StudyWorkbenchPage` 页面职责，移除学习地图风格的大块导学内容
- 重写 `frontend/src/pages/StudyWorkbenchPage.tsx` 的信息层级：
  - 顶部仅保留资料标题、PDF 标识、当前阶段、当前单元入口、本轮进度、返回学习地图
  - 中间只保留当前训练主卡片（题目、回答区、提示、跳过）
  - 右侧答题前只显示作答规则，提交后切换为反馈 / 原文依据 / 新增未掌握点
  - 底部固定本轮进度与主操作（提交答案 / 下一题 / 完成本轮）
- 明确 answering 状态不再展示：
  - 核心要点
  - 难点提醒
  - 完整单元导学说明
  - 系统反馈
  - source refs
  - 新增未掌握点
- 保留真实训练链路：
  - `getDocumentById`
  - `getLearningUnits`
  - `generateLearningUnits`
  - `getQuestions`
  - `generateQuestions`
  - `submitAnswer`
  - `getWeaknessDetail`
- 补充答题前辅助操作：
  - `查看提示`
  - `我不会，跳过本题`
- 保留并继续处理边界状态：
  - loading
  - error
  - no units
  - no questions
  - submit failed
  - source refs 为空
  - weakness 为空
- 本次未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 DeepSeek / LLM / OCR / 向量搜索 / RAG / 多文档 / FSRS
  - 未新增学习记录页面
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过
  - 使用隔离 headless Chrome 预览本地路由 `http://127.0.0.1:5173/study/doc_2c830f773aae414f94d8c6da434b843b`

### TASK 041

- 依据 Stitch 设计资产重做 `StudyWorkbenchPage` visual alignment pass
- 重点参考：
  - `docs/design-assets/study-workbench/p1-active-learning-flow/01-answering-state/code.html`
  - `docs/design-assets/study-workbench/p1-active-learning-flow/02-feedback-not-final-question/code.html`
  - `docs/design-assets/study-workbench/p1-active-learning-flow/03-feedback-final-question/code.html`
- 对齐并迁移的视觉结构：
  - 固定左侧 Sidebar 骨架
  - 页面级顶部文档栏
  - 中间训练主卡片
  - 右侧作答指南 / 反馈面板
  - 底部训练导航栏
  - 蓝灰色 token、边框、圆角、按钮、阴影与间距风格
- 具体实现调整：
  - `TopNav` 在 `/study/:documentId` 路由不再渲染，避免与页面级顶部文档栏重复
  - `Sidebar` 改为 Stitch 风格的固定全高侧栏
  - `globals.css` 将基础主题 token 从旧版绿色收口到 Stitch 使用的蓝灰体系
  - `StudyWorkbenchPage` 重新按三态组织：
    - answering：题目、输入框、查看提示、跳过、本卡片内提交答案
    - submitted_not_final：只读回答、反馈、依据、未掌握点，底部主按钮为“下一题”
    - submitted_final：只读回答、反馈、依据、未掌握点，底部主按钮为“完成本轮”
- 保留真实链路：
  - `document -> learning unit -> question -> answer attempt -> weakness item`
- 本次未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 LLM / DeepSeek / OCR / 向量搜索 / RAG / 多文档 / FSRS
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过
  - 使用隔离 headless Chrome 预览本地路由 `http://127.0.0.1:5173/study/doc_2c830f773aae414f94d8c6da434b843b`

### TASK 042

- 实现资料中心 / 上传页真实上传交互，并对齐 Stitch `document-center` 设计资产
- 重点参考：
  - `docs/design-assets/document-center/p1-upload-flow/01-upload-ready-state/code.html`
  - `docs/design-assets/document-center/p1-upload-flow/01-upload-ready-state/screen.png`
- 重写 `frontend/src/pages/UploadPage.tsx`：
  - 资料中心页面改为 Stitch 风格的主内容区 + 右侧说明栏
  - 最近资料改为真实读取 `GET /api/documents`
  - 叠加当前上传中的临时状态卡：`上传中 / 解析中 / 解析失败 / 已解析`
  - 上传成功后不再直接跳走，改为在页内提供”查看学习地图 / 开始学习”入口
  - 点击最近资料按钮会保存当前 `documentId` 并跳转到 `/analysis/:documentId` 或 `/study/:documentId`
- 重写 `frontend/src/components/workspace/UploadCard.tsx`：
  - 点击选择文件后立即上传，不再要求二次点击”上传”
  - 支持拖拽上传
  - `accept` 改为 `application/pdf,.pdf`
  - 增加拖拽高亮、上传中状态、非 PDF / 超限 / 后端失败提示
- 调整壳层：
  - `frontend/src/components/layout/TopNav.tsx` 改为 Stitch 参考中的搜索栏 + 右侧图标结构
  - `frontend/src/components/layout/AppShell.tsx` 在 `/` 路由移除额外圆角包裹层，让资料中心页面结构更接近设计资产
- 本次未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 DeepSeek / LLM / OCR / 向量搜索 / RAG / 多文档 / FSRS
  - 未新增 documents 全量管理页
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过

### TASK 043

- 实现学习地图 P1 页面，对齐 Stitch `learning-map/p1-path-view` 设计资产
- 重点参考：
  - `docs/design-assets/learning-map/p1-path-view/01-structure-view/code.html`
  - `docs/design-assets/learning-map/p1-path-view/01-structure-view/DESIGN.md`
- 重写 `frontend/src/pages/AnalysisPage.tsx`：
  - 整体改为三栏布局：左侧可滚动中心内容 + 右侧固定 360px 详情面板
  - 顶部：学习地图标题、资料标题、已解析状态、描述
  - 统计区：学习单元数、基础题数、未掌握点数、整体进度
  - 视图切换：结构视图 / 优先处理
  - 章节折叠卡片：显示标题、单元数、章节进度条
  - 学习单元卡片：序号、标题、来源页码、题目数、核心概念、重难点、状态、操作按钮
  - 单元状态：未开始 / 学习中 / 已完成 / 需要复习（从真实数据推断）
  - 路径可视化：垂直连接线 + 状态圆点 + 选中高亮
  - 选中单元蓝色左边框 + 光晕效果
  - 右侧详情面板：选中单元信息、题目进度、来源位置、核心概念标签、重难点列表、易错点、原文片段、主操作按钮
  - 底部固定学习建议栏
- 更新 `Sidebar.tsx`：
  - 移除用户 / 个人设置区域
  - 底部改为版本信息 “v0.1-alpha 本地版”
  - 品牌区保持 “知返 / Zhifan Professional Learning”
- 更新 `TopNav.tsx`：
  - 移除通知铃铛和个人设置图标
  - 保留搜索框（placeholder “搜索当前资料”）和帮助按钮
  - 添加 “Z” 头像按钮
- 更新 `AppShell.tsx`：
  - 侧栏宽度从 w-64 调整为 w-60 (240px)
  - 学习地图页面不使用圆角内容包裹
- 更新 `globals.css`：
  - 新增 P1 设计 token：app-bg, panel-bg, surface 系列, info-bg/text, review-bg/text, warning-bg/text, path-line, border-default/soft
  - 主色从 #0037b0 更新为 #002899
- 更新 `index.html`：lang=”zh-CN”，title “知返 - Zhifan Professional Learning”
- 数据来源：
  - document metadata: `getDocumentById`
  - learning units: `getLearningUnits` / `generateLearningUnits`
  - weakness items: `getWeaknessItems`
- 使用 fallback 的字段：
  - 题目数量：使用 keyPoints.length 作为近似值（后端无单独题目计数 API）
  - 单元状态：基于 status 字段和 weakness items 推断（后端无训练进度 API）
  - 整体进度：基于已完成单元数 / 总单元数计算
  - 易错点：从 weakness items 的 missingPoint / errorReason / concept 展示
  - 优先处理视图：仅切换 UI 状态，排序逻辑待后续实现
- P1 隐藏项确认：
  - 左侧导航只保留：资料中心、学习地图、学习工作台、复习队列、设置
  - 不显示：学习记录、用户个人设置、通知中心、账号管理
  - 不出现学习工作台元素（提交答案、下一题、完成本轮等）
- 本次未做：
  - 未改 backend
  - 未改数据库 schema
  - 未接 DeepSeek / LLM / OCR / 向量搜索 / RAG / 多文档 / FSRS
  - 未实现多章节分组（P1 单组）
  - 未实现优先处理排序逻辑
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过

### TASK 044

- 修复左侧导航多项同时高亮的全局导航 bug
- 根因：`Sidebar.tsx` 的 `isActive()` 函数使用解析后的 `to` 值做匹配，但当 `documentId` 为 `null` 时（资料中心页面），`analysisTo` 和 `studyTo` 都回退到 `'/'`，导致三个导航项同时命中 `isActive('/')`
- 修复：将 active 状态判断与导航目标解耦，每个导航项使用独立的 `isActive` 函数检查 `pathname.startsWith('/analysis')` 等前缀
- 同时将无 documentId 时的 fallback `to` 值从 `'/'` 改为 `'/analysis'` 和 `'/study'`
- 仅修改 `frontend/src/components/layout/Sidebar.tsx`
- 未改 backend、未改数据库、未改设计资产
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过

### TASK 045

- 修复左侧导航「学习工作台」「学习地图」在资料中心页点击无效的问题
- 根因：`useCurrentDocumentId()` 在资料中心 `/` 页面只从 URL 提取 documentId，URL 无 documentId 时返回 null；Sidebar 将 null fallback 为 `/study` 和 `/analysis`，这两个路由不存在，命中 catch-all 重定向回 `/`
- 修复 `use-current-document-id.ts`：
  - URL 无 documentId 时回退到 `getCurrentDocumentFromStorage()?.id`
  - 移除 localStorage 回退仅限 weakness detail 页面的限制，改为全局可用
- 修复 `Sidebar.tsx`：
  - 无 documentId 时 fallback 从 `/analysis` 和 `/study` 改为 `/`（资料中心）
  - 避免跳转到不存在的路由
- 修改文件：`frontend/src/lib/use-current-document-id.ts`、`frontend/src/components/layout/Sidebar.tsx`
- 未改 backend、未改数据库、未改设计资产
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过

### TASK 046

- 完成产品文档与开发文档同步更新（docs-only）
- 更新 `docs/PRD.md`：
  - 更新产品主线：从"上传资料 → 生成题目 → 用户答题 → 错题进入复习"更新为"用户上传资料后，系统将资料拆分为学习单元，在学习地图中展示结构路径与学习状态；用户在学习工作台中进行主动回忆训练，系统根据未掌握点、前置缺口和难度层级生成可解释的复习队列，引导用户按合理难度曲线补齐知识缺口"
  - 更新页面体系：资料中心、学习地图、学习工作台、复习队列、设置
  - 强化资料中心定义：学习资料进入主动学习闭环的入口
  - 强化学习地图定义：章节分组结构 + 学习单元路径 + 核心概念摘要 + 重难点摘要 + 学习状态 + 优先处理提示 + 训练入口
  - 新增学习地图 P1/P2/P3 分期
  - 重写复习队列定义：基于未掌握点、前置缺口、难度层级和学习进度生成的优先处理队列
  - 新增复习队列 P1 弱调度规则
  - 新增复习任务类型：补前置、重学概念、纠正误区、重新练习、间隔复习
  - 新增难度层级与降阶策略：L1-L5
  - 新增前置知识 / 阻塞后续概念
  - 新增作答行为信号（替代心理推断）
  - 新增 LLM 与规则系统分工
  - 更新 P1 不做范围
  - 新增设计资产路径
- 更新 `docs/FRONTEND_SPEC.md`：
  - 同步页面体系和左侧导航
  - 强化资料中心定义
  - 强化学习地图定义
  - 强化复习队列定义（含弱调度规则、任务类型）
  - 更新 P1 不做范围
  - 新增设计资产路径
- 更新 `docs/DESIGN.md`：
  - 更新视觉风格：克制、干净、轻量、专注、学习感、可解释
  - 更新页面职责边界
  - 更新视觉方向：浅灰蓝背景、白色圆角卡片、深蓝主按钮、低饱和状态标签
  - 更新 P1 不做范围
  - 新增设计资产路径
- 更新 `docs/DEV_PLAN.md`：
  - 新增学习地图 P1/P2/P3 分期
  - 新增复习队列 P1 弱调度规则
  - 新增难度层级与降阶策略
  - 新增前置知识 / 阻塞后续
  - 更新 P1 不做范围
- 更新 `docs/DECISIONS.md`：
  - 新增决策：学习地图定义与分期
  - 新增决策：复习队列定义与弱调度规则
  - 新增决策：复习任务类型
  - 新增决策：难度层级与降阶策略
  - 新增决策：前置知识与阻塞后续
  - 新增决策：作答行为信号替代心理推断
  - 新增决策：LLM 与规则系统分工
- 本次仅修改文档
- 未修改 `backend/app`
- 未修改 `frontend/src`
- 未修改数据库 schema
- 未新增依赖
- 未提交 commit

### TASK 047

- 实现复习队列 P1 优先处理视图
- 重写 `frontend/src/pages/WeaknessPage.tsx`：
  - 三栏布局：左侧 Sidebar + 中间可滚动任务队列 + 右侧固定详情面板
  - 中间区域：页面标题、筛选标签（全部/优先处理/补前置/纠正误区/重新练习/间隔复习）、排序控件（推荐优先）、优先处理分组、稍后复习分组、查看全部入口
  - 任务卡片：序号、任务类型标签、标题、来源单元、来源位置、难度层级、错误类型、推荐动作、优先级、主操作按钮
  - 右侧详情：当前选中任务、推荐原因、任务信息、原文依据、下一步动作、底部主按钮
  - 任务类型和优先级基于现有 WeaknessItemResponse 字段推断（reviewStatus + errorReason + missingPoint）
  - 筛选标签可按任务类型过滤列表
  - 点击卡片选中并更新右侧面板
- 修改 `frontend/src/components/layout/AppShell.tsx`：
  - 复习队列页面（`/weakness`）使用全宽布局，不再套用约束容器
- 修改 `frontend/src/styles/globals.css`：
  - 新增 brand-blue 设计令牌（`--color-brand-blue`、`--color-brand-blue-hover`、`--color-brand-blue-soft`、`--color-brand-border`）
- 设计资产参考：`docs/design-assets/review-queue/p1-priority-review/`
- 数据降级策略：
  - 任务类型：基于 reviewStatus + errorReason + missingPoint 推断
  - 优先级：基于字段组合推断（高/中/低）
  - 难度层级：显示"待评估"（后端无此字段）
  - 错误类型：显示"未分类"（后端无此字段）
  - 重复错误次数：不显示（后端无此字段）
  - 上次错误时间：不显示（后端无此字段）
  - 单元名称：使用序号占位"单元 N"（未调用单元标题 API）
- 未改 backend、未改数据库 schema、未接 LLM、未接 RAG、未接向量搜索、未接 FSRS、未接完整知识图谱
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过

### TASK 048

- 修复本地开发 API 默认端口与前端主链路兜底行为
- 更新 `frontend/src/lib/api.ts` 与 `frontend/.env.example`：
  - 默认开发 API base 从 `http://127.0.0.1:8000` 改为 `http://127.0.0.1:8010`
  - 继续支持 `VITE_API_BASE_URL` 覆盖
- 更新 `frontend/src/routes/index.tsx`：
  - 新增 `/analysis` 与 `/study` 页面级兜底路由
- 更新 `frontend/src/components/layout/Sidebar.tsx`：
  - 无最近资料时，学习地图 / 学习工作台不再回退到 `/`
  - 改为进入各自页面级兜底路由，避免“点击无反应”
- 更新 `frontend/src/components/layout/TopNav.tsx` 与 `frontend/src/components/layout/AppShell.tsx`：
  - 兼容 `/study` 与 `/analysis` 无 `documentId` 路径
- 更新 `frontend/src/lib/document-session.ts`：
  - 新增最近学习单元保存与读取，用于学习地图进入学习工作台时恢复当前单元
- 更新 `frontend/src/pages/AnalysisPage.tsx`：
  - 支持从本地 session 恢复最近 `documentId`
  - 无资料上下文时显示明确空状态并返回资料中心
  - 从学习地图进入学习工作台时保存当前学习单元
- 更新 `frontend/src/pages/StudyWorkbenchPage.tsx`：
  - 支持从 URL / localStorage 恢复最近资料
  - 无资料上下文时显示明确空状态
  - 无当前学习单元时显示“请先从学习地图选择学习单元”
- 更新 `frontend/src/pages/WeaknessPage.tsx`：
  - 文档加载成功后回写最近资料 session，保证复习队列后续导航稳定
- 更新 `docs/FRONTEND_SPEC.md`：
  - 补充 `/analysis`、`/study` 兜底入口与空状态规则
- 未改 backend、未改数据库 schema、未新增 LLM / RAG / 向量搜索 / FSRS / 完整知识图谱能力
- 验证：
  - `cd D:\zhifan\frontend && npm run lint` 通过
  - `cd D:\zhifan\frontend && npm run build` 通过

### TASK 049

- 修复资料中心与上传链路的网络异常提示
- 新增 `frontend/.env.local`：
  - `VITE_API_BASE_URL=http://127.0.0.1:8010`
- 更新 `frontend/src/lib/api.ts`：
  - 统一通过 `safeFetch` 处理浏览器级网络失败
  - 当后端不可达时，统一返回：`无法连接本地后端服务，请确认 http://127.0.0.1:8010 已启动。`
  - 后端返回错误时优先使用后端可读错误信息，不再裸露 `Failed to fetch`
- 更新 `frontend/src/pages/UploadPage.tsx`：
  - 最近资料请求失败时显示翻译后的中文错误
  - 上传后轮询若发现后端不可达或状态异常，转为明确失败态，不伪装成功
- 更新 `frontend/src/components/layout/TopNav.tsx`：
  - 移除右上角 `?` 帮助图标
  - 移除右上角 `Z` 头像
  - 仅保留搜索框与 `P1 本地版` 标识
- 更新空状态文案：
  - `StudyWorkbenchPage` 无单元时改为“尚未选择学习单元 / 请先从学习地图选择一个学习单元。”
  - `WeaknessPage` 无文档上下文时改为“请先上传资料并从学习地图进入，以查看复习队列。”
- 本次未改：
  - 未改 backend
  - 未改数据库 schema
  - 未接入 LLM / RAG / 向量搜索 / FSRS / 完整知识图谱
- 注意：
  - 新建 `.env.local` 后，Vite 需要重启 dev server 才会读取新 env

### TASK 050

- 执行 P1 前端能力降级与后端能力对齐
- 更新 `frontend/src/pages/SettingsPage.tsx`：
  - 移除 DeepSeek、检索 provider、API Key、模型配置等伪可用表单
  - 改为 `v0.1-alpha 本地版` 说明页，只展示当前能力边界与暂未开放项
  - 停止引用 `frontend/src/mock/settings.ts`，保留文件但不删除
- 更新 `frontend/src/pages/WeaknessPage.tsx`：
  - 保留三栏布局，但把“调度系统”文案降级为“基础复习入口”
  - 页面头部改为：`根据当前未掌握点的基础信息进行前端弱排序，仅供 P1 复习入口使用。`
  - `推荐原因` 改为 `处理提示`，并明确不是模型推荐
  - 任务类型改为前端标签：`缺少关键点 / 理解偏差 / 回看概念 / 重新练习 / 稍后回顾`
  - 难度层级统一显示 `待评估`
  - 空状态改为“暂无未掌握点。完成学习工作台练习后，这里会显示需要回顾的内容。”
- 更新 `frontend/src/pages/AnalysisPage.tsx`：
  - 单元状态文案统一为：`待学习 / 已练习 / 有未掌握点`
  - 移除百分比式“整体进度”，改为 `P1 状态标记` 与说明文案
  - `优先处理` 改为 `待复习提示`
  - 章节区与底部提示明确：当前只做 P1 前端辅助标记，不承诺真实学习进度或调度
- 更新文档：
  - `docs/FRONTEND_SPEC.md` 同步 Settings / Analysis / Weakness 的 P1 降级口径
  - `docs/AI_WORKLOG.md` 追加本次记录
- 本次未做：
  - 未改 backend
  - 未改数据库 schema
  - 未新增 LLM / RAG / 向量搜索 / FSRS / 完整知识图谱能力

### TASK 051

- 记录 P1 本地 browser 验收结果（docs-only）
- 已完成本地主链路验收：
  - 资料中心 → 学习地图 → 学习工作台 → 复习队列 → 设置
- 已确认本地可访问：
  - `frontend` `http://127.0.0.1:5173`
  - `backend` `http://127.0.0.1:8010`
- 已确认通过的接口：
  - `GET /api/documents`
  - `GET /api/documents/{id}`
  - `GET /api/documents/{id}/learning-units`
  - `GET /api/documents/{id}/weakness-items`
  - `GET /api/learning-units/{id}/questions`
  - `POST /api/documents/upload`
- 已确认页面状态：
  - 页面无业务 Console 红色错误
  - 设置页已降级为 P1 本地版说明
  - 学习地图已移除“基础题近似”和 P1 混淆文案
  - 复习队列已弱化调度表达
- 本次验收明确未覆盖：
  - LLM 出题
  - LLM 判题
- 本次验收明确未新增：
  - RAG
  - 向量搜索
  - FSRS
  - 完整知识图谱
- 当前遗留 P2：
  - `LearningUnit` 标题生成质量仍需后续优化，例如“学习单元 02 · 么错误？”
  - 复习队列仍只是基于 `WeaknessItem` 的基础入口，不是真实调度系统
  - 学习进度和学习记录后端仍未完整实现
- 本次仅修改：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 未修改 `frontend/`
- 未修改 `backend/`
- 未修改 `schema`
- 未修改 `tests`

### TASK 052

- 修复 `LearningUnit.title` 的异常残片问题
- 更新 `backend/app/services/learning_unit_service.py`：
  - 保留当前“从 chunk 开头提取标题”的规则主路径
  - 新增标题清洗与最终格式化逻辑
  - 对空标题、过短标题、疑问尾巴、只有标点、明显半截残片执行 fallback
  - fallback 后标题改为稳定编号：`学习单元 01`、`学习单元 02`
  - 正常标题继续保留格式：`学习单元 01 · 正常标题`
- 当前标题 fallback 重点拦截：
  - `么错误？`
  - `是什么？`
  - `怎么办？`
  - `有哪些？`
  - `为什么？`
  - 仅标点或长度过短的片段
- 未改：
  - `keyPoints`
  - `difficulties`
  - `sourceRefs`
  - Question 生成逻辑
  - DeepSeek / LLM 接入方式
- 更新 `backend/tests/test_learning_unit_service.py`：
  - 覆盖正常标题保留
  - 覆盖空标题 fallback
  - 覆盖过短标题 fallback
  - 覆盖 `么错误？` fallback
  - 覆盖多个 learning units 编号稳定
  - 保留原有 learning unit 生成链路测试
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 本次未改：
  - 未改 `frontend`
  - 未改 `schema`
  - 未新增 LLM / RAG / 向量搜索 / FSRS / 完整知识图谱能力

### TASK 053

- 完成 v0.1-alpha / P1 题目生成边界的 docs-only 收口
- 更新 `README.md`：
  - 新增“当前题目生成边界”
  - 明确题目链路为 `PDF 文本 → chunks → LearningUnit → keyPoints / difficulties → 规则模板基础回忆题 → AnswerAttempt → WeaknessItem`
  - 明确当前题目不依赖 LLM，不代表成熟智能出题系统
- 更新 `backend/README.md`：
  - 补充当前 Question 生成边界
  - 明确当前链路主要用于验证 `LearningUnit → Question → AnswerAttempt → WeaknessItem`
- 更新 `docs/PRD.md`、`docs/FRONTEND_SPEC.md`、`docs/DEV_PLAN.md`、`docs/DESIGN.md`、`docs/DECISIONS.md`：
  - 统一“规则模板基础回忆题”口径
  - 明确当前题目不是 LLM / DeepSeek / AI 智能出题
  - 明确 `answer` 来自 `keyPoint` 原文、`explanation` 使用固定模板、`source_refs` 沿用 LearningUnit 来源
- 本次仅修改文档
- 未修改 `frontend/`
- 未修改 `backend/` 业务代码
- 未修改 `schema`
- 未修改 `tests`
- 未提交 commit

### TASK 054

- 完成本地运行端口说明统一
- 更新 `README.md`：
  - 新增本地运行端口说明
  - 统一 backend 默认 `8010`
  - 统一 frontend 默认 `5173`
  - 补充推荐启动命令
- 更新 `backend/README.md`：
  - 启动命令端口从 `8000` 改为 `8010`
  - 明确不再把 `8000` 写成本项目推荐启动端口
- 更新 `docs/DECISIONS.md`：
  - 追加本地开发端口统一决策：`backend 8010 / frontend 5173`
- 本次仅修改文档
- 未修改 `frontend/`
- 未修改 `backend/` 业务代码
- 未修改 `schema`
- 未修改 `tests`
- 未提交 commit

### TASK 056

- 修复资料中心资料卡片“查看学习地图”点击后无导航的问题
- 根因收敛：
  - 资料卡片 CTA 原先使用 `button + onClick + navigate()` 的命令式跳转，DOM 上没有真实 `/analysis/:documentId` 链接目标
  - 同时最近资料卡片在 `xl` 双栏布局下继续使用卡片内横向分布，导致右侧说明栏 `aside` 覆盖到 CTA 点击区域
  - browser 实测时点到的是覆盖层，不是卡片 CTA，所以 URL 仍停留在 `/`
- 更新 `frontend/src/pages/UploadPage.tsx`：
  - 将最近资料卡片中的“查看学习地图”从 `button` 改为真实 `Link`
  - `to` 明确指向 `/analysis/:documentId`
  - 保留点击前写入 `zhifan.current-document` session 的逻辑
  - 将最近资料卡片内容区的横向布局断点从 `lg` 收紧到 `2xl`，避免常见桌面验收宽度下 CTA 落到右侧 `aside` 下面
  - 同步调整上传完成后右侧辅助卡片中的“查看学习地图”实现方式，保持一致
- 未改：
  - `backend`
  - `schema`
  - 学习地图 / 学习工作台 / 复习队列业务逻辑
  - LLM / RAG / 向量搜索 / FSRS / 知识图谱能力

### TASK 057

- 记录 v0.1-alpha final browser acceptance（docs-only）
- 已使用 browser 实测通过自然主路径：
  - 资料中心
  - 资料卡片“查看学习地图”
  - 学习地图
  - 学习工作台
  - 提交错误答案
  - 生成 WeaknessItem
  - 复习队列
  - 设置页
- 本次验收使用：
  - `documentId`: `doc_84b67c3d40284cbbaf58780b6658d84a`
  - 资料中心 CTA 跳转 URL：`http://127.0.0.1:5173/analysis/doc_84b67c3d40284cbbaf58780b6658d84a`
  - 学习工作台 URL：`http://127.0.0.1:5173/study/doc_84b67c3d40284cbbaf58780b6658d84a`
  - 复习队列 URL：`http://127.0.0.1:5173/weakness/document/doc_84b67c3d40284cbbaf58780b6658d84a`
- 已确认：
  - 从资料中心 CTA 自然进入学习地图
  - `LearningUnit` 标题为 `学习单元 01 · Zhifan Fresh PDF Acceptance Pack`
  - 学习工作台可见基础回忆题
  - 提交错误答案后页面显示“结果：回答有误”
  - 新增 `WeaknessItem`: `weakness-07d440595be5`
  - `weakness-items total` 从 `1` 变为 `2`
  - 复习队列显示正常
  - 设置页为 `v0.1-alpha 本地版` 说明
  - Console 无业务 `error/warn`
  - Network 关键接口成功
  - 未发现阻塞问题
  - 建议封 `v0.1-alpha`
- 已确认关键接口：
  - `GET /api/documents` 成功，`total: 11`
  - `GET /api/documents/{id}` 成功
  - `GET /api/documents/{id}/learning-units` 成功，`total: 1`
  - `GET /api/learning-units/{id}/questions` 成功，`total: 2`
  - `POST /api/questions/{id}/answer` 成功
  - `GET /api/documents/{id}/weakness-items` 成功，`total: 2`
  - `GET /api/weakness-items/weakness-07d440595be5` 成功
- 非阻塞观察：
  - 同一题重复答错会累计重复 `WeaknessItem`，后续可作为 P2 幂等 / 去重任务处理
  - 题干和 `keyPoint` 仍有英文截断痕迹，后续可作为 P2 `chunk / keyPoint` 质量优化处理
- 本次仅修改：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 未修改：
  - `frontend/`
  - `backend/`
  - `schema`
  - `tests`

### TASK 058

- 修复 `WeaknessItem` 重复生成问题，实现基础去重 / 幂等
- 这是 `v0.1-beta` 的第一个数据质量修复任务
- 更新 `backend/app/services/answer_service.py`：
  - 提交错误或部分正确答案时，先按当前题目链路查找已有 `WeaknessItem`
  - 同一 `document_id + learning_unit_id + question_id` 命中已有记录时，不再新建重复 `WeaknessItem`
  - 命中已有记录时复用原 `id`，并更新 `attempt_id`、`missing_point`、`error_reason`、`source_refs_json`、`updated_at`
  - 继续保留每次新的 `AnswerAttempt`
- 更新 `backend/app/storage/repositories.py` 与 `backend/app/storage/__init__.py`：
  - 新增按题目维度查找已有 `WeaknessItem` 的仓储方法
  - 新增更新已有 `WeaknessItem` 的仓储方法
- 更新测试：
  - `backend/tests/test_answer_service.py`
  - `backend/tests/test_answer_weakness_api.py`
  - 覆盖首次错误创建、同题重复错误不增量、不同题仍创建多条、重复错误后返回同一 `weaknessItemId`
- 本次未改：
  - `frontend/`
  - 数据库 schema
  - API 响应结构
  - LLM / RAG / 向量搜索 / FSRS / 知识图谱
- 保持 `v0.1-alpha` 主路径不变

### TASK 059

- 建立统一文档解析器接口，新增 Markdown 解析器
- 这是 `v0.1-beta` 资料导入链路的第一个模块
- 新增 `backend/app/services/document_parsers.py`：
  - 定义通用 `ParsedPage` 和 `ParsedDocument` 数据类
  - 定义 `ParseError` 异常类
  - 实现 `parse_markdown()` 函数，支持 `.md` / `.markdown` 文件
  - 实现 `get_parser()` 分发器，根据文件后缀选择 parser
  - Markdown 解析保留标题、正文、链接文字、引用、代码；移除图片、HTML 标签、代码块、水平线
  - Markdown 文件作为单页文档处理（pageCount=1）
  - 不支持的文件格式返回明确 `ParseError`，包含当前支持的格式列表
- 重构 `backend/app/services/pdf_parser.py`：
  - 共享类型从 `document_parsers` 导入
  - `ParsedPdfPage = ParsedPage`（向后兼容别名）
  - `ParsedPdfDocument = ParsedDocument`（向后兼容别名）
  - `PdfParserError = ParseError`（向后兼容别名）
  - `parse_pdf()` 功能不变
- 更新 `backend/app/services/text_chunker.py`：
  - 从 `document_parsers` 导入 `ParsedPage`，不再直接依赖 `pdf_parser`
  - `chunk_pages()` 接受 `list[ParsedPage]`，功能不变
- 更新 `backend/app/services/document_ingestion.py`：
  - 从 `document_parsers` 导入 `ParsedDocument`
  - `ingest_parsed_document()` 接受 `ParsedDocument`，功能不变
- 更新 `backend/app/services/document_processor.py`：
  - 新增 `process_document()` 作为通用入口，根据文件类型自动选择 parser
  - `process_pdf_document` 保留为向后兼容别名
  - 错误消息调整为通用表述
- 更新 `backend/app/api/documents.py`：
  - `POST /documents/upload` 现在接受 `.pdf`、`.md`、`.markdown` 文件
  - 不支持的格式返回 `UNSUPPORTED_FILE_TYPE` 错误
  - 临时文件保留原始扩展名
- 更新 `backend/app/services/__init__.py`：
  - 新增导出：`ParseError`、`ParsedDocument`、`ParsedPage`、`get_parser`、`parse_markdown`、`process_document`
  - 保留旧导出：`ParsedPdfDocument`、`ParsedPdfPage`、`PdfParserError`、`process_pdf_document`
- 新增 `backend/tests/test_document_parsers.py`：
  - 14 个测试覆盖 Markdown 解析（正常、UTF-8、语法清除、空文件、编码错误、扩展名）和 parser 分发（各格式路由、不支持格式）
- 更新 `backend/tests/test_pdf_parser.py`：无功能变化
- 更新 `backend/tests/test_document_processor.py`：错误消息断言更新
- 更新 `backend/tests/test_documents_upload_api.py`：monkeypatch 目标更新为 `process_document`
- 本次未改：
  - `frontend/`
  - 数据库 schema
  - LLM / RAG / 向量搜索 / FSRS / 知识图谱
  - PPTX parser
- 验证：
  - `cd <worktree-root>\import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `185 passed, 3 warnings`

### TASK 060

- Markdown upload API 端到端测试验证
- 更新 `backend/tests/test_documents_upload_api.py`：
  - 新增 `test_upload_md_end_to_end`：真实上传 `.md` 文件，走完整 parse → ingest → chunk 链路，验证 Document 创建、chunks 生成、chunk 内容包含标题/正文/列表文本
  - 新增 `test_upload_markdown_ext_end_to_end`：真实上传 `.markdown` 文件，验证相同链路
  - 修复已有 `test_upload_md_success` mock 测试中 `_success_md_result` 的 `file_name` 断言不匹配 bug
- 未改：
  - `frontend/`
  - API / 数据模型 / 路由
  - LLM / RAG / PPTX / FSRS
- 验证：
  - `cd <worktree-root>\import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `190 passed, 3 warnings`
  - `.md` upload API 测试通过
  - `.markdown` upload API 测试通过
  - PDF upload 测试仍通过（回归）
  - 不支持格式错误路径仍通过

### TASK 061

- Codex review NEEDS_FIX 修复：Markdown fenced code block / .ppt 错误提示 / 文档同步
- 更新 `backend/app/services/document_parsers.py`：
  - 将 `_CODE_BLOCK_RE`（匹配整个 ```...```）拆分为 `_CODE_BLOCK_FENCE_OPEN_RE` 和 `_CODE_BLOCK_FENCE_CLOSE_RE`
  - 只去掉围栏符号（```），保留代码块内部文本
- 更新 `backend/tests/test_document_parsers.py`：
  - `test_strips_code_blocks` 重命名为 `test_strips_code_block_fences_preserves_content`，断言从 `"print" not in text` 改为 `"print('hello')" in text`
  - 新增 `test_preserves_multiline_code_block_content`：验证多行代码块内容完整保留
- 更新 `backend/app/api/documents.py`：
  - .ppt 上传错误提示从通用"不支持的文件格式: .ppt"改为"旧版 .ppt 暂不支持，请转换为 .pptx 后上传"
- 更新 `backend/tests/test_documents_upload_api.py`：
  - `test_upload_unsupported_ppt_returns_400` 新增断言：message 包含 "pptx" 和 "旧版"/"转换"
- 更新文档：
  - `README.md`：同步 P1 支持 PDF/Markdown/PPTX
  - `docs/PRD.md`：同步输入范围描述
  - `docs/DECISIONS.md`：新增 P1 输入范围扩展决策
- 未改：
  - `frontend/`
  - 数据库模型 / 路由结构 / API 契约结构
  - `backend/pyproject.toml`
  - LLM / 向量检索 / FSRS / 知识图谱 / OCR / LibreOffice
- 验证：
  - `cd <worktree-root>\import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `203 passed, 3 warnings`
  - Markdown fenced code block 测试通过
  - .ppt upload 测试通过
  - 全量 203 passed，无失败

### TASK 062

- Codex 二审 NEEDS_FIX 修复：PRD 文档口径残留收口
- 更新 `docs/PRD.md`：
  - §3.2 "PDF chunks" → "资料 chunks（PDF / Markdown / PPTX）"，补充 Markdown/PPTX 提取能力
  - §3.2 题目生成边界 "PDF 文本" → "资料文本"
  - §5 当前版本定义 "基于单个文本型 PDF" → "基于单份学习资料（PDF / Markdown / PPTX）"
  - §6.1 进度文案 "整份 PDF" → "整份资料"
  - §7.2 资料中心 P1 做 "上传文本型 PDF" → "上传 PDF / Markdown / PPTX"
  - §12 成功标准第 1 条 "上传单个文本型 PDF" → "上传单份 PDF / Markdown / PPTX 学习资料"
- 未改：
  - `backend/`
  - `frontend/`
  - 数据库模型 / 路由结构 / API 契约
  - `README.md`、`docs/DECISIONS.md`（无当前状态冲突）
- 验证：
  - grep PRD.md 确认无遗漏的旧口径
  - 未修改任何代码文件
- 前端上传入口 UI 适配，支持 PDF / Markdown / PPTX 格式
- 更新 `frontend/src/components/workspace/UploadCard.tsx`：
  - `accept` 属性扩展为 `.pdf`, `.md`, `.markdown`, `.pptx` 及对应 MIME 类型
  - 校验逻辑从仅支持 `.pdf` 改为支持四种扩展名
  - `.ppt` 文件明确拒绝，提示"暂不支持旧版 .ppt 格式，请转换为 .pptx 后上传"
  - 不支持的扩展名提示"支持的格式：PDF / Markdown / PPTX"
  - 拖拽提示文案从"拖拽文本型 PDF"改为"拖拽 PDF / Markdown / PPTX"
  - 副标题从"支持单个文本型 PDF"改为"支持 PDF、Markdown、PPTX 格式的单个文件上传"
- 更新 `frontend/src/pages/UploadPage.tsx`：
  - 页面副标题、空状态文案、侧边栏限制说明同步更新
  - 处理步骤 1 从"提取 PDF 文本"改为"提取文档文本"
  - 失败提示从"请更换 PDF 后重试"改为"请更换文件后重试"
- 更新 `frontend/src/lib/api.ts`：
  - `UNSUPPORTED_FILE_TYPE` 错误消息改为"支持的格式：PDF / Markdown / PPTX"
  - `DOCUMENT_PROCESSING_FAILED` 错误消息改为"请更换文件后重试"
- 本次未改：
  - `backend/`
  - 数据库 schema
  - API 契约
  - LLM / DeepSeek / OCR / LibreOffice / 向量检索 / FSRS / 知识图谱
  - 上传 API 调用方式
- 验证：`npm run build` 通过

### TASK 063

- 为现有 LLM 问答边界补充 mock-first 测试覆盖
- 更新 `backend/tests/test_llm_client.py`：
  - 新增 `DeepSeekClient(api_key="   ")` 构造配置错误测试
  - 新增 `NotConfiguredLLMClient` 抛出 `LLMClientError` 的测试
- 更新 `backend/tests/test_question_answering.py`：
  - 断言有 chunks 时会把格式化后的 context 传给 fake `LLMClient`
  - 覆盖无 chunks 时不调用 LLM
  - 覆盖默认 `NotConfiguredLLMClient` 路径
  - 覆盖 `LLMRequestError` → `status="llm_failed"`
  - 覆盖 `LLMResponseError` / 空响应语义 → `status="llm_failed"`
- 更新 `backend/tests/test_documents_ask_api.py`：
  - 覆盖 `no_context` 响应中的 `errorMessage`
  - 覆盖 `LLM_NOT_CONFIGURED` 时不会继续调用 `ask_document_question`
  - 覆盖 API 层会先 `strip()` question 再传给 service
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 本次未改：
  - `frontend/`
  - 数据库 schema
  - LearningUnit / Question / Answer / Weakness 规则逻辑
  - API 契约结构
  - 真实 DeepSeek 调用
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py tests/test_question_answering.py tests/test_documents_ask_api.py` → `56 passed, 3 warnings`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 待本轮全量验证

### TASK 064

- 修复 `tests/test_cors.py` 的测试隔离问题，恢复后端全量 pytest 全绿
- 更新 `backend/tests/test_cors.py`：
  - 将 `test_actual_request_returns_cors_headers` 的实际 GET 目标从 `/api/documents` 改为不依赖数据库的稳定路由 `/health`
- 修复原因：
  - 原测试只想验证正常 GET 响应是否带 CORS header
  - 但 `/api/documents` 依赖 `documents` 表，测试环境未建表时会抛 `sqlite3.OperationalError`
  - 这不是 CORS 配置错误，而是测试选错了带业务依赖的路由
- 本次未改：
  - `backend/app`
  - 数据库 schema
  - API 契约
  - frontend
  - DeepSeek / LLM 服务实现
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_cors.py -q` → `3 passed, 3 warnings`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py tests/test_question_answering.py tests/test_documents_ask_api.py -q` → `56 passed, 3 warnings`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `211 passed, 3 warnings`

### TASK 065

- 新增最小可用 `QuestionLLMService`，保持 service-level only
- 新增 `backend/app/services/question_llm_service.py`：
  - 输入 learning unit 标题、摘要、要点、难点、context chunks、source refs
  - 构造 JSON-only prompt
  - 调用注入的 `LLMClient`
  - 防御式解析 JSON
  - 输出规范化 `LLMQuestionCandidate`
  - 统一返回 `QuestionLLMResult`
  - 状态仅包含：`generated` / `no_context` / `llm_failed` / `parse_failed`
- 更新 `backend/app/services/__init__.py`：
  - 导出 `LLMContextChunk`、`LLMQuestionCandidate`、`QuestionLLMResult`、`generate_question_candidates_with_llm`
- 新增 `backend/tests/test_question_llm_service.py`：
  - 覆盖合法 JSON、多个题目、prompt/context 注入、空内容、malformed JSON、`questions` 缺失、`questions` 非 list
  - 覆盖单条坏题跳过、未知 `question_type` 回退默认值、`source_refs` fallback
  - 覆盖 `LLMRequestError`、`LLMResponseError`、`LLMClientError`、`NotConfiguredLLMClient`
  - 覆盖空 chunks `no_context`
  - 明确本轮仅做 service-level，不接 API、不替换规则法生成链路
- 本次未改：
  - `frontend/`
  - 数据库 schema
  - API 契约
  - 上传 / 导入 / retrieval / Answer / Weakness 逻辑
  - 规则法 `question_service` 主链路
  - 真实 DeepSeek 调用
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_llm_service.py -q` → `17 passed`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py tests/test_question_answering.py tests/test_documents_ask_api.py -q` → `56 passed, 3 warnings`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `228 passed, 3 warnings`

### TASK 066

- 建立最小题型规范化层，先收口 canonical type，再为后续 `QuestionLLMService` 接线做准备
- 新增 `backend/app/services/question_types.py`：
  - 定义 canonical 题型：`concept_recall`、`understanding`、`application`、`judgment`、`single_choice`
  - 提供 `normalize_question_type()` 与 `question_type_label()`
  - 兼容中文题型、旧英文题型、`judgement`、`multiple_choice`
  - 未知值、空字符串、`None` 统一安全降级到 `concept_recall`
- 更新 `backend/app/services/question_llm_service.py`：
  - 改为复用统一 `normalize_question_type()`
  - prompt 中的允许题型改为 canonical：`judgment` / `single_choice`
  - 兼容输入 `judgement` 归一为 `judgment`
  - 兼容输入 `multiple_choice` 归一为 `single_choice`
- 更新 `backend/app/services/__init__.py`：
  - 最小导出 `normalize_question_type`、`question_type_label`
- 新增 `backend/tests/test_question_types.py`：
  - 覆盖中文、旧英文、拼写差异、未知值、空值与 label fallback
- 更新 `backend/tests/test_question_llm_service.py`：
  - 新增 `judgement -> judgment`
  - 新增 `multiple_choice -> single_choice`
- 新增 `frontend/src/lib/questionTypes.ts`：
  - 提供 `normalizeQuestionType()` 与 `getQuestionTypeLabel()`
  - 前端统一支持旧中文值、旧英文值、LLM 英文值
  - 未知值安全回退为 `回忆题`
- 更新 `frontend/src/pages/StudyWorkbenchPage.tsx`：
  - 不再使用页内窄映射
  - 题型显示改为复用 `questionTypes.ts`
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 本次未改：
  - 未做规则生成旁路接线
  - 未改数据库 schema
  - 未改 API 契约
  - 未新增依赖
  - 未改上传 / 导入 / retrieval / Answer / Weakness 逻辑
  - 未做真实 DeepSeek 调用
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_types.py tests/test_question_llm_service.py -q` → `27 passed`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `238 passed, 3 warnings`
  - `cd <worktree-root>\llm\frontend && npm install` → installed frontend dependencies needed for local validation
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed

### TASK 067

- 实现后端 Question 读写边界规范化，不改 schema、不改 API 契约
- 更新 `backend/app/services/question_service.py`：
  - `save_questions()` 在写入 `questions.type` 前统一调用 `normalize_question_type()`
  - 规则法内部仍可保留中文 `回忆题` 临时值，但持久化写库后统一为 canonical
- 更新 `backend/app/api/documents.py`：
  - Questions API 新增最小 `_build_question_item()` 收口点
  - `GET /api/learning-units/{id}/questions` 返回前统一规范化 `type`
  - `POST /api/learning-units/{id}/generate-questions` 复用同一规范化出口
  - 历史中文值、旧英文值、未知值对外都返回 canonical
- 更新 `backend/tests/test_question_service.py`：
  - 覆盖规则法 `回忆题` 持久化后写库值为 `concept_recall`
  - 覆盖 `judgement` 写入前规范化为 `judgment`
- 更新 `backend/tests/test_questions_api.py`：
  - 现有生成 API 断言改为 `concept_recall`
  - 新增历史值读取兼容测试：
    - `回忆题 -> concept_recall`
    - `judgement -> judgment`
    - `multiple_choice -> single_choice`
    - `essay_like -> concept_recall`
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 本次未改：
  - 未修改 DB schema
  - 未修改 API response shape
  - 未修改 frontend
  - 未新增依赖
  - 未做 `QuestionLLMService` 规则旁路接线
  - 未做真实 DeepSeek 调用
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_types.py tests/test_question_llm_service.py -q` → `27 passed`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py -q` → `6 passed`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest -k "question or learning" -q` → passed with warnings summary
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `243 passed, 3 warnings`

### TASK 068

- 在真实仓储文件 `backend/app/storage/repositories.py` 做最小题型写入兜底
- 更新 `insert_question()`：
  - 保持函数签名不变
  - 在写入 `questions.type` 前统一调用 `normalize_question_type()`
  - 不改 DB schema
  - 不改读取层返回结构
- 保留 `question_service.save_questions()` 现有 normalize，不为去重而删除；仓储层与 service 层重复 normalize 视为幂等防御
- 更新 `backend/tests/test_question_service.py`：
  - 新增直接调用 `insert_question()` 的仓储层兜底测试
  - 覆盖：
    - `回忆题 -> concept_recall`
    - `judgement -> judgment`
    - `multiple_choice -> single_choice`
    - `essay_like -> concept_recall`
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 本次未改：
  - 未修改 DB schema
  - 未修改 API 契约
  - 未修改 frontend
  - 未新增依赖
  - 未做 `QuestionLLMService` 旁路接线
  - 未做真实 DeepSeek 调用
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_types.py -q` → `8 passed`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py tests/test_questions_api.py -q` → `19 passed` with warnings summary
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `247 passed, 3 warnings`

### TASK 069

- 在现有题目生成链路旁边接入 `QuestionLLMService` 最小尝试路径，并保留规则法 fallback
- 更新 `backend/app/services/question_service.py`：
  - 新增 `create_question_llm_client()` 工厂
  - 新增基于 `learning_unit.source_refs` + 文档 chunks 的 LLM context 构造
  - 在 `generate_questions_for_learning_unit()` 内部优先尝试 `generate_question_candidates_with_llm()`
  - 仅当 `status == "generated"` 且 candidates 非空时，才转换为 `GeneratedQuestion`
  - LLM 失败或不可用时统一回退现有规则法
  - LLM 成功后仍走既有 `save_questions()`
- 更新 `backend/app/services/__init__.py`：
  - 最小导出 `create_question_llm_client`
- 更新 `backend/tests/test_question_service.py`：
  - 覆盖 service 层 LLM 成功生成
  - 覆盖 `no_context` / `llm_failed` / `parse_failed` / generated empty candidates 的 fallback
  - 覆盖 `NotConfiguredLLMClient` fallback
- 更新 `backend/tests/test_questions_api.py`：
  - 覆盖 API 层 LLM 成功生成并返回 canonical type
  - 覆盖 `judgement -> judgment`
  - 覆盖 `multiple_choice -> single_choice`
  - 覆盖 fallback 仍返回规则法默认题目
  - 覆盖 response shape 未改变
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 本次未改：
  - 未修改 DB schema
  - 未修改 API response shape
  - 未修改 frontend
  - 未新增依赖
  - 未做真实 DeepSeek 调用
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_llm_service.py -q` → `19 passed`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py tests/test_questions_api.py -q` → `31 passed` with warnings summary
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `259 passed, 3 warnings`

### TASK 070

- 为题目生成链路增加最小内部可观测性，只记录本次实际使用的生成策略，不改 API / DB / frontend
- 更新 `backend/app/services/question_service.py`：
  - 新增内部 `QuestionGenerationResult`
  - 新增内部 helper `_generate_questions_for_learning_unit_result()`
  - 将 LLM 与规则 fallback 的实际路径映射为内部 strategy/status
  - 保持公开 `generate_questions_for_learning_unit()` 继续只返回 `list[GeneratedQuestion]`
  - 保持 LLM 成功后仍走既有 `save_questions()`
- 内部 strategy 值：
  - `llm_generated`
  - `fallback_no_context`
  - `fallback_llm_failed`
  - `fallback_parse_failed`
  - `fallback_empty_candidates`
  - `fallback_not_configured`
  - `fallback_rule_only`
- 更新 `backend/tests/test_question_service.py`：
  - 覆盖 LLM 成功时内部 strategy 为 `llm_generated`
  - 覆盖 `no_context` / `llm_failed` / `parse_failed` / empty candidates / `NotConfiguredLLMClient` 的 strategy 可观测性
  - 覆盖公开 `generate_questions_for_learning_unit()` 仍返回原来的 list
- 更新 `backend/tests/test_questions_api.py`：
  - 断言 API response body 不包含 `strategy` / `llmStatus` / `source` / `provider`
  - 保持既有 response shape 校验
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 本次未改：
  - 未修改 API response shape
  - 未修改 DB schema
  - 未修改 frontend
  - 未新增依赖
  - 未做真实 DeepSeek 调用
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py tests/test_questions_api.py -q`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest`

### TASK 071

- 为题目生成链路补最小 LLM 配置/启用控制层准备，不改 API / DB / frontend
- 更新 `backend/app/services/llm_client.py`：
  - 新增 `is_llm_enabled_from_env()`
  - 新增 `LLMClientAvailability`
  - 新增 `create_llm_client_from_env()`
  - 使用环境变量：
    - `ZHIFAN_LLM_ENABLED`
    - `DEEPSEEK_API_KEY`
  - 行为：
    - `ZHIFAN_LLM_ENABLED=false/0/off/no` → `NotConfiguredLLMClient`
    - enabled/default + 缺少 `DEEPSEEK_API_KEY` → `NotConfiguredLLMClient`
    - enabled/default + `DEEPSEEK_API_KEY` 存在 → `DeepSeekClient`
- 更新 `backend/app/services/question_service.py`：
  - `create_question_llm_client()` 改为统一走 `create_llm_client_from_env()`
  - 保持题目生成链路不直接散读 env
  - 保持 `fallback_not_configured` 语义不变
- 更新测试：
  - `backend/tests/test_llm_client.py`
    - 覆盖 `ZHIFAN_LLM_ENABLED=false/0/off/no`
    - 覆盖 disabled / missing key / configured 三种工厂选择行为
  - `backend/tests/test_question_service.py`
    - 覆盖 `create_question_llm_client()` 的 env 门控行为
    - 覆盖 disabled / missing key 时题目生成 strategy 仍为 `fallback_not_configured`
  - `backend/tests/test_questions_api.py`
    - 覆盖禁用 LLM 环境变量时 API 仍走规则 fallback
    - 保持 response body 不暴露 `strategy` / `llmStatus` / `source` / `provider`
- 更新文档：
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- 本次未改：
  - 未修改 API response shape
  - 未修改 DB schema
  - 未修改 frontend
  - 未新增依赖
  - 未做真实 DeepSeek 调用
- 验证：
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py -q`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_llm_service.py tests/test_question_service.py tests/test_questions_api.py -q`
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest`

### TASK 072

- 建立真实 LLM 本地 smoke test 流程，不进入 CI，不要求提交或暴露真实 key
- 新增 `docs/LLM_SMOKE_TEST.md`：
  - 明确测试目标、安全边界、禁止提交真实 key
  - 记录 PowerShell 临时环境变量设置方式
  - 覆盖禁用 LLM、缺 key fallback、真实 key smoke、失败 fallback
  - 记录 key 泄露检查、环境变量清理、验收标准、常见失败原因
  - 明确真实 LLM smoke test 不进入 CI
- 新增 `backend/scripts/smoke_llm_question_generation.py`：
  - 仅手动运行，不被 pytest 自动发现
  - 需要显式传入 `--confirm-real-llm-call`
  - 从当前 shell 环境变量读取 key，但不打印、不写入 key
  - 使用临时 SQLite 数据库和现有 question generation service 路径
  - 可用 `--expect-fallback` 验证错误 key / 断网 fallback
- 本次未改：
  - 未修改 API response shape
  - 未修改 DB schema
  - 未修改 frontend
  - 未修改 CI
  - 未新增依赖
  - 未修改 LLM 出题业务逻辑
  - 未运行真实 smoke test
  - 未真实调用 DeepSeek
- 验证：
  - `cd <worktree-root>\llm && D:\zhifan\backend\.venv\Scripts\python.exe -m py_compile backend/scripts/smoke_llm_question_generation.py` → 通过（沙箱内写 pyc 权限失败后，按规则在沙箱外重跑通过）
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `277 passed, 3 warnings`
  - key 泄露搜索 → 仅命中既有 fake test placeholder / README 示例，未发现真实 key

### TASK 073

- 为资料导入链路新增最小 `.docx` 支持，不支持 `.doc`
- 后端：
  - `backend/app/api/documents.py` 允许 `.docx` 上传
  - `.doc` 返回明确转换提示
  - 不支持格式提示同步列出 `.pdf/.md/.markdown/.pptx/.docx`
- 解析：
  - `backend/app/services/document_parsers.py` 新增 DOCX 解析
  - 使用 OOXML 标准库解析 `word/document.xml`，提取段落、标题文本、表格文本
  - 表格按 `cell | cell | cell` 行文本保留到后续 chunk 流程
- 前端：
  - 上传入口与说明文案改为 `PDF / Markdown / PPTX / DOCX`
  - `accept` 增加 `.docx`，不显示 `.doc` 支持
- 测试：
  - 新增/更新 parser 与 upload API 测试，覆盖 `.docx` 接受、文本提取、表格保留、`.doc` 拒绝、learning unit 流程接入
- 本次未改：
  - 未修改 Tauri
  - 未修改 launcher
  - 未修改学习地图 UI
  - 未修改多题型业务逻辑
  - 未新增第三方依赖
- 验证：
  - `cd <worktree-root>\docx-import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `365 passed, 4 warnings`
  - `cd <worktree-root>\docx-import\frontend && npm run lint` → passed
  - `cd <worktree-root>\docx-import\frontend && npm run build` → passed

### TASK 074

- 将 Tauri Desktop 启动器从”开发诊断页”收口为”客户可用启动器”
- 后端新增 / 完善 Desktop 配置层：
  - `backend/app/models/desktop_config.py`
  - `backend/app/services/desktop_config_service.py`
  - `backend/app/api/desktop_config.py`
- Desktop 配置 API 现在支持：
  - Provider 元信息（仅 DeepSeek / MiMo）
  - 本机 `~/.zhifan/config.json` 持久化
  - 真实 `/models` 拉取，失败时回退到内置推荐模型
  - 真实测试连接请求
  - 保存后同步现有 `DEEPSEEK_* / ZHIFAN_LLM_*` env，使现有题目生成链路可直接读取
  - 对外响应仅返回脱敏配置字段，不回显明文 API Key；留空保存会保留原 Key
- 前端 Desktop 启动器与配置页调整：
  - 首页只显示 AI 状态 / 知返状态
  - 端口、命令、health、日志移入”高级诊断”
  - 未配置时默认进入 AI 配置流
  - 已配置时才 auto-start backend，并在健康后自动进入主应用
  - 按钮文案改为”进入知返”
  - 保持 Desktop 内嵌、单 Router、不依赖 5173
- MiMo 当前明确按 OpenAI-compatible 支持：
  - 默认地址 `https://api.xiaomimimo.com/v1`
  - 默认模型 `mimo-v2.5-pro`
  - 备用模型 `mimo-v2.5`
  - 未伪装 Anthropic Messages 支持
- 新增回归测试：
  - `backend/tests/test_desktop_config_api.py`
  - 并补强现有 env 隔离测试，避免本机 `ZHIFAN_LLM_API_KEY` 污染 pytest
- 运行态验收：
  - 无配置冷启动：Desktop 窗口打开，8010 / 5173 不监听
  - DeepSeek 假配置冷启动：8010 健康，5173 不监听
  - MiMo 保存后重启：provider / model 持久化仍存在
  - 测试连接 / 模型列表失败时返回真实失败并显示内置推荐模型

## 2026-07-12

### TASK 078

- Executor: codex
- Scope: scripts, docs, release validation
- `scripts/package_windows_portable.ps1`：
  - 从根 `VERSION.json` 校验并读取机器版本、通道和展示版本
  - 保留 `-Version` 兼容参数并在值不一致时于构建前拒绝
  - 默认生成包含 `candidate-<short-sha>` 的候选目录、ZIP 与 SHA256
  - `-Release` 仅在 clean、已解析分支且 HEAD 精确匹配 `displayVersion` tag 时允许正式命名
  - 构建前运行版本一致性门禁，并将 `VERSION.json` 复制到 portable 根目录
  - Tauri 构建临时 remap 仓库与 Cargo home 路径，避免本机绝对编译路径进入 EXE
  - 支持通过 `-PythonPath` 显式选择已确认的构建 Python 环境
- `scripts/check_version_consistency.py`：新增 portable 版本来源、候选命名、正式 tag 门禁和 manifest 复制能力检查，保持只读与 Python 3.10 兼容。
- 文档：区分源码维护候选 `v0.1-alpha.1` 与公开可下载版本 `v0.1-alpha`，补充候选/正式 portable 发布门禁和 tag 不可移动原则。
- 已验证：版本检查通过；旧 `-Version v0.1-alpha` 在构建前拒绝；dirty 候选构建拒绝；后端 `401 passed, 3 warnings`；前端 lint/build 通过；Cargo release `11 passed`；Tauri no-bundle 构建通过；debug Cargo 仍为既有 `0xc0000139` 环境问题。
- 边界：未修改业务、数据库、API contract、前端/Tauri manifest；未创建或移动 tag，未 push，未创建 GitHub Release，未修改公开仓。

