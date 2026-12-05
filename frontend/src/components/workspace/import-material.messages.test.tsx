import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { importMaterialToWorkbench } from '@/components/workspace/import-material'
import { getDocumentById, uploadDocument } from '@/lib/api'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    uploadDocument: vi.fn(),
    getDocumentById: vi.fn(),
  }
})

const uploadDocumentMock = vi.mocked(uploadDocument)
const getDocumentByIdMock = vi.mocked(getDocumentById)

function file(name = 'note.md') {
  return new File(['# 标题\n\n正文'], name, { type: 'text/markdown' })
}

/**
 * 导入失败的提示必须把用户送回「资料库」（`docs/UX_BASELINE.md` §用户可见术语）。
 * 旧叫法「资料中心」在界面上已经不存在，指向它的报错等于让用户去找一个查不到的名字。
 */
describe('导入失败的提示指向资料库（#155 术语）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    window.localStorage.clear()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('上传后状态不可解析时，报错指向资料库', async () => {
    uploadDocumentMock.mockResolvedValue({
      documentId: 'doc-1',
      status: 'failed',
      fileName: 'note.md',
      title: 'note',
      pageCount: 0,
      chunkCount: 0,
      errorMessage: null,
    })

    await expect(importMaterialToWorkbench(file())).rejects.toThrow(
      '资料解析未就绪，请前往资料库确认。',
    )
  })

  it('轮询到无法识别的解析状态时，报错指向资料库', async () => {
    vi.useFakeTimers()
    uploadDocumentMock.mockResolvedValue({
      documentId: 'doc-1',
      status: 'processing',
      fileName: 'note.md',
      title: 'note',
      pageCount: 0,
      chunkCount: 0,
      errorMessage: null,
    })
    getDocumentByIdMock.mockResolvedValue({
      id: 'doc-1',
      title: 'note',
      fileName: 'note.md',
      pageCount: 1,
      chunkCount: 2,
      status: 'queued',
      createdAt: '2026-11-29T00:00:00Z',
    })

    const pending = importMaterialToWorkbench(file())
    const assertion = expect(pending).rejects.toThrow('请前往资料库确认。')
    await vi.advanceTimersByTimeAsync(2_000)
    await assertion
  })
})
