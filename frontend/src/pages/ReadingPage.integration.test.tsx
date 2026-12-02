/// <reference types="node" />
import { spawn, type ChildProcess } from 'node:child_process'
import { once } from 'node:events'
import { resolve } from 'node:path'
import process from 'node:process'
import { createInterface } from 'node:readline'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useRoutes } from 'react-router-dom'
import { afterAll, beforeAll, expect, it, vi } from 'vitest'

let server: ChildProcess
let base: string
let Reader: typeof import('./ReadingPage').ReadingPage
let api: typeof import('@/lib/api')
let createAppRoutes: typeof import('@/routes').createAppRoutes
let Desktop: typeof import('./DesktopPage').DesktopPage
let fixtures: Record<string, { documentId: string; unitId: string; chunkId: string }>

function startReadingServer() {
  // Python binds port 0 itself and holds the socket for its entire lifetime.
  // Keep the PDF parser in the same process group for cleanup.
  const child = spawn('bash', ['scripts/backend-python.sh', 'tests/reading_server.py', '0', '--fixtures'], {
    cwd: resolve(process.cwd(), '..'), stdio: ['ignore', 'pipe', 'pipe'], detached: true,
  })
  server = child
  return new Promise<{ port: number; manifest: string }>((resolve, reject) => {
    let output = ''
    let manifest: string | undefined
    const lines = createInterface({ input: child.stdout })
    const remember = (line: string) => { output = (output + line).slice(-8192) }
    const timeout = setTimeout(() => fail('timed out after 30s'), 30_000)
    const fail = (reason: string) => {
      clearTimeout(timeout)
      reject(new Error(`isolated reading backend ${reason}\n${output}`))
    }
    child.stderr.setEncoding('utf8').on('data', remember)
    child.once('error', (error) => fail(`could not spawn (${error.message})`))
    child.once('close', (code, signal) => fail(`closed before readiness (${signal ?? code})`))
    lines.on('line', (line) => {
      remember(`${line}\n`)
      if (line.startsWith('READING_FIXTURES=')) manifest = line.slice('READING_FIXTURES='.length)
      if (!line.startsWith('READING_READY=')) return
      const port = Number(line.slice('READING_READY='.length))
      if (!manifest || !Number.isInteger(port) || port < 1 || port > 65535) {
        fail('reported an invalid ready message')
        return
      }
      clearTimeout(timeout)
      resolve({ port, manifest })
    })
  })
}

beforeAll(async () => {
  const ready = await startReadingServer()
  base = `http://127.0.0.1:${ready.port}`
  fixtures = JSON.parse(ready.manifest) as typeof fixtures
  vi.stubGlobal('__ZHIFAN_VERSION__', 'test')
  vi.stubGlobal('__ZHIFAN_CHANNEL__', 'test')
  vi.stubGlobal('__ZHIFAN_DISPLAY_VERSION__', 'test')
  vi.stubEnv('VITE_API_BASE_URL', base)
  vi.resetModules()

  // The desktop route tree now mounts the startup gate first. These tests exercise the
  // route content, not startup, so give the gate a healthy backend without a real Tauri host.
  vi.doMock("@/lib/desktop-api", async (importOriginal) => {
    const actual = await importOriginal<typeof import("@/lib/desktop-api")>()
    return {
      ...actual,
      getBackendStatus: vi.fn(async () => ({
        running: true,
        healthy: true,
        has_child: true,
        controlled_by_desktop: true,
        port: 8010,
        port_in_use: true,
        status: "running",
        message: "test backend",
        recent_logs: [],
        last_error: null,
        last_health_error: null,
        last_exit_code: null,
        command: null,
        cwd: null,
      })),
      startBackend: vi.fn(async () => "Backend already running"),
    }
  })
  api = await import('@/lib/api')
  ;({ ReadingPage: Reader } = await import('./ReadingPage'))
  ;({ createAppRoutes } = await import('@/routes'))
  ;({ DesktopPage: Desktop } = await import('./DesktopPage'))
}, 45000)

function stopReadingGroup(pid: number, signal: NodeJS.Signals) {
  try {
    process.kill(-pid, signal)
  } catch (error) {
    if (!(error instanceof Error && 'code' in error && error.code === 'ESRCH')) throw error
  }
}

afterAll(async () => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.doUnmock('@/lib/desktop-api')
  if (!server?.pid) return
  const pid = server.pid
  stopReadingGroup(pid, 'SIGTERM')
  if (server.exitCode !== null || server.signalCode !== null) return
  try {
    await once(server, 'exit', { signal: AbortSignal.timeout(3_000) })
  } catch (error) {
    if (!(error instanceof Error && error.name === 'AbortError')) throw error
    stopReadingGroup(pid, 'SIGKILL')
    await once(server, 'exit', { signal: AbortSignal.timeout(1_000) })
  }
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
    <Route path="/study/:documentId" element={<p>{workbenchStub}</p>} />
  </Routes></MemoryRouter>)
  await screen.findByRole('heading', { name: 'fixed-reading', level: 1 })
  const actual = Array.from(view.container.querySelectorAll('pre')).map((p) => p.textContent).join('\n')
  expect(actual).toBe(body.blocks.map((b) => b.text).join('\n'))
  expect(actual).toContain(code.repeat(80))
  expect(screen.getByRole('complementary')).toHaveTextContent('原文依据与逻辑位置')
  fireEvent.click(screen.getByRole('link', { name: /旧版训练/ }))
  expect(await screen.findByText(workbenchStub)).toBeInTheDocument()
})

it.each(['md', 'docx', 'pdf', 'pptx'])('renders full %s fixture from the real API with exact source target', async (suffix) => {
  const { documentId, unitId, chunkId } = fixtures[suffix]
  const body = await api.getLearningUnitReading(documentId, unitId)
  const view = render(<MemoryRouter initialEntries={[`/read/${documentId}/${unitId}?chunkId=${chunkId}`]}><BrowserRoutes /></MemoryRouter>)
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-reading-body-status]')).not.toBeNull(),
  )
  const actual = Array.from(view.container.querySelectorAll('pre')).map((p) => p.textContent).join('\n')
  expect(actual).toBe(body.blocks.map((b) => b.text).join('\n'))
  expect(globalThis.document.getElementById(`chunk-${chunkId}`)).toBeInTheDocument()
  if (suffix === 'md') {
    expect(actual.match(/def sample\(\):/g)).toHaveLength(100)
    expect(actual).toContain("\n    API_KEY = 'not-a-secret-test-value'\n\treturn lesson_chart.png  ")
    expect(globalThis.document.querySelectorAll('[data-source-location-status]').length).toBeGreaterThan(1)
  } else if (suffix === 'docx') {
    expect(actual).toContain('Name | Value\nlesson_chart.png | 42')
    expect(globalThis.document.querySelectorAll('[data-source-location-status]').length).toBeGreaterThan(1)
  } else {
    // 页/幻灯片范围：块标题带 location 状态与编号，断言读属性而不是逐字标题。
    expect(
      Array.from(globalThis.document.querySelectorAll('[data-block-location-status]')).map((node) =>
        node.getAttribute('data-block-location-status'),
      ),
    ).toEqual([`${suffix === 'pdf' ? 'page' : 'slide'}:1`, `${suffix === 'pdf' ? 'page' : 'slide'}:2`])
    // 整棵路由树里还有外壳侧栏（aria-label="应用导航"），来源面板是另一个 complementary。
    const sourcePanel = screen
      .getAllByRole('complementary')
      .find((panel) => panel.getAttribute('aria-label') !== '应用导航')
    expect(sourcePanel).toHaveTextContent(/不是精确字符引用/)
  }
})

// 路由桩文案：断言读同一处来源。
const workbenchStub = '主动回忆工作台入口'

/** 回忆页与记录视图的 `role="status"` 文案：按区域取证，不按文本节点。 */
function statusTexts(): string[] {
  return screen.queryAllByRole('status').map((node) => node.textContent ?? '')
}

function BrowserRoutes() { return useRoutes(createAppRoutes()) }

it('navigates from the real learning map to body and back to the real workbench', async () => {
  const { documentId } = await importMaterial()
  render(<MemoryRouter initialEntries={[`/analysis/${documentId}`]}><BrowserRoutes /></MemoryRouter>)
  // 这一跳要等真实后端返回学习地图投影，默认 1s 预算在并发下不够；断言不变，只给 I/O 边界显式预算。
  const entry = (await screen.findAllByRole('link', { name: '阅读完整正文' }, { timeout: 5000 }))[0]
  fireEvent.click(entry)
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-reading-body-status]')).not.toBeNull(),
  )
  fireEvent.click(screen.getByRole('link', { name: /旧版训练/ }))
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-workbench-stage]')).not.toBeNull(),
  )
})

it('enters basic recall directly from a unit without a reading prerequisite', async () => {
  const { documentId } = fixtures.md
  render(<MemoryRouter initialEntries={[`/analysis/${documentId}`]}><BrowserRoutes /></MemoryRouter>)
  fireEvent.click((await screen.findAllByRole('link', { name: '直接主动回忆' }))[0])
  const recallStart = await screen.findByRole('button', { name: '开始主动回忆' })
  expect(recallStart).toBeEnabled()
  expect(globalThis.document.querySelector('[data-reading-body-status]')).toBeNull()
  fireEvent.click(recallStart)
  expect(await screen.findByRole('textbox', { name: '你的回答' })).toBeInTheDocument()
  expect(globalThis.document.querySelector('[data-reference-status]')).toBeNull()
})

it('opens real persisted question evidence from the workbench and returns to the same unit', async () => {
  const { documentId, unitId } = fixtures.docx
  render(<MemoryRouter initialEntries={[{ pathname: `/study/${documentId}`, state: { unitId } }]}><BrowserRoutes /></MemoryRouter>)
  // 同上：题目来自真实后端的持久化事实，不是本地渲染。
  fireEvent.click(await screen.findByRole('button', { name: '跳过本题' }, { timeout: 5000 }))
  fireEvent.click(await screen.findByRole('button', { name: '查看原文依据' }))
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-reading-body-status]')).not.toBeNull(),
  )
  expect(getReadingUnitLink()).toHaveAttribute('href', `/study/${documentId}`)
  expect(screen.getAllByText(/DOCX 正文块/).length).toBeGreaterThan(1)
  fireEvent.click(getReadingUnitLink())
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-workbench-stage]')).not.toBeNull(),
  )
})

it.each(['browser', 'desktop'])('real %s no-key reader → recall → self-check → history → review loop', async (environment) => {
  const { documentId, unitId } = fixtures.pptx
  const view = render(<MemoryRouter initialEntries={[`/read/${documentId}/${unitId}`]}>
    {environment === 'desktop' ? <Desktop /> : <BrowserRoutes />}
  </MemoryRouter>)
  fireEvent.click(await screen.findByRole('link', { name: '开始无 Key 主动回忆' }))
  fireEvent.click(await screen.findByRole('button', { name: '开始主动回忆' }))
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('正在回忆')))
  expect(globalThis.document.querySelector('[data-reference-status]')).toBeNull()
  expect(screen.queryByText(/Name \| Value/)).not.toBeInTheDocument()
  const raw = '  字典查找失败时不会抛出 KeyError。\n\t我的原始回答  '
  fireEvent.change(screen.getByRole('textbox', { name: '你的回答' }), { target: { value: raw } })
  fireEvent.click(globalThis.document.querySelector('[data-recall-submit-status="idle"]') as HTMLElement)
  await waitFor(() =>
    expect(statusTexts()).toContainEqual(expect.stringContaining('已提交，等待自主核对')),
  )
  expect(view.container.querySelector('pre')?.textContent).toBe(raw)
  expect(globalThis.document.querySelector('[data-evaluation-status]')).toHaveAttribute('data-evaluation-status', 'unknown')
  expect(globalThis.document.querySelector('[data-block-location-status]')).toHaveAttribute(
    'data-block-location-status',
    'slide:1',
  )
  fireEvent.click(globalThis.document.querySelector('input[value="PARTIALLY_MATCHES"]') as HTMLElement)
  fireEvent.click(globalThis.document.querySelector('[data-self-check-save-status="idle"]') as HTMLElement)
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('自主核对已保存')))
  const saved = (await api.getLearningHistory(documentId)).attempts[0]
  expect(saved.selfAssessment).toBe('PARTIALLY_MATCHES')
  fireEvent.click(screen.getByRole('link', { name: '查看资料学习历史' }))
  const entries = await screen.findAllByRole('link', { name: /初次\/普通回答 ·/ })
  fireEvent.click(entries[0])
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('自主核对已保存')))
  expect(screen.getByRole('radio', { name: '部分符合' })).toBeChecked()
  fireEvent.click(screen.getByRole('radio', { name: '无法确定' }))
  fireEvent.click(screen.getByRole('button', { name: '保存自主核对' }))
  await waitFor(() => expect(view.container.querySelectorAll('ol li')).toHaveLength(2))
  const original = await api.getLearningRecord(documentId, saved.attemptId)
  expect(original.selfAssessments).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: '再次主动回忆' }))
  // 这一跳要真的建一条复习任务（HTTP 写 + 整棵路由重渲染）才能出现这段文案，
  // `findBy` 的默认预算只有 1000ms。全量并发跑时实测这条等待会超出去
  // （20 次全量里 1 次，报「Unable to find an element with the text: 正在回忆 ·
  // 复习再次回答」，同一用例先前各步都正常），所以给它一个与本用例
  // 15000ms 超时相称的显式预算：断言没变，只是不再赌 1s 够不够。
  await waitFor(
    () =>
      expect(statusTexts()).toContainEqual(expect.stringContaining('正在回忆 · 复习再次回答')),
    { timeout: 5000 },
  )
  expect(screen.queryByText('冻结参考内容与来源')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '明确跳过' }))
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-record-activity="skip"]')).not.toBeNull(),
  )
  const again = (await api.getLearningHistory(documentId)).attempts[0]
  expect(again.attemptId).not.toBe(saved.attemptId)
  expect(again.reviewTaskId).toBeTruthy()
  const repeat = await api.getLearningRecord(documentId, again.attemptId)
  expect(repeat.referenceReading).toEqual(original.referenceReading)
  expect(repeat.instrumentSnapshotId).toBe(original.instrumentSnapshotId)
  expect(repeat.sourceAttemptId).toBe(original.attemptId)
}, 15000)

function getReadingUnitLink() { return screen.getByRole('link', { name: /旧版训练/ }) }

it.each(['browser', 'desktop'])('reader reachable through real %s route tree with no API key', async (environment) => {
  const { documentId, unit } = await importMaterial()
  render(<MemoryRouter initialEntries={[`/read/${documentId}/${unit.id}`]}>
    {environment === 'desktop' ? <Desktop /> : <BrowserRoutes />}
  </MemoryRouter>)
  await screen.findByRole('heading', { name: 'fixed-reading', level: 1 })
  expect(globalThis.document.querySelector('[data-reading-body-status]')).not.toBeNull()
})
