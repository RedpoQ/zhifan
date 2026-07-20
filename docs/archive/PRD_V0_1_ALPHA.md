# 归档说明

> 本文件完整保存知返 v0.1-alpha 阶段的历史 PRD。它不再代表当前产品定位或当前代码范围；当前产品定义请查看 `docs/PRODUCT_CHARTER.md`、`docs/PRD.md` 和 `docs/CURRENT_PRODUCT_SCOPE.md`。

以下历史正文保持原意，仅供追溯。

---

# 知返 / Zhifan Learning v0.1-alpha PRD

## 1. 文档目的

本版 PRD 只记录仓库当前真实状态与下一阶段目标，不再把“计划接入”写成“已经具备”。

## 2. 产品定位

知返是基于资料的 AI 学习训练系统，不是普通 RAG 聊天工具。

知返不是：

- 普通 RAG 文档聊天工具
- PDF 总结工具
- 通用知识库
- 网盘
- 错题本
- 任务管理器

知返要验证的是：

```text
用户上传资料后，系统将资料拆分为学习单元，在学习地图中展示结构路径与学习状态；
用户在学习工作台中进行主动回忆训练，系统根据未掌握点、前置缺口和难度层级生成
可解释的复习队列，引导用户按合理难度曲线补齐知识缺口。
```

目标路径：

```text
资料中心 → 学习地图 → 学习工作台 → 复习队列
```

## 3. 当前真实能力

### 3.1 输入范围

- 当前支持单个文本型 PDF、Markdown（.md / .markdown）、PPTX（.pptx）
- 当前不支持扫描版 PDF
- 当前不支持 OCR
- 当前不支持旧版 .ppt（需转换为 .pptx）
- 当前不支持 TXT / 多文档
- 当前不支持 LibreOffice 转换、向量检索、FSRS、知识图谱

### 3.2 已完成闭环骨架

当前真实闭环：

```text
资料 chunks（PDF / Markdown / PPTX）
→ LearningUnit
→ Question
→ AnswerAttempt
→ WeaknessItem
```

当前已具备：

- PDF 逐页文本提取与 chunk 保存
- Markdown 文本提取与 chunk 保存
- PPTX 幻灯片文本提取与 chunk 保存
- 规则法 LearningUnit 生成
- 规则法 Question 生成（`strategy: rule_based`）
- LLM Question 生成（`strategy: llm_generated`，通过 OpenAI-compatible provider）
- 规则法 Answer 判定
- WeaknessItem 生成与读取
- `source_refs` 真实落到 `chunkId` / `page` / `excerpt`

当前题目生成边界：

```text
路径 A：LLM 出题
资料文本 → chunks → LearningUnit → LLMClient → Question（strategy: llm_generated）→ AnswerAttempt → WeaknessItem

路径 B：规则法 fallback
资料文本 → chunks → LearningUnit → keyPoints / difficulties → 规则模板基础回忆题（strategy: rule_based）→ AnswerAttempt → WeaknessItem
```

推荐口径：

> v0.1-alpha 的题目支持两种生成路径：LLM 出题（`strategy: llm_generated`）和规则法 fallback（`strategy: rule_based`）。LLM 出题通过 OpenAI-compatible provider 实现，已验证 MiMo Token Plan / mimo-v2.5。规则法用于无 LLM 配置场景兜底。该能力用于验证单文档学习闭环，不代表成熟的智能出题系统。

### 3.3 已完成上下文能力

已补齐：

- `GET /api/documents`
- `GET /api/documents/{documentId}`

前端已支持：

- AnalysisPage 从 URL `documentId` 恢复真实 metadata
- StudyWorkbenchPage 从 URL `documentId` 恢复真实 metadata
- WeaknessPage 支持 `/weakness/document/:documentId`
- WeaknessDetailPage 使用 `item.documentId` 回退
- Sidebar / TopNav 不再硬编码 demo document

## 4. 当前未完成

- LLM 出题链路已打通服务端，但当前配置仍是开发者环境变量方式，不是完整产品化设置页
- LearningUnit 主要由规则法生成，LLM 版本待验证
- Question 已支持 LLM 出题（`strategy: llm_generated`），但真实资料 UI 复测仍有 P1 问题
- AnswerAttempt 判定主要由规则法完成，LLM 版判定待接入
- 学习工作台 UI 仍偏”三栏信息展示”，还不是完整训练流
- OCR / TXT / 多文档不做
- 旧版 .ppt 不做（需转换为 .pptx）
- 复杂文档解析和向量检索暂不接入

## 5. 当前版本定义

v0.1-alpha 当前定义：

```text
单文档 AI 主动学习闭环验证版
```

它验证：

```text
单份资料导入
→ 学习单元拆分
→ LLM 出题（或规则法 fallback）
→ 主动回忆训练
→ 作答反馈
→ 未掌握点沉淀
→ 复习队列雏形
```

它强调：

- 数据链路真实
- 引用可回溯
- 上下文不丢失
- 训练主路径明确
- LLM 出题链路可运行（开发者环境变量方式）

它不强调：

- LLM 质量与个性化
- 复杂文档解析
- 多资料知识管理
- 完整产品化设置页

## 6. 核心对象

### Document

保存资料 metadata 与状态。

### Chunk

保存文档切分后的文本块。

### LearningUnit

当前最核心的学习载体，包含：

- 标题
- 摘要
- 核心要点
- 难点
- 原文引用

### Question

当前针对单个 LearningUnit 生成的检查题。

### AnswerAttempt

保存用户一次作答与系统判定结果。

### WeaknessItem

保存未掌握点及其出处。

## 6.1 训练层级

```text
Document
  └── 多个 LearningUnit
        └── 每个 LearningUnit 多道 Question
              └── 每次 AnswerAttempt 记录作答
                    └── 错误 / 遗漏生成 WeaknessItem
```

关键规则：

- 一轮训练只围绕当前 LearningUnit 抽取题
- 进度文案"本轮 3 / 5"指的是当前训练轮次的第 3 题、共 5 题，不是整份资料的全部题数
- 每轮训练结束后可进入下一个 LearningUnit 或返回学习地图

## 6.2 题型边界

P1 支持短答式主动回忆题，并可在 `question_type` 上区分语义类型（如 `concept_recall`、`understanding`）。

当前题目生成路径：

**LLM 出题（`strategy: llm_generated`）：**

- 服务端通过 OpenAI-compatible provider 生成题目
- 已验证 MiMo Token Plan / mimo-v2.5
- 可生成 `concept_recall` / `understanding` 等语义类型
- 当前配置仍是开发者环境变量方式

**规则法 fallback（`strategy: rule_based`）：**

- 从 LearningUnit 的 `keyPoints` 中取前若干条
- 用规则模板改写成基础回忆题
- `answer` 直接来自 `keyPoint` 原文
- `explanation` 使用固定模板
- `source_refs` 沿用 LearningUnit 来源
- 无 LLM 配置也能运行

当前题目生成不是：

- 完整多题型交互系统
- 带干扰项的选择题系统
- 根据学习记录动态调题

P1 不承诺完整多题型交互系统。真正的选择题、判断题、多选题需要 `options` / `correct_option` / `interaction_mode` 等 schema 扩展，放入 P1.5 / P2。

后续题型目标（不承诺 P1 已实现）：

- 概念判断题
- 单选题
- 多选题
- 概念理解题
- 应用迁移题
- 依据追溯题

P1 前端可预留 `QuestionRenderer` 组件，默认渲染短答 / 回忆题。

## 7. 用户主流程

完整学习流程：

```text
资料中心 → 上传资料 → 展示解析状态 → 最近资料 → 进入学习地图
学习地图 → 查看结构路径 → 了解学习状态 → 选择学习单元 → 进入学习工作台
学习工作台 → 主动回忆训练 → 提交答案 → 反馈 → 原文依据 → 未掌握点
复习队列 → 基于未掌握点、前置缺口、难度层级生成优先处理任务
```

### 7.1 页面职责边界

左侧导航 P1 统一为：

```text
资料中心
学习地图
学习工作台
复习队列
设置
```

P1 不出现：

```text
学习记录
登录
用户头像
云同步
Premium
会员
订阅
收藏
星标
```

页面职责划分：

```text
资料中心 = 学习资料进入主动学习闭环的入口：上传资料、展示解析状态、最近资料、进入学习地图
学习地图 = 章节分组结构 + 学习单元路径 + 核心概念摘要 + 重难点摘要 + 学习状态 + 优先处理提示 + 训练入口
学习工作台 = 当前学习单元的主动回忆训练、提交答案、反馈、原文依据、未掌握点
复习队列 = 基于未掌握点、前置缺口、难度层级和学习进度生成的优先处理队列
设置 = API Key 与高级设置，P1 低优先级
```

特别强调：

- 学习地图的单元导学不要塞进学习工作台
- 学习工作台不要展示大段核心要点 / 难点提醒
- 资料中心不要显示本轮、当前单元、返回学习地图等训练页元素
- 最后一个单元完成后不要自动进入复习队列，而是进入本资料学习完成页
- 上传完成后的主路径是：资料中心 → 查看学习地图 → 选择学习单元 → 进入学习工作台
- 复习队列不是"错题堆"，而是"把用户拉回合理难度曲线的学习调度器"

### 7.2 资料中心

资料中心 = 学习资料进入主动学习闭环的入口。

资料中心不是：

- 网盘
- 复杂文件管理器
- 知识库问答入口
- AI 总结页

P1 做：

```text
上传 PDF / Markdown / PPTX
展示上传状态
展示解析状态
展示最近资料
进入学习地图
进入学习工作台
说明当前能力边界
```

P1 不做：

```text
OCR
AI 总结
文档问答
多文档合并
向量搜索
RAG
复杂文件夹管理
分享权限
云同步
```

资料中心不应该出现：

```text
本轮 3 / 5
当前单元 2 / 6
返回学习地图
提交答案
下一题
完成本轮
```

这些只属于学习工作台。

### 7.3 学习地图

学习地图 = 章节分组结构 + 学习单元路径 + 核心概念摘要 + 重难点摘要 + 学习状态 + 优先处理提示 + 训练入口。

学习地图不是：

- 资料中心的重复列表
- 普通章节目录
- 完整 Obsidian 知识图谱
- 复杂毛球图

P1 学习地图主对象是 LearningUnit / 学习单元。

LearningUnit 可以来自：

```text
章节
小节
连续 chunks
主题段落组
```

UI 不应强行写死"第一章 / 第一节"，除非后端真的解析到了标题。

P1 学习地图应包含：

```text
章节 / 分组折叠
学习单元路径
核心概念摘要
重难点摘要
来源页码 / chunkId
学习状态
未掌握点数量
进入学习工作台按钮
结构视图 / 优先处理视图
右侧当前单元详情
```

P1 不做：

```text
完整知识图谱
跨文档概念网络
自由拖拽节点
Obsidian 毛球图
ConceptRelation 正式图谱
复杂学习路径算法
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

### 7.4 StudyWorkbenchPage 定位

StudyWorkbenchPage 只负责当前学习单元的训练。

它应该聚焦：

```text
当前单元标题
当前题目
用户作答
提交答案
系统反馈
原文依据 source_refs
新增未掌握点 WeaknessItem
下一题 / 完成本轮
```

不应该大面积展示：

```text
核心要点
难点提醒
完整单元导学说明
```

这些应该放在学习地图 / 单元详情 / 训练前导学中。

### 7.5 最后一题逻辑

- 如果当前题不是本轮最后一题：提交后主操作是"下一题"
- 如果当前题是本轮最后一题：提交后不显示"下一题"，主操作改为"完成本轮"
- 完成本轮后可引导：查看复习队列、返回学习地图、继续下一个单元
- 但主按钮只能是"完成本轮"

### 7.6 复习队列

P1 复习队列是 WeaknessItem 驱动的弱调度视图。它展示未掌握点、来源、推荐原因、基础优先级。前置缺口、难度降阶、重复错误、间隔复习在 P1 只做弱规则或展示预留，不承诺成熟算法。

长期愿景：

```text
复习队列 = 基于未掌握点、前置知识、难度层级和学习进度生成的优先处理队列。
```

复习队列不是：

- 错题本
- 未掌握点列表
- 学习记录
- 任务管理器
- 后台 dashboard

一句话解释：复习队列不是"错题堆"，而是"把用户拉回合理难度曲线的学习调度器"。

它要回答（P1 只回答前两问，后续为 P2+ 愿景）：

```text
我现在最该补什么？              ← P1：基于 WeaknessItem 优先级
为什么先补这个？                ← P1：展示推荐原因和来源
它缺了什么前置？                ← P2：需要 ConceptRelation
当前难度是否过高？              ← P2：需要难度降阶算法
下一步应该补前置、重学概念、纠正误区、重新练习，还是间隔复习？  ← P2：需要完整调度
```

#### 复习队列生成条件

进入复习队列的条件：

```text
用户答错
用户部分正确
用户跳过
系统判断缺少关键点
用户主动点击加入复习队列
```

WeaknessItem 应包含或展示：

```text
未掌握点标题
原因说明
来源页码
chunkId
excerpt
相关题目或回答
复习状态
```

不要把未掌握点展示在答题前。

#### 复习任务类型

复习队列包含 5 类复习任务：

```text
补前置 = 当前错误来自更基础的知识缺口
重学概念 = 概念理解不稳定，需要回到原文
纠正误区 = 用户形成了错误理解
重新练习 = 缺口已定位，需要再次训练
间隔复习 = 曾经掌握，需要防止遗忘
```

复习队列不是简单错题列表，而是可执行的学习修复任务队列。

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

P1 不做：

```text
完整 FSRS
完整知识图谱调度
LLM 实时推荐
主观心理推断
个性化最优路径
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

核心概念：

```text
前置缺口 = 当前错误来自更基础的知识缺口
阻塞后续 = 前序单元未掌握，影响后续单元学习
影响范围 = 该知识点影响的后续学习单元范围
建议降阶 = 系统建议降低难度层级
```

P1 前置关系先做弱版本：

```text
同一资料中前序 LearningUnit 可视作弱前置
当前单元未完成，则后续单元不建议优先
前序单元存在未掌握点，则提高优先级
```

P2 / P3 再做正式 ConceptRelation。

避免在 P1 文档中承诺复杂知识图谱能力。

#### 作答行为信号

禁止使用主观心理推断类文案；统一使用"作答行为信号"与可观测行为描述。

可记录的行为信号：

```text
作答耗时
是否跳过
是否打开提示
是否多次修改
是否提交空答案
是否回答过短
是否连续答错同类题
```

P1 不做复杂行为分析。P2 可以预留 AttemptSignals。

文案必须中性：

```text
本题作答耗时较长
多次修改答案
打开过提示
跳过本题
```

### 7.7 单元完成逻辑

一个学习单元包含一轮 3 到 5 道题。

完成本单元题目后，不应该立即强制跳转复习队列。

单元完成后应该提供：

```text
继续下一单元
查看本单元未掌握点
返回学习地图
```

主线学习应该继续推进，复习队列持续积累。

### 7.8 全资料完成逻辑

最后一个单元完成后，不要自动进入复习队列。

应该进入本资料学习完成页，该页面显示：

```text
已完成学习单元数量
已完成题目数量
新增未掌握点数量
掌握较好的单元
需要复习的单元
建议下一步
```

如果有未掌握点：

```text
主按钮：开始复习队列
次按钮：返回学习地图
次按钮：重新训练薄弱单元
```

如果没有明显未掌握点：

```text
主按钮：返回学习地图
次按钮：上传新资料
次按钮：再来一轮巩固训练
```

### 7.9 学习记录

P1 暂时不显示学习记录入口。

原因：当前后端没有 AnswerAttempt 历史查询 API。等后续补充历史作答查询接口后，再加入学习记录页面。

## 8. 页面定义

当前页面：

- `/`：资料中心（上传页）
- `/analysis/:documentId`：学习地图
- `/study/:documentId`：学习工作台
- `/weakness`：复习队列入口
- `/weakness/document/:documentId`：资料维度复习队列
- `/weakness/detail/:id`：未掌握点详情
- `/settings`：设置

页面职责边界：

```text
资料中心 = 上传资料、展示解析状态、展示最近资料、进入学习地图或开始学习
学习地图 = 单元导学、重难点、易错点、原文范围、学习路径、进入训练
学习工作台 = 当前单元主动训练，只负责题目、作答、反馈、依据、未掌握点、下一题 / 完成本轮
复习队列 = 未掌握点复习，不是简单错题列表
设置 = API Key / 高级设置等
```

## 9. AI 能力定义

当前状态：

- 已有规则法版本（规则法 fallback 保留）
- 已具备服务端 LLM 出题链路，支持 OpenAI-compatible provider
- MiMo Token Plan / mimo-v2.5 真实 smoke 已通过（`strategy: llm_generated`，`question_count: 2`）
- 当前 LLM 配置仍是开发者环境变量方式，不是完整产品化设置页
- 真实资料 UI 复测仍有 P1 问题，暂不能 merge

后续 AI 能力拆分保持为 4 类：

1. 资料结构分析
2. 学习单元生成
3. 检查题生成
4. 答案判定

### 9.1 LLM 与规则系统分工

不是所有学习调度都交给 LLM。

系统分工：

```text
规则系统负责事实与排序
LLM 负责语义解释与生成
```

不需要 LLM 的部分：

```text
答题是否正确
是否跳过
作答耗时
是否存在 WeaknessItem
是否完成本轮
历史错误次数
优先级排序基础规则
```

适合 LLM 的部分：

```text
错误归因
未掌握点提取
核心概念提取
重难点摘要
缺失前置概念判断
推荐原因生成
降阶练习题生成
```

P1 仍然明确：

```text
不接 OCR
不接向量搜索
不接 RAG
```

P1 已具备服务端 LLM 出题链路，支持 OpenAI-compatible provider，并保留规则法 fallback。

### 9.2 Provider 兼容性说明

OpenAI-compatible 不等于零适配。不同 provider 对 `max_tokens`、`max_completion_tokens`、`thinking`、`response_format` 的支持存在差异。知返通过 `LLMClient` 配置层隔离 provider 差异。

当前验证情况：

```text
MiMo Token Plan / mimo-v2.5：真实 smoke 已通过。
  成功配置：mimo-v2.5, max_completion_tokens=4096, thinking=disabled, response_format=json_object, top_p=0.95, stream=false
  smoke 输出：strategy=llm_generated, llm_status=generated, question_count=2, types=[concept_recall, understanding]

DeepSeek：作为 OpenAI-compatible 目标 provider 或备选 provider 保留。
```

不要夸大为"所有 OpenAI-compatible provider 都已支持"。

## 10. 下一阶段优先级

### P1：LLM 学习闭环验证与真实资料 UI 验收

任务顺序：

1. 先修正真实资料 UI 复测发现的 P1 问题（见 10.1 P1 真实资料 UI 验收门槛）
2. 再完善学习地图 / 单元导学
3. 再做单元完成页
4. 再做全资料完成页
5. LLM 出题链路已打通，确保真实资料场景稳定运行

StudyWorkbenchPage 重构目标：

```text
理解 → 主动回忆 → 作答 → 反馈 → 原文依据 → 未掌握点
```

#### 10.1 P1 真实资料 UI 验收门槛

P1 merge 前必须满足以下验收条件：

```text
1. 文档名称必须显示原始文件名或清洗后的标题，不能显示 hash / document id。
2. Markdown 文件不能显示 PDF 标签。
3. 学习地图、学习工作台、复习队列不能把 document id / chunk id / raw hash 作为主标题或副标题。
4. source_refs 必须显示为可读来源，例如"第 1 页 · 片段 1"。
5. 所有可点击按钮必须有真实行为，不能保留 placeholder。
6. 复习队列中无效"查看详情"入口必须移除或补齐行为。
7. 用户点击"我不会"时，反馈应显示"已标记为未掌握"，不能显示"回答错误"。
8. 用户输入错误答案时，仍可显示"回答有误"。
```

### P2：LLM 能力扩展与多题型

目标模块：

- `QuestionLLMService` 扩展多题型生成
- `AnswerJudgeLLMService` LLM 版判定接入
- `LearningUnitLLMService` LLM 版学习单元生成

要求：

- 保留规则法 fallback
- 规则法可继续支撑无 LLM 配置场景
- 多题型需要 schema 扩展（`options` / `correct_option` / `interaction_mode`）

### P3：扩展抽象层

预留但不提前接入：

- `ParserProvider`
- `RetrievalProvider`
- `MemoryProvider`
- `ReviewScheduler`

## 11. 非目标范围

当前不做：

- OCR
- 扫描版 PDF
- 旧版 .ppt（需转换为 .pptx）
- TXT / 多文档联学
- LibreOffice 转换
- 向量数据库 / 向量检索
- RAG-Anything
- turbovec
- MinerU
- Docling
- FSRS 实装
- 知识图谱
- 登录 / 团队 / 会员 / 云同步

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
不做完整多题型交互系统
不做 OCR
不做向量搜索
不做 RAG
不做多文档学习
不做完整产品化 LLM 设置页
不改 schema
```

## 12. 成功标准

当前阶段成功标准不是”接了多少技术名词”，而是：

1. 用户能上传单份 PDF / Markdown / PPTX 学习资料
2. 系统能保存 chunks
3. 系统能生成 LearningUnit
4. 系统能生成 Question
5. 用户作答后能形成 AnswerAttempt
6. 错误或部分正确时能形成 WeaknessItem
7. 前端能稳定根据 URL 恢复资料上下文
8. 学习工作台能按”理解 → 回忆 → 作答 → 反馈 → 依据 → 未掌握点”流程推进
9. 最后一题提交后能引导用户完成本轮
10. 资料中心、学习地图、学习工作台、复习队列职责清晰，不越界
11. 学习地图承载单元导学，学习工作台只做训练
12. 最后单元完成后进入全资料完成页，不自动进入复习队列
13. LLM 出题链路可运行，规则法 fallback 可兜底

## 13. 测试与质量门禁

### P1 测试资料

```text
clean-active-recall.md          — 干净文本，基础主动回忆测试
network-dns-http.md             — 网络知识，中等复杂度
algorithm-hash-table.md         — 算法知识，结构化内容
noisy-ocr-sample.md             — 带噪声文本，边界测试
后续长文档测试资料              — 验证 source_refs 定位准确性
```

### P1 验收流程

```text
1. 后端 pytest 通过
2. 前端 lint/build 通过
3. LLM smoke 通过（MiMo Token Plan / mimo-v2.5）
4. 真实资料 UI 复测通过
5. 文档名、来源、题目、反馈、复习队列无 raw id 泄露
6. 合并前由 Codex 做最终 review
```

### 后续测试方向

```text
Playwright / browser E2E
Prompt 评测集
长文档 source_refs 定位准确性测试
多题型交互测试（P1.5 / P2）
```

## 14. 设计资产路径

P1 前端设计资产：

```text
docs/design-assets/document-center/p1-upload-flow/
docs/design-assets/learning-map/p1-path-view/
docs/design-assets/study-workbench/p1-active-learning-flow/
docs/design-assets/review-queue/p1-priority-review/
```

对应：

```text
资料中心 P1 上传流
学习地图 P1 路径视图
学习工作台 P1 主动学习流
复习队列 P1 优先处理视图
```

说明：

```text
screen.png = 最终视觉参考
code.html = Stitch 静态布局 / 样式参考，不允许直接复制到 frontend/src
DESIGN.md = 局部页面设计说明
```
