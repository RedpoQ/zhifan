# F-D01 资料陪学：导入 → 阅读 → 组织教学 → 开始学习

从一份真实文件走到学习线程：导入只产生可读资料，组织教学和开始学习都是显式动作，
阅读不是学习动作，重复「开始学习」不会造第二条线程。

## Sub-features

- `F-D01-import`：首页快速开始的真实文件输入 → 导入 → 落到资料地图 `/analysis/:documentId`；资料可读、单元未组织。
- `F-D01-organize`：资料地图的「组织教学」按钮 → `data-unit-list-status` 从 `unorganized` 变 `ready`，单元出现。
- `F-D01-read`：单元「阅读完整正文」→ 阅读页；`study_threads` 不增。
- `F-D01-start`：单元「开始学习」→ `/threads/:threadId`，线程 `sourceRef` 指向该 `documentId` + `learningUnitId`。
- `F-D01-idempotent`：同一单元再点「开始学习」回到同一 `threadId`，`study_threads` 仍为 1。

## How to get to it (user POV)

- 打开应用 → 今日学习台（`tauri://localhost/`）。
- 在「快速投入学习」卡片里选择要导入的资料文件（也可以把文件拖进输入框区域）。
- 导入完成自动进入资料地图；先「组织教学」，再在单元的「开始学习」上进入工作台。

## Driving it（MyGo 宿主 / mygo-automation）

状态：`PARTIAL`。

本轮 `VERIFIED` 的部分（`acceptance` 旅程，`acceptance-nomodel-reading-available`）：导入
`sequence-limit.md` → 1 document / 1 chunk；`GET /api/documents/<id>/teaching-outline` 读到 1 个
section（`数列极限`）；`GET /api/documents/<id>/reading?section=数列极限` 读到 4 个 block、
`status=RESOLVED`。这条路径全程不需要模型（DEF-07 §1）。

页面级旅程仍然没有移植：MyGo 窗口里页面自己的传输已经接通（本轮 `page-reaches-backend` `VERIFIED`，
#652 的缺陷已修），但「组织教学 → 开始学习」那一串还没有人按 `eval` 重写，所以那些卡片与按钮的行为
仍是 `NOT RUN`。旧 WebDriver 旅程的 20 项断言已随通道退役删除，逐条对照与替代见
[`driver-mapping.md`](./driver-mapping.md) §4。

同一运行里 `business` 旅程在传输层证明过（不经页面，直接调页面用的同一个绑定 `Desktop.IpcSend`）：
`GET /api/documents` 空库、导入 `limit-continuity.md` 得到 1 个 document 与 1 个 chunk、
`GET /api/documents/<id>` 回读到同一份、`provider_calls=0`、重启后仍在。它证明 IPC 与后端可用，
**不证明**页面可用，替代不了本功能的状态。

迁移页面级旅程时选择器照用，取值方式换成 `eval`：

| 步骤 | 句柄 | 新通道怎么取值 |
| --- | --- | --- |
| 导入 | `input[type="file"]`（首页快速开始卡片里唯一的文件输入） | `NOT RUN`：page 窗口没有原生文件对话框，见 [`driver-mapping.md`](./driver-mapping.md) §1 |
| 组织教学 | `[data-unit-list-status="unorganized"] button`（文本「组织教学」） | `eval '(document.querySelector(…).click(), true)'` |
| 单元就绪 | `[data-unit-list-status="ready"]` | `eval 'document.querySelector(…).dataset.unitListStatus'` |
| 阅读 | 链接文本「阅读完整正文」 | `eval '[...document.querySelectorAll("a")].find(a => a.innerText.includes("阅读完整正文"))'` |
| 开始学习 | 按钮文本「开始学习」 | 同上，取到元素后 `click()` |

可观察的结束状态（迁移后照旧）：URL 是 `/threads/<id>`，`GET /api/study-threads/<id>` 的 `sourceRef`
与单元一致，导入后 `learning_units=0`、`study_threads=0`，组织教学后 `learning_units>0`、`study_threads=0`。

## Gotchas

- 资料地图里同一句「组织教学」出现两次（侧栏与正文）；按 `data-unit-list-status` 限定到正文那个。
- 导入只在 `data/` 之外的隔离数据根落盘；若看到仓库 `data/` 变了，先查隔离而不是查导入。
- PDF/DOCX/PPTX 走同一入口，但本轮只验证 Markdown；不要用 Markdown 的通过代表其余格式。
- 页面级断言要等 §13.1 的传输修好才能补；在那之前不要用传输层的通过冒充页面通过。
