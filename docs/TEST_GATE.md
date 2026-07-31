# TEST_GATE

## 目的

定义当前阶段的最小测试门槛与何时必须阻断继续开发。

## v0.1-alpha 公开测试发布门禁

发布前必须执行：

```powershell
Get-Location
git status -sb

cd D:\zhifan\backend
.\.venv\Scripts\python.exe -m pytest

cd D:\zhifan\frontend
npm run lint
npm run build
npm run tauri build -- --no-bundle

cd D:\zhifan
git diff --stat
git ls-files frontend/src-tauri/target frontend/src-tauri/gen
```

安全审计必须执行：

```powershell
git ls-files | findstr /i "env key secret token log cache target gen xwin"
git grep -n -i -E "api_key|apikey|secret|token|sk-|password|authorization|bearer" -- .
```

阻断条件：

- 真实 API Key、token、secret、password 被提交
- `.env`、日志、缓存、构建产物被提交
- `frontend/src-tauri/target/**` 被提交
- `frontend/src-tauri/gen/**` 被提交
- `.xwin-cache` 被提交
- Tauri Desktop 构建版依赖 5173
- Tauri Desktop 默认打开外部浏览器
- Tauri Desktop 强制 kill 未知 8010 进程
- README / Release Note 把未完成能力写成已完成

## 文档更新阶段

仅修改文档时，最小门槛：

- `Get-Location`
- `git status`
- 确认未误改业务代码

## 前端改动阶段

触发条件：

- 修改 `frontend/src`

最小门槛：

```powershell
cd frontend
npm install
npm test
npm run lint
npm run build
```

阻断条件：

- `npm run build` 失败
- `npm test` 或 `npm run lint` 失败
- 路由与 `documentId` 上下文恢复失效
- UI 出现英文导航或 demo document 回退

## 后端改动阶段

触发条件：

- 修改 `backend/app`

最小门槛：

```powershell
cd backend
python -m pytest
```

阻断条件：

- metadata API 失效
- `LearningUnit` / `Question` / `AnswerAttempt` / `WeaknessItem` 闭环中断
- `source_refs` 丢失 `chunkId` / `page` / `excerpt`

## 跨阶段通用阻断条件

- 把未完成能力写成已完成
- 引入 OCR
- 引入多文档主路径
- 引入向量检索作为当前默认方案
- 引入 RAG-Anything / turbovec / MinerU / Docling
- 引入与当前目标无关的重依赖

## ReviewTask E2 改动阶段

触发条件：修改复习后再次验证、ReviewTask 状态、AnswerAttempt 关联或验证 UI。

除前后端完整门禁外，必须定向验证：

- 旧 E1 数据库幂等升级，`awaiting_validation` 不被误改为 `validated`；
- 正确与错误验证都创建新 AnswerAttempt，且能追溯到 ReviewTask；
- AnswerAttempt、验证历史、WeaknessItem 与 ReviewTask 在同一事务提交或回滚；
- 相同幂等键重放不增加 Attempt/次数，不同输入复用 key 返回冲突；
- 已完成验证请求的旧幂等键重放不能逆转当前任务；`validated` 后出现新的普通失败 Attempt 时必须重开为 `pending`；
- 列表、生成、下一题与验证题读取均只返回 learner-safe Question 字段；从 ReviewTask 的 `questionId` / `learningUnitId` 绕到普通读取也不能获得敏感字段；
- 列表、生成、下一题与验证题只在 Learner Text Contract 成立时返回 `interactionMode: text` 和空 `options`；可见题干必须保留同一持久化 Question 的题目级语义，不能改写为 LearningUnit 通用题干。新规则 judgment 必须包含完整可判断命题并要求输入 `正确` 或 `错误`；名词短语、标题、残句、虚构 fallback、历史损坏题或依赖隐藏选项的题目必须 `409 QUESTION_TEXT_CONTRACT_UNAVAILABLE` fail closed，不得创建 Attempt 或更新任务。当前规则生成器不得被声明为可证明中性的结构化选择题来源；普通训练和验证中的 `selectedOptionKeys`、`selectedEvidenceKeys`、`selectedChunkIds`、`judgment` 或其他结构化注入都不得判正确，空文本得到 `unknown`，独立正确文本仍可产生 Attempt 和反馈；
- ReviewTask 的 `sourceAttemptId` 与当前 WeaknessItem `attemptId` 都必须属于该任务 `questionId`；任何跨题或缺失关联在读题和提交时都必须 `409`，且不创建 Attempt 或更新任务。前端同一答案在结果未知时重用 idempotency key，编辑答案后创建新 key；
- 前端失败保留输入，刷新从后端恢复 `validated` 或错误后的 `pending`；
- 前端必须验证：提交前无反馈/来源，依据追溯为文本输入，提交后才显示反馈与来源，验证模式不读取普通题目；
- 无 API Key 可完成全流程，且未调用 LLM 或题目生成；
- 资料重处理先清理验证关联，再按既有安全顺序清理 ReviewTask 和 AnswerAttempt。

## 当前阶段通过标准

当前阶段要求：

1. 单个 PDF / DOCX / Markdown / PPTX 导入基础路径成立
2. 文档上下文恢复稳定
3. 训练闭环对象真实存在
4. 多题型练习流可运行
5. LLM 题目生成有规则法 fallback
6. Desktop 可构建
7. 文档口径与实现状态一致
