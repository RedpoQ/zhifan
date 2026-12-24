# 知返 / Zhifan

![license: FSL-1.1-ALv2](https://img.shields.io/badge/license-FSL--1.1--ALv2-orange)
![status: alpha](https://img.shields.io/badge/status-early%20alpha-yellow)
![platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-blue)

**知返是本地优先的 AI 学习 Agent 工作台：不替你答，先让你试一步，再按卡点讲解、隔天提醒复习；资料、笔记和进度默认留在自己电脑上。**

[官网](https://zhifan.redpoq.de5.net) · [下载 v0.1-alpha](https://github.com/RedpoQ/zhifan/releases/tag/v0.1-alpha) · [反馈问题](https://github.com/RedpoQ/zhifan/issues) · [已知限制](docs/KNOWN_LIMITATIONS.md) · [隐私说明](docs/PRIVACY.md)

## 现在能做什么

- 导入 PDF / Markdown / PPTX / DOCX，理出学习地图
- 不填 Key 也能用：阅读、笔记、自测练习、复习调度
- 接 OpenAI 兼容 API Key 或本机 Ollama / LM Studio 后：Agent 出题、点评、图解
- Windows 64 位便携包，解压即用，不装 Python 或 Node

## 30 秒上手

1. 到 [v0.1-alpha Release](https://github.com/RedpoQ/zhifan/releases/tag/v0.1-alpha) 的 Assets 下载 `zhifan-v0.1-alpha-windows-x64-portable.zip`。
2. 校验 SHA256：`3934AA3464C115B99F322A86AE636E4DA3C5B06BDFD6C297A554AF887A12C7AA`，不一致不要运行。
3. 解压，运行 `zhifan-desktop.exe`。
4. 用官网首页的 1 页样例《沉没成本与机会成本》先试一轮，不用先找自己的书。

Windows Defender 或 SmartScreen 会提示「未知发布者」，因为当前安装包还没有代码签名。点「更多信息 → 仍要运行」；如果校验值对不上，不要运行。

## 现状与边界（不夸大）

- 早期 alpha，仅支持 Windows 64 位，UI 和交互仍在打磨。
- 官网展示的新版工作台、多轮陪学和按需互动图解还在内测，不都在 v0.1-alpha 里。
- 文档解析、题目质量可能不稳定，长文档与复杂 DOCX/PPTX 较慢。
- 不做通用 RAG 聊天、云协作 / 账号同步、通用 Agent 平台或云题库。
- 详见 [Known Limitations](docs/KNOWN_LIMITATIONS.md) 与 [Privacy](docs/PRIVACY.md)。

## 反馈与贡献

- 提 issue 前先搜重复项；缺陷报告 / 桌面启动 / 导入与学习地图 / 功能建议四类模板见 [Issues](https://github.com/RedpoQ/zhifan/issues/new/choose)。
- 不要粘贴 API Key、Token、私人资料全文；截图和日志先脱敏。
- 贡献流程与 PR 要求见 [CONTRIBUTING.md](CONTRIBUTING.md)。
- 第一次贡献可先看 `good first issue` 标签；维护者按标签分诊，详见 CONTRIBUTING.md。

## 仓库关系

- 本仓库是知返的公开开发仓：Issue、Release 都在这里，源码正在迁入本仓库。
- 官网：<https://zhifan.redpoq.de5.net>
- 源码迁入完成前，当前版本以下载的 Release 为准。

## 许可证

本项目按 **Functional Source License 1.1（FSL-1.1-ALv2）** 发布，不是 OSI 开源许可证：

- 可以读、修改、fork、自用、非竞争性商用。
- 不能拿它做替代本产品的商业产品或服务。
- 每个版本发布满两年后转为 Apache-2.0。

完整条款见 [LICENSE](LICENSE)；第三方依赖、字体、图标与示例资料沿用各自许可证。
