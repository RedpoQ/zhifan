# 资料中心导入与继续学习

用户把本地 PDF、Markdown、PPTX 或 DOCX 导入知返，确认解析结果，并从已保存资料开始学习线程或打开学习单元。

## Sub-features

- `F-01-upload-center`：`/upload` 选择单份不超过 10MB 的文件并显示真实解析状态。
- `F-01-continue-thread`：已解析资料生成/复用学习单元，预选资料进入新线程创建流程。
- `F-01-open-units`：打开 `/analysis/:documentId` 查看学习单元。
- `F-01-open-history`：打开 `/history/:documentId` 查看已有学习历史。
- `F-01-global-import`：侧栏「导入或新建」弹窗导入资料、创建问题线程或粘贴片段。
- `F-01-format-limits`：旧 `.ppt`/`.doc`、扫描 PDF/OCR、多文件合并不属于当前能力。

## How to get to it (user POV)

- 主导航「资料库」或直接访问 `/upload`。
- 点击「选择文件」，或把一份文件拖入导入区。
- 资料卡片上点击「打开学习单元」或「学习历史」；上传完成会自动进入工作台，不需要再点「用这份资料开始学习」。
- 侧栏点击 `aria-label="导入或新建"`，在「导入资料 / 输入问题 / 粘贴片段」间切换。
- 直接访问 `/` 或 `/threads` 可不用弹窗创建学习线程。

## Driving it with Playwright

Preconditions:

- 已按 Skill Launch，`/upload` 显示「还没有已保存的资料」。
- 样本为 `sample.md`，内容包含主动回忆与间隔练习；默认浏览器驱动已生成。
- 无 Provider；导入与单元生成不需要模型。

- **打开资料中心。** 访问 `/upload`。等待标题「资料中心」和 `data-materials-status="empty"`。保存 `01-upload-empty.png` 与 ARIA 快照。
- **选择文件。** 对 `getByLabel('上传资料文件')` 调用 `setInputFiles(samplePath)`。选择即导入，页面应自动进入 `/threads/:threadId`；若停在 `/upload` 则本次验证失败。
- **确认保存。** 用 `GET /api/study-threads/:id` 读 `sourceState.source`，取 `documentId` 与 `learningUnitId`，并核对页面标题与线程标题一致。保存 `02-workbench-after-import.png`。
- **直达后继续。** 直接在工作台写草稿；不再选单元、不再填「我现在卡在哪件事」。需要改来源时用工作台内的「绑定资料」。
- **第二入口。** 首页 `/` 是「今日学习台」：拖入同一份文件应同样一步直达工作台；`/threads` 仍保留旧的问题表单入口，两者都要可达。
- **副作用。** 核对 `counts.json` 的 `documents/pages/chunks/learning_units` 大于零，`repo/data/documents/<document-id>/` 存在，真实 `data/` 前后哈希一致。

## Gotchas

- 全局弹窗与资料中心现在共用 `frontend/src/components/workspace/import-material.ts` 的格式校验：`.pdf/.md/.markdown/.pptx/.docx`，不含 `.txt`。若某入口又出现 `.txt`，是回退缺陷。
- 同一份文件从首页或弹窗导入两次会建出两个学习线程；资料卡片的「打开学习单元」才复用已有线程。验收时说明用的哪个入口。
- 左栏释放计数（`已释放 X/N`）要等 `#221` 的只读投影，当前不显示真实计数，不要把缺失当 bug。
- Markdown 的标题来自文件名，不是 Markdown 一级标题；默认样本显示 `sample`。
- 首次导入与 reprocess 的失败清理语义不同，本地图不把 reprocess 当作已验证。
- PDF 页码、PPTX 幻灯片、DOCX 逻辑位置含义不同，验收时必须记录格式。
- 默认端到端只实跑 Markdown。PDF/DOCX/PPTX 需要对应合成样本，状态仍是 `NOT RUN`，不能由 Markdown 结果外推。
