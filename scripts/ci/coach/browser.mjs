import { chromium, expect } from '@playwright/test'
import assert from 'node:assert/strict'

const topic = '搞懂二叉树遍历'
const browser = await chromium.launch()
try {
  const page = await browser.newPage({ locale: 'zh-CN' })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  for (const url of ['http://127.0.0.1:8010/health', 'http://127.0.0.1:5173/']) {
    await expect.poll(async () => fetch(url).then(r => r.ok).catch(() => false),
      { timeout: 45000 }).toBe(true)
  }
  await page.goto('http://127.0.0.1:5173/')
  await page.getByLabel('想学的主题或问题').fill(topic)
  const created = page.waitForResponse(r => r.request().method() === 'POST'
    && new URL(r.url()).pathname === '/api/study-threads')
  await page.getByRole('button', { name: '开始学习', exact: true }).click()
  const response = await created
  assert.ok(response.ok(), String(response.status()))
  const { bundle } = await response.json()
  assert.equal(bundle.thread.title, topic)
  await page.waitForURL(url => url.href.includes(bundle.thread.id))
  await page.reload()
  await expect(page.getByText(topic, { exact: true }).first()).toBeVisible({ timeout: 15000 })
  assert.deepEqual(errors, [])
  console.log(JSON.stringify({ topic, created: true, reloaded: true, chromium: browser.version() }))
} finally {
  await browser.close()
}
