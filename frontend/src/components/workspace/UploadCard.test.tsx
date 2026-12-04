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
/**
 * 上传按钮是页面里唯一的动作按钮：状态读 `data-state`（值就是 `status`），
 * 不读按钮文案。保留的文案只有错误提示原文与“不伪造进度”的说明句。
 */
function uploadButton(): HTMLElement {
  return screen.getByRole('button', { name: /^(选择文件|上传中)$/ })
}
function dropZone(): HTMLElement {
  return screen.getByTestId('upload-dropzone')
}
const COPY = {
  uploadFailed: '上传未完成',
  singleFileOnly: '每次仅支持上传一个文件',
  noFakeProgress: '暂无可验证的进度百分比',
  networkError: '服务不可达',
}

it('offers one native keyboard-operable picker without nested interactive roles', async () => {
  const { input } = setup()
  const picker = vi.spyOn(input, 'click')
  const button = screen.getByRole('button', { name: '选择文件' })
  await userEvent.tab()
  expect(button).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(picker).toHaveBeenCalledOnce()
  // Two entries now: one file, or a whole folder (#424). The single picker is
  // still the only primary action.
  expect(screen.getAllByRole('button')).toHaveLength(2)
  expect(screen.getByRole('button', { name: '导入文件夹' })).toBeEnabled()
  expect(input).toHaveAttribute('accept', expect.stringContaining('.pptx'))
})
it.each(['slides.ppt', 'document.doc', 'archive.zip'])('rejects unsupported %s before making a request', async (name) => {
  const { input, onUploadError } = setup()
  fireEvent.change(input, { target: { files: [new File(['text'], name)] } })
  expect(screen.getByRole('alert')).toHaveTextContent(COPY.uploadFailed)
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
  fireEvent.drop(dropZone(), { dataTransfer: { files: [new File(['a'], 'a.md'), new File(['b'], 'b.md')] } })
  expect(screen.getByRole('alert')).toHaveTextContent(COPY.singleFileOnly)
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
  expect(uploadButton()).toHaveAttribute('data-state', 'uploading')
  expect(uploadButton()).toBeDisabled()
  expect(screen.getByRole('status')).toHaveTextContent(COPY.noFakeProgress)
  const result = { documentId: 'doc-1', title: '合成资料', fileName: 'study.md', pageCount: 1, chunkCount: 1, status: 'processing' } as UploadDocumentResponse
  await act(async () => { resolve(result) })
  expect(onUploadSuccess).toHaveBeenCalledWith(result)
  expect(input.value).toBe('')
  fireEvent.change(input, { target: { files: [file] } })
  expect(uploadDocument).toHaveBeenCalledTimes(2)
})
it('reports network failure without claiming parsed success and unlocks retry', async () => {
  vi.mocked(uploadDocument).mockRejectedValue(new Error(COPY.networkError))
  const { input, onUploadError } = setup()
  fireEvent.change(input, { target: { files: [new File(['text'], 'study.md')] } })
  await waitFor(() =>
    expect(onUploadError).toHaveBeenCalledWith({ fileName: 'study.md', message: COPY.networkError }),
  )
  expect(screen.getByRole('alert')).toHaveTextContent(COPY.networkError)
  // 失败后按钮重新可用（可以再选同一个文件），但状态如实是 failed。
  expect(uploadButton()).toHaveAttribute('data-state', 'failed')
  expect(uploadButton()).toBeEnabled()
  expect(uploadButton()).not.toHaveAttribute('data-state', 'success')
})
