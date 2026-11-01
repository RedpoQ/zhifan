# 知返 / Zhifan Learning

知返是**本地优先的个人主动学习工作台**。长期目标不是把所有学习搬进一个 App，而是根据用户的学习目标和真实学习证据，帮助判断当前在哪里、下一步最值得做什么，并在合适的时候验证是否真的取得了进展。

```text
组织 → 理解 → 训练 → 复习
```

Windows Desktop 是当前主要产品交付形态；资料和学习数据默认保存在本机。知返不是普通 RAG 聊天工具、PDF 总结器或封闭 AI Tutor。学习可以发生在课堂、教材、视频、IDE、题库或其他 AI 工具中；AI 是可选能力，不是产品身份。

当前源码维护候选是 `v0.2-alpha.1`（SemVer `0.2.0-alpha.1`，待重新构建）；它描述当前代码版本，不代表已经公开发布。当前公开可下载版本仍是 `v0.1-alpha` 公开测试版：功能可运行、可验证，但不是稳定正式版。目标是让外部测试者 clone 仓库后能上传资料、生成学习单元与练习题、完成作答反馈，并把问题反馈回来。

## 当前支持

- 单个本地资料导入：PDF、DOCX、Markdown（`.md` / `.markdown`）、PPTX
- 文档文本提取、chunks 保存、LearningUnit 生成
- 多题型练习流：判断、单选、多选、短答、应用迁移、依据追溯
- LLM 题目生成：通过 OpenAI-compatible provider，当前配置支持 DeepSeek / MiMo
- 无 API Key 时保留规则法 fallback
- AnswerAttempt 作答记录与 WeaknessItem 薄弱点沉淀
- WeaknessItem 驱动的基础复习队列和详情入口
- `source_refs` 可追溯到 `chunkId` / `page` / `excerpt`
- Tauri Desktop 启动器：在 Desktop 窗口内进入主应用，不依赖 5173，不默认打开外部浏览器

## 当前不支持

- 云同步、多用户、账号、团队、会员
- OCR、扫描版 PDF 识别
- 多文档学习主路径
- 通用 RAG Chat 或作为当前必需能力的向量数据库
- 成熟复习调度或完整 FSRS
- 完整知识图谱或通用 Wiki 编辑器
- 旧版 `.ppt` 解析，请先转换为 `.pptx`
- 生产级隐私、权限和密钥管理

完整限制见 [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md)。

## 产品文档

- [Product Charter](docs/PRODUCT_CHARTER.md)：长期产品方向、用户、原则与愿景
- [Learning Model v1](docs/LEARNING_MODEL_V1.md)：学习决策语义，以及 Evidence / Interpretation / Verification / Policy 边界
- [Product Requirements Document](docs/PRD.md)：当前产品流程、需求、阶段范围与指标
- [Current Product Scope](docs/CURRENT_PRODUCT_SCOPE.md)：当前代码能力、发布边界与已知缺口
- [Development Environment](docs/DEVELOPMENT_ENVIRONMENT.md)：当前开发环境分工、工具链与仓库工作流

## 仓库导航

| 区域 | 职责／实现入口 |
| --- | --- |
| `backend/app/api/` | 本地 HTTP 接口；入口为 `backend/app/api/router.py` |
| `backend/app/services/` | 资料入库、学习单元、题目、作答与复习编排 |
| `backend/app/storage/` | SQLite 连接、schema 与 repository：`database.py`、`schema.sql`、`repositories.py` |
| `frontend/src/` | React 页面与组件；业务 HTTP client 为 `lib/api.ts` |
| `frontend/src-tauri/` | Desktop 壳与后端进程生命周期 |
| `scripts/` | 开发与打包工具 |
| `docs/` | 产品、契约与开发门禁文档 |

以上入口已按当前仓库路径核对。接口边界见 [API Contract](docs/API_CONTRACT.md)，
产品意图与实现事实按上方 canonical 文档的各自职责读取。

## 快速开始

当前开发环境分工、工具链和验证流程见 [Development Environment](docs/DEVELOPMENT_ENVIRONMENT.md)。

当前本地开发工具链：

- Python 3.12+
- Node.js 24+
- Rust stable

首次恢复前端依赖时使用 `npm ci`。详细开发、测试和平台验证流程见
[docs/DEVELOPMENT_ENVIRONMENT.md](docs/DEVELOPMENT_ENVIRONMENT.md) 和
[docs/TEST_GATE.md](docs/TEST_GATE.md)。

## API Key 配置

开发版后端可通过临时环境变量配置 OpenAI-compatible provider：

```powershell
$env:ZHIFAN_LLM_ENABLED = "true"
$env:ZHIFAN_LLM_PROVIDER = "deepseek"
$env:ZHIFAN_LLM_BASE_URL = "https://api.deepseek.com/v1"
$env:ZHIFAN_LLM_MODEL = "deepseek-chat"
$env:ZHIFAN_LLM_API_KEY = "<your-api-key>"
```

MiMo 当前按 OpenAI-compatible 接入，不宣称 Anthropic Messages 支持。

Desktop 版可在本机设置页填写 API Key。配置保存在用户本机 `~/.zhifan/config.json`，API 响应只返回脱敏状态。

不要把自己的 API Key 写入仓库文件，不要提交 `.env`、日志、截图或配置文件中的真实密钥。

## 测试命令

按变更范围执行 [docs/TEST_GATE.md](docs/TEST_GATE.md) 中的测试、lint、build
和 Tauri 验证。

## 示例材料

安全测试样例放在 [docs/examples](docs/examples)。这些文件是原创短文本，不包含私人信息或真实课程资料，可直接用于上传流程测试。

## 反馈问题

反馈 issue 时请尽量包含：

- 操作系统、Node.js 版本、Python 版本
- 启动方式：后端+前端开发版，或 Tauri Desktop
- 上传文件格式和大致页数/字数
- 复现步骤、期望结果、实际结果
- 终端错误、浏览器控制台错误或 Desktop 诊断日志

请不要在 issue、截图或日志中包含真实 API Key、私人资料内容或个人隐私信息。

## 发布说明

- [docs/RELEASE_0.1_ALPHA.md](docs/RELEASE_0.1_ALPHA.md)
- [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md)
- [docs/TEST_GATE.md](docs/TEST_GATE.md)
