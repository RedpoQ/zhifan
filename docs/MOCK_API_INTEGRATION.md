# 前后端 mock API 联调报告

## 1. 阶段结论

当前前端主数据来源已切换到 FastAPI mock API。

`/workspace/processing`、`/workspace/qa`、`/workspace/quiz`、`/wrong-questions`、`/wrong-questions/:id`、`/settings` 已通过统一前端 API client 请求后端 mock 接口完成数据加载，并保留加载状态与错误状态。

## 2. 启动方式

后端启动命令：

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

前端启动命令：

```powershell
cd frontend
npm run dev
```

## 3. API 地址

前端默认 API Base URL：

```text
http://127.0.0.1:8000
```

也可通过 `frontend/.env` 配置：

```text
VITE_API_BASE_URL=http://127.0.0.1:8000
```

## 4. 已联调接口

- `GET /health`
- `GET /api/documents/current`
- `GET /api/sources/mock`
- `GET /api/qa/mock`
- `GET /api/quiz/mock`
- `GET /api/wrong-questions/mock`
- `GET /api/wrong-questions/{wrong_question_id}`
- `GET /api/settings/mock`

## 5. 已联调页面

- `/workspace/processing`
- `/workspace/qa`
- `/workspace/quiz`
- `/wrong-questions`
- `/wrong-questions/:id`
- `/settings`

## 6. 验收命令

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest

cd frontend
npm run build
```

## 7. 当前不做

- 不解析真实 PDF
- 不调用 DeepSeek
- 不做 SQLite
- 不做真实检索
- 不保存真实错题
- 不保存真实 API Key
- 不做 Electron 打包

## 8. 下一阶段

下一阶段是：

本地文档解析与数据存储设计阶段。
