# 知返 v0.1-alpha 开发计划

> **历史快照（2026-11-06 退出当前执行入口）。** 当前产品与任务见 [PRD](PRD.md)、[路线图](ACTIVE_DEVELOPMENT_ROADMAP.md) 和 [文档索引](README.md)。下文的“当前”“下一步”仅属于原日期，不能用来禁止学习 Agent、恢复旧 alpha 发布或覆盖现行审查规则。原始问题与证据继续保留。

> **文档状态：历史开发计划与早期阶段快照，非当前 canonical 规格。** 本文保留其原有规划历史；其中“当前”能力、输入范围、设置页和页面职责描述不代表当前代码事实，也不构成新的排期。
>
> 当前产品定位、范围与页面职责以 [`PRODUCT_CHARTER.md`](PRODUCT_CHARTER.md)、[`PRD.md`](PRD.md) 和 [`CURRENT_PRODUCT_SCOPE.md`](CURRENT_PRODUCT_SCOPE.md) 为准；与这些 canonical 文档冲突时，必须以前者为准。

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

当前题目生成边界：

```text
PDF 文本
→ chunks
→ LearningUnit
→ keyPoints / difficulties
→ 规则模板基础回忆题
→ AnswerAttempt
→ WeaknessItem
```

说明：

- 当前题目不依赖 DeepSeek / LLM
- 当前题目只用于验证单文档学习闭环
- 当前题目不代表成熟智能出题系统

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
资料中心 → 学习地图 → 学习工作台 → 复习队列
```

#### 学习地图 P1 / P2 / P3 分期

**P1：路径式学习地图**

能力：

```text
章节 / 分组折叠
学习单元节点
学习状态
核心概念摘要
重难点摘要
未掌握点数量
source_refs
进入训练
结构视图 / 优先处理视图
```

目标：让用户理解资料结构，并知道下一步学哪里。

**P2：单文档知识点图谱**

能力：

```text
Concept 节点
ConceptRelation 边
知识点所属学习单元
知识点原文依据
薄弱知识点高亮
点击节点进入训练 / 复习
```

目标：让用户看到单份资料内部知识点关系。

**P3：跨文档 Obsidian 式知识网络**

能力：

```text
多文档概念合并
跨资料知识点连接
同一概念聚合
跨文档学习路径推荐
全局知识网络
```

目标：形成个人长期知识网络。

#### 复习队列 P1 弱调度规则

P1 做可解释的弱调度，不做复杂算法。

P1 排序基于明确事实：

```text
是否存在 WeaknessItem
是否来自当前学习中单元
是否重复错误
是否属于前序学习单元
是否影响后续学习
任务优先级
难度层级
source_refs 是否存在
```

推荐排序规则：

```text
1. 前置缺口 / 阻塞后续
2. 反复错误
3. 当前学习中单元未掌握点
4. 高难度但必要重难点
5. 普通未掌握点
6. 已复习但到期回顾
```

#### 难度层级与降阶策略

难度层级：

```text
L1 概念识别
L2 规则复述 / 概念辨析
L3 直接应用
L4 条件判断
L5 综合迁移
```

降阶原则：错了高难任务时，不一定继续推同类高难题，而是降到可修复层级。

降阶示例：

```text
L5 综合迁移错
→ 降到 L4 条件判断
→ 仍错，降到 L2 规则复述
→ 仍错，降到 L1 概念识别
```

#### 前置知识 / 阻塞后续

P1 前置关系先做弱版本：

```text
同一资料中前序 LearningUnit 可视作弱前置
当前单元未完成，则后续单元不建议优先
前序单元存在未掌握点，则提高优先级
```

P2 / P3 再做正式 ConceptRelation。

#### 拆解任务

- 重排学习工作台信息层级
- 明确当前步骤状态（三种状态：答题前 / 提交后 / 最后一题提交后）
- 强化遗漏点 / 错误原因 / 原文依据的联动展示
- 收紧自由问答为辅助入口
- 实现”本轮 3 / 5”进度指示
- 实现”查看全部单元”轻量浮层
- 实现”返回学习地图”独立按钮
- 最后一题提交后主操作改为”完成本轮”
- 完成本轮后引导：查看复习队列、返回学习地图、继续下一个单元
- 预留 QuestionRenderer 组件，默认渲染规则模板基础回忆题
- 答题前隐藏提示、依据、未掌握点，避免泄露线索
- 完善学习地图 / 单元导学（P1 先用规则提取 / 原文片段，P2 再接入 LLM）
- 实现单元完成页
- 实现全资料完成页
- 明确资料中心、学习地图、学习工作台、复习队列的职责边界

#### P1 不做

- 不接入 LLM / DeepSeek
- 不把当前题目包装成 AI 智能出题
- 不实现真实多题型后端生成
- 不改 schema
- 不做 OCR / 多文档 / 向量检索
- 不做学习记录页面（等后续补充 AnswerAttempt 历史查询 API）
- 不做完整知识图谱
- 不做完整 FSRS
- 不做主观心理推断
- 不做 AI 智能推荐路径
- 不做完整个性化调度
- 不做跨文档 Obsidian 图谱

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

P1 不做范围（统一）：

```text
不做登录
不做云同步
不做会员体系
不做学习记录页面
不做收藏 / 星标
不做完整知识图谱
不做完整 FSRS
不做主观心理推断
不做 AI 智能推荐路径
不做完整个性化调度
不做跨文档 Obsidian 图谱
不做 DeepSeek / LLM 实时接入
不做 OCR
不做向量搜索
不做 RAG
不做多文档学习
不改 schema
```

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
