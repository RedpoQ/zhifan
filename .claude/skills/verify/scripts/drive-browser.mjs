import { createRequire } from 'node:module'
import { appendFile, mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendPackage = path.resolve(fileURLToPath(new URL('../../../../frontend/package.json', import.meta.url)))
const require = createRequire(frontendPackage)
const { chromium, expect } = require('@playwright/test')

const evidence = process.env.VERIFY_EVIDENCE
const uiUrl = process.env.VERIFY_UI_URL
const apiUrl = process.env.VERIFY_API_URL
const samplePath = process.env.VERIFY_SAMPLE
const expectedVersion = process.env.VERIFY_VERSION

for (const [name, value] of Object.entries({ VERIFY_EVIDENCE: evidence, VERIFY_UI_URL: uiUrl, VERIFY_API_URL: apiUrl, VERIFY_SAMPLE: samplePath, VERIFY_VERSION: expectedVersion })) {
  if (!value) throw new Error(`${name} is required`)
}

await mkdir(evidence, { recursive: true })
const actionLog = path.join(evidence, 'browser-actions.jsonl')
await writeFile(actionLog, '')

async function action(page, name, details = {}) {
  const row = { at: new Date().toISOString(), name, url: page.url(), ...details }
  await appendFile(actionLog, `${JSON.stringify(row)}\n`)
}

async function proof(page, name) {
  await page.screenshot({ path: path.join(evidence, `${name}.png`), fullPage: true })
  await writeFile(path.join(evidence, `${name}.aria.txt`), await page.locator('body').ariaSnapshot())
  await action(page, 'proof-captured', { artifact: name })
}

const browser = await chromium.launch({ headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
const page = await context.newPage()
const pageErrors = []
const consoleErrors = []
const apiFailures = []
page.on('pageerror', (error) => pageErrors.push(String(error)))
page.on('console', (message) => {
  if (message.type() === 'error') consoleErrors.push(message.text())
})
page.on('response', (response) => {
  if (response.url().startsWith(apiUrl) && response.status() >= 500) {
    apiFailures.push({ url: response.url(), status: response.status() })
  }
})

try {
  await page.goto(`${uiUrl}/upload`, { waitUntil: 'networkidle' })
  await expect(page.getByRole('heading', { name: '资料中心', exact: true })).toBeVisible()
  await expect(page.getByText(`${expectedVersion} 本地版`, { exact: true }).filter({ visible: true }).first()).toBeVisible()
  const uiVersion = await page.evaluate(() => document.body.innerText)
  if (!uiVersion.includes(`${expectedVersion} 本地版`)) throw new Error('UI version label does not match VERSION.json')
  await expect(page.locator('[data-materials-status="empty"]')).toHaveCount(1)
  await expect(page.getByText('还没有已保存的资料', { exact: true })).toBeVisible()
  await action(page, 'open-upload', { emptyState: true })
  await proof(page, '01-upload-empty')

  await page.getByLabel('上传资料文件').setInputFiles(samplePath)
  await expect(page.locator('[data-upload-status="ready"]')).toHaveCount(1, { timeout: 30_000 })
  const material = page.locator('[data-material-id][data-material-status="ready"]').first()
  await expect(material).toBeVisible()
  const documentId = await material.getAttribute('data-material-id')
  if (!documentId) throw new Error('uploaded material has no document id')
  const title = path.basename(samplePath, path.extname(samplePath))
  await expect(material.getByRole('heading', { name: title, exact: true })).toBeVisible()
  await action(page, 'upload-confirmed', { documentId, title })
  await proof(page, '02-upload-ready')

  await material.getByRole('button', { name: '用这份资料开始学习', exact: true }).click()
  await page.waitForURL((url) => url.pathname === '/' && url.searchParams.get('documentId') === documentId)
  const unitSelect = page.getByLabel('学习单元', { exact: true })
  await expect(unitSelect).toBeVisible()
  await expect.poll(() => unitSelect.locator('option').count()).toBeGreaterThan(1)
  const unitId = await unitSelect.locator('option').nth(1).getAttribute('value')
  if (!unitId) throw new Error('source picker returned no learning unit id')
  await unitSelect.selectOption(unitId)
  await page.getByRole('button', { name: '使用该资料位置', exact: true }).click()
  await page.getByLabel('我现在卡在哪件事 / 这轮想解决什么问题？').fill('如何用自己的话解释主动回忆，并说明间隔练习的作用？')
  await page.getByLabel('简短标题（可选，留空会自动从问题提取）').fill('验证：主动回忆学习线程')
  await page.getByRole('button', { name: '开始这个学习线程', exact: true }).click()
  await page.waitForURL(/\/threads\/[^/]+$/)
  await expect(page.getByRole('heading', { name: '验证：主动回忆学习线程', exact: true })).toBeVisible()
  const threadId = new URL(page.url()).pathname.split('/').pop()
  await action(page, 'thread-created', { documentId, unitId, threadId })
  await proof(page, '03-thread-created')

  const draftBody = '主动回忆是先自己检索答案，再核对反馈。间隔练习把多次检索分散开，避免只在一次学习中制造熟悉感。'
  await page.getByLabel('作品笔记正文').fill(draftBody)
  await expect(page.getByTestId('draft-save-status')).toHaveText('已自动保存', { timeout: 15_000 })
  await action(page, 'draft-autosaved', { threadId })
  await proof(page, '04-draft-saved')

  await page.reload({ waitUntil: 'networkidle' })
  await expect(page.getByRole('heading', { name: '验证：主动回忆学习线程', exact: true })).toBeVisible()
  await expect(page.getByLabel('作品笔记正文')).toHaveValue(draftBody)
  await action(page, 'persistence-after-reload', { threadId, draftRestored: true })
  await proof(page, '05-draft-restored')

  await page.getByRole('button', { name: '打开教练', exact: true }).click()
  await expect(page.getByRole('complementary', { name: 'Agent', exact: true })).toBeVisible()
  await expect(page.getByText('Agent 暂不可用', { exact: true })).toBeVisible()
  const capabilityResponse = await page.request.get(`${apiUrl}/api/agent/capability`)
  const capability = await capabilityResponse.json()
  await writeFile(path.join(evidence, 'agent-capability.json'), `${JSON.stringify(capability, null, 2)}\n`)
  if (!(capability.selectionReady === false || capability.credential_configured === false)) {
    throw new Error(`isolated coach unexpectedly reports a usable provider: ${JSON.stringify(capability)}`)
  }
  await action(page, 'coach-no-provider-boundary', { selectionReady: capability.selectionReady, credentialConfigured: capability.credential_configured, reason: capability.reason })
  await proof(page, '06-coach-no-provider')

  await page.goto(`${uiUrl}/threads`, { waitUntil: 'networkidle' })
  await page.getByRole('link', { name: /验证：主动回忆学习线程/ }).click()
  await page.waitForURL(new RegExp(`/threads/${threadId}$`))
  await expect(page.getByLabel('作品笔记正文')).toHaveValue(draftBody)
  await action(page, 'thread-reopened-from-list', { threadId, draftRestored: true })
  await proof(page, '07-thread-reopened')

  if (pageErrors.length || apiFailures.length) {
    throw new Error(`browser/API errors: ${JSON.stringify({ pageErrors, apiFailures })}`)
  }
  await writeFile(path.join(evidence, 'browser-result.json'), `${JSON.stringify({ result: 'PASS', documentId, unitId, threadId, title, draftRestored: true, coachBoundary: capability.reason, pageErrors, apiFailures }, null, 2)}\n`)
  await writeFile(path.join(evidence, 'browser-console.json'), `${JSON.stringify({ pageErrors, consoleErrors, apiFailures }, null, 2)}\n`)
  console.log(JSON.stringify({ result: 'PASS', documentId, unitId, threadId, evidence }))
} catch (error) {
  await proof(page, '99-failure').catch(() => {})
  await writeFile(path.join(evidence, 'browser-console.json'), `${JSON.stringify({ pageErrors, consoleErrors, apiFailures }, null, 2)}\n`)
  throw error
} finally {
  await context.close()
  await browser.close()
}
