# 知返 / Zhifan Learning

知返是**本地优先的个人主动学习工作台**。它把已有学习资料整理成清晰、可追溯的学习单元，并通过理解、主动训练和复习行动帮助用户真正掌握。

```text
组织 → 理解 → 训练 → 复习
```

Windows Desktop 是当前主要产品交付形态；资料和学习数据默认保存在本机。知返不是普通 RAG 聊天工具或 PDF 总结器，AI 是可选增强，不是基础学习流程能否使用的前提。

当前源码维护候选是 `v0.1-alpha.2`；它描述当前代码版本，不代表已经公开发布。当前公开可下载版本仍是 `v0.1-alpha` 公开测试版：功能可运行、可验证，但不是稳定正式版。目标是让外部测试者 clone 仓库后能上传资料、生成学习单元与练习题、完成作答反馈，并把问题反馈回来。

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
- [Product Requirements Document](docs/PRD.md)：当前产品流程、需求、阶段范围与指标
- [Current Product Scope](docs/CURRENT_PRODUCT_SCOPE.md)：当前代码能力、发布边界与已知缺口

## 快速开始

建议在 Windows + PowerShell 环境测试。仓库路径示例使用 `D:\zhifan`，如果你 clone 到其他目录，请替换命令中的路径。

### 1. 后端

```powershell
cd D:\zhifan\backend
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload
```

后端默认地址：`http://127.0.0.1:8010`

### 2. 前端开发版

```powershell
cd D:\zhifan\frontend
npm install
npm run dev
```

前端默认地址：`http://127.0.0.1:5173`

前端端口固定为 5173，端口被占用时会直接失败。可先运行：

```powershell
cd D:\zhifan
.\scripts\stop_zhifan_dev.ps1
```

也可以直接在仓库根目录一键启动前后端：

```powershell
cd D:\zhifan
.\scripts\dev.ps1
```

### 3. Desktop 版

Desktop 使用 Tauri。首次构建前请安装 Node.js、Rust MSVC toolchain、Visual Studio Build Tools（含 Desktop development with C++、x64/x86 MSVC tools 和 Windows SDK），以及（按系统需要）WebView2 runtime。

```powershell
cd D:\zhifan\frontend
npm install
npm run tauri build -- --no-bundle
```

测试构建产物通常位于：

```text
frontend\src-tauri\target\release\zhifan-desktop.exe
```

Desktop 版会在窗口内展示启动器和主应用。它不会默认打开外部浏览器；生产构建使用 `frontend/dist`，不是 `http://127.0.0.1:5173`。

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

后端：

```powershell
cd D:\zhifan\backend
.\.venv\Scripts\python.exe -m pytest
```

前端：

```powershell
cd D:\zhifan\frontend
npm test
npm run lint
npm run build
```

Tauri：

```powershell
cd D:\zhifan\frontend
npm run tauri build -- --no-bundle
```

公开测试门禁见 [docs/TEST_GATE.md](docs/TEST_GATE.md)。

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
