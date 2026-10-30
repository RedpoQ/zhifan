import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type { DocumentListItem, UploadDocumentResponse } from '@/lib/api-types'
import { UploadPage } from './UploadPage'

const upload = { documentId: 'new', title: '本次资料', fileName: 'new.md', pageCount: 1, chunkCount: 1, status: 'ready' } as UploadDocumentResponse
vi.mock('@/lib/api', () => ({ getDocuments: vi.fn(), getDocumentById: vi.fn() }))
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

function item(status = 'ready', id = 'B', fileName = 'b.md'): DocumentListItem {
  return { id, title: `资料 ${id}`, fileName, pageCount: 1, chunkCount: 1, status, createdAt: '2026-01-01T12:00:00' }
}
function renderPage() {
  return render(<MemoryRouter><Routes>
    <Route path="/" element={<UploadPage />} />
    <Route path="/analysis/:documentId" element={<p>选择学习单元 B</p>} />
    <Route path="/study/:documentId" element={<p>不应自动打开旧训练</p>} />
  </Routes></MemoryRouter>)
}
function setup(status = 'ready') {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [item(status)], total: 1 })
  return renderPage()
}
beforeEach(() => { vi.resetAllMocks(); localStorage.clear() })
afterEach(() => { vi.useRealTimers() })

it('opens material units rather than automatic legacy execution and exposes read-only history', async () => {
  setup()
  const open = await screen.findByRole('link', { name: '打开学习单元' })
  expect(open).toHaveAttribute('href', '/analysis/B')
  expect(screen.getByRole('link', { name: '学习历史' })).toHaveAttribute('href', '/history/B')
  await userEvent.click(open)
  expect(screen.getByText('选择学习单元 B')).toBeInTheDocument()
  expect(screen.queryByText('不应自动打开旧训练')).not.toBeInTheDocument()
  expect(JSON.parse(localStorage.getItem('zhifan.current-document')!).id).toBe('B')
})
it.each(['processing', 'failed', 'unexpected'])('keeps persisted %s honest and history accessible', async (status) => {
  setup(status)
  expect(await screen.findByText(status === 'processing' ? '解析中' : status === 'failed' ? '解析失败' : '状态未知（unexpected）')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '打开学习单元' })).not.toBeInTheDocument()
  expect(screen.getByRole('link', { name: '查看已有历史' })).toHaveAttribute('href', '/history/B')
})
it('does not show an empty library or zero count while its request is unresolved', () => {
  vi.mocked(api.getDocuments).mockReturnValue(new Promise(() => {}))
  renderPage()
  expect(screen.getByText('正在加载已保存的资料…')).toBeInTheDocument()
  expect(screen.queryByText('共 0 份资料')).not.toBeInTheDocument()
  expect(screen.queryByText('还没有已保存的资料')).not.toBeInTheDocument()
})
it('distinguishes a failed list request from a successful empty library and offers retry', async () => {
  vi.mocked(api.getDocuments).mockRejectedValueOnce(new Error('列表不可达')).mockResolvedValueOnce({ documents: [], total: 0 })
  renderPage()
  expect(await screen.findByText('资料列表加载失败')).toBeInTheDocument()
  expect(screen.queryByText('还没有已保存的资料')).not.toBeInTheDocument()
  expect(screen.getByText('资料数量暂不可用')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '刷新资料' }))
  expect(await screen.findByText('还没有已保存的资料')).toBeInTheDocument()
})
it('shows all persisted materials and format-aware locations without inventing dates for uploads', async () => {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: Array.from({ length: 8 }, (_, index) => item('ready', String(index), index === 7 ? 'slides.pptx' : 'b.md')), total: 8 })
  renderPage()
  expect(await screen.findByText('共 8 份资料')).toBeInTheDocument()
  expect(screen.getAllByRole('link', { name: '打开学习单元' })).toHaveLength(8)
  expect(screen.getByText(/1 张幻灯片/)).toBeInTheDocument()
  expect(screen.getAllByText(/导入于 2026\/01\/01/)).toHaveLength(8)
  await userEvent.click(screen.getByRole('button', { name: '测试上传中' }))
  expect(screen.getByText(/正在上传 draft.md/)).toBeInTheDocument()
  expect(screen.getByText('共 8 份资料')).toBeInTheDocument()
})
it('shows confirmed upload results separately without synthesizing a persisted creation time', async () => {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [], total: 0 })
  renderPage()
  await screen.findByText('共 0 份资料')
  await userEvent.click(screen.getByRole('button', { name: '测试已解析' }))
  expect(screen.getByText('本次上传 · 后端已返回')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '打开学习单元' })).toHaveAttribute('href', '/analysis/new')
  expect(screen.queryByText(/导入于/)).not.toBeInTheDocument()
})
it('does not label missing identity or a network upload error as parsing failure', async () => {
  setup()
  await screen.findByText('共 1 份资料')
  await userEvent.click(screen.getByRole('button', { name: '测试缺身份' }))
  expect(screen.getByText(/上传结果未知/)).toBeInTheDocument()
  expect(screen.queryByText('解析失败')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '测试上传错误' }))
  expect(screen.getByText(/上传未完成/)).toBeInTheDocument()
  expect(screen.queryByText('解析失败')).not.toBeInTheDocument()
})
it('ends bounded polling with an explicit last-known state and refresh, not a false failure', async () => {
  setup()
  await screen.findByText('共 1 份资料')
  vi.mocked(api.getDocumentById).mockResolvedValue(item('processing', 'new'))
  vi.useFakeTimers()
  fireEvent.click(screen.getByRole('button', { name: '测试解析中' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(30000) })
  expect(api.getDocumentById).toHaveBeenCalledTimes(15)
  expect(screen.getByText(/已停止自动查询/)).toBeInTheDocument()
  expect(screen.queryByText('解析失败')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '刷新资料' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
  expect(api.getDocumentById).toHaveBeenCalledTimes(16)
})
it('a polling connection failure remains unknown and refresh can confirm ready', async () => {
  setup()
  await screen.findByText('共 1 份资料')
  vi.mocked(api.getDocumentById).mockRejectedValueOnce(new Error('服务断开')).mockResolvedValueOnce(item('ready', 'new'))
  vi.useFakeTimers()
  fireEvent.click(screen.getByRole('button', { name: '测试解析中' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
  expect(screen.getByText(/最新解析状态暂未确认/)).toBeInTheDocument()
  expect(screen.queryByText('解析失败')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '刷新资料' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
  expect(screen.queryByText(/最新解析状态暂未确认/)).not.toBeInTheDocument()
  expect(screen.getAllByRole('link', { name: '打开学习单元' }).some((link) => link.getAttribute('href') === '/analysis/new')).toBe(true)
  vi.useRealTimers()
  await waitFor(() => expect(api.getDocumentById).toHaveBeenCalledTimes(2))
})
