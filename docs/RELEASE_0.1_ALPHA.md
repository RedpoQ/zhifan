# 知返 v0.1-alpha 公开测试说明

发布日期目标：2026-06-24

`v0.1-alpha` 是知返第一个公开测试版本，用于验证外部用户能否在本地完成单文档学习训练闭环。它不是稳定正式版。

## 已支持能力

- PDF / DOCX / Markdown / PPTX 单文件导入基础能力
- 文本提取、chunks 保存、LearningUnit 生成
- 多题型练习流：判断、单选、多选、短答、应用迁移、依据追溯
- LLM 题目生成：通过 OpenAI-compatible provider
- DeepSeek / MiMo 配置；MiMo 当前按 OpenAI-compatible 接入
- 无 API Key 时规则法 fallback
- AnswerAttempt 保存与 WeaknessItem 生成
- evidence tracing 答案载荷修复
- document metadata API 与 URL `documentId` 上下文恢复
- Tauri Desktop 启动器：
  - Desktop 内部进入主应用
  - 不依赖 5173
  - 不默认打开外部浏览器
  - 不 kill 未知 8010 进程
  - API Key 响应脱敏

## 测试入口

开发版：

```powershell
cd <repo-root>\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload

cd <repo-root>\frontend
npm run dev
```

Desktop：

```powershell
cd <repo-root>\frontend
npm run tauri build -- --no-bundle
```

测试样例：

- `docs/examples/active-recall-mini.md`

## 回归命令

```powershell
cd <repo-root>\backend
.\.venv\Scripts\python.exe -m pytest

cd <repo-root>\frontend
npm run lint
npm run build
npm run tauri build -- --no-bundle
```

## 安全说明

- 不要提交真实 API Key、token、secret、`.env`、日志或本机配置文件
- Desktop 配置保存在用户本机 `~/.zhifan/config.json`
- Desktop 配置 API 响应只返回 `has_api_key` / `masked_api_key`，不返回明文 API Key
- 仓库不应提交 `frontend/src-tauri/target/**`
- 仓库不应提交 `frontend/src-tauri/gen/**`
- 仓库不应提交 `.xwin-cache`

## 已知限制

- 本地单用户
- 不支持云同步
- 不支持多用户
- 不保证所有 PDF / PPTX 解析质量
- MiMo 当前按 OpenAI-compatible 接入，不宣称 Anthropic Messages 支持
- 动态调题 / 学习调度算法仍是后续版本
- 不是生产级隐私/权限系统
- 不支持 OCR、扫描版 PDF、多文档学习、向量数据库、RAG、FSRS、复杂知识图谱

更多限制见 [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md)。

## 不支持能力

当前版本不做：

- OCR
- TXT 主路径
- 多文档主路径
- 云同步 / 登录 / 团队 / 会员
- 向量检索 / RAG
- FSRS
- 新模型供应商接入
- 复杂安装器

## 发布前门禁

发布前必须通过 [TEST_GATE.md](TEST_GATE.md) 中的 `v0.1-alpha` 门禁，并完成安全审计命令：

```powershell
git status -sb
git ls-files | findstr /i "env key secret token log cache target gen xwin"
git grep -n -i -E "api_key|apikey|secret|token|sk-|password|authorization|bearer" -- .
git ls-files frontend/src-tauri/target frontend/src-tauri/gen
```
