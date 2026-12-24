<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="design/brand/zhifan-banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="design/brand/zhifan-banner-light.svg" />
    <img alt="Zhifan 知返" src="design/brand/zhifan-banner-light.svg" width="100%" />
  </picture>
</p>

# 知返 / Zhifan Learning

[![License: AGPL v3+](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue.svg)](LICENSE)
[![Issues](https://img.shields.io/github/issues/RedpoQ/zhifan-learning)](https://github.com/RedpoQ/zhifan-learning/issues)

知返是 AI 原生、本地优先、以统一学习 Agent 为核心的个人学习工作台。目标是让用户在软件内理解、练习、修正和复习，并把产品外的必要学习记录接回来，帮助下一次继续。

目标产品支持从问题、目标、资料或笔记开始，先学习，再逐步规划。Agent 与直接操作界面共享目标、内容和活动。完整范围见 [PRD](docs/PRD.md)，其中的目标能力不表示当前代码已交付。

产品边界：不做通用 RAG 聊天、云协作/账号同步、通用 Agent 平台或需云后端的题库产品；扩大范围需要明确的产品决定（[PRODUCT_CHARTER](docs/PRODUCT_CHARTER.md) §8）。

## 开源与协作

知返按 [GNU Affero General Public License version 3 or later](LICENSE) 发布。欢迎提交 Issue、Discussion 和 Pull Request，参与代码、文档、测试和产品反馈。提交较大的功能或架构调整前，请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 并在 Issue 中讨论方案。

知返当前处于持续开发阶段。已实现范围、已知缺口和未验收平台见 [CURRENT_PRODUCT_SCOPE](docs/CURRENT_PRODUCT_SCOPE.md)。安全问题请阅读 [SECURITY.md](SECURITY.md)，不要在公开内容中提交凭据或私人学习资料。



| 项目 | 事实 |
| --- | --- |
| Desktop 通信 | React/`desktop-api.ts` → 生成的 `desktop-client` → `window.mygo.call("Desktop.*")` → Go/MyGo 宿主（`desktop/`）→ stdio NDJSON → Python worker → FastAPI；正式业务不依赖本地 HTTP 监听 |
| 技术栈 | React + TypeScript + Vite（前端）/ FastAPI + SQLite（后端）/ Go + MyGo（桌面宿主，`desktop/`）；Python 版本固定见 `backend/.python-version` |
| 浏览器开发 | React 通过同一业务 client 的 HTTP Transport 使用 FastAPI |
| 本地与模型 | 数据默认本地保存；使用远程模型时会发送该功能所需内容。资料、阅读、笔记、历史与复习调度不调用模型；需要模型的能力在无可用模型时明确失败，keyless Provider 属于合法模型配置（[PRODUCT_DEFINITION](docs/PRODUCT_DEFINITION.md) `DEF-07`） |

当前实现、未验收项与限制见 [CURRENT_PRODUCT_SCOPE](docs/CURRENT_PRODUCT_SCOPE.md)。实时任务状态见 GitHub Issue/PR 与 Herdr task board；代码事实见 Git。
代码版本号不等于公开发布。

## 开发入口

先读 [文档地图](docs/README.md) 定位要看的文件；Coding Agent 从 [AGENTS.md](AGENTS.md) 开工。

- [产品目的](docs/PRODUCT_CHARTER.md) / [产品行为与验收](docs/PRD.md) / [UX 基线与未决项](docs/UX_BASELINE.md)
- [当前开发路线](docs/ACTIVE_DEVELOPMENT_ROADMAP.md) / [架构所有权](docs/ARCHITECTURE_CONTRACT.md)
- [环境与运行](docs/DEVELOPMENT_ENVIRONMENT.md) / [检查与验收](docs/TEST_GATE.md) / [审查](docs/REVIEW_POLICY.md)
- [Git 工作流](docs/GIT_WORKFLOW.md) / [历史决策](docs/DECISIONS.md)

环境与验证命令见 [DEVELOPMENT_ENVIRONMENT](docs/DEVELOPMENT_ENVIRONMENT.md) 和 [TEST_GATE](docs/TEST_GATE.md)。

## 代码入口

| 区域 | 职责 |
| --- | --- |
| backend/app/api/ | 协议、参数与错误映射 |
| backend/app/services/ | 学习、资料、任务和配置的应用服务 |
| backend/app/storage/ | SQLite、来源快照与存储原语 |
| backend/app/ipc_worker.py | Desktop IPC 到 ASGI 的传输适配 |
| frontend/src/lib/api.ts | 前端业务函数 |
| frontend/src/lib/transport.ts | HTTP/IPC 选择与请求传输 |
| frontend/src/lib/desktop-api.ts | 宿主绑定适配、IPC 与生命周期边界 |
| desktop/ | Go/MyGo 宿主：窗口、进程、请求关联与传输边界 |
| docs/ | 产品、现状、合同与历史 |

## 数据与反馈

Desktop 普通配置与凭据分离；Windows 使用 DPAPI，其他平台使用受限权限文件，不把后者称为加密。密钥不进入普通配置、学习内容或普通导出；具体行为见实现事实与相关合同。

[原创示例](docs/examples)可用于资料路径。报告问题时给出候选版本、系统、启动方式、操作、期望与实际结果，移除 Key、私人内容及认证信息。
