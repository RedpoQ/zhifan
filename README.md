<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="design/brand/zhifan-banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="design/brand/zhifan-banner-light.svg" />
    <img alt="知返 Zhifan" src="design/brand/zhifan-banner-light.svg" width="720" />
  </picture>
</p>

<h1 align="center">知返 Zhifan</h1>

<p align="center">
  把一份资料变成今天可以完成的学习任务。
</p>

<p align="center">
  <a href="https://github.com/RedpoQ/zhifan/releases/tag/v0.1-alpha">下载 Windows 版</a> ·
  <a href="https://zhifan.redpoq.de5.net">产品网站</a> ·
  <a href="https://github.com/RedpoQ/zhifan/issues">反馈问题</a> ·
  <a href="CONTRIBUTING.md">参与贡献</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-blue.svg" alt="AGPL-3.0-or-later license" /></a>
  <a href="https://github.com/RedpoQ/zhifan/releases"><img src="https://img.shields.io/github/v/release/RedpoQ/zhifan?include_prereleases&label=release" alt="Latest release" /></a>
  <a href="https://github.com/RedpoQ/zhifan/issues"><img src="https://img.shields.io/github/issues/RedpoQ/zhifan" alt="Open issues" /></a>
</p>

知返是一个本地优先的 AI 学习工作台。你先阅读和尝试，再根据卡点获得讲解、练习和后续复习。资料、笔记和学习进度默认保存在自己的电脑上。

> 当前版本处于 early alpha。界面、数据格式和桌面体验仍在持续开发。

### 今天学习台

<p align="center">
  <img src="docs/evidence/learning-ui-desktop/01-workspace.png" alt="知返今天学习台" width="760" />
</p>

## 你可以用知返做什么

- 导入 PDF、DOCX、PPTX 或 Markdown 资料
- 阅读资料，并从资料建立学习单元
- 从一个问题或一份资料开始学习
- 先写下自己的理解，再查看讲解和反馈
- 记录笔记、学习历史和需要回看的内容
- 根据已有学习记录安排后续复习

### 学习地图预览

下面两张图来自仓库中的产品设计资产，用来说明目标交互。当前 alpha 版本的实际界面以发布包和主线代码为准。

<p align="center">
  <img src="docs/design-assets/learning-map/p1-path-view/01-structure-view/screen.png" alt="知返学习地图预览" width="760" />
</p>

## 一次学习会怎样进行

1. 导入一份资料，或输入一个想弄懂的问题。
2. 阅读资料，查看学习地图和当前单元。
3. 先写下自己的理解，保留一次真实尝试。
4. 使用 AI 讲解、练习和反馈处理卡点。
5. 之后回到复习队列，继续巩固薄弱内容。

### 学习工作台预览

<p align="center">
  <img src="docs/design-assets/study-workbench/p1-active-learning-flow/01-answering-state/screen.png" alt="知返学习工作台预览" width="760" />
</p>

## 下载并开始

### Windows x64 便携版

当前唯一公开 Release 是 [`v0.1-alpha`](https://github.com/RedpoQ/zhifan/releases/tag/v0.1-alpha)。它包含一个 Windows x64 便携包：

[下载 `zhifan-v0.1-alpha-windows-x64-portable.zip`](https://github.com/RedpoQ/zhifan/releases/download/v0.1-alpha/zhifan-v0.1-alpha-windows-x64-portable.zip)

1. 下载并解压 zip 文件。
2. 运行 `zhifan-desktop.exe`。
3. 在「资料」中导入一份 PDF、DOCX、PPTX 或 Markdown 文件。
4. 用仓库里的 [active-recall-mini.md](docs/examples/active-recall-mini.md) 先试一次。

这个安装包早于当前主线源码。它是早期 alpha 构建，没有 Linux 或 macOS 安装包，也没有安装器。Windows 可能显示 SmartScreen 未知发布者提示，因为当前安装包没有代码签名。

### 从源码运行

源码运行适合开发和体验当前主线。需要 Python 3.12、Node.js 24。桌面窗口开发还需要 Go 1.27.3、GTK 4 和 WebKitGTK 6。

```bash
git clone https://github.com/RedpoQ/zhifan.git
cd zhifan
```

然后按 [开发环境](docs/DEVELOPMENT_ENVIRONMENT.md) 设置 `backend/.venv`，启动后端和前端：

```bash
bash scripts/dev-backend.sh
cd frontend && npm run dev
```

浏览器开发地址默认是 `http://127.0.0.1:5173`。Linux 桌面开发窗口可以运行：

```bash
cd desktop && ZHIFAN_HOST_MODE=dev go tool mygo dev
```

## 模型配置

资料导入、解析、阅读、笔记、历史和复习调度不调用模型。

题目生成、AI 学习任务、资料问答、讲解和反馈需要可用模型。打开「设置 → AI 与模型」，添加并选中一个提供商，然后进行连接测试。

知返支持 OpenAI-compatible 端点、本地模型和多个远程 Provider。没有可用模型时，模型能力会明确失败，并引导你去设置页面。知返不会伪造题目、反馈或学习结论。

## 隐私与数据

- 默认没有账号、云同步或多人协作。
- SQLite、全文索引、原始资料和学习记录默认保存在本机。
- 使用远程模型时，执行该功能所需的输入和资料片段可能发送给你配置的模型服务商。
- 不需要模型的功能不会发送学习内容。
- API key、私人资料和日志不会进入公开仓库。
- 提交 Issue 前，请删除 API key、token、密码、私人资料全文和未脱敏日志。

详细说明见 [SECURITY.md](SECURITY.md) 和 [开发环境](docs/DEVELOPMENT_ENVIRONMENT.md)。

## 当前限制

- 知返仍处于 early alpha，接口和数据格式可能变化。
- Windows 便携版早于当前主线源码，不能代表当前全部功能。
- 复杂 PDF、扫描件和复杂 DOCX/PPTX 的解析质量仍在改进。
- AI 生成质量和长期学习效果还没有完成全面的真实用户验收。
- macOS 没有构建和验收记录。
- 账号、云同步、团队协作和学校管理后台不在当前产品范围内。

当前实现范围和验证边界见 [CURRENT_PRODUCT_SCOPE.md](docs/CURRENT_PRODUCT_SCOPE.md)。

## 参与贡献

知返采用 [GNU Affero General Public License version 3 or later](LICENSE) 发布，欢迎提交 Issue、文档修正、测试改进和 Pull Request。

- 先查看已有 [Issues](https://github.com/RedpoQ/zhifan/issues)。
- 较大的功能、架构调整或交互变化，请先开 Issue 讨论目标和验证方式。
- 提交 Bug 时提供版本、系统、启动方式、复现步骤、期望行为和实际行为。
- 提交 PR 时说明改动范围、验证命令和未覆盖的平台。
- 不要在公开内容中提交密钥、私人学习资料或未脱敏日志。

详细规则见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 开发者入口

| 你要了解的内容 | 文档 |
|---|---|
| 产品定义和边界 | [PRODUCT_DEFINITION.md](docs/PRODUCT_DEFINITION.md) |
| 当前实现和缺口 | [CURRENT_PRODUCT_SCOPE.md](docs/CURRENT_PRODUCT_SCOPE.md) |
| 开发环境 | [DEVELOPMENT_ENVIRONMENT.md](docs/DEVELOPMENT_ENVIRONMENT.md) |
| 架构所有权 | [ARCHITECTURE_CONTRACT.md](docs/ARCHITECTURE_CONTRACT.md) |
| 测试和验证门禁 | [TEST_GATE.md](docs/TEST_GATE.md) |
| 分支、worktree 和 PR 流程 | [GIT_WORKFLOW.md](docs/GIT_WORKFLOW.md) |
| 文档地图 | [docs/README.md](docs/README.md) |

## 技术栈

- React、TypeScript、Vite
- FastAPI、SQLite、FTS5
- Go、MyGo、WebKitGTK 或 Windows WebView2

正式桌面业务通过 Go/MyGo 宿主和本地 Python worker 通信。浏览器开发使用同一套业务 client 连接 FastAPI。

## 许可证

知返采用 GNU Affero General Public License version 3 or later。完整条款见 [LICENSE](LICENSE)。第三方依赖、字体、图标和示例资料沿用各自许可证。
