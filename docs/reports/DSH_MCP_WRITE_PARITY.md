# DSH 工件与笔记能力对齐

[#200](https://github.com/RedpoQ/zhifan-learning/issues/200) 复用 [#198](https://github.com/RedpoQ/zhifan-learning/issues/198) 的每 run MCP 通道。DSH 继续调度工具。Native 与 DSH 共用 `ActionDispatcher` 的工件事务和笔记确认入口。

- `artifact.create` 接收相同的 OpenUI 组件规则和兼容参数。产品在一次事务内提交工件、幂等回执和 `artifact_ready` 事件。
- `note.create` 与 `note.patch` 先记录提案。用户提供匹配的 run 与对话才能确认。更新目标必须匹配预览的笔记和修订，并在提交时重新检查修订。
- Cordis 在一次 run 内识别重复的 MCP 模型调用 ID。相同输入复用原结果，输入变更时拒绝。MCP stdio 请求也有独立的写入回执键。
- 没有授权材料时不列出 `document.read_unit`。现有 Native 开关可继续验证同一工作流。

## 真实运行

锁定版 DSH `0.2.1-rc.5` 在仅有回环的网络命名空间中调用本地 fake Provider。测试使用合成内容和独立 SQLite 库。

| 场景 | 观测 |
| --- | --- |
| 工件创建 | 工具名和 OpenUI 指引进入实际模型请求。第二条请求收到已提交工件的 ID，产品收到一次 `artifact_ready`。 |
| 工件重复调用 | 两个相同模型调用 ID 得到同一个工件结果。DSH 的 Messages 请求拒绝重复 ID，run 产生一个失败终态，已提交工件保留。 |
| 笔记创建和更新 | 确认前初始数据保持原样，确认后保存新笔记或写入预期修订。 |
| 拒绝、取消、更新冲突 | 拒绝和取消都保留原笔记。更新冲突保留学习者的新修订。各 run 只产生一个终态。 |

复跑使用 [MCP 集成报告的命令](DSH_MCP_DOMAIN_TOOLS_INTEGRATION.md#复跑)，测试入口为 `tests/test_dsh_learning_profile_experiment.py`。

Windows 正式分发验收与真实模型质量测试另行验证。移除 Native 与 `activate_skill` 以正式分发验收通过为前提。
