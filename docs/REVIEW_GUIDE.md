# Review Guide

> **历史快照（2026-11-06 退出当前执行入口）。** 当前产品与任务见 [PRD](PRD.md)、[路线图](ACTIVE_DEVELOPMENT_ROADMAP.md) 和 [文档索引](README.md)。下文的“当前”“下一步”仅属于原日期，不能用来禁止学习 Agent、恢复旧 alpha 发布或覆盖现行审查规则。原始问题与证据继续保留。

## 目的

统一知返当前阶段的 review 重点，避免评审只看代码风格，不看产品路径和真实状态。

## 当前阶段 review 优先级

### P0

- 是否破坏单个文本型 PDF 主路径
- 是否破坏 `documentId` 上下文恢复
- 是否把假数据、demo 数据重新带回主流程
- 是否把“未接入能力”写成“已完成能力”

### P1

- 是否破坏 `LearningUnit` / `Question` / `AnswerAttempt` / `WeaknessItem` 闭环
- 是否破坏 `source_refs` 的 `chunkId` / `page` / `excerpt`
- 是否让学习工作台重新滑回聊天工具

### P2

- 是否提前引入 OCR / 多文档 / 向量检索 / 重依赖
- 是否出现过度抽象

## 文档 review 检查项

1. 当前能力是否写成真实能力
2. 未完成项是否明确写出
3. 候选方案是否被错误写成当前方案
4. 下一阶段优先级是否一致

## 前端 review 检查项

1. 路由是否继续使用真实 `documentId`
2. Analysis / Study / Weakness 页面是否都能恢复资料上下文
3. `/weakness/detail/:id` 是否仍安全
4. 是否弱化了训练主路径

## 后端 review 检查项

1. metadata API 是否保持稳定
2. LearningUnit / Question / AnswerAttempt / WeaknessItem 链路是否仍可闭合
3. `source_refs` 是否仍可追溯到 chunk
4. 是否把规则法和 LLM 路径混淆

## 当前阶段不接受的变更方向

- 先接复杂依赖，再补主流程
- 先大重构，再修训练体验
- 先做多文档，再收口单文档
- 先讲愿景，再忽略真实状态
