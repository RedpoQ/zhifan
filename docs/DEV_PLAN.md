# 知返 v0.1-alpha 开发计划

## 当前阶段

前端静态骨架阶段。

## 阶段 1：前端静态骨架

目标：

- React + Vite + TypeScript
- Tailwind CSS
- shadcn/ui
- lucide-react
- react-router-dom
- mock 数据
- 5 个核心页面
- 不接真实后端

页面：

- /workspace/processing
- /workspace/qa
- /workspace/quiz
- /wrong-questions/:id
- /settings

不做：

- 真实 PDF 解析
- 真实 DeepSeek 调用
- 真实 SQLite
- 真实检索
- Electron 打包
- 账号系统
- 云同步

验收：

- npm install 成功
- npm run dev 成功
- npm run build 成功
- 5 个页面可访问
- UI 全中文
- mock 数据集中管理
- 组件拆分清晰

## 阶段 2：FastAPI 后端骨架

目标：

- 建立 FastAPI 项目
- 提供 mock API
- 前端从 mock 文件切换到 API 请求

## 阶段 3：PDF 解析

目标：

- 上传 PDF
- 提取文本
- 分页
- chunk 切分
- 保存本地数据

## 阶段 4：SQLite FTS5 检索

目标：

- 保存 chunk
- 建立本地全文索引
- 根据问题检索原文片段
- 返回原文出处

## 阶段 5：DeepSeek 接入

目标：

- 配置 API Key
- 基于检索片段回答
- 生成一道单选题
- 生成解释

## 阶段 6：错题本

目标：

- 保存错题
- 展示错题
- 支持回到原文