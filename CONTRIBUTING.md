# Contributing to Zhifan

感谢你愿意参与知返。知返是一个本地优先的 AI 学习工作台，欢迎通过 Issue、Discussion 和 Pull Request 帮助我们改进产品、文档、测试和开发体验。

## 先讨论，再实现

提交较大的功能、架构调整或用户体验变化前，请先创建 Issue，说明问题、目标用户、预期行为和验证方式。维护者确认方向后再开始实现，可以减少无法合并的工作。

小型文档修正、可复现的缺陷修复和测试补充可以直接提交 Pull Request。

## 提交 Issue

请先搜索已有 Issue，并尽量提供：

- 知返版本或提交
- 操作系统和启动方式
- 最小复现步骤
- 期望行为与实际行为
- 相关日志和截图

请删除 API key、token、私人资料和其他敏感信息。安全问题请按照 [SECURITY.md](SECURITY.md) 处理。

## 提交 Pull Request

1. 从最新的 `main` 创建分支。
2. 在 PR 描述中关联 Issue，说明改动范围和未包含的内容。
3. 遵守 [AGENTS.md](AGENTS.md)、[架构合同](docs/ARCHITECTURE_CONTRACT.md) 和 [测试门禁](docs/TEST_GATE.md)。
4. 运行与改动范围对应的验证，并在 PR 中粘贴真实结果。
5. 保持一个 PR 只解决一个清晰的问题。
6. 等待 CI 和维护者审查，不要直接修改 `main`。

维护者可能要求先拆分 PR、补充测试或调整产品边界。提交 PR 不代表一定会合并。

## 代码与文档

- 产品事实以 `docs/` 中的权威文档为准。
- 页面和组件通过统一 client 访问业务数据。
- 读取路径不得写库。
- 需要模型的能力在无可用模型时必须明确失败。
- 新改动需要说明验证边界，未执行的桌面、Provider 或平台验收要标为 `NOT RUN`。

## 许可证与贡献

知返以 GNU Affero General Public License version 3 or later 发布。提交贡献前，请确认你有权提交这些内容。除非贡献中另有明确声明，贡献会在同一许可证下提供。
