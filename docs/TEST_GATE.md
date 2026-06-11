# TEST_GATE

## 目的

定义当前阶段的最小测试门槛与何时必须阻断继续开发。

## 文档更新阶段

仅修改文档时，最小门槛：

- `Get-Location`
- `git status`
- 确认未误改业务代码

## 前端改动阶段

触发条件：

- 修改 `frontend/src`

最小门槛：

```powershell
cd frontend
npm install
npm run build
```

阻断条件：

- `npm run build` 失败
- 路由与 `documentId` 上下文恢复失效
- UI 出现英文导航或 demo document 回退

## 后端改动阶段

触发条件：

- 修改 `backend/app`

最小门槛：

```powershell
cd backend
python -m pytest
```

阻断条件：

- metadata API 失效
- `LearningUnit` / `Question` / `AnswerAttempt` / `WeaknessItem` 闭环中断
- `source_refs` 丢失 `chunkId` / `page` / `excerpt`

## 跨阶段通用阻断条件

- 把未完成能力写成已完成
- 引入 OCR
- 引入多文档主路径
- 引入向量检索作为当前默认方案
- 引入 RAG-Anything / turbovec / MinerU / Docling
- 引入与当前目标无关的重依赖

## 当前阶段通过标准

当前阶段只要求：

1. 单个文本型 PDF 主路径成立
2. 文档上下文恢复稳定
3. 训练闭环对象真实存在
4. 文档口径与实现状态一致
