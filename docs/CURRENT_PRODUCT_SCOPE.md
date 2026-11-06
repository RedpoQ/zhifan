# 知返当前实现与验证事实

更新：2026-11-06；静态源码基线：`main@0e24bb01d10f9db7f4e0b8205212460a49b16b1c`。
本文件只记录该基线事实；目标产品看 [PRD](PRD.md)，执行入口看 [路线图](ACTIVE_DEVELOPMENT_ROADMAP.md)。

## 1. 核对边界

本轮读取 GitHub 主线目录、路由、Transport、Rust 生命周期、Python worker、配置/凭据与既有合同，并核对全部 454 条主线可达提交、90 个分支及开放 PR。
没有运行应用、真实模型、数据库迁移、构建或 Windows 包；没有读取其他机器的未提交工作。

IMPLEMENTED 表示源码存在；INTEGRATED 表示正式调用链静态接通；两者均不等于本轮运行通过。
历史测试只在原候选与场景内有效。新产品 PRD 不作为实现证据。

## 2. 当前架构事实

- 浏览器开发：React → `src/lib/api.ts` → `transport.ts` 的 HTTP 分支 → FastAPI。
- 正式 Desktop 业务：React → api/Transport → `desktop-api.ts` → Tauri/Rust → stdio NDJSON → Python worker → ASGITransport → FastAPI。
- 正式桌面业务不依赖 uvicorn 或固定业务 TCP 端口；Vite、HTTP 开发与验收端口属于各自环境。
- Rust 负责进程、请求关联和协议传输；业务与 SQLite/文件仍由 Python 核心处理。
- 配置与凭据分开；Windows 凭据使用 DPAPI，其他平台为受限权限独立文件，不声称等价加密。普通配置不保存明文 Key。
- Transport 已有 signal/timeout 和 IPC cancel 路径；页面是否传 signal、后端取消后的业务原子性仍需逐用例核验。

依据：[Transport](../frontend/src/lib/transport.ts)、[desktop-api](../frontend/src/lib/desktop-api.ts)、[配置 client](../frontend/src/lib/desktop-config-api.ts)、[Rust](../frontend/src-tauri/src/lib.rs)、[worker](../backend/app/ipc_worker.py)、[secret store](../backend/app/services/secret_store.py)、[IPC 合同](DESKTOP_IPC_PROTOCOL.md)。

## 3. 产品能力矩阵

| 能力 | 主线静态事实 | 未完成/未验证边界 |
| --- | --- | --- |
| 资料导入、阅读、回忆、自评、历史与再次复习 | 已有资料主路径与正式路由；PDF/DOCX/Markdown/PPTX 基础路径已有代码 | 复杂版面、扫描内容、语义质量和当前 Windows 完整业务验收未在本轮执行 |
| Goal/Objective/Evidence/Policy/Action Session | 内部服务与技术合同存在 | 不等于统一学习 Agent、多目标计划或完整产品入口已交付 |
| Transport 与 IPC | 已合入 main；不是“下一阶段才迁移” | 新能力仍须验证两种传输与失败路径；代码存在不等于当前包已验收 |
| 凭据隔离 | DPAPI/独立 secret store 已存在 | 不等于完整安全评估，不能改回普通配置或日志 |
| 首页与导航 | 浏览器根路由仍是 UploadPage；Desktop 经 DesktopPage 进入；资料/阅读/回忆/历史/旧训练/复习/设置路由保留 | 概览/目标/学习/独立笔记/复习的新导航与工作区不是当前路由事实 |
| 启动界面 | 主线仍保留启动面板及诊断控制 | 用户已决定移除独立启动台，必要诊断移设置；文档整理不代表 UI 已改 |
| 统一 Agent、无资料教学、OpenUI、独立笔记 | PRD/UX 的目标与待验证范围 | 本轮未核对到完整正式用户闭环，不能宣传已完成 |
| 模型配置 | 已有配置、连接测试及 OpenAI-compatible 适配 | 多配置、所有网关、订阅额度统计和教学质量须各自验证 |

依据：[实际路由](../frontend/src/routes/index.tsx)、[API 注册](../backend/app/api/router.py)、[前端业务入口](../frontend/src/lib/api.ts)及对应服务。API endpoint 存在不等于产品 UI 已接入。

## 4. 验证与发布

- 历史 PR #55、#67、#68 以及 R1/IPC 报告保留各自的提交、平台与结果，不改写为本轮 PASS。
- 本轮只做主线产品/文档治理；静态核对、文档检查和独立审查单独记录。
- 2026-11-06 查询本仓库 GitHub Releases 返回空列表。这不证明其他分发渠道不存在安装包；旧 README 的“当前公开可下载 v0.1-alpha”缺本轮可核实资产，不继续写成事实。
- 源码版本标签、提交、打包产物、公开发布是不同状态；本轮不修改版本号，不宣布产品可发布。
- 完整发布仍遵守 [TEST_GATE](TEST_GATE.md) 和 [GIT_WORKFLOW](GIT_WORKFLOW.md)。

## 5. 仍需处理的事项

| 项目 | 状态与处置 |
| --- | --- |
| R1-005 ReviewTask 双形状 | 保留原 BLOCKED 语义；新复习入口不能用假资料/空字段悄悄统一 |
| R1-014 failed 资料是否接管会话 | 保留原 BLOCKED；布局设计或市场建议不能替代产品决定 |
| 一致性备份、历史规模与解析风险 | 旧报告是问题来源，实施前对当前候选复现和界定影响 |
| 旧 HTTP 启动/身份修复候选 | 与已落地主线 IPC 重新比较，不能整条合入过时启动逻辑 |
| 用户本机工作与未推送更新 | 本轮未访问；后续开工先核对实际 worktree，不覆盖未知改动 |

2026-10-22 的完整旧快照可从 [固定历史版本](https://github.com/RedpoQ/zhifan-learning/blob/0e24bb01d10f9db7f4e0b8205212460a49b16b1c/docs/CURRENT_PRODUCT_SCOPE.md) 查询。它不再覆盖本文件的当前事实。
