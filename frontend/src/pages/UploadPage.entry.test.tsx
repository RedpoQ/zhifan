import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type { DocumentListItem, GenerateLearningUnitsResponse, UploadDocumentResponse } from '@/lib/api-types'
import { createStudyThread, listStudyThreads, type CreateStudyThreadResult } from '@/lib/clients/study-threads'
import { UploadPage } from './UploadPage'

const upload = { documentId: 'new', title: '本次资料', fileName: 'new.md', pageCount: 1, chunkCount: 1, status: 'ready' } as UploadDocumentResponse
vi.mock('@/lib/api', () => ({
  getDocuments: vi.fn(),
  getDocumentById: vi.fn(),
  generateLearningUnits: vi.fn(),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: false })),
}))
vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    createStudyThread: vi.fn(),
    listStudyThreads: vi.fn(),
  }
})
vi.mock('@/components/workspace/UploadCard', () => ({
  UploadCard: ({ onUploadStart, onUploadSuccess, onUploadError }: {
    onUploadStart: (payload: { fileName: string }) => void
    onUploadSuccess: (payload: UploadDocumentResponse) => void
    onUploadError: (payload: { message: string }) => void
  }) => <div>
    <button onClick={() => onUploadStart({ fileName: 'draft.md' })}>测试上传中</button>
    <button onClick={() => onUploadSuccess(upload)}>测试已解析</button>
    <button onClick={() => onUploadSuccess({ ...upload, status: 'processing' })}>测试解析中</button>
    <button onClick={() => onUploadSuccess({ ...upload, documentId: '' })}>测试缺身份</button>
    <button onClick={() => onUploadError({ message: '网络响应未确认' })}>测试上传错误</button>
  </div>,
}))

// 路由桩文案：断言读同一处来源，不在断言里重复写字符串。
const unitSelectionStub = '选择学习单元 B'
const legacyStub = '不应自动打开旧训练'

function item(status = 'ready', id = 'B', fileName = 'b.md'): DocumentListItem {
  return { id, title: `资料 ${id}`, fileName, pageCount: 1, chunkCount: 1, status, createdAt: '2026-01-01T12:00:00' }
}
function makeUnit(id = 'unit-1', documentId = 'doc-a') {
  return {
    id,
    documentId,
    title: '第 1 节 核心概念',
    summary: '单元摘要',
    keyPoints: [],
    difficulties: [],
    sourceRefs: [],
    status: 'ready' as const,
  }
}
function makeThreadResult(threadId: string): CreateStudyThreadResult {
  return {
    status: 'applied',
    bundle: {
      thread: {
        id: threadId,
        title: '第 1 节 核心概念',
        problemStatement: '单元摘要',
        checkpointSummary: null,
        nextAction: null,
        revision: 1,
        sourceRef: null,
        noteId: 'note-1',
        conversationId: null,
        reviewSessionId: null,
        objectiveVersionId: null,
        createdAt: '2026-01-01T12:00:00',
        updatedAt: '2026-01-01T12:00:00',
      },
      artifactNoteState: { status: 'missing', note: null },
      sourceState: { status: 'none', source: null, detail: null },
      checkpoints: [],
      activeChallenge: null,
      latestSubmission: null,
      schedule: null,
    },
  }
}
function renderPage() {
  return render(<MemoryRouter><Routes>
    <Route path="/" element={<UploadPage />} />
    <Route path="/analysis/:documentId" element={<p>选择学习单元 B</p>} />
    <Route path="/threads/:threadId" element={<p>线程工作台</p>} />
    <Route path="/study/:documentId" element={<p>不应自动打开旧训练</p>} />
  </Routes></MemoryRouter>)
}
/** 页面上所有 `role="status"` 区域的文本：列表加载、上传进度、轮询结论共用这个角色。 */
function statusTexts(): string[] {
  return screen.queryAllByRole('status').map((node) => node.textContent ?? '')
}
function setup(status = 'ready') {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [item(status)], total: 1 })
  vi.mocked(api.generateLearningUnits).mockResolvedValue({ documentId: 'B', generated: 0, units: [] })
  vi.mocked(listStudyThreads).mockResolvedValue({ threads: [], nextCursor: null })
  return renderPage()
}
beforeEach(() => { vi.resetAllMocks(); localStorage.clear() })
afterEach(() => { vi.useRealTimers() })

it('opens material units rather than automatic legacy execution and exposes read-only history', async () => {
  setup()
  const open = await screen.findByRole('link', { name: '打开学习单元' })
  expect(open).toHaveAttribute('href', '/analysis/B')
  expect(globalThis.document.querySelector('a[href="/history/B"]')).toHaveAttribute('href', '/history/B')
  await userEvent.click(open)
  expect(screen.getByText(unitSelectionStub)).toBeInTheDocument()
  expect(screen.queryByText(legacyStub)).not.toBeInTheDocument()
  expect(JSON.parse(localStorage.getItem('zhifan.current-document')!).id).toBe('B')
})
it.each(['processing', 'failed', 'unexpected'])('keeps persisted %s honest and history accessible', async (status) => {
  setup(status)
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-material-status]')).toHaveAttribute(
      'data-material-status',
      status,
    ),
  )
  expect(globalThis.document.querySelector('[data-material-status]')).toHaveAttribute(
    'data-material-status',
    status,
  )
  expect(globalThis.document.querySelector('a[href="/analysis/B"]')).toBeNull()
  expect(globalThis.document.querySelector('a[href="/history/B"]')).toHaveAttribute('href', '/history/B')
})
it('does not show an empty library or zero count while its request is unresolved', () => {
  vi.mocked(api.getDocuments).mockReturnValue(new Promise(() => {}))
  renderPage()
  expect(statusTexts()).toContainEqual(expect.stringContaining('正在加载已保存的资料'))
  expect(globalThis.document.querySelector('[data-material-count]')).toHaveAttribute(
    'data-material-count',
    '0',
  )
  expect(globalThis.document.querySelector('[data-material-count-status]')).toHaveAttribute(
    'data-material-count-status',
    'loading',
  )
  expect(globalThis.document.querySelector('[data-materials-status="empty"]')).toBeNull()
})
it('distinguishes a failed list request from a successful empty library and offers retry', async () => {
  vi.mocked(api.getDocuments).mockRejectedValueOnce(new Error('列表不可达')).mockResolvedValueOnce({ documents: [], total: 0 })
  renderPage()
  expect(await screen.findByRole('alert')).toHaveTextContent('资料列表加载失败')
  expect(globalThis.document.querySelector('[data-materials-status="empty"]')).toBeNull()
  expect(globalThis.document.querySelector('[data-material-count-status]')).toHaveAttribute(
    'data-material-count-status',
    'unavailable',
  )
  await userEvent.click(screen.getByRole('button', { name: '刷新资料' }))
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-materials-status="empty"]')).not.toBeNull(),
  )
})
it('shows all persisted materials and format-aware locations without inventing dates for uploads', async () => {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: Array.from({ length: 8 }, (_, index) => item('ready', String(index), index === 7 ? 'slides.pptx' : 'b.md')), total: 8 })
  renderPage()
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-materials-status]')).toHaveAttribute(
      'data-materials-status',
      'ready',
    ),
  )
  expect(globalThis.document.querySelector('[data-material-count]')).toHaveAttribute('data-material-count', '8')
  expect(globalThis.document.querySelectorAll('a[href^="/analysis/"]')).toHaveLength(8)
  expect(globalThis.document.querySelector('[data-material-format="pptx"]')).toHaveAttribute(
    'data-material-pages',
    '1',
  )
  expect(globalThis.document.querySelectorAll('[data-material-created-status="present"]')).toHaveLength(8)
  await userEvent.click(screen.getByRole('button', { name: '测试上传中' }))
  expect(statusTexts()).toContainEqual(expect.stringContaining('正在上传 draft.md'))
  expect(globalThis.document.querySelector('[data-material-count]')).toHaveAttribute('data-material-count', '8')
})
it('shows confirmed upload results separately without synthesizing a persisted creation time, then enters unit 1 directly', async () => {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [], total: 0 })
  let finishUnits: ((value: GenerateLearningUnitsResponse) => void) | null = null
  vi.mocked(api.generateLearningUnits).mockReturnValue(new Promise((resolve) => { finishUnits = resolve }))
  vi.mocked(createStudyThread).mockResolvedValue(makeThreadResult('thread-new-1'))
  renderPage()
  await screen.findByText('共 0 份资料')
  await userEvent.click(screen.getByRole('button', { name: '测试已解析' }))
  expect(globalThis.document.querySelector('[data-upload-result-status]')).toHaveAttribute(
    'data-upload-result-status',
    'confirmed',
  )
  expect(globalThis.document.querySelector('[data-material-created-status]')).toBeNull()

  await act(async () => {
    finishUnits?.({ documentId: 'new', generated: 1, units: [makeUnit('unit-new-1', 'new')] })
  })
  expect(await screen.findByText('线程工作台')).toBeInTheDocument()
  expect(createStudyThread).toHaveBeenCalledWith(
    expect.objectContaining({
      sourceRef: { documentId: 'new', learningUnitId: 'unit-new-1' },
    }),
  )
})
it('does not label missing identity or a network upload error as parsing failure', async () => {
  setup()
  await screen.findByText('共 1 份资料')
  await userEvent.click(screen.getByRole('button', { name: '测试缺身份' }))
  expect(globalThis.document.querySelector('[data-upload-issue-status]')).toHaveAttribute(
    'data-upload-issue-status',
    'unknown',
  )
  expect(globalThis.document.querySelector('[data-material-status="failed"]')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '测试上传错误' }))
  expect(globalThis.document.querySelector('[data-upload-issue-status]')).toHaveAttribute(
    'data-upload-issue-status',
    'error',
  )
  expect(globalThis.document.querySelector('[data-material-status="failed"]')).toBeNull()
})
it('ends bounded polling with an explicit last-known state and refresh, not a false failure', async () => {
  setup()
  await screen.findByText('共 1 份资料')
  vi.mocked(api.getDocumentById).mockResolvedValue(item('processing', 'new'))
  vi.useFakeTimers()
  fireEvent.click(screen.getByRole('button', { name: '测试解析中' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(30000) })
  expect(api.getDocumentById).toHaveBeenCalledTimes(15)
  expect(statusTexts()).toContainEqual(expect.stringContaining('已停止自动查询'))
  expect(globalThis.document.querySelector('[data-material-status="failed"]')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '刷新资料' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
  expect(api.getDocumentById).toHaveBeenCalledTimes(16)
})
it('a polling connection failure remains unknown and refresh can confirm ready and enter workbench', async () => {
  setup()
  await screen.findByText('共 1 份资料')
  vi.mocked(api.getDocumentById).mockRejectedValueOnce(new Error('服务断开')).mockResolvedValueOnce(item('ready', 'new'))
  vi.mocked(api.generateLearningUnits).mockResolvedValue({ documentId: 'new', generated: 1, units: [makeUnit('unit-new-1', 'new')] })
  vi.mocked(createStudyThread).mockResolvedValue(makeThreadResult('thread-polled-1'))
  vi.useFakeTimers()
  fireEvent.click(screen.getByRole('button', { name: '测试解析中' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
  expect(statusTexts()).toContainEqual(expect.stringContaining('最新解析状态暂未确认'))
  expect(globalThis.document.querySelector('[data-material-status="failed"]')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '刷新资料' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
  vi.useRealTimers()
  await waitFor(() => expect(api.getDocumentById).toHaveBeenCalledTimes(2))
  expect(await screen.findByText('线程工作台')).toBeInTheDocument()
})

function EntryRouteProbe() {
  const loc = useLocation()
  return <output data-testid="entry-route">{`${loc.pathname}${loc.search}`}</output>
}

function renderEntryRoute() {
  return render(
    <MemoryRouter initialEntries={['/upload']}>
      <EntryRouteProbe />
      <Routes>
        <Route path="/upload" element={<UploadPage />} />
        <Route path="/threads/:threadId" element={<p>线程工作台</p>} />
        <Route path="/analysis/:documentId" element={<p>学习地图</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

it('prepares learning units before 1-step navigation into unit 1 workbench and saves the selected document', async () => {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [item('ready', 'doc-a')], total: 1 })
  vi.mocked(listStudyThreads).mockResolvedValue({ threads: [], nextCursor: null })
  vi.mocked(createStudyThread).mockResolvedValue(makeThreadResult('thread-doc-a'))
  let finish: ((value: GenerateLearningUnitsResponse) => void) | null = null
  vi.mocked(api.generateLearningUnits).mockReturnValue(new Promise((resolve) => { finish = resolve }))
  renderEntryRoute()

  fireEvent.click(await screen.findByRole('button', { name: '用这份资料开始学习' }))
  // 开关读取先于生成：生成仍会发生（关闭态保留旧行为），只是晚一个微任务。
  await waitFor(() => expect(api.generateLearningUnits).toHaveBeenCalledExactlyOnceWith('doc-a'))
  expect(screen.getByRole('button', { name: '正在打开…' })).toBeDisabled()
  // 这个动作按开关可能直接进学习地图：忙碌态不能先承诺「准备学习单元」。
  expect(screen.queryByRole('button', { name: /学习单元/ })).toBeNull()
  expect(screen.getByTestId('entry-route')).toHaveTextContent('/upload')
  expect(localStorage.getItem('zhifan.current-document')).toBeNull()

  await act(async () => {
    finish?.({ documentId: 'doc-a', generated: 1, units: [makeUnit('unit-a1', 'doc-a')] })
  })
  await waitFor(() => expect(screen.getByTestId('entry-route')).toHaveTextContent('/threads/thread-doc-a'))
  expect(JSON.parse(localStorage.getItem('zhifan.current-document')!).id).toBe('doc-a')
})

it('keeps a failed learning-unit preparation on upload with an actionable error', async () => {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [item('ready', 'doc-a')], total: 1 })
  vi.mocked(api.generateLearningUnits).mockRejectedValue(new Error('无法创建单元'))
  renderEntryRoute()

  fireEvent.click(await screen.findByRole('button', { name: '用这份资料开始学习' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('无法创建单元')
  expect(screen.getByRole('alert')).toHaveTextContent('重试')
  expect(screen.getByTestId('entry-route')).toHaveTextContent('/upload')
  expect(localStorage.getItem('zhifan.current-document')).toBeNull()
  expect(screen.getByRole('button', { name: '用这份资料开始学习' })).toBeEnabled()
})

it('removes misleading breadcrumb, avoids empty copy duplication, and opens unit 1 workbench directly (#160 & #215)', async () => {
  vi.mocked(api.getDocuments)
    .mockResolvedValueOnce({ documents: [], total: 0 })
    .mockResolvedValueOnce({ documents: [item('ready', 'doc-a'), item('ready', 'doc-b')], total: 2 })
  vi.mocked(api.generateLearningUnits).mockResolvedValue({
    documentId: 'doc-a',
    generated: 1,
    units: [makeUnit('unit-a1', 'doc-a')],
  })
  vi.mocked(listStudyThreads).mockResolvedValue({ threads: [], nextCursor: null })
  vi.mocked(createStudyThread).mockResolvedValue(makeThreadResult('thread-doc-a'))

  const emptyView = renderPage()
  expect(await screen.findByText('还没有已保存的资料')).toBeInTheDocument()
  expect(screen.queryByText(/组织\s*→\s*理解/)).not.toBeInTheDocument()
  expect(screen.queryByText(/选择上方/)).not.toBeInTheDocument()
  expect(screen.queryByText('导入之后')).not.toBeInTheDocument()
  expect(screen.queryByText('当前边界')).not.toBeInTheDocument()
  emptyView.unmount()

  const { container } = render(
    <MemoryRouter initialEntries={['/upload']}>
      <Routes>
        <Route path="/upload" element={<UploadPage />} />
        <Route path="/threads/:threadId" element={<EntryRouteProbe />} />
      </Routes>
    </MemoryRouter>,
  )

  const startButtons = await screen.findAllByRole('button', { name: '用这份资料开始学习' })
  expect(startButtons).toHaveLength(2)
  expect(startButtons[0]!.className).not.toContain('bg-[var(--primary)]')

  // UploadPage 自身不渲染任何实心主按钮，把唯一 primary 留给 UploadCard。
  const primaryInPage = Array.from(container.querySelectorAll('a, button')).filter((el) =>
    (el.getAttribute('class') ?? '').includes('bg-[var(--primary)]'),
  )
  expect(primaryInPage).toHaveLength(0)

  await userEvent.click(startButtons[0]!)
  expect(api.generateLearningUnits).toHaveBeenCalledExactlyOnceWith('doc-a')
  await waitFor(() => expect(screen.getByTestId('entry-route')).toHaveTextContent('/threads/thread-doc-a'))
  expect(JSON.parse(localStorage.getItem('zhifan.current-document')!).id).toBe('doc-a')
})
