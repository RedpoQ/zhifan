import { act, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import {
  DocumentReprocessError,
  REPROCESS_NO_CHUNKS_CODE,
  REPROCESS_SOURCE_FILE_MISSING_CODE,
} from '@/lib/api-errors'
import type { DocumentListItem, ReprocessDocumentResponse } from '@/lib/api-types'
import { UploadPage } from './UploadPage'

vi.mock('@/lib/api', () => ({
  getDocuments: vi.fn(),
  getDocumentById: vi.fn(),
  generateLearningUnits: vi.fn(),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: false })),
  uploadDocument: vi.fn(),
  importDocumentsBatch: vi.fn(),
  reprocessDocument: vi.fn(),
}))
vi.mock('@/components/workspace/UploadCard', () => ({
  UploadCard: () => <div data-testid="upload-card">上传区</div>,
}))

const reprocessed: ReprocessDocumentResponse = {
  documentId: 'B',
  chunksCount: 12,
  learningUnitsCount: 2,
  learningUnitTitles: ['第 1 节 核心概念', '第 2 节 边界'],
  deletedCounts: {},
  retainedCounts: {},
  contentRevisionId: 'rev-2',
  warning: null,
}

function item(status: string, id = 'B'): DocumentListItem {
  return {
    id,
    title: `资料 ${id}`,
    fileName: 'b.md',
    pageCount: 1,
    chunkCount: 0,
    status,
    createdAt: '2026-01-01T12:00:00',
  }
}

function RouteProbe() {
  const loc = useLocation()
  return <output data-testid="route">{loc.pathname}</output>
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/upload']}>
      <RouteProbe />
      <Routes>
        <Route path="/upload" element={<UploadPage />} />
        <Route path="/analysis/:documentId" element={<p>学习地图</p>} />
        <Route path="/history/:documentId" element={<p>学习历史</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

/** One click on the row's reprocess entry, after the list has rendered. */
async function clickReprocess() {
  const button = await screen.findByRole('button', { name: '重新解析' })
  await act(async () => {
    button.click()
  })
}

function setup(status = 'failed') {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [item(status)], total: 1 })
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: false })
})

it('reprocesses a failed material and enters its learning map when it becomes ready', async () => {
  setup('failed')
  vi.mocked(api.reprocessDocument).mockResolvedValue(reprocessed)
  renderPage()

  const button = await screen.findByRole('button', { name: '重新解析' })
  // 失败行仍然给只读历史，重新解析是额外入口，不替换它。
  expect(globalThis.document.querySelector('a[href="/history/B"]')).toHaveAttribute('href', '/history/B')
  expect(globalThis.document.querySelector('[data-reprocess-status]')).toHaveAttribute(
    'data-reprocess-status',
    'idle',
  )
  await act(async () => {
    button.click()
  })

  await waitFor(() => expect(api.reprocessDocument).toHaveBeenCalledExactlyOnceWith('B'))
  await waitFor(() => expect(screen.getByTestId('route')).toHaveTextContent('/analysis/B'))
  expect(JSON.parse(localStorage.getItem('zhifan.current-document')!).id).toBe('B')
})

it('names an empty source file as its own outcome and points at re-upload', async () => {
  setup('failed')
  vi.mocked(api.reprocessDocument).mockRejectedValue(
    new DocumentReprocessError(REPROCESS_NO_CHUNKS_CODE, 'backend said: zero extractable chunks'),
  )
  renderPage()

  await clickReprocess()

  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('这份文件没有可提取的正文')
  // 服务端通用 message 不能顶替这条结论。
  expect(alert).not.toHaveTextContent('zero extractable chunks')
  // 错误码只留在 data-* 里，不进入学习者可见文案。
  expect(alert).not.toHaveTextContent('NO_CHUNKS')
  expect(globalThis.document.querySelector('[data-reprocess-error]')).toHaveAttribute(
    'data-reprocess-error',
    REPROCESS_NO_CHUNKS_CODE,
  )
  expect(screen.getByRole('link', { name: '换一份文件重新上传' })).toHaveAttribute(
    'href',
    '#material-upload',
  )
  // 结论说清楚之后仍留在资料库，状态没有被说成 ready。
  expect(screen.getByTestId('route')).toHaveTextContent('/upload')
  expect(globalThis.document.querySelector('[data-material-status="failed"]')).toBeInTheDocument()
})

it('names a missing source file as its own outcome and points at re-upload', async () => {
  setup('failed')
  vi.mocked(api.reprocessDocument).mockRejectedValue(
    new DocumentReprocessError(REPROCESS_SOURCE_FILE_MISSING_CODE, 'backend said: no such file'),
  )
  renderPage()

  await clickReprocess()

  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('原始文件已不在磁盘上')
  expect(alert).not.toHaveTextContent('no such file')
  expect(alert).not.toHaveTextContent('SOURCE_FILE_MISSING')
  expect(globalThis.document.querySelector('[data-reprocess-error]')).toHaveAttribute(
    'data-reprocess-error',
    REPROCESS_SOURCE_FILE_MISSING_CODE,
  )
  expect(screen.getByRole('link', { name: '换一份文件重新上传' })).toHaveAttribute(
    'href',
    '#material-upload',
  )
})

it('keeps an unrecognised reprocess failure generic and retryable', async () => {
  setup('failed')
  vi.mocked(api.reprocessDocument).mockRejectedValue(
    new DocumentReprocessError('REPROCESS_FAILED', '原始文件不可读'),
  )
  renderPage()

  await clickReprocess()

  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('重新解析没有完成')
  expect(alert).toHaveTextContent('原始文件不可读')
  expect(globalThis.document.querySelector('[data-reprocess-error]')).toHaveAttribute(
    'data-reprocess-error',
    'REPROCESS_FAILED',
  )
  expect(screen.getByRole('link', { name: '换一份文件重新上传' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '重新解析' })).toBeEnabled()
})

it('sends one request for a double click through the shared single-flight gate', async () => {
  setup('failed')
  let finish: ((value: ReprocessDocumentResponse) => void) | null = null
  vi.mocked(api.reprocessDocument).mockReturnValue(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  renderPage()

  const button = await screen.findByRole('button', { name: '重新解析' })
  // 两次点击落在同一个批次里：本地 busy 守卫还没重渲染，去重只能来自 single-flight。
  await act(async () => {
    button.click()
    button.click()
  })
  expect(api.reprocessDocument).toHaveBeenCalledExactlyOnceWith('B')

  await act(async () => {
    finish?.(reprocessed)
  })
  await waitFor(() => expect(screen.getByTestId('route')).toHaveTextContent('/analysis/B'))
})

it('offers no reprocess entry where the backend reported neither failure nor readiness', async () => {
  setup('processing')
  renderPage()

  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-material-status]')).toHaveAttribute(
      'data-material-status',
      'processing',
    ),
  )
  expect(screen.queryByRole('button', { name: '重新解析' })).toBeNull()
  expect(globalThis.document.querySelector('a[href="/history/B"]')).toHaveAttribute('href', '/history/B')
})
