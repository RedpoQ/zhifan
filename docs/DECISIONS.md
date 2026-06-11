# 技术与产品决策记录

## 2026-06-05：v0.1-alpha 聚焦单个文本型 PDF 学习闭环

决定：

- 当前只支持单个文本型 PDF
- 目标是最小学习闭环
- 不把产品做成通用资料聊天工具

原因：

- 第一版必须先验证训练闭环
- 输入范围过大只会拖慢闭环验证

## 2026-06-06：规则法先落地，LLM 后接入

决定：

- 先用规则法生成 LearningUnit
- 先用规则法生成 Question
- 先用规则法判定 AnswerAttempt
- LLM 放到下一阶段接入

原因：

- 当前优先目标是打通真实数据链路
- 没有稳定链路时，先接 LLM 只会放大问题

## 2026-06-06：`source_refs` 必须可回溯到 chunk

决定：

所有学习闭环对象的出处都应落到：

- `chunkId`
- `page`
- `excerpt`

原因：

- 原文依据必须可验证
- 后续不论规则法还是 LLM，都要共享统一出处结构

## 2026-06-10：学习工作台必须以 LearningUnit 为中心

决定：

- 中间区域承载当前学习单元
- 右侧承载训练与反馈
- 自由问答只能作为辅助能力

原因：

- 否则产品会回退成资料问答工具

## 2026-06-11：document metadata API 补齐为 P0

决定：

优先补齐：

- `GET /api/documents`
- `GET /api/documents/{documentId}`

并要求前端各页从 URL `documentId` 恢复真实上下文。

原因：

- 学习页、分析页、未掌握点页必须绑定真实资料
- 没有 metadata API，前端只能依赖本地 session 或 demo 数据

## 2026-06-11：document context 恢复优先级高于继续扩功能

决定：

先修：

- AnalysisPage metadata 恢复
- StudyWorkbenchPage metadata 恢复
- WeaknessPage 路由支持
- WeaknessDetailPage 回退逻辑
- Sidebar / TopNav 路由联动

再做下一阶段功能。

原因：

- 上下文错乱会直接破坏学习闭环可信度
- 在上下文不稳定时继续接新能力，会造成更多假状态

## 2026-06-11：DeepSeek 进入 P2，不进入当前文档口径的“已完成”

决定：

- DeepSeek 相关能力只写为下一阶段
- 当前文档必须明确：尚未接入可用产品流程

原因：

- 仓库现阶段的主价值在真实规则法闭环
- 不能把“有类名 / 有草稿能力”写成“产品已支持”

## 2026-06-11：复杂解析与向量检索只保留为候选

决定：

以下仅作为候选，不进入当前版本：

- RAG-Anything
- turbovec
- MinerU
- Docling
- FSRS

原因：

- 当前版本仍在验证学习工作台与最小训练闭环
- 提前接入会让系统复杂度失控
