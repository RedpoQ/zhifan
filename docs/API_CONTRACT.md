# API 契约 / v0.1-alpha mock API

## 1. 当前阶段

当前只做 mock API。

所有接口返回静态 JSON，用于替代前端本地 mock 文件，便于下一阶段切换到 FastAPI mock API。

## 2. 接口列表

- `GET /health`
- `GET /api/documents/current`
- `GET /api/sources/mock`
- `GET /api/qa/mock`
- `GET /api/quiz/mock`
- `GET /api/wrong-questions/mock`
- `GET /api/wrong-questions/{wrong_question_id}`
- `GET /api/settings/mock`

## 3. 返回字段

### `GET /health`

```json
{
  "status": "ok",
  "service": "zhifan-backend",
  "version": "0.1-alpha"
}
```

### `GET /api/documents/current`

```json
{
  "id": "doc-001",
  "title": "深度学习导论.pdf",
  "totalPages": 64,
  "parsedPages": 12,
  "chunkCount": 48,
  "status": "processing"
}
```

### `GET /api/sources/mock`

```json
[
  {
    "id": "source-001",
    "documentTitle": "深度学习入门：基于 Python 的理论与实现.pdf",
    "page": 87,
    "section": "第四章 神经网络的学习",
    "excerpt": "神经网络的学习中的“指标”称为损失函数（loss function）。这个损失函数可以使用任意函数，但一般用均方误差和交叉熵误差等。"
  }
]
```

### `GET /api/qa/mock`

```json
{
  "question": "请基于《深度学习入门：基于 Python 的理论与实现》第四章的内容，解释一下什么是损失函数，并举例说明。",
  "answer": "在神经网络的学习中，损失函数是衡量当前模型输出与监督数据之间偏差程度的指标，用来判断网络表现是否还需要继续优化。",
  "citationIds": ["source-001", "source-002"]
}
```

### `GET /api/quiz/mock`

```json
{
  "id": "quiz-001",
  "title": "当前测验：认知负荷理论",
  "description": "测试你对多媒体学习原则的理解。",
  "progressText": "第 1 / 5 题",
  "question": "根据斯威勒的认知负荷理论，以下哪种负荷是由学习材料本身的固有复杂性引起的，且在不改变学习目标的情况下无法直接降低？",
  "options": [
    { "key": "A", "text": "外在认知负荷" },
    { "key": "B", "text": "内在认知负荷" },
    { "key": "C", "text": "相关认知负荷" },
    { "key": "D", "text": "交互认知负荷" }
  ],
  "selectedOption": "B",
  "correctAnswer": "B",
  "sourceIds": ["source-quiz-001"]
}
```

### `GET /api/wrong-questions/mock`

```json
[
  {
    "id": "wrong-001",
    "question": "在设计系统架构时，微服务相比单体应用的主要优势是什么？",
    "userAnswer": "A",
    "correctAnswer": "B"
  }
]
```

### `GET /api/wrong-questions/{wrong_question_id}`

```json
{
  "id": "wrong-001",
  "question": "在设计系统架构时，微服务相比单体应用的主要优势是什么？",
  "options": [
    { "key": "A", "text": "降低了系统的整体复杂度，使得部署和维护更加简单直接。" },
    { "key": "B", "text": "提高了系统的可扩展性和独立部署能力，便于按模块独立演进。" },
    { "key": "C", "text": "消除了服务间通信的网络延迟问题。" },
    { "key": "D", "text": "强制所有服务使用相同的编程语言和技术栈。" }
  ],
  "userAnswer": "A",
  "correctAnswer": "B",
  "explanation": "微服务架构并不能降低整体复杂度，相反，它往往会引入分布式系统的复杂性。",
  "reviewSuggestion": "你似乎将微服务的“业务解耦”与“系统复杂度降低”混淆。建议复习单体架构与微服务的对比图表。",
  "relatedPoints": ["CAP 定理", "服务发现", "独立部署"],
  "sourceIds": ["source-review-001"]
}
```

### `GET /api/settings/mock`

```json
{
  "deepseek": {
    "apiBaseUrl": "https://api.deepseek.com",
    "apiKey": "",
    "defaultModel": "deepseek-v4-flash",
    "highQualityModel": "deepseek-v4-pro",
    "thinkingMode": false
  },
  "retrieval": {
    "currentMode": "本地关键词检索",
    "advancedRetrieval": {
      "advancedExpandedByDefault": false,
      "semanticRetrievalEnabled": false,
      "provider": "阿里云百炼 text-embedding-v4",
      "providerOptions": [
        { "id": "bailian", "label": "阿里云百炼 text-embedding-v4" },
        { "id": "doubao", "label": "火山方舟 Doubao-embedding" },
        { "id": "bge-m3", "label": "本地 BGE-M3" }
      ],
      "apiBaseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
      "apiKey": "",
      "modelName": "text-embedding-v4",
      "topK": 6,
      "chunkSize": 800,
      "chunkOverlap": 120
    }
  },
  "documentSettings": {
    "storagePath": "~/Documents/zhifan/documents",
    "localIndexPath": "~/Documents/zhifan/indexes",
    "autoExtractMetadata": true
  }
}
```

## 4. 当前不做

- 不解析真实 PDF
- 不调用 DeepSeek
- 不做 SQLite
- 不做真实检索
- 不保存真实错题
- 不保存真实 API Key

## 5. 下一阶段

下一阶段是：

前端从本地 mock 文件切换到 FastAPI mock API。
