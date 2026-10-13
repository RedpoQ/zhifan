import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'

import { uploadDocument } from '@/lib/api'
import type { UploadDocumentResponse } from '@/lib/api-types'
import { UploadCard } from './UploadCard'

vi.mock('@/lib/api', () => ({ uploadDocument: vi.fn() }))
beforeEach(() => { vi.resetAllMocks() })
function setup() {
  const callbacks = { onUploadStart: vi.fn(), onUploadSuccess: vi.fn(), onUploadError: vi.fn() }
  render(<UploadCard {...callbacks} />)
  return { ...callbacks, input: screen.getByLabelText('上传资料文件') as HTMLInputElement }
}
it('offers one native keyboard-operable picker without nested interactive roles', async () => {
  const { input } = setup()
  const picker = vi.spyOn(input, 'click')
  const button = screen.getByRole('button', { name: '选择文件' })
  await userEvent.tab()
  expect(button).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(picker).toHaveBeenCalledOnce()
  expect(screen.getAllByRole('button')).toHaveLength(1)
  expect(input).toHaveAttribute('accept', expect.stringContaining('.pptx'))
})
it.each(['slides.ppt', 'document.doc', 'archive.zip'])('rejects unsupported %s before making a request', async (name) => {
  const { input, onUploadError } = setup()
  fireEvent.change(input, { target: { files: [new File(['text'], name)] } })
  expect(screen.getByRole('alert')).toHaveTextContent('上传未完成')
  expect(onUploadError).toHaveBeenCalledOnce()
  expect(uploadDocument).not.toHaveBeenCalled()
})
it('does not interpret picker cancellation as an upload failure', () => {
  const { input, onUploadError } = setup()
  fireEvent.change(input, { target: { files: [] } })
  expect(onUploadError).not.toHaveBeenCalled()
  expect(uploadDocument).not.toHaveBeenCalled()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})
it('rejects excessive size before upload', () => {
  const { input } = setup()
  const file = new File(['text'], 'big.pdf')
  Object.defineProperty(file, 'size', { value: 10 * 1024 * 1024 + 1 })
  fireEvent.change(input, { target: { files: [file] } })
  expect(screen.getByRole('alert')).toHaveTextContent('10MB')
  expect(uploadDocument).not.toHaveBeenCalled()
})
it('rejects multi-file drop instead of silently discarding extra files', () => {
  setup()
  const dropZone = screen.getByRole('button', { name: '选择文件' }).parentElement!
  fireEvent.drop(dropZone, { dataTransfer: { files: [new File(['a'], 'a.md'), new File(['b'], 'b.md')] } })
  expect(screen.getByRole('alert')).toHaveTextContent('每次仅支持上传一个文件')
  expect(uploadDocument).not.toHaveBeenCalled()
})
it('locks concurrent uploads, reports actual response, and permits choosing the same file again', async () => {
  let resolve!: (value: UploadDocumentResponse) => void
  vi.mocked(uploadDocument).mockReturnValue(new Promise((done) => { resolve = done }))
  const { input, onUploadStart, onUploadSuccess } = setup()
  const file = new File(['# 合成资料'], 'study.md')
  fireEvent.change(input, { target: { files: [file] } })
  fireEvent.change(input, { target: { files: [file] } })
  expect(uploadDocument).toHaveBeenCalledTimes(1)
  expect(onUploadStart).toHaveBeenCalledWith({ fileName: 'study.md' })
  expect(screen.getByRole('button', { name: '上传中' })).toBeDisabled()
  expect(screen.getByRole('status')).toHaveTextContent('暂无可验证的进度百分比')
  const result = { documentId: 'doc-1', title: '合成资料', fileName: 'study.md', pageCount: 1, chunkCount: 1, status: 'processing' } as UploadDocumentResponse
  await act(async () => { resolve(result) })
  expect(onUploadSuccess).toHaveBeenCalledWith(result)
  expect(input.value).toBe('')
  fireEvent.change(input, { target: { files: [file] } })
  expect(uploadDocument).toHaveBeenCalledTimes(2)
})
it('reports network failure without claiming parsed success and unlocks retry', async () => {
  vi.mocked(uploadDocument).mockRejectedValue(new Error('服务不可达'))
  const { input, onUploadError } = setup()
  fireEvent.change(input, { target: { files: [new File(['text'], 'study.md')] } })
  await waitFor(() => expect(onUploadError).toHaveBeenCalledWith({ fileName: 'study.md', message: '服务不可达' }))
  expect(screen.getByRole('alert')).toHaveTextContent('服务不可达')
  expect(screen.getByRole('button', { name: '选择文件' })).toBeEnabled()
  expect(screen.queryByText('已解析')).not.toBeInTheDocument()
})
