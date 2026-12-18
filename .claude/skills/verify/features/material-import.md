# 资料中心导入与继续学习

## Drive entry

- `entry_linux`: `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`
- `verify_case`: `.claude/skills/verify/scripts/lib/journey.mjs#import-lands-on-material-map`

用户把本地 PDF、Markdown、PPTX 或 DOCX 导入知返，确认解析结果，并从已保存资料开始学习线程或打开学习单元。

## Sub-features

- `F-01-upload-center`：`/upload` 选择单份不超过 10MB 的文件并显示真实解析状态。
- `F-01-read-only-import`：导入只产生可读资料，进入 `/analysis/:documentId`；不预生成教学单元，也不创建学习线程。
- `F-01-organize-teaching`：资料已可阅读时显示「资料已可阅读，尚未组织教学」与显式「组织教学」；未组织资料的大纲在 `/materials` 的「章节树」；点按钮才写单元。
- `F-01-start-study`：已组织教学的单元上有显式「开始学习」，创建或复用该单元的学习线程并进入 `/threads/:threadId`（与自由探索共用同一工作台）；同单元重复点不产生第二个线程。
- `F-01-open-units`：打开 `/analysis/:documentId` 查看学习单元。
- `F-01-open-history`：打开 `/history/:documentId` 查看已有学习历史。
- `F-01-global-import`：侧栏「导入或新建」弹窗导入资料、创建问题线程或粘贴片段。
- `F-01-format-limits`：旧 `.ppt`/`.doc`、扫描 PDF/OCR、多文件合并不属于当前能力。

## How to get to it (user POV)

- 主导航「资料库」或直接访问 `/upload`。
- 点击「选择文件」，或把一份文件拖入导入区。
- 上传完成进入资料的学习地图：先点「组织教学」把章节变成学习单元，再点单元上的「开始学习」进入工作台；阅读或切章节都不建线程。
- 资料卡片上点击「学习历史」查看已有记录。
- 侧栏点击 `aria-label="导入或新建"`，在「导入资料 / 输入问题 / 粘贴片段」间切换。
- 直接访问 `/` 或 `/threads` 可不用弹窗创建学习线程。

## Driving it with Playwright

Preconditions:

- 已按 Skill Launch，`/upload` 显示「还没有已保存的资料」。
- 样本为 `sample.md`，内容包含主动回忆与间隔练习；默认浏览器驱动已生成。
- 无 Provider；导入与单元生成不需要模型。

- **打开资料库。** 访问 `/upload`。等待标题「资料库」和 `data-materials-status="empty"`。保存 `01-upload-empty.png` 与 ARIA 快照。
- **选择文件。** 对 `getByLabel('上传资料文件')` 调用 `setInputFiles(samplePath)`。选择即导入，页面应进入 `/analysis/:documentId`（不是 `/threads/:threadId`）；断言「资料已可阅读，尚未组织教学」、`data-unit-list-status="unorganized"` 和 `GET /api/study-threads` 仍为 0。保存 `02-material-unorganized.png`。
- **组织教学。** 点学习地图空态里的「组织教学」，等 `data-unit-list-status="ready"`，并从 `GET /api/documents/:id/learning-units` 读真实单元 id。保存 `03-teaching-organized.png`。
- **组织前读大纲。** 进入 `/materials`，点「章节树」展开 `document-outline-<documentId>`，点第一个章节按钮进入 `/read/:documentId?section=...`，核对正文后返回 `/analysis/:documentId`；`study_threads` 仍为 0。
- **阅读不建线程。** 组织教学后点单元「阅读完整正文」进入 `/read/:documentId/:unitId`，核对标题后返回学习地图；第二个单元也必须打开。样本少于两个单元时验收失败。断言 `study_threads` 仍为 0。保存 `04-reading-no-thread.png`。
- **显式开始学习。** 点单元上的「开始学习」，等待 `/threads/:threadId`；用 `GET /api/study-threads/:id` 读 `sourceState.source`，核对 `documentId`/`learningUnitId` 就是刚点的单元，页面标题等于线程标题。保存 `05-workbench-from-explicit-start.png`。
- **幂等。** 回 `/analysis/:documentId` 再点同一单元的「开始学习」，应回到同一 `threadId`，`study_threads` 仍为 1。保存 `06-same-thread-no-duplicate.png`。
- **直达后继续。** 直接在工作台写草稿；不再选单元、不再填「我现在卡在哪件事」。需要改来源时用工作台内的「绑定资料」。
- **第二入口。** 首页 `/` 是「今日学习台」，`/threads` 保留旧的问题表单入口；导入路径都先落到学习地图，不因入口不同直接建线程。
- **副作用。** 核对 `counts.json` 的 `documents/pages/chunks/learning_units` 大于零、双章都开始学习后 `study_threads == 2`、`notes == 2`，`repo/data/documents/<document-id>/` 存在，真实 `data/` 前后哈希一致。

## Gotchas

- 全局弹窗与资料中心现在共用 `frontend/src/components/workspace/import-material.ts` 的格式校验：`.pdf/.md/.markdown/.pptx/.docx`，不含 `.txt`。若某入口又出现 `.txt`，是回退缺陷。
- 同一份文件从首页或弹窗导入两次会得到两份资料；同一单元重复点「开始学习」只重开同一线程（先找后建），但换一份资料就是另一个线程。验收时说明用的哪个入口。
- 左栏释放计数（`已释放 X/N`）要等 `#221` 的只读投影，当前不显示真实计数，不要把缺失当 bug。
- Markdown 的标题来自文件名，不是 Markdown 一级标题；默认样本显示 `sample`。
- 首次导入与 reprocess 的失败清理语义不同，本地图不把 reprocess 当作已验证。
- PDF 页码、PPTX 幻灯片、DOCX 逻辑位置含义不同，验收时必须记录格式。
- 默认端到端只实跑 Markdown。PDF/DOCX/PPTX 需要对应合成样本，状态仍是 `NOT RUN`，不能由 Markdown 结果外推。
