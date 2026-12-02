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

## Driving it with WebKitWebDriver

`node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs run material-journey --label material --record`

每一步的句柄：

| 步骤 | 句柄 |
| --- | --- |
| 导入 | `input[type="file"]`（首页快速开始卡片里唯一的文件输入） |
| 组织教学 | `[data-unit-list-status="unorganized"] button`（文本「组织教学」） |
| 单元就绪 | `[data-unit-list-status="ready"]` |
| 阅读 | 链接文本「阅读完整正文」 |
| 开始学习 | 按钮文本「开始学习」 |

可观察的结束状态：URL 是 `/threads/<id>`，`GET /api/study-threads/<id>` 的 `sourceRef` 与单元一致，
`counts-after-import.json` 里 `learning_units=0`、`study_threads=0`，`counts-organized.json` 里
`learning_units>0`、`study_threads=0`。

## Gotchas

- 资料地图里同一句「组织教学」出现两次（侧栏与正文）；按 `data-unit-list-status` 限定到正文那个。
- 导入只在 `data/` 之外的隔离数据根落盘；若看到仓库 `data/` 变了，先查隔离而不是查导入。
- PDF/DOCX/PPTX 走同一入口，但本轮只验证 Markdown；不要用 Markdown 的通过代表其余格式。
