import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { UploadPage } from './UploadPage'
import * as api from '@/lib/api'

vi.mock('@/lib/api', () => ({ getDocuments: vi.fn(), getDocumentById: vi.fn() }))
vi.mock('@/components/workspace/UploadCard', () => ({ UploadCard: () => <p>导入资料</p> }))
beforeEach(() => { vi.clearAllMocks(); localStorage.clear() })
function setup(status = 'ready') {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [{ id: 'B', title: '资料 B', fileName: 'b.md', pageCount: 1, chunkCount: 1, status, createdAt: '2026-01-01' }], total: 1 })
  return render(<MemoryRouter><Routes>
    <Route path="/" element={<UploadPage />} />
    <Route path="/analysis/:documentId" element={<p>选择学习单元 B</p>} />
    <Route path="/study/:documentId" element={<p>不应自动打开旧训练</p>} />
  </Routes></MemoryRouter>)
}
it('starts learning at material units, not automatic legacy question execution', async () => {
  setup()
  await userEvent.click(await screen.findByRole('button', { name: '开始学习' }))
  expect(screen.getByText('选择学习单元 B')).toBeInTheDocument()
  expect(screen.queryByText('不应自动打开旧训练')).not.toBeInTheDocument()
})
it.each(['failed', 'unexpected'])('does not turn %s into processing or parsed success', async (status) => {
  setup(status)
  expect((await screen.findAllByText(status === 'failed' ? '解析失败' : '状态未知（unexpected）')).length).toBeGreaterThan(0)
  expect(screen.queryByText('解析中')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '开始学习' })).not.toBeInTheDocument()
})
