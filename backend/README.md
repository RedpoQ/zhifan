# 知返后端 / zhifan-backend

最小 FastAPI 后端骨架，服务于“知返 / Local Knowledge Studio v0.1-alpha”后续的 mock API 阶段开发。

## 当前阶段

FastAPI mock API 阶段。

当前提供最小应用入口、健康检查和一组 mock API，不包含真实业务能力。

## 安装命令

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

## 启动命令

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## 测试命令

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## 当前不做的功能

- 不解析真实 PDF
- 不接 DeepSeek API
- 不做 SQLite
- 不做真实检索
- 不做上传接口
- 不做错题保存
- 不接前端
- 不引入 Docker
- 不引入数据库 ORM

## 当前接口

### `GET /health`

返回后端服务状态：

```json
{
  "status": "ok",
  "service": "zhifan-backend",
  "version": "0.1-alpha"
}
```

## mock API 访问说明

启动服务后，可直接访问以下 mock 接口：

- `GET /api/documents/current`
- `GET /api/sources/mock`
- `GET /api/qa/mock`
- `GET /api/quiz/mock`
- `GET /api/wrong-questions/mock`
- `GET /api/wrong-questions/{wrong_question_id}`
- `GET /api/settings/mock`

这些接口返回静态 JSON，用于与当前前端 `frontend/src/mock/` 中的数据结构对齐。

## 本地开发跨域

当前已允许以下前端开发地址访问：

- `http://127.0.0.1:5173`
- `http://localhost:5173`
- `http://127.0.0.1:4173`
- `http://localhost:4173`
