# 知返前端

## 当前阶段

前端已从 mock API 联调切换到真实状态流。工作区页面现在基于上传结果驱动，不再依赖 `/api/documents/current` mock 数据。

### 已实现的真实能力

- PDF 上传（`POST /api/documents/upload`）
- 上传成功后获得 `documentId` / `title` / `fileName` / `status` / `pageCount` / `chunkCount`
- 基于资料追问（`POST /api/documents/{documentId}/ask`）
- 回答与引用依据展示

### 当前未实现

- 学习材料生成
- 出题功能
- 错题本
- 文档列表管理
- 用户系统
- 设置页面（已禁用入口，重定向回工作区）
- QA / Quiz / 错题页面（已禁用入口，重定向回工作区）

### 工作区状态流

1. **未上传**：显示上传卡片 + 空状态提示"尚未上传资料"
2. **上传中**：显示"正在上传并解析"，按钮 disabled
3. **上传成功**：显示 ProcessingCard（文档已就绪）、DocumentStatusCard（处理摘要）、QuestionAnswerCard（基于资料追问）

### 右侧原文出处

- 未上传：显示"上传资料后，引用依据会显示在这里"
- 上传中：显示"资料解析完成并产生引用后显示出处"
- 已上传未提问：显示"提问后，相关引用依据会显示在这里"
- 回答无引用：显示"不含引用依据"
- 回答有引用：显示真实 citations

### 左侧导航

- 工作区：可点击
- 其他入口：显示"即将开放"，不可点击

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
