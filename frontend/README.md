# 知返前端

## 当前阶段

当前前端已从 `src/mock/*.ts` 的页面直连方式切换到 FastAPI mock API。

当前已完成 mock API 联调、PDF 上传最小接入和前端问答最小接入。上传成功且文档状态为 ready 后，工作区主视图会显示问答组件，用户可输入问题并查看回答与引用依据；当前只保留最近一次问答，不做多轮对话、不做问答历史持久化。DeepSeek API key 由后端环境变量 `DEEPSEEK_API_KEY` 配置，前端不提供 API key 输入框。

## 环境变量

复制 `frontend/.env.example` 为本地 `.env` 后，可按需覆盖默认 API 地址：

```bash
VITE_API_BASE_URL=http://127.0.0.1:8000
```

如果未配置 `.env`，前端会默认请求 `http://127.0.0.1:8000`。

## 开发命令

```bash
cd frontend
npm install
npm run dev
npm run build
```

## 联调依赖

后端默认启动命令：

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

前端当前会请求以下接口：

- `GET /api/documents/current`
- `POST /api/documents/upload`（PDF 上传）
- `GET /api/sources/mock`
- `GET /api/qa/mock`
- `GET /api/quiz/mock`
- `GET /api/wrong-questions/mock`
- `GET /api/wrong-questions/{wrong_question_id}`
- `GET /api/settings/mock`
- `POST /api/documents/{document_id}/ask`（问答）
