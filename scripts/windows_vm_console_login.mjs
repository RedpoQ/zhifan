#!/usr/bin/env node
// One-time-per-boot console login for the Omarchy Windows VM through its noVNC web console.
import fs from 'node:fs'
import path from 'node:path'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)
let chromium
try {
  ({ chromium } = require('playwright'))
} catch {
  ({ chromium } = require('@playwright/test'))
}

const credentialsFile = path.join(process.env.HOME, '.config', 'windows', 'credentials')
const credentials = Object.fromEntries(
  fs.readFileSync(credentialsFile, 'utf8').split('\n').filter(Boolean).map((line) => {
    const index = line.indexOf('=')
    return [line.slice(0, index), line.slice(index + 1)]
  }),
)
const executablePath = process.env.ZHIFAN_CHROME || '/usr/bin/google-chrome-stable'

async function main() {
  const browser = await chromium.launch({
    executablePath: fs.existsSync(executablePath) ? executablePath : undefined,
    args: ['--no-sandbox'],
  })
  try {
    const context = await browser.newContext({
      viewport: { width: 1280, height: 800 },
      httpCredentials: { username: credentials.USERNAME, password: credentials.PASSWORD },
    })
    const page = await context.newPage()
    await page.goto('http://127.0.0.1:8006/', { timeout: 20000 })
    await page.waitForTimeout(3500)
    await page.mouse.click(640, 400)
    await page.keyboard.press('Shift')
    await page.waitForTimeout(1500)
    await page.mouse.click(640, 461)
    await page.waitForTimeout(300)
    await page.keyboard.type(credentials.PASSWORD, { delay: 60 })
    await page.waitForTimeout(200)
    await page.keyboard.press('Enter')
    await page.waitForTimeout(12000)
    await page.screenshot({ path: '/tmp/zhifan-winvm-console.png' })
    console.log('console login attempted')
  } finally {
    await browser.close()
  }
}

main().catch((error) => {
  console.error(`console login failed: ${error.message}`)
  process.exit(1)
})
