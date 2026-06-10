# 知返前端

## 当前阶段

前端主路径已调整为“上传资料 → 资料分析 → 学习工作台 → 未掌握点”，不再把自由问答作为首页中心。

### 已实现的真实能力

- PDF 上传（`POST /api/documents/upload`）
- 上传成功后获得 `documentId` / `title` / `fileName` / `status` / `pageCount` / `chunkCount`
- 资料分析结果页（静态 mock 学习单元概览）
- 学习工作台三栏布局（静态 mock 主动检查、作答、判定反馈）
- 未掌握点列表与详情页（静态 mock 复习入口）
- 基于资料追问（`POST /api/documents/{documentId}/ask`）保留为学习工作台右侧辅助入口

### 当前未实现

- 真实学习单元生成
- 真实出题与答案判定
- 真实未掌握点持久化
- 文档列表管理
- 用户系统
- TXT / Markdown 实际上传能力

### 工作区状态流

1. **上传资料**：显示上传卡片与学习闭环说明
2. **上传成功**：跳转到资料分析结果页
3. **进入工作台**：左侧学习单元，中间学习内容，右侧主动检查与判定反馈
4. **进入未掌握点**：查看错误题目、用户答案、标准要点、错误原因、原文依据

### 路由

- `/`：上传资料页
- `/analysis/:documentId`：资料分析结果页
- `/study/:documentId`：学习工作台
- `/weakness`：未掌握点列表
- `/weakness/:id`：未掌握点详情
- `/settings`：设置页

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

- `POST /api/documents/upload`（PDF 上传）
- `POST /api/documents/{document_id}/ask`（问答）
