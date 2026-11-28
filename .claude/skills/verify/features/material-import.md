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
- 资料卡片上点击「用这份资料开始学习」「打开学习单元」或「学习历史」。
- 侧栏点击 `aria-label="导入或新建"`，在「导入资料 / 输入问题 / 粘贴片段」间切换。
- 直接访问 `/` 或 `/threads` 可不用弹窗创建学习线程。

## Driving it with Playwright

Preconditions:

- 已按 Skill Launch，`/upload` 显示「还没有已保存的资料」。
- 样本为 `sample.md`，内容包含主动回忆与间隔练习；默认浏览器驱动已生成。
- 无 Provider；导入与单元生成不需要模型。

- **打开资料中心。** 访问 `/upload`。等待标题「资料中心」和 `data-materials-status="empty"`。保存 `01-upload-empty.png` 与 ARIA 快照。
- **选择文件。** 对 `getByLabel('上传资料文件')` 调用 `setInputFiles(samplePath)`。等待 `data-upload-status="ready"`；不得把 uploading 当作保存成功。
- **确认保存。** 在 `[data-material-id][data-material-status="ready"]` 核对标题 `sample`、文件名 `sample.md`、解析状态和文本块数。记录 ID，保存 `02-upload-ready.png`。
- **继续学习。** 点击该卡片「用这份资料开始学习」。等待 `/?documentId=<id>`，在 SourcePicker 选择真实非空学习单元，点击「使用该资料位置」。
- **创建线程。** 填写问题与标题，点击「开始这个学习线程」。等待 `/threads/:threadId`，记录资料、单元、线程 ID，保存 `03-thread-created.png`。
- **第二入口。** 另起空 run，在新资料卡片点击「打开学习单元」，等待 `/analysis/:documentId`，核对单元标题与来源位置。再点击「学习历史」，核对 `/history/:documentId` 的空状态或真实记录。
- **全局弹窗。** 点击「导入或新建」，分别执行三种 tab。导入路径必须观察最终路由/资料卡片；问题与片段路径必须进入 `/threads/:threadId`。
- **副作用。** 核对 `counts.json` 的 `documents/pages/chunks/learning_units` 大于零，`repo/data/documents/<document-id>/` 存在，真实 `data/` 前后哈希一致。

## Gotchas

- 全局弹窗接受 `.txt`，但后端 parser 不支持 TXT；这是当前 `PARTIAL` 缺陷，不得改成上传 Markdown 后宣称 TXT 通过。
- 全局弹窗文件 accept 未列 PPTX，而资料中心与后端支持 PPTX；分别记录两个入口，不能互相代替。
- Markdown 的标题来自文件名，不是 Markdown 一级标题；默认样本显示 `sample`。
- 首次导入与 reprocess 的失败清理语义不同，本地图不把 reprocess 当作已验证。
- PDF 页码、PPTX 幻灯片、DOCX 逻辑位置含义不同，验收时必须记录格式。
- 默认端到端只实跑 Markdown。PDF/DOCX/PPTX 需要对应合成样本，状态仍是 `NOT RUN`，不能由 Markdown 结果外推。
