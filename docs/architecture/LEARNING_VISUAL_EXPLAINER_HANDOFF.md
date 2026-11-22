# 学习校验图解交接

> **状态：`ARCHIVED`（2026-11-22）。** 2026-11-18 的工作区快照与设计讨论记录，不是当前契约；
> 图解/工件的当前实现事实见 [CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md) §6.2，
> 生成式预览边界见 [EXPLAINER_HTML_EXPORT](../EXPLAINER_HTML_EXPORT.md)。

2026-11-18 · `feat/diagnostic-tutor-loop` 工作区快照。本文记录本轮设计讨论、已有接线与建议验收。线程存储、HTTP、桌面 IPC 和版本契约见 [学习线程 V1 技术交接](STUDY_THREAD_V1_HANDOFF.md)。接手前先核对分支上的本地改动。

## 学员收到什么

校验反馈先让学员看清本次作答，必要时再提供一张图解。图解按四步组织。先展示原答、判定和提示使用情况，再定位第一个可指出的推理断点。用一个只改变单项条件的反例说明边界，最后给一道迁移题。参考解默认收起。模型推测的错因标为待确认。缺少适用判定标准时，显示「未自动判定」。

| 学习任务 | 呈现方式 |
| --- | --- |
| 查定义、日期或一个公式 | 在教练栏直接回答。 |
| 理解数学关系、电子信息或系统架构 | 用步骤、对照或图形呈现关系。参数会改变结果时，先请学员预测，再用控件改变参数。 |
| 理清历史顺序 | 按日期组织时间线，并关联来源。 |
| 辨析历史解释 | 并排呈现史料、语境和各自支持的主张。请学员用具体证据为自己的解释辩护。 |

子网掩码样例用同一对 IP `192.168.1.20`、`192.168.2.50` 对照 `/24` 和 `/22`。前者对应 `192.168.1.0` 与 `192.168.2.0`，后者都对应 `192.168.0.0`。迁移题改用 `/26`，请学员先算 `192.168.1.62`、`192.168.1.65` 各自的网络地址，再展开参考解。

## Skill、OpenUI 与文件格式

| 名称 | 职责 | 当前状态 |
| --- | --- | --- |
| `karpathy-visual-explainer` | 定义图解何时使用，以及怎样组织原答、断点、反例和自检。 | 用户级 skill，**不在本仓库**（只读参考）。本轮补充「用于作答校验后的反馈」。运行时能否读取并应用该文件尚未验证。 |
| OpenUI | 知返工作区内的互动卡。适合对照、步骤、提示、参数示意、短答和选择题。 | 自研白名单 catalog，通过 `artifact.create` 创建并以 `artifact_ready` 通知宿主。现有滑块更新局部值并可显示示例。联动函数图和历史时间线需要另行设计。 |
| HTML | 自包含的浏览器阅读页，可分享或离线复盘。可以用原生折叠区展示参考解。 | 线程页已有模板导出。模板能接收校验快照，但下载入口当前只传线程 bundle。 |
| SVG | 矢量图形，适合框图、电路、时间线和函数曲线。可单独导出，也可嵌入 HTML。 | 候选格式。优先由应用用可信模板根据节点、连线或数值生成。 |
| CSV | 可用表格工具打开的数据文件，适合实验读数、事件清单和记录导出。 | 候选格式。图形与交互由消费这些数据的视图提供。 |
| Markdown / JSON | Markdown 适合用户继续编辑的笔记。JSON 适合应用传递步骤、对照、题面、来源和记录引用。 | 复用已有 Note 与 Artifact 契约。校验反馈的共享投影是后续设计。 |

工作台渲染已校验的组件属性。HTML 导出使用应用模板并转义学员和模型文本。可打印图形先用应用生成的静态 SVG。答案、正式判定和提示事实由已有作答服务提供。来源或判定数据缺失时，保留真实的缺失状态。学习图解 skill 本身是个人资产（不入库），它的产品相关约束只以编译后的契约存在：`backend/app/services/agent/prompt.py` 的提示词常量与前端组件白名单。

`answer-me-with-html` 是本轮会话使用的独立制页工具。它生成产品讨论页和样例页。知返产品内的下载由 `visual-explainer-html.ts` 负责。用户明确请求 HTML 时，再调用会话 skill。WSL 下把生成页复制到 Windows「下载」文件夹，并用默认浏览器打开。该偏好已记录在本机 skill 文件。

## 当前接线与缺口

| 路径 | 当前分支 |
| --- | --- |
| 全局 AI 栏 → 中央工作区 | 生成 Artifact 后显示「在工作区打开诊断卡」，点击进入 `/learning` 的 OpenUI 标签。会话 store 也会在收到 `artifact_ready` 时注册该标签。 |
| 学习线程页 | 线程路由隐藏全局 AI 栏。页内左半在教练和原文之间切换，右半是作品草稿、学习经过与独立检验。教练的「生成 OpenUI 图解卡」目前把卡片嵌在教练区。 |
| 作答 → 校验 → 导出 | 线程校验区、OpenUI 卡片与 HTML 导出读同一份作答快照（`bundle.latestSubmission` / `GET …/challenges/{promptId}`）。导出调用 `buildStudyThreadExplainerHtml(bundle, snapshot)`，含题面、原答、作答前提示事实、`not_judged` 判定与仅属于该作答的模型点评；点评失败时仍导出已保存作答，并在页面写「暂无模型点评」。 |
| 复习与跨天恢复 | Review API 提供会话与排期。线程后端已注册 `/api/study-threads`（迁移 0020 + 前向 0021），Agent 服务端上下文消费 `studyThreadId` 并校验 run stamp。重启恢复走真实 HTTP 与桌面 IPC：`backend/tests/test_ipc_worker.py` 在同一临时库上建线程、追加经过、提交作答并校验重放。 |

源码入口见 [全局 AI 栏](../../frontend/src/components/layout/AgentDock.tsx)、[线程页](../../frontend/src/pages/StudyThreadPage.tsx)、[线程教练](../../frontend/src/components/study-thread/ThreadCoachPane.tsx)、[校验区](../../frontend/src/components/study-thread/ThreadChallengeSection.tsx)、[HTML 模板](../../frontend/src/lib/study-thread/visual-explainer-html.ts) 和 [OpenUI catalog](../../frontend/src/lib/workspace/openui/catalog.ts)。

## 已实装的接线（本轮）

- 一份作答快照：`submit` 回执、`GET /api/study-threads/{id}/challenges/{promptId}` 与 `bundle.latestSubmission` 由同一个服务端投影生成；前端 `snapshotFromSaved` 把它变成校验区/图解区/HTML 导出共用的 `ChallengeSnapshot`，`isModelFeedback` 保证点评只贴在自己的作答上（HTML 导出也用同一条守卫）。
- 子网样例：`/24` 判断题随题面显示对照卡与 `/26` 迁移入口；`/26` 的参考解只在**该题已交卷**后进入 DOM。演示用的判定标准版本见 `backend/tests/test_study_thread_subnet_acceptance.py`：Markdown 手动题保存原话并返回 `not_judged`；绑定 `practiceChoice` 的选择题由已冻结选项集判定 `app_judged`（测试内禁用模型，证明正式判定不经过模型），卡片绑定不含正确 key。
- 三栏工作室：左栏「正在做的事」、中栏四舞台（原文 / 草稿与经过 / 检验与作答 / 图解与对照）、右栏就地教练（全局 AgentDock 绑定 `studyThreadId`）。

## 建议实现顺序（后续）

1. **以一份作答为入口。** 已落地；后续扩展新交互类型时继续复用同一快照字段，不要在校验区重新推导答案。
2. **在中央打开图解。** 在校验结果旁提供「查看纠偏图解」。复用中央工作区的内容引用和 OpenUI 渲染。验证从线程打开卡片后能回到原稿、原文和作答。先用对照、步骤和一道迁移题验收首版。
3. **接回现有学习对象。** 目标用于可选的学习方向关联。笔记保存学员确认的成果。复查日期由学员确认，统一写入现有 Review 排期。线程保存本次学习的引用与下一步。再次练习先展示题面，交卷后再看旧答案与点评。
4. **按任务增加图形。** 静态对照和步骤覆盖首版。验证存在参数曲线或需要单独分享矢量图的场景后，再扩展 SVG 或专用 OpenUI 组件。表格数据需要带走时，用 CSV。

OpenUI 的短答和选择题要做正式判定，须绑定题目与可用标准。选择题提交需要用服务端持有的选项绑定核对选项。复用 [Artifact 跟进服务](../../backend/app/services/artifact_followup_service.py)、Answer 与 Review 服务。自由试讲保留原答和点评，判定可为 `not_judged`。

## 接手验收

- 用子网掩码样例走一遍「提交 → 判定 → 展开中央图解 → 做新题 → 导出」。检查无提示答对、提示后答对、缺少标准三种呈现。核对 HTML 中题面、提示、原答和点评与工作区一致。
- 从线程切到图解再返回。检查草稿、原文定位和当前题目。重启后，通过真实 HTTP 和桌面 IPC 恢复同一任务并继续复查。模型不可用时验证手动复习与原记录回看。
- 运行现有 OpenUI、HTML 导出、线程和复习定向测试，并按 [测试门禁](../TEST_GATE.md) 执行对应检查。

本轮之前的定向验证曾通过 23 项 OpenUI 渲染和 HTML 导出测试，以及 124 项教学、出题、作答与复习后端测试。后端出题用受控模拟模型。Windows Chrome 已打开过工作区流程样例。真实 Provider 教学质量、线程跨天恢复和产品内交互导出仍待验收。

本机 Windows「下载」中有两份可参考样例。`subnet-validation-20261118-134527.html` 是四段式校验图解。`zhifan-workspace-flow-20261118-140146.html` 是工作区与学习流程图。
