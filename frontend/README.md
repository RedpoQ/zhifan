# 知返前端

## 当前阶段

当前前端已从 `src/mock/*.ts` 的页面直连方式切换到 FastAPI mock API。

当前仍然只做 mock API 联调，不接真实 PDF、DeepSeek、SQLite、真实检索、真实上传或真实错题保存。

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
- `GET /api/sources/mock`
- `GET /api/qa/mock`
- `GET /api/quiz/mock`
- `GET /api/wrong-questions/mock`
- `GET /api/wrong-questions/{wrong_question_id}`
- `GET /api/settings/mock`
