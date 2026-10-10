/// <reference types="node" />
import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:net'
import { resolve } from 'node:path'
import process from 'node:process'
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useRoutes } from 'react-router-dom'
import { afterAll, beforeAll, expect, it, vi } from 'vitest'

let server: ChildProcess
let base: string
let Reader: typeof import('./ReadingPage').ReadingPage
let api: typeof import('@/lib/api')
let createAppRoutes: typeof import('@/routes').createAppRoutes
let Desktop: typeof import('./DesktopPage').DesktopPage
let fixtures: Record<string, { documentId: string; unitId: string; chunkId: string }>

beforeAll(async () => {
  const port = await new Promise<number>((resolve) => {
    const socket = createServer()
    socket.listen(0, '127.0.0.1', () => {
      const address = socket.address()
      const chosen = typeof address === 'object' && address ? address.port : 0
      socket.close(() => resolve(chosen))
    })
  })
  base = `http://127.0.0.1:${port}`
  server = spawn('bash', ['scripts/backend-python.sh', 'tests/reading_server.py', String(port), '--fixtures'], {
    cwd: resolve(process.cwd(), '..'), stdio: ['ignore', 'pipe', 'pipe'],
  })
  let output = ''
  server.stdout?.on('data', (data: Buffer) => { output += data.toString() })
  server.stderr?.on('data', (data: Buffer) => { output += data.toString() })
  let ready = false
  for (let i = 0; i < 100; i++) {
    if (server.exitCode !== null) throw new Error(`isolated backend failed: ${output}`)
    try { ready = (await fetch(`${base}/health`)).ok } catch { /* startup */ }
    if (ready) break
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
  if (!ready) throw new Error(`isolated backend did not start: ${output}`)
  const manifest = output.split('\n').find((line) => line.startsWith('READING_FIXTURES='))
  if (!manifest) throw new Error(`four-format fixture manifest missing: ${output}`)
  fixtures = JSON.parse(manifest.slice('READING_FIXTURES='.length)) as typeof fixtures
  Object.assign(globalThis, { __ZHIFAN_VERSION__: 'test', __ZHIFAN_CHANNEL__: 'test', __ZHIFAN_DISPLAY_VERSION__: 'test' })
  vi.stubEnv('VITE_API_BASE_URL', base)
  vi.resetModules()
  api = await import('@/lib/api')
  ;({ ReadingPage: Reader } = await import('./ReadingPage'))
  ;({ createAppRoutes } = await import('@/routes'))
  ;({ DesktopPage: Desktop } = await import('./DesktopPage'))
}, 20000)

afterAll(async () => {
  if (server && server.exitCode === null) {
    const stopped = new Promise<void>((resolve) => server.once('exit', () => resolve()))
    server.kill('SIGTERM')
    await stopped
  }
  vi.unstubAllEnvs()
})

const code = "def f():\n    value = 'lesson_chart.png'\n\treturn value\n"
const input = '# 阅读主题\n\n第一段。\n\n第二段。\n\n```python\n' + code.repeat(80) + '```\n'

async function importMaterial() {
  // Node fetch cannot encode jsdom's browser FormData implementation.
  const boundary = 'zhifan-fixed-reading-boundary'
  const body = `--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="fixed-reading.md"\r\nContent-Type: text/markdown\r\n\r\n${input}\r\n--${boundary}--\r\n`
  const response = await fetch(`${base}/api/documents/upload`, { method: 'POST', body, headers: { 'Content-Type': `multipart/form-data; boundary=${boundary}` } })
  expect(response.status, await response.clone().text()).toBe(200)
  const { documentId } = await response.json() as { documentId: string }
  const units = await api.generateLearningUnits(documentId)
  const unit = units.units.find((u) => u.sourceRefs.some((s) => s.excerpt.includes('def f():')))!
  expect(unit).toBeDefined()
  return { documentId, unit }
}

it('reads real backend long body and source in React, then returns to workbench route', async () => {
  const { documentId, unit } = await importMaterial()
  const body = await api.getLearningUnitReading(documentId, unit.id)
  const view = render(<MemoryRouter initialEntries={[`/read/${documentId}/${unit.id}?chunkId=${unit.sourceRefs[0].chunkId}`]}><Routes>
    <Route path="/read/:documentId/:unitId" element={<Reader />} />
    <Route path="/study/:documentId" element={<p>主动回忆工作台入口</p>} />
  </Routes></MemoryRouter>)
  await screen.findByRole('heading', { name: 'fixed-reading', level: 1 })
  const actual = Array.from(view.container.querySelectorAll('pre')).map((p) => p.textContent).join('\n')
  expect(actual).toBe(body.blocks.map((b) => b.text).join('\n'))
  expect(actual).toContain(code.repeat(80))
  expect(screen.getByText('原文依据与逻辑位置')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('link', { name: /返回学习工作台/ }))
  expect(await screen.findByText('主动回忆工作台入口')).toBeInTheDocument()
})

it.each(['md', 'docx', 'pdf', 'pptx'])('renders full %s fixture from the real API with exact source target', async (suffix) => {
  const { documentId, unitId, chunkId } = fixtures[suffix]
  const body = await api.getLearningUnitReading(documentId, unitId)
  const view = render(<MemoryRouter initialEntries={[`/read/${documentId}/${unitId}?chunkId=${chunkId}`]}><BrowserRoutes /></MemoryRouter>)
  await screen.findByText('持久化正文（非规则摘要）')
  const actual = Array.from(view.container.querySelectorAll('pre')).map((p) => p.textContent).join('\n')
  expect(actual).toBe(body.blocks.map((b) => b.text).join('\n'))
  expect(document.getElementById(`chunk-${chunkId}`)).toBeInTheDocument()
  if (suffix === 'md') {
    expect(actual.match(/def sample\(\):/g)).toHaveLength(100)
    expect(actual).toContain("\n    API_KEY = 'not-a-secret-test-value'\n\treturn lesson_chart.png  ")
    expect(screen.getAllByText(/Markdown 行/).length).toBeGreaterThan(1)
  } else if (suffix === 'docx') {
    expect(actual).toContain('Name | Value\nlesson_chart.png | 42')
    expect(screen.getAllByText(/DOCX 正文块/).length).toBeGreaterThan(1)
  } else {
    const prefix = suffix === 'pdf' ? 'PDF 页' : '幻灯片'
    expect(screen.getByRole('heading', { name: `${prefix} 1` })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: `${prefix} 2` })).toBeInTheDocument()
    expect(screen.getByText(/不是精确字符引用/)).toBeInTheDocument()
  }
})

function BrowserRoutes() { return useRoutes(createAppRoutes()) }

it('navigates from the real learning map to body and back to the real workbench', async () => {
  const { documentId } = await importMaterial()
  render(<MemoryRouter initialEntries={[`/analysis/${documentId}`]}><BrowserRoutes /></MemoryRouter>)
  const entry = await screen.findByRole('link', { name: '阅读完整正文' })
  fireEvent.click(entry)
  await screen.findByText('持久化正文（非规则摘要）')
  fireEvent.click(screen.getByRole('link', { name: /返回学习工作台/ }))
  expect(await screen.findByText('当前阶段：')).toBeInTheDocument()
})

it('opens real persisted question evidence from the workbench and returns to the same unit', async () => {
  const { documentId, unitId } = fixtures.docx
  render(<MemoryRouter initialEntries={[{ pathname: `/study/${documentId}`, state: { unitId } }]}><BrowserRoutes /></MemoryRouter>)
  fireEvent.click(await screen.findByRole('button', { name: '跳过本题' }))
  fireEvent.click(await screen.findByRole('button', { name: '查看原文依据' }))
  await screen.findByText('持久化正文（非规则摘要）')
  expect(getReadingUnitLink()).toHaveAttribute('href', `/study/${documentId}`)
  expect(screen.getAllByText(/DOCX 正文块/).length).toBeGreaterThan(1)
  fireEvent.click(getReadingUnitLink())
  expect(await screen.findByText('当前阶段：')).toBeInTheDocument()
})

function getReadingUnitLink() { return screen.getByRole('link', { name: /返回学习工作台/ }) }

it.each(['browser', 'desktop'])('reader reachable through real %s route tree with no API key', async (environment) => {
  const { documentId, unit } = await importMaterial()
  render(<MemoryRouter initialEntries={[`/read/${documentId}/${unit.id}`]}>
    {environment === 'desktop' ? <Desktop /> : <BrowserRoutes />}
  </MemoryRouter>)
  await screen.findByRole('heading', { name: 'fixed-reading', level: 1 })
  expect(screen.getByText('持久化正文（非规则摘要）')).toBeInTheDocument()
})
