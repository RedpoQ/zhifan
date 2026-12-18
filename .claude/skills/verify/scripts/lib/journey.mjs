/**
 * 知返资料旅程，只写一遍，通过一个小驱动接口跑在两种浏览器上。
 *
 * 这个模块必须保持「零 import、零 process/env」：ego 驱动由
 * `drive-browser.mjs` 把本文件源码内联进 `ego-browser nodejs` 执行的脚本，
 * 所以它唯一允许的模块语法是顶层的 `export`。
 *
 * 驱动接口（`drive-browser.mjs` 里的 Playwright 实现与 `lib/ego.mjs` 都提供）：
 *   driverName: 'playwright' | 'ego'
 *   phase: 'primary' | 'restart'
 *   config: { uiUrl, apiUrl, expectedVersion, samplePath }
 *   stats: { passed, failed, skipped }
 *   pageErrors / consoleErrors / apiFailures: 数组，由驱动填充
 *   beginSession(), goto(url), reload(), url(), waitForUrl(pattern, { timeout })
 *   click(target, { label }), fill(target, text), setFiles(target, file)
 *   assertVisible(target, { timeout })
 *   assertCount(target, expected, { timeout })
 *   assertText(target, expected, { timeout })
 *   assertValue(target, expected, { timeout })
 *   assertPageText(text, { exact, timeout })
 *   assertEqual(actual, expected, what), assertTrue(condition, what, { expected, actual })
 *   api(path)
 *   action(name, details), proof(name), writeEvidence(name, content), drainEvents()
 */

/**
 * 定位目标。这里只描述「用户看到的是什么」，两种驱动各自翻译成自己的选择器：
 *   css(选择器)                    现有 data-* 状态与容器
 *   role(角色, 名字, { match })    ARIA 角色 + 可访问名（match: 'exact' | 'substring'）
 *   role('heading', 名字, { level })
 *   label(标签)                    aria-label / <label> 关联的控件
 *   testId(id)                     data-testid
 *   inside(容器CSS, 角色, 名字)    在某个容器内按角色和名字找
 *   linkContaining(文本)           第一个包含该文本的链接
 */
export const TARGET = {
  css: (selector) => ({ kind: 'css', selector }),
  role: (role, name, options = {}) => ({ kind: 'role', role, name, ...options }),
  label: (name) => ({ kind: 'label', name }),
  testId: (id) => ({ kind: 'testId', id }),
  inside: (scope, role, name) => ({ kind: 'inside', scope, role, name }),
  linkContaining: (text) => ({ kind: 'linkContaining', text }),
}

export async function runPhase(driver) {
  if (driver.phase === 'primary') return runPrimary(driver)
  if (driver.phase === 'restart') return runRestartRecovery(driver)
  throw new Error(`VERIFY_DRIVE_PHASE must be primary or restart, got ${driver.phase}`)
}

/**
 * 跑完一个阶段，写证据、写结果、关闭浏览器。两种驱动共用这一段，所以
 * `browser-result.json` 的字段与原来一致，`verify-backend-flow.sh` 的 jq 断言不用改。
 */
export async function runSession(driver) {
  const phase = driver.phase
  const resultName = phase === 'primary' ? 'browser-result.json' : 'browser-result-restart.json'
  const startedAt = Date.now()
  const summary = (result, extra = {}) => ({
    result,
    phase,
    driver: driver.driverName,
    assertions: { ...driver.stats },
    elapsedMs: Date.now() - startedAt,
    ...extra,
  })
  try {
    const result = await runPhase(driver)
    await driver.drainEvents()
    if (driver.pageErrors.length || driver.apiFailures.length) {
      throw new Error(`browser/API errors: ${JSON.stringify({ pageErrors: driver.pageErrors, apiFailures: driver.apiFailures })}`)
    }
    const evidenceGaps = driver.evidenceGaps?.() ?? []
    const verdict = evidenceGaps.length ? 'INCOMPLETE' : 'PASS'
    const body = {
      result: verdict,
      phase,
      driver: driver.driverName,
      ...result,
      pageErrors: driver.pageErrors,
      apiFailures: driver.apiFailures,
      assertions: { ...driver.stats },
      evidenceGaps,
    }
    await driver.writeEvidence(resultName, `${JSON.stringify(body, null, 2)}\n`)
    await driver.writeEvidence('browser-console.json', `${JSON.stringify({ pageErrors: driver.pageErrors, consoleErrors: driver.consoleErrors, apiFailures: driver.apiFailures }, null, 2)}\n`)
    const outcome = summary(verdict, { threadId: result.threadId, evidenceGaps: evidenceGaps.length })
    console.log(JSON.stringify(outcome))
    return outcome
  } catch (error) {
    const message = String(error?.message ?? error).split('\n')[0]
    // 截图/快照失败不是断言失败：分开记，否则一次截图超时会拖死刚通过的那几条断言（#410）。
    const failureKind = error?.evidenceFailure ? 'evidence-capture' : 'assertion'
    // 失败也必须保留已经收集到的缺口（#529）：这些缺口是这一轮失败前唯一的证据线索，
    // 丢掉它们就只能去翻一堆单独的 `*.capture-failure.json`。
    const evidenceGaps = driver.evidenceGaps?.() ?? []
    await driver.proof(phase === 'primary' ? '99-failure' : '99-restart-failure').catch(() => {})
    await driver
      .writeEvidence(
        'browser-failure.json',
        `${JSON.stringify(
          {
            result: 'FAIL',
            phase,
            driver: driver.driverName,
            failureKind,
            error: message,
            evidenceFailure: error?.evidenceFailure ?? null,
            assertions: { ...driver.stats },
            evidenceGaps,
          },
          null,
          2,
        )}\n`,
      )
      .catch(() => {})
    await driver.writeEvidence('browser-console.json', `${JSON.stringify({ pageErrors: driver.pageErrors, consoleErrors: driver.consoleErrors, apiFailures: driver.apiFailures }, null, 2)}\n`).catch(() => {})
    console.log(JSON.stringify(summary('FAIL', { failureKind, error: message, evidenceGaps: evidenceGaps.length })))
    throw error
  } finally {
    // 契约拒绝在汇总前就分类完了，这里只负责把这类事实写进证据（#684）。
    await writeContractRefusals(driver).catch((error) => {
      console.log(`[journey] 写契约拒绝证据失败：${String(error?.message ?? error).split('\n')[0]}`)
    })
    await driver.close()
  }
}

/**
 * #216：笔记不再是默认可见的分栏，而是中央工作台的视图 3「坑点笔记」。
 * 驱动按用户路径点进去，并确认正文编辑区在（不只是找到一个同名节点）。
 */
async function openPitfallView(driver) {
  await driver.click(TARGET.role('tab', '坑点笔记', { match: 'substring' }))
  await driver.assertVisible(TARGET.label('坑点笔记正文'))
}

async function threadBundle(driver, threadId) {
  return driver.api(`/api/study-threads/${encodeURIComponent(threadId)}`)
}

/** `study_threads` 行数，按公开列表 API 报告的结果。 */
async function threadCount(driver) {
  let cursor = null
  let total = 0
  do {
    const query = new URLSearchParams({ limit: '100' })
    if (cursor) query.set('cursor', cursor)
    const body = await driver.api(`/api/study-threads?${query.toString()}`)
    total += (body.threads ?? []).length
    cursor = body.nextCursor ?? null
  } while (cursor)
  return total
}

/** 线程草稿所在的那条笔记，按公开 bundle 报告的结果。 */
async function threadNote(driver, threadId) {
  const bundle = await threadBundle(driver, threadId)
  const note = bundle?.artifactNoteState?.note ?? null
  await driver.assertTrue(Boolean(note), `线程 ${threadId} 绑定的笔记`, { expected: '存在', actual: '缺失' })
  return note
}

async function openSecondChapter(driver, documentId, unitId) {
  await driver.goto(`${driver.config.uiUrl}/analysis/${encodeURIComponent(documentId)}`)
  await driver.click(TARGET.inside(`article[data-unit-id="${unitId}"]`, 'button', '开始学习'))
  await driver.waitForUrl(/\/threads\/[^/]+$/, { timeout: 45_000 })
  const threadId = new URL(await driver.url()).pathname.split('/').pop()
  const bundle = await threadBundle(driver, threadId)
  const source = bundle.sourceState?.source
  await driver.assertEqual(
    [source?.documentId, source?.learningUnitId], [documentId, unitId], '第二章的资料与单元',
  )
  await openPitfallView(driver)
  return threadId
}

// --- Phase 1: the material journey ---------------------------------------

const rawAnswerTarget = TARGET.css('[data-record-status] > pre')
const recallAnswer = '先合上资料，自己回想。\n再对照原文。'

async function saveRecall(driver, documentId, unitId) {
  await driver.goto(`${driver.config.uiUrl}/recall/${encodeURIComponent(documentId)}/${encodeURIComponent(unitId)}`)
  await driver.click(TARGET.role('button', '开始回忆'))
  await driver.assertVisible(TARGET.css('[data-recall-generation-status="source_bound"] #recall-answer'))
  await driver.assertCount(TARGET.role('heading', '冻结参考内容与来源'), 0)
  await driver.fill(TARGET.css('#recall-answer'), recallAnswer)
  await driver.click(TARGET.role('button', '提交回答'))
  await driver.assertVisible(TARGET.css('[data-record-status="awaiting_self_check"][data-record-evaluation-status="unknown"]'))
  await driver.assertText(rawAnswerTarget, recallAnswer)
  await driver.assertVisible(TARGET.role('heading', '冻结参考内容与来源'))
  await driver.click(TARGET.css('input[value="PARTIALLY_MATCHES"]'))
  await driver.click(TARGET.role('button', '保存自主核对'))
  await driver.assertVisible(TARGET.css('[data-record-status="self_checked"]'))
  const history = await driver.api(`/api/documents/${documentId}/history`)
  await driver.assertEqual(history.attempts.length, 1, '首次回忆只保存一份作答')
  const attemptId = history.attempts[0].attemptId
  const record = await driver.api(`/api/documents/${documentId}/history/${attemptId}`)
  await driver.assertEqual(record.rawAnswer, recallAnswer, '保留原始作答与换行')
  await driver.assertEqual(record.selfAssessment, 'PARTIALLY_MATCHES', '自主核对选择落盘')
  await driver.assertEqual(record.systemEvaluation.result, 'unknown', '自主核对不能代替评分')
  await driver.assertTrue(Boolean(record.instrumentSnapshotId && record.referenceReading), '冻结参考和任务快照存在')
  await driver.proof('10c-recall-self-checked')
  return { attemptId, snapshotId: record.instrumentSnapshotId, rawAnswer: record.rawAnswer }
}

async function reopenRecall(driver, { documentId, recall }) {
  const historyPath = `/documents/${documentId}/history`
  await driver.goto(`${driver.config.uiUrl}/history/${encodeURIComponent(documentId)}`)
  await driver.click(TARGET.linkContaining('初次/普通回答'))
  await driver.waitForUrl(new RegExp(`/history/${documentId}/${recall.attemptId}$`))
  await driver.assertVisible(TARGET.css('[data-record-status="self_checked"] input[value="PARTIALLY_MATCHES"]:checked'))
  await driver.assertText(rawAnswerTarget, recallAnswer)
  const original = await driver.api(`/api${historyPath}/${recall.attemptId}`)
  await driver.assertEqual(original.instrumentSnapshotId, recall.snapshotId, '重启后回到同一冻结快照')
  await driver.assertEqual(original.rawAnswer, recallAnswer, '重启后原始作答未变')
  await driver.proof('10d-history-restored')
  await driver.click(TARGET.role('button', '再次主动回忆'))
  await driver.assertVisible(TARGET.css('[data-recall-task-status="review_round"] #recall-answer'))
  await driver.assertCount(TARGET.role('heading', '冻结参考内容与来源'), 0)
  await driver.click(TARGET.role('button', '明确跳过'))
  await driver.assertVisible(TARGET.css('[data-record-activity="skip"][data-record-evaluation-status="unknown"]'))
  const history = await driver.api(`/api${historyPath}`)
  await driver.assertEqual(history.attempts.length, 2, '再次回忆新增且仅新增一次作答')
  const repeat = history.attempts.find(item => item.attemptId !== recall.attemptId)
  const saved = await driver.api(`/api${historyPath}/${repeat.attemptId}`)
  await driver.assertEqual(saved.sourceAttemptId, recall.attemptId, '复习指向原始作答')
  await driver.assertEqual(saved.instrumentSnapshotId, recall.snapshotId, '复习沿用原任务')
  await driver.assertEqual(saved.referenceReading, original.referenceReading, '复习沿用冻结参考')
  await driver.assertEqual([saved.activity, saved.rawAnswer, saved.systemEvaluation.result], ['skip', '', 'unknown'], '跳过不算错误')
  await driver.proof('10e-frozen-review-skip')
  return repeat.attemptId
}

async function runPrimary(driver) {
  const { uiUrl, expectedVersion, samplePath } = driver.config
  const unitRow = (unitId) => `article[data-unit-id="${unitId}"]`

  await driver.goto(`${uiUrl}/upload`)
  await driver.assertVisible(TARGET.role('heading', '资料库'))
  await driver.assertPageText(`${expectedVersion} 本地版`)
  await driver.assertCount(TARGET.css('[data-materials-status="empty"]'), 1)
  await driver.assertPageText('还没有已保存的资料')
  await driver.action('open-upload', { emptyState: true })
  await driver.proof('01-upload-empty')

  // One step: choosing a file imports it. It does NOT create a learning thread
  // any more (#287): the material becomes readable and lands on its learning
  // map, where teaching is organized and studying is started explicitly (#288 P3).
  await driver.setFiles(TARGET.label('上传资料文件'), samplePath)
  await driver.waitForUrl(/\/analysis\/[^/]+$/, { timeout: 45_000 })
  const documentId = decodeURIComponent(new URL(await driver.url()).pathname.split('/').pop() ?? '')
  await driver.assertTrue(Boolean(documentId), '导入后落在带资料 id 的地址上', { expected: '/analysis/<documentId>', actual: await driver.url() })
  await driver.assertVisible(TARGET.role('heading', '资料已可阅读，尚未组织教学'))
  await driver.assertVisible(TARGET.css('[data-unit-list-status="unorganized"]'))
  await driver.assertEqual(await threadCount(driver), 0, '导入资料后创建的 study_threads 行数')
  await driver.action('import-lands-on-material-map', { documentId, threads: 0 })
  await driver.proof('02-material-unorganized')

  // Reading before teaching exists (#387): one outline node is a control that
  // opens the persisted text of that section. It must organize nothing.
  const outline = await driver.api(`/api/documents/${encodeURIComponent(documentId)}/teaching-outline`)
  const outlineSection = (outline.sections ?? [])[0] ?? null
  await driver.assertTrue(Boolean(outlineSection?.key), '导入后大纲的第一段锚点', {
    expected: '存在',
    actual: JSON.stringify(outline.sections ?? []),
  })
  // The body excerpt comes from the anchor's own read API, not from the page:
  // the L1 contract proves the API text, this step proves the page shows it.
  const sectionReading = await driver.api(
    `/api/documents/${encodeURIComponent(documentId)}/reading?section=${encodeURIComponent(outlineSection.key)}`,
  )
  await driver.assertEqual(sectionReading.status, 'RESOLVED', '大纲区间正文的状态')
  const bodyExcerpt = (sectionReading.blocks ?? [])
    .map((block) => (block.text ?? '').replace(/\s+/g, ' ').trim())
    .sort((left, right) => right.length - left.length)[0]
    ?.slice(0, 16) ?? ''
  await driver.assertTrue(bodyExcerpt.length >= 8, '大纲区间正文的可核对片段', {
    expected: '至少 8 个字符',
    actual: JSON.stringify(sectionReading.blocks ?? []),
  })
  // v8 moved the document outline into Materials → 「章节树」.
  await driver.goto(`${uiUrl}/materials`)
  await driver.click(TARGET.role('button', '章节树'))
  await driver.assertVisible(TARGET.css(`[data-testid="document-outline-${documentId}"]`), { timeout: 15_000 })
  await driver.click(
    TARGET.inside(`[data-testid="document-outline-${documentId}"]`, 'button', outlineSection.title),
  )
  await driver.waitForUrl(/\/read\/[^/?]+\?section=/, { timeout: 15_000 })
  await driver.assertVisible(TARGET.role('navigation', '资料结构阅读导航'), { timeout: 15_000 })
  await driver.assertVisible(TARGET.role('heading', outlineSection.title, { level: 2 }))
  await driver.assertVisible(TARGET.css('[data-reading-body-status="loaded"]'), { timeout: 15_000 })
  await driver.assertPageText(bodyExcerpt, { exact: false })
  await driver.assertEqual(await threadCount(driver), 0, '从大纲读正文后创建的 study_threads 行数')
  const readingUrl = await driver.url()
  await driver.action('outline-section-reading-opened', {
    documentId,
    sectionKey: outlineSection.key,
    sectionTitle: outlineSection.title,
    route: `${new URL(readingUrl).pathname}${new URL(readingUrl).search}`,
    status: sectionReading.status,
    blocks: (sectionReading.blocks ?? []).length,
    excerpt: bodyExcerpt,
    threads: 0,
  })
  await driver.proof('02b-outline-section-reading')

  // The outline read is not a substitute for teaching organization: going back
  // to the material map still finds nothing organized.
  await driver.goto(`${uiUrl}/analysis/${encodeURIComponent(documentId)}`)
  await driver.assertVisible(TARGET.css('[data-unit-list-status="unorganized"]'), { timeout: 15_000 })
  await driver.assertEqual(
    await threadCount(driver),
    0,
    '读正文后、组织教学前的 study_threads 行数',
  )

  // Teaching organization is an explicit action too: nothing is written before it.
  await driver.click(TARGET.inside('[data-unit-list-status="unorganized"]', 'button', '组织教学'))
  await driver.assertVisible(TARGET.css('[data-unit-list-status="ready"]'), { timeout: 45_000 })
  const units = (await driver.api(`/api/documents/${encodeURIComponent(documentId)}/learning-units`)).units ?? []
  await driver.assertTrue(units.length >= 2, '双章样本必须生成两个独立单元', { expected: '>= 2', actual: units.length })
  const unitId = units[0].id
  await driver.action('teaching-organized', { documentId, unitCount: units.length, unitId })
  await driver.proof('03-teaching-organized')

  // Reading is not a study action: opening the material and walking its chapters
  // must leave `study_threads` untouched.
  for (const unit of units.slice(0, 2)) {
    await driver.click(TARGET.inside(unitRow(unit.id), 'link', '阅读完整正文'))
    await driver.waitForUrl(new RegExp(`/read/${documentId}/${unit.id}$`), { timeout: 15_000 })
    // Wait for the reading page itself before asserting its heading: the analysis
    // rows keep their h3 headings until React swaps the route.
    await driver.assertVisible(TARGET.role('navigation', '阅读上下文导航'), { timeout: 15_000 })
    await driver.assertVisible(TARGET.role('heading', unit.title, { level: 2 }))
    await driver.action('reading-opened', { documentId, unitId: unit.id })
    await driver.goto(`${uiUrl}/analysis/${encodeURIComponent(documentId)}`)
    await driver.assertVisible(TARGET.css('[data-unit-list-status="ready"]'), { timeout: 15_000 })
  }
  const threadsAfterReading = await threadCount(driver)
  await driver.assertEqual(threadsAfterReading, 0, '阅读章节后新增的 study_threads 行数')
  await driver.action('reading-creates-no-thread', { documentId, chaptersRead: 2, threads: threadsAfterReading })
  await driver.proof('04-reading-no-thread')

  // The explicit study action: an organized unit enters the shared workbench.
  await driver.click(TARGET.inside(unitRow(unitId), 'button', '开始学习'))
  await driver.waitForUrl(/\/threads\/[^/]+$/, { timeout: 45_000 })
  const threadId = new URL(await driver.url()).pathname.split('/').pop()
  await driver.assertTrue(Boolean(threadId), '开始学习落在带线程 id 的地址上', { expected: '/threads/<threadId>', actual: await driver.url() })
  await driver.action('explicit-start-landed', { documentId, unitId, threadId })
  // The URL changes before React swaps the route; wait for the workbench itself.
  await driver.assertVisible(TARGET.role('tab', '坑点笔记', { match: 'substring' }), { timeout: 45_000 })

  const bundle = await threadBundle(driver, threadId)
  const source = bundle?.sourceState?.source ?? null
  const boundDocumentId = source?.documentId ?? null
  const boundUnitId = source?.learningUnitId ?? null
  await driver.assertEqual(
    { documentId: boundDocumentId, learningUnitId: boundUnitId },
    { documentId, learningUnitId: unitId },
    '线程来源单元',
  )
  const title = (bundle?.thread?.title ?? '').trim()
  await driver.assertVisible(TARGET.role('heading', title))
  await driver.action('thread-bound-source', { documentId: boundDocumentId, unitId: boundUnitId, title })
  await driver.proof('05-workbench-from-explicit-start')

  // Repeating the same explicit action reopens that thread; it never creates a second one.
  await driver.goto(`${uiUrl}/analysis/${encodeURIComponent(documentId)}`)
  await driver.click(TARGET.inside(unitRow(unitId), 'button', '开始学习'))
  await driver.waitForUrl(new RegExp(`/threads/${threadId}$`), { timeout: 45_000 })
  const threadsAfterRepeat = await threadCount(driver)
  await driver.assertEqual(threadsAfterRepeat, 1, '重复点开始学习后的 study_threads 行数')
  await driver.action('explicit-start-is-idempotent', { documentId, unitId, threadId, threads: threadsAfterRepeat })
  await driver.proof('06-same-thread-no-duplicate')

  // 「现在」的计划只排真实存在的事项，而这条线程的候选就是它自己的下一步
  // （`study_threads.next_action`，`frontend/src/lib/coach/now-plan.ts` 的
  // `continueThreadAction`）。这里用工作台里用户可见的「调整任务」表单填一次，与笔记
  // 草稿同一类页面动作：点按钮、填字段、提交，不写库、不走内部 setter、不用测试端点。
  // 入口是顶栏按钮的可访问名（窄栏只显示图标时 `aria-label`/`title` 仍是它）；
  // 展开后表单里是「下一步约定」（`#meta-next`）与提交按钮「保存目标」。
  // 没有这一步，计划里只会有一条「打开一份资料或一个学习线程」，无法验证计划里的
  // 「开始」是否回到这条线程。
  const nextAction = '把这条线程的坑点笔记补成一句话，再对照参考要点自检一次。'
  await driver.click(TARGET.role('button', '调整任务'))
  // 展开反馈：按钮可访问名切到「收起任务调整」，表单字段与提交按钮出现。
  await driver.assertVisible(TARGET.role('button', '收起任务调整'), { timeout: 15_000 })
  await driver.assertVisible(TARGET.css('#meta-next'), { timeout: 15_000 })
  await driver.fill(TARGET.css('#meta-next'), nextAction)
  await driver.assertValue(TARGET.css('#meta-next'), nextAction)
  await driver.click(TARGET.role('button', '保存目标'))
  // 保存反馈：表单关闭、按钮可访问名回到「调整任务」、输入框消失，
  // 摘要区显示「下一步约定：<文本>」；同时按公开 bundle 复核一次。
  await driver.assertVisible(TARGET.role('button', '调整任务'), { timeout: 15_000 })
  await driver.assertCount(TARGET.css('#meta-next'), 0, { timeout: 15_000 })
  await driver.assertPageText(nextAction, { exact: false, timeout: 15_000 })
  const afterNextAction = await threadBundle(driver, threadId)
  await driver.assertEqual(afterNextAction?.thread?.nextAction ?? null, nextAction, '线程保存后的下一步约定')
  await driver.action('thread-next-action-saved', { threadId, documentId, unitId, nextAction })
  await driver.proof('06b-thread-next-action')

  const draftBody = '主动回忆是先自己检索答案，再核对反馈。间隔练习把多次检索分散开，避免只在一次学习中制造熟悉感。'
  await openPitfallView(driver)
  await driver.fill(TARGET.label('坑点笔记正文'), draftBody)
  await driver.assertText(TARGET.testId('draft-save-status'), '已自动保存', { timeout: 15_000 })
  await driver.action('draft-autosaved', { threadId })
  await driver.proof('07-draft-saved')

  await driver.reload()
  await driver.assertVisible(TARGET.role('heading', title))
  await openPitfallView(driver)
  await driver.assertValue(TARGET.label('坑点笔记正文'), draftBody)
  await driver.action('persistence-after-reload', { threadId, draftRestored: true })
  await driver.proof('08-draft-restored')

  // 全屏教练的「现在」（`/coach/now`）。入口是命令面板里的真实条目
  // `nav-coach-now`：标题取 `pageTitleForPath('/coach/now')`，副标题是「一次坐下的
  // 30 分钟计划与当前交互卡」。条目本身没有 `data-testid`，用户能看到的定位信息就是
  // 这两段文本，所以按可访问名的这一段副标题定位（不要按 id 或列表下标）。
  // 面板本身由顶栏那个 `aria-label="快速跳转"` 的按钮打开：驱动接口没有键盘，
  // Ctrl+K 走不了，而这是用户同样能点的同一个控件。
  const noteBeforeNow = await threadNote(driver, threadId)
  await driver.click(TARGET.label('快速跳转'))
  await driver.assertVisible(TARGET.css('[data-testid="command-palette"]'))
  await driver.click(TARGET.role('option', '一次坐下的 30 分钟计划', { match: 'substring' }))
  await driver.waitForUrl(/\/coach\/now$/, { timeout: 15_000 })
  await driver.assertVisible(TARGET.role('heading', '现在'), { timeout: 15_000 })
  // 计划预算只写在 `NOW_PLAN_BUDGET_MINUTES` 一处，页面把它落在分区的可访问名上。
  await driver.assertVisible(TARGET.css('section[aria-label="30 分钟计划"]'), { timeout: 15_000 })
  await driver.assertVisible(TARGET.testId('coach-now-plan'))
  // 三个只读来源都读到了：没有报错态，也没有「缺了哪一块」的提示。
  await driver.assertCount(TARGET.testId('coach-now-error'), 0)
  await driver.assertCount(TARGET.testId('coach-now-partial'), 0)
  await driver.assertPageText(`继续「${title}」`, { exact: false })
  await driver.action('coach-now-opened', {
    entry: 'command-palette:nav-coach-now',
    route: '/coach/now',
    planBudgetMinutes: 30,
    threadId,
    nextAction,
  })
  await driver.proof('08b-coach-now-plan')

  // 计划里的「开始」必须回到刚才这条线程：不是新建线程、不是线程列表、也不是
  // 另一个单元的复习页。顺带证明这一页只读：笔记 identity 与 revision、线程行数都没变。
  //
  // 每条计划链接的可见文字都是「开始」，区分它们的是页面给的 `aria-label`
  // （`开始：<动作标题>`）。这里按「继续线程」那条自己的名字定位，不用列表下标，
  // 也不依赖「第一条开始链接」这种顺序假设。
  await driver.click(
    TARGET.inside(
      '[data-testid="coach-now-action-continue-thread"]',
      'link',
      `开始：继续「${title}」`,
    ),
  )
  await driver.waitForUrl(new RegExp(`/threads/${threadId}$`), { timeout: 45_000 })
  await driver.assertVisible(TARGET.role('heading', title))
  const noteAfterNow = await threadNote(driver, threadId)
  await driver.assertEqual(noteAfterNow.id, noteBeforeNow.id, '「现在」往返后读到的笔记 id')
  await driver.assertEqual(noteAfterNow.revision, noteBeforeNow.revision, '「现在」往返后的草稿版本号（只读页面不得写库）')
  const threadsAfterNow = await threadCount(driver)
  await driver.assertEqual(threadsAfterNow, 1, '「现在」往返后的 study_threads 行数')
  await driver.action('coach-now-start-returns-thread', {
    threadId,
    documentId,
    unitId,
    noteRevision: noteAfterNow.revision,
    threads: threadsAfterNow,
  })
  await driver.proof('08c-coach-now-start-returns')

  await driver.click(TARGET.role('button', '打开教练'))
  await driver.assertVisible(TARGET.role('complementary', 'Agent'))
  await driver.assertPageText('教练暂不可用')
  const capability = await driver.api('/api/agent/capability')
  await driver.writeEvidence('agent-capability.json', `${JSON.stringify(capability, null, 2)}\n`)
  await driver.assertTrue(
    capability.selectionReady === false || capability.credential_configured === false,
    '隔离环境里的教练可用性',
    { expected: 'selectionReady === false 或 credential_configured === false', actual: JSON.stringify(capability) },
  )
  await driver.action('coach-no-provider-boundary', { selectionReady: capability.selectionReady, credentialConfigured: capability.credential_configured, reason: capability.reason })
  await driver.proof('09-coach-no-provider')

  await driver.goto(`${uiUrl}/threads`)
  await driver.click(TARGET.linkContaining(title))
  await driver.waitForUrl(new RegExp(`/threads/${threadId}$`))
  await openPitfallView(driver)
  await driver.assertValue(TARGET.label('坑点笔记正文'), draftBody)
  await driver.action('thread-reopened-from-list', { threadId, draftRestored: true })
  await driver.proof('10-thread-reopened')

  // What the restart has to find again: the same thread, the same note, and the
  // same revision. A new revision after the restart would mean the recovery
  // rewrote the draft instead of reading it.
  const note = await threadNote(driver, threadId)
  const secondId = await openSecondChapter(driver, documentId, units[1].id)
  await driver.assertTrue(secondId !== threadId, '两章不能共用线程', { expected: '不同线程', actual: secondId })
  const secondDraft = '第二章：把复习分散到不同日期。'
  await driver.fill(TARGET.label('坑点笔记正文'), secondDraft)
  await driver.assertText(TARGET.testId('draft-save-status'), '已自动保存', { timeout: 15_000 })
  const secondNote = await threadNote(driver, secondId)
  await driver.assertTrue(secondNote.id !== note.id, '两章不能共用笔记', { expected: '不同笔记', actual: secondNote.id })
  await driver.assertEqual(secondNote.bodyMarkdown, secondDraft, '第二章保存的正文')
  const firstNote = await threadNote(driver, threadId)
  await driver.assertEqual(
    [firstNote.id, firstNote.revision, firstNote.bodyMarkdown],
    [note.id, note.revision, draftBody], '写第二章不改第一章笔记',
  )
  await driver.assertEqual(await threadCount(driver), 2, '两章各有一条线程')
  await driver.proof('10b-second-chapter-saved')
  const state = {
    recall: await saveRecall(driver, documentId, unitId),
    second: {
      unitId: units[1].id, threadId: secondId, noteId: secondNote.id,
      noteRevision: secondNote.revision, draftBody: secondDraft,
    },
    documentId,
    unitId,
    threadId,
    title,
    draftBody,
    noteId: note.id,
    noteRevision: note.revision,
    threads: 2,
  }
  await driver.writeEvidence('drive-state.json', `${JSON.stringify(state, null, 2)}\n`)
  return {
    ...state,
    nextAction,
    draftRestored: true,
    coachBoundary: capability.reason,
    explicitStart: true,
    readingCreatesNoThread: true,
    startIdempotent: true,
    coachNowPlanRead: true,
    coachNowStartReturnsThread: true,
  }
}

// --- Phase 2: the same isolated data root, after a backend restart --------

async function runRestartRecovery(driver) {
  const { uiUrl } = driver.config
  const state = JSON.parse(await driver.readEvidence('drive-state.json'))
  const repeatAttemptId = await reopenRecall(driver, state)

  // The normal entry, not a remembered deep link: the thread list the user sees
  // after reopening the app.
  await driver.goto(`${uiUrl}/threads`)
  await driver.assertVisible(TARGET.linkContaining(state.title), { timeout: 30_000 })
  await driver.click(TARGET.linkContaining(state.title))
  await driver.waitForUrl(new RegExp(`/threads/${state.threadId}$`), { timeout: 30_000 })
  await driver.assertVisible(TARGET.role('heading', state.title), { timeout: 30_000 })
  const threads = await threadCount(driver)
  await driver.assertEqual(threads, state.threads, '后端重启后线程列表的行数')
  await driver.action('thread-reopened-after-restart', { threadId: state.threadId, threads })
  await driver.proof('11-thread-reopened-after-restart')

  await openPitfallView(driver)
  await driver.assertValue(TARGET.label('坑点笔记正文'), state.draftBody, { timeout: 30_000 })
  const note = await threadNote(driver, state.threadId)
  await driver.assertEqual(note.id, state.noteId, '重开线程读到的笔记 id')
  await driver.assertEqual(note.bodyMarkdown, state.draftBody, '重启后读到的草稿正文')
  await driver.assertEqual(note.revision, state.noteRevision, '重启后读到的草稿版本号')
  await driver.action('draft-restored-after-restart', { threadId: state.threadId, noteId: note.id, revision: note.revision })
  await driver.proof('12-draft-restored-after-restart')

  // The explicit start action must still resolve to the thread created before the
  // restart, with the same source unit and the same draft revision.
  await driver.goto(`${uiUrl}/analysis/${encodeURIComponent(state.documentId)}`)
  await driver.assertVisible(TARGET.css('[data-unit-list-status="ready"]'), { timeout: 45_000 })
  await driver.click(TARGET.inside(`article[data-unit-id="${state.unitId}"]`, 'button', '开始学习'))
  await driver.waitForUrl(new RegExp(`/threads/${state.threadId}$`), { timeout: 45_000 })
  await driver.assertVisible(TARGET.role('tab', '坑点笔记', { match: 'substring' }), { timeout: 45_000 })
  const threadsAfterStart = await threadCount(driver)
  await driver.assertEqual(threadsAfterStart, state.threads, '重启后点开始学习新增的 study_threads 行数')
  const reopened = await threadBundle(driver, state.threadId)
  const source = reopened?.sourceState?.source ?? null
  await driver.assertEqual(
    { documentId: source?.documentId ?? null, learningUnitId: source?.learningUnitId ?? null },
    { documentId: state.documentId, learningUnitId: state.unitId },
    '重启后线程的来源单元',
  )
  const reopenedNote = reopened?.artifactNoteState?.note ?? null
  await driver.assertEqual(
    { noteId: reopenedNote?.id ?? null, revision: reopenedNote?.revision ?? null },
    { noteId: state.noteId, revision: state.noteRevision },
    '重启后点开始学习读到的草稿身份',
  )
  await openPitfallView(driver)
  await driver.assertValue(TARGET.label('坑点笔记正文'), state.draftBody)
  await driver.action('same-thread-after-restart', {
    threadId: state.threadId,
    documentId: state.documentId,
    unitId: state.unitId,
    threads: threadsAfterStart,
    noteRevision: reopenedNote.revision,
  })
  await driver.proof('13-same-thread-after-restart')

  const secondId = await openSecondChapter(driver, state.documentId, state.second.unitId)
  await driver.assertEqual(secondId, state.second.threadId, '重启后第二章仍打开原线程')
  await driver.assertValue(TARGET.label('坑点笔记正文'), state.second.draftBody)
  const secondNote = await threadNote(driver, secondId)
  await driver.assertEqual(
    [secondNote.id, secondNote.revision, secondNote.bodyMarkdown],
    [state.second.noteId, state.second.noteRevision, state.second.draftBody],
    '重启后第二章笔记身份、版本和正文',
  )
  await driver.assertEqual(await threadCount(driver), state.threads, '重开第二章不创建线程')
  await driver.proof('14-second-chapter-restored')

  return {
    recall: state.recall,
    repeatAttemptId,
    second: state.second,
    threadId: state.threadId,
    documentId: state.documentId,
    unitId: state.unitId,
    noteId: state.noteId,
    noteRevision: state.noteRevision,
    draftRestored: true,
    threadListUnchanged: true,
    startStillIdempotent: true,
  }
}

// --- 记录的 API 事实（#684）-------------------------------------------------
//
// 一条被记录的 API 响应用原来只有一种含义：`status >= 500` 就是浏览器旅程故障。
// 在这个验证脚本自己的无模型模式下，这个判据是错的：`GET
// /api/artifacts/explainers?checkModel=true` 按产品契约回 503
// `MODEL_NOT_CONFIGURED`（`ModelUnavailable` -> `backend/app/main.py` 里唯一的
// handler；前端 `use-explainer-cache.ts` 显式识别它），而
// `scripts/verify-backend-flow.sh` 就是带 `ZHIFAN_LLM_ENABLED=0` 启动后端的。
// 把这条设计内的拒绝当成驱动故障，会让 40 条断言全过的旅程 FAIL（#684）。
//
// 除它以外一律不放行。下面五条必须同时成立，缺一条仍记失败：
//   1. 本次运行确实是无模型模式（`llmEnabled === false`，来自启动脚本的环境，
//      不靠猜、不默认成立）；
//   2. 响应与被测后端同源；
//   3. 请求是旅程预期的那个：`GET /api/artifacts/explainers`、`checkModel=true`，
//      且 `learningUnitId` / `studyThreadId` 恰好给一个（与后端入参契约一致）；
//   4. 状态恰好 503；
//   5. 响应体 `detail.code` 恰好是 `MODEL_NOT_CONFIGURED`——从响应体里认，不靠状态码猜。
// 其它 5xx、读不到响应体、响应体解析失败、以及其它契约码一律仍是失败。
// 放行也不等于丢弃：它照样以独立计数与条目进 `browser-contract-refusals*.json`。

/** `ZHIFAN_LLM_ENABLED` 里表示「没有模型」的取值。 */
export const LLM_DISABLED_VALUES = ['0', 'false', 'off', 'no']

/**
 * `ZHIFAN_LLM_ENABLED` -> `true` / `false`；这次运行没说就是 `null`。
 * 保持纯函数：读进程环境是驱动的事，这里只解析。没写、写空一律 `null`，
 * 而 `null` 永远不放行（见 `contractRefusalCode`）。
 */
export function llmEnabledFromEnv(raw) {
  if (raw === undefined || raw === null || String(raw).trim() === '') return null
  return !LLM_DISABLED_VALUES.includes(String(raw).trim().toLowerCase())
}

/** 唯一一个「无模型拒绝」属于契约、不属于故障的请求。 */
export const MODEL_NOT_CONFIGURED_REFUSAL = {
  method: 'GET',
  pathname: '/api/artifacts/explainers',
  queryFlag: 'checkModel',
  queryTargets: ['learningUnitId', 'studyThreadId'],
  status: 503,
  code: 'MODEL_NOT_CONFIGURED',
}

/** 2xx/3xx 不记；其余都记，包括状态为 0 或缺失的网络错误。 */
export function isRecordedApiStatus(status) {
  const numeric = Number(status)
  return !(Number.isFinite(numeric) && numeric >= 200 && numeric < 400)
}

/** 这条响应带的契约码；不是契约拒绝就 `null`。 */
function contractRefusalCode({ apiUrl, llmEnabled, method, url, status, bodyText }) {
  const route = MODEL_NOT_CONFIGURED_REFUSAL
  if (llmEnabled !== false) return null
  if (Number(status) !== route.status) return null
  if (String(method ?? '').toUpperCase() !== route.method) return null
  let target
  try {
    target = new URL(url)
    if (target.origin !== new URL(apiUrl).origin) return null
  } catch (error) {
    return null
  }
  if (target.pathname !== route.pathname) return null
  if (target.searchParams.get(route.queryFlag) !== 'true') return null
  const targets = route.queryTargets.filter((name) => (target.searchParams.get(name) ?? '').length > 0)
  if (targets.length !== 1) return null
  let body
  try {
    body = JSON.parse(String(bodyText ?? ''))
  } catch (error) {
    return null
  }
  const detail = body?.detail
  const code = detail && typeof detail === 'object' ? detail.code : null
  return code === route.code ? code : null
}

/**
 * 一条被记录的 API 响应到底是什么：不记时 `null`，否则
 * `{ kind: 'refusal' | 'failure', fact }`。两个驱动问的是同一个问题，所以判据只在这里。
 */
export function classifyApiResponse(input) {
  if (!isRecordedApiStatus(input.status)) return null
  const code = contractRefusalCode(input)
  if (code) {
    return {
      kind: 'refusal',
      fact: {
        url: input.url,
        status: MODEL_NOT_CONFIGURED_REFUSAL.status,
        method: MODEL_NOT_CONFIGURED_REFUSAL.method,
        code,
      },
    }
  }
  // 形状与改动前一致：真实故障读起来没有变化。
  return { kind: 'failure', fact: { url: input.url, status: input.status } }
}

/**
 * 把本阶段「产品按契约拒绝」单独写成证据文件。
 *
 * 不并进 `browser-result*.json` / `browser-console.json`：那两个文件的字段正被
 * `scripts/verify-backend-flow.sh` 的 jq 断言消费。事实仍然逐阶段落盘，带计数。
 */
export async function writeContractRefusals(driver) {
  const refusals = driver.contractRefusals ?? []
  const name = driver.phase === 'primary' ? 'browser-contract-refusals.json' : 'browser-contract-refusals-restart.json'
  await driver.writeEvidence(
    name,
    `${JSON.stringify({ phase: driver.phase, driver: driver.driverName, count: refusals.length, contractRefusals: refusals }, null, 2)}\n`,
  )
  console.log(`[journey] contractRefusals=${refusals.length} -> ${name}${refusals.length ? ` ${JSON.stringify(refusals)}` : ''}`)
}
