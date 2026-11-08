# v0.2-alpha 发布准备与后续产品计划

> **历史快照（2026-11-06 退出当前执行入口）。** 当前产品与任务见 [PRD](PRD.md)、[路线图](ACTIVE_DEVELOPMENT_ROADMAP.md) 和 [文档索引](README.md)。下文的“当前”“下一步”仅属于原日期，不能用来禁止学习 Agent、恢复旧 alpha 发布或覆盖现行审查规则。原始问题与证据继续保留。

更新日期：2026-10-22。实现核对基线：`a827a59ad5f7c6e7d03cbe402d4bb71793d42606`。
本文把本轮产品讨论整理为可评审计划；产品行为以 [PRD](PRD.md) 为准，
实现与证据以 [Current Scope](CURRENT_PRODUCT_SCOPE.md) 为准，当前执行范围见
[路线图](ACTIVE_DEVELOPMENT_ROADMAP.md)。计划登记不等于实现、测试或发布通过。

## 1. 优先级与执行原则

- **A / alpha 发布准备**：对外提供 v0.2-alpha 候选包前完成或明确处置。A08/A09
  是既有 PRD 验收要求；A01–A07/A10 是本轮讨论的文档、可靠性和体验工作。
  A06 的最低恢复方案是建议发布门槛，须在发布判断中明确采纳或延期及理由。
- **B / 原型与持续验证**：可以单独评估，不自动成为 alpha 阻塞项。
- **C / 后续候选**：保留问题、最小范围和验证方式；不默认排进下一版本。
- 静态风险先验证；已确认且影响正确性、安全或数据完整性的问题按 TEST_GATE /
  GIT_WORKFLOW 处置。不要把“尚未实测”写成故障已经发生。
- 每项实施前记录负责人、候选 SHA、适用测试和证据位置；目前未分派负责人、
  未承诺工期。历史通过结果只在版本及影响范围适用时复用。
- 本轮只更新五份 Markdown 文档；无产品源码、依赖、数据库或发布元数据变更。

## 2. A：发布准备任务表

| ID | 任务与最低范围 | 依赖 | 验收 / 退出条件 | 当前状态 |
| --- | --- | --- | --- | --- |
| A01 | 同步 PRD、Current Scope、路线图及历史证据 | 无 | 已实现、已集成、候选验证、公开发布分别记录；旧阶段授权不再充当当前状态 | 文档更新待审 |
| A02 | 修正重处理删除历史的旧设计；确认实际历史保留 | A01 | 文档删除冲突指令；候选回归确认旧 Question / Attempt / Review / Snapshot 和自评可访问且未被改写 | 文档纠正待审；运行回归待执行 |
| A03 | 验证并修复静态资源路径边界 | A01 | 构建资源存在时，普通及编码路径变体不能越出静态目录；合法资源和 SPA 路由正常 | 静态风险，待复现及修复 |
| A04 | Desktop 后端身份与版本策略 | A01 | 正确服务可连接；错误身份、无效 JSON、超时有明确处理；版本采用阻断或仅诊断策略须明示；不终止未知进程 | PR #69 已有修复候选；Windows 验收与合并待收口 |
| A05 | 导入阻塞与读取量限制的最低修复 | A01 | 受控读取；同步解析不阻塞事件循环；代表性慢资料导入期间其他请求仍响应，失败可重试 | 静态缺口，待实施 / 测量 |
| A06 | 最低一致性备份与恢复方案 | A02 | SQLite、原文件及必要 revision sidecar 一致恢复；检查完整性和来源关系；失败不覆盖现有数据；普通备份默认排除密钥 | 建议门槛，方案待定 |
| A07 | 明确 AI 新生成、历史复用及重试合同 | A01 | 不把历史题称为新生成；失败与重试可理解；同一提交重试不重复保存；更换模型不改写旧生成身份 | 行为部分已有实现，文档与候选验证待收口 |
| A08 | 固定 12 个真实 AI 任务人工质量验收 | A02、A07；固定资产和候选版本 | 按 PRD 第 8 节覆盖四格式，逐题核验参考正确性与引用支撑；保留实际运行身份和输出 | 尚无本基线完整通过结论 |
| A09 | 完整 Windows 业务验收与发布判断 | A02–A05、A07、A08、A10；A06 处置 | 精确候选包上的两条主路径、升级/历史、重启退出及失败场景通过；适用完整 TEST_GATE 通过；形成 GO / NO-GO / DEFER | 部分历史原生证据已存在；完整 gate 待收口 |
| A10 | 简化启动界面与失败恢复 | A04；复用现有自动进入行为 | 正常启动自动进入；无 Key 可用；快速、较慢、失败及重试场景清楚；诊断信息可找；不引入额外等待 | 需求已登记，待实施 |

A05 不要求先建设完整后台任务系统。A06 可以先交付明确操作步骤或工具与恢复验证，
不要求完整备份管理页面。A10 恢复上次学习位置只有在状态确实可恢复时才展示；
保存阅读断点和草稿属于 C04，不是 A10 的隐藏前提。

A04 复用 [Issue #11](https://github.com/RedpoQ/zhifan-learning/issues/11) 与
[草稿 PR #69](https://github.com/RedpoQ/zhifan-learning/pull/69)：候选
`82e05a0a980f7fba661346a9f7003175180c5383` 已报告 Linux Rust 19 项测试和 Tauri 构建通过，
版本字段目前仅用于诊断；Windows 原生验收仍待收口，尚未合并。本轮未重跑该候选。
不得将主线缺口等同于没有开发进展，也不重复实现同一修复。

推荐顺序：A01/A02 文档对齐 → A03–A07 与 A10 的最小实现和适用工程检查 →
固定候选身份 → A08/A09 真实业务验收 → 单独发布决定。
缺资产、模型未实际调用或 Windows 流程未执行必须保留对应缺口。

## 3. B：评估与验证

| ID | 工作 | 最小产出 | 升级条件 / 边界 |
| --- | --- | --- | --- |
| B01 | 历史列表规模检查与分页优化 | 代表性数据量、机器环境、查询与页面耗时；优化时列表直接取摘要，详情按需加载 | 若支持规模下明显阻断使用则提前修；不凭静态 N+1 机制宣布已发生卡顿 |
| B02 | 小规模用户试用 | 首次完成阅读—回忆—核对的耗时、放弃位置、再次复习行为及用户反馈 | 衡量产品负担；不将完成率或使用时长当作学习效果 |
| B03 | 扩展 AI 样本与变更回归策略 | 错误类型清单；模型、Prompt、Parser 或组件改变时适用的回归集 | 12 题是首轮准入检查，不是普遍质量证明 |
| B04 | DSH 接入验证 | 固定 SDK/运行时版本，专属运行目录，一个只读学习工具；事件、取消、恢复、Windows 打包与退出清理记录 | 不修改学习数据；不成为核心启动依赖；验证后才决定 C02 |
| B05 | 交互式学习原型 | 以二次函数参数探索为首个候选，比较文字解释与交互解释的理解表现、耗时、成本和错误 | 与 DSH 独立；OpenUI 为候选；不默认扩为通用程序执行平台 |

## 4. C：后续候选与顺序建议

| ID | 候选 | 最小范围 / 验证重点 |
| --- | --- | --- |
| C01 | 旧工作台拆分 | 明确兼容入口职责，拆分状态与编排；仅在维护需要时做，避免为发布大重构 |
| C02 | 可替换 DSH Agent 插件 | 用户选定资料和时间预算 → 读取资料/历史 → 提出学习安排；由用户选择后进入已有流程 |
| C03 | Agent 定制 | 先开放角色、流程和允许工具组合；第三方可执行插件单独评估 |
| C04 | 断点续学 | 阅读位置、当前任务、未提交草稿；草稿与正式回答分离；revision 变化时保留原草稿并提示；验证恢复学习耗时 |
| C05 | 原文困惑标记 | 引用、revision、用户问题与原因；可暂存和回访；不自动变成系统 Weakness/Evidence |
| C06 | 对比辨析 | 同一资料内两个概念的成立条件、同例对比、边界案例和新辨析题；核验依据与概念准确性 |
| C07 | 渐进提示 | 独立引导练习模式，先用已核验提示；记录帮助程度；不把辅助完成当独立表现 |
| C08 | 错例修复 | 固定、已核验错误案例；用户定位、解释和修正；不能默认模型编造的错误一定成立 |
| C09 | 用户安排复习 | 复用现有手动复习，评估日期安排与发现入口；依据是用户选择而非推断掌握；不要求完整 FSRS |
| C10 | 可恢复后台任务 | 仅在实际长任务需要时引入取消、状态恢复和断点处理 |
| C11 | 完整 Goal / Policy 用户集成 | 继续 DEFER；不因 Agent 或生成 UI 引入完整学习决策平台 |

产品候选优先探索 C04、C05、C06；该顺序是建议，须先检查与已有能力的重合。
研究结论、工程假设与用户个人偏好分别标注。未定义的工期和投入不以低成本承诺代替评估。

## 5. DSH 技术选型边界

DSH 指 DeepSeek 官方 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)，
不是知返的学习数据模型。2026-10-22 阅读的官方 README 仍说明预览状态和兼容性变化。

候选结构：知返界面 → FastAPI Agent 适配层 → Python SDK / stdio JSON-RPC →
DSH 子进程 → 知返提供的学习工具 → 现有业务服务。
官方 [Python SDK](https://github.com/deepseek-ai/deepseek-harness/blob/master/python/sdk/README.md)
及 [运行时说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/python/sdk-runtime/README.md)
描述了子进程、显式 Harness home、会话恢复和 Windows x64 运行时；
这些文档能力不等于知返打包、性能或运行验证通过。

约束：

- 知返持有业务任务身份、原始回答、revision、快照、自评及 Evidence 边界；
  DSH 会话日志不是学习事实库。
- 工具读写经过现有业务服务和范围/版本/幂等校验；不把数据库直接开放给插件。
- 使用专属 home、工作区和固定版本；按需加载，Agent 故障不阻断基础学习。
- 运行超时、取消、预算、重试和退出清理由适配层明确管理。
- 子进程不等于文件权限沙箱。首期只加载经过评审的组合；
  第三方代码扩展另行定义执行权限及隔离。官方限制见
  [SAFETY.md](https://github.com/deepseek-ai/deepseek-harness/blob/master/SAFETY.md)。
- 原型选型须记录实际版本/commit、许可与依赖分发成本、Windows 实测和失败处理；
  不默认新增正式依赖，不假设 SDK 名称或接口永远稳定。

## 6. 交互式理解的技术候选

产品合同见 PRD 第 15 节。当前更贴近聊天内组件组合的候选是
[thesysdev/openui](https://github.com/thesysdev/openui)；其
[生成 UI 文档](https://github.com/thesysdev/openui/blob/main/docs/content/docs/agent/core-concepts/generative-ui.mdx)
说明模型组合应用定义的组件，交互可本地更新或继续对话。
同名 [wandb/openui](https://github.com/wandb/openui) 偏向 UI 生成/预览开发工具，不能混为同一方案。

首期采用受约束的组件配置：模型选择场景和组织解释，组件负责确定性计算、
参数范围、单位和交互。是否采用 OpenUI 须通过 B05；框架不自动提供物理/数学正确性。
不将任意生成 JavaScript、通用脚本执行或特定模型作为初期必需条件。

保存演示定义、组件版本、关键参数及相关资料 revision；版本不可用时明确提示，
不能用最新演示悄悄覆盖历史。交互失败提供文字/静态替代，关键操作无需重复模型调用。
组件渲染、表达式与动作均须经过约束和校验，不能由生成内容直接获得文件或数据库访问权。

## 7. 评审与状态维护

GitHub 执行入口为 [总计划 Issue #84](https://github.com/RedpoQ/zhifan-learning/issues/84)，
其中维护顺序、依赖和当前状态；具体解决方案与验收清单在以下 Issue：

| 任务 | GitHub |
| --- | --- |
| A01/A02 文档与历史保留 | [#71](https://github.com/RedpoQ/zhifan-learning/issues/71) |
| A03 静态路径边界 | [#72](https://github.com/RedpoQ/zhifan-learning/issues/72) |
| A04 后端身份 | [#11](https://github.com/RedpoQ/zhifan-learning/issues/11)，已有 PR #69 |
| A05 导入响应与限制 | [#73](https://github.com/RedpoQ/zhifan-learning/issues/73) |
| A06 备份恢复 | [#12](https://github.com/RedpoQ/zhifan-learning/issues/12) |
| A07 AI 生命周期 | [#74](https://github.com/RedpoQ/zhifan-learning/issues/74) |
| A08 真实 AI 验收 | [#75](https://github.com/RedpoQ/zhifan-learning/issues/75) |
| A09 Windows 与发布判断 | [#76](https://github.com/RedpoQ/zhifan-learning/issues/76) |
| A10 启动体验 | [#77](https://github.com/RedpoQ/zhifan-learning/issues/77) |
| B01 历史规模 | [#78](https://github.com/RedpoQ/zhifan-learning/issues/78) |
| B02 用户观察 | [#79](https://github.com/RedpoQ/zhifan-learning/issues/79) |
| B03 AI 回归策略 | [#80](https://github.com/RedpoQ/zhifan-learning/issues/80) |
| B04 DSH 原型 | [#81](https://github.com/RedpoQ/zhifan-learning/issues/81) |
| B05 交互理解 / OpenUI | [#82](https://github.com/RedpoQ/zhifan-learning/issues/82) |
| C01–C11 后续候选 | [#83](https://github.com/RedpoQ/zhifan-learning/issues/83) |

A01/A02 的文档部分可在本次文档 PR 中收口；其他代码、原型和运行验收尚未执行。
评审时检查：任务范围是否与 PRD 一致、A06 门槛处置、候选功能是否混入 alpha、
真实 Provider 与 Windows 证据是否属于同一候选且覆盖相应场景。
状态变更记录具体证据位置，不仅填写“完成”。

本轮不合并、不发布、不调用付费模型；下一步代码任务按本计划拆分范围，
遵守 [TEST_GATE](TEST_GATE.md) 与 [Git Workflow](GIT_WORKFLOW.md)。
