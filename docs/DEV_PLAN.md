# 知返 v0.1-alpha 开发计划

## 1. 计划目标

这份计划只按当前真实实现推进，不再回退到“重新做 schema / 重新做基础骨架”的阶段描述。

## 2. 当前真实阶段

当前处于：

```text
真实学习闭环骨架已打通
文档与阶段认知需要同步
```

当前已完成：

- 单个文本型 PDF 上传
- PDF 文本提取与 chunks 保存
- `LearningUnit` 真实生成
- `Question` 真实生成
- `AnswerAttempt` 真实写入
- `WeaknessItem` 真实写入
- document metadata API 补齐
- URL `documentId` 上下文恢复修复

当前未完成：

- DeepSeek API Key 配置链路
- LLM 版 LearningUnit / Question / AnswerJudge
- 训练流程优先的学习工作台 UI

## 3. 已完成阶段归档

### 阶段 A：基础上传与解析

已完成：

- 单个文本型 PDF 上传
- PDF 文本提取
- chunks 保存
- document metadata 存储

### 阶段 B：学习闭环数据骨架

已完成：

- LearningUnit
- Question
- AnswerAttempt
- WeaknessItem
- `source_refs` 出处链路

### 阶段 C：document context P0 修复

已完成：

- `GET /api/documents`
- `GET /api/documents/{documentId}`
- AnalysisPage 通过 URL 恢复文档 metadata
- StudyWorkbenchPage 通过 URL 恢复文档 metadata
- WeaknessPage 支持 `/weakness/document/:documentId`
- WeaknessDetailPage 通过 `item.documentId` 回退
- Sidebar / TopNav 不再硬编码 demo document
- `/weakness/detail/:id` 不再被误解析为资料页

## 4. 下一阶段优先级

### P1：页面职责修正与学习流程完善

任务顺序：

1. 先修正 StudyWorkbenchPage 页面职责与视觉
2. 再完善学习地图 / 单元导学
3. 再做单元完成页
4. 再做全资料完成页
5. 最后扩展多题型和 LLM 导学生成

目标：

- 把当前”三栏信息面板”重构为”训练流程”
- 中间区不只展示信息，要明确训练顺序
- 右侧区不只显示结果，要承载作答与反馈主流程
- 资料中心、学习地图、学习工作台、复习队列职责清晰

目标流程：

```text
理解 → 主动回忆 → 作答 → 反馈 → 原文依据 → 未掌握点 → 下一题 / 完本轮
```

拆解任务：

- 重排学习工作台信息层级
- 明确当前步骤状态（三种状态：答题前 / 提交后 / 最后一题提交后）
- 强化遗漏点 / 错误原因 / 原文依据的联动展示
- 收紧自由问答为辅助入口
- 实现”本轮 3 / 5”进度指示
- 实现”查看全部单元”轻量浮层
- 实现”返回学习地图”独立按钮
- 最后一题提交后主操作改为”完成本轮”
- 完成本轮后引导：查看复习队列、返回学习地图、继续下一个单元
- 预留 QuestionRenderer 组件，默认渲染短答 / 回忆题
- 答题前隐藏提示、依据、未掌握点，避免泄露线索
- 完善学习地图 / 单元导学（P1 先用规则提取 / 原文片段，P2 再接入 LLM）
- 实现单元完成页
- 实现全资料完成页
- 明确资料中心、学习地图、学习工作台、复习队列的职责边界

不做：

- 不接入 LLM / DeepSeek
- 不实现真实多题型后端生成
- 不改 schema
- 不做 OCR / 多文档 / 向量检索
- 不做学习记录页面（等后续补充 AnswerAttempt 历史查询 API）

### P2：DeepSeek 接入

目标：

- 接入 `LLMClient`
- 实现 `LearningUnitLLMService`
- 实现 `QuestionLLMService`
- 实现 `AnswerJudgeLLMService`
- 保留规则法 fallback

验收要点：

- 无 API Key 时仍可走规则法
- 有 API Key 时可切到 LLM 路径
- LLM 失败时不影响基本闭环

### P3：抽象扩展层

目标：

- `ParserProvider`
- `RetrievalProvider`
- `MemoryProvider`
- `ReviewScheduler`

说明：

- 这一层是为后续扩展预留
- 当前不应先做重抽象、后补业务

## 5. 当前明确不做

- OCR
- TXT / Markdown 主路径
- 多文档学习
- 向量检索落地
- RAG-Anything 集成
- turbovec 集成
- MinerU 集成
- Docling 集成
- FSRS 实装

## 6. 文档与实现同步要求

后续每阶段都必须同步更新：

- `README.md`
- `docs/PRD.md`
- `docs/DEV_PLAN.md`
- `docs/CHANGELOG_DEV.md`
- `docs/HANDOFF.md`

规则：

- 已完成写成“已完成”
- 未接入写成“未接入”
- 参考方案写成“参考 / 候选”，不能写成“当前方案”
