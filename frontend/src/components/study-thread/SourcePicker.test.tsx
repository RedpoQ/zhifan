import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  generateLearningUnits,
  getDocumentById,
  getDocuments,
  getLearningUnits,
  uploadDocument,
} from '@/lib/api'
import type { DocumentListItem, LearningUnitResponse } from '@/lib/api-types'
import { SourcePicker } from './SourcePicker'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getDocuments: vi.fn(),
    getDocumentById: vi.fn(),
    getLearningUnits: vi.fn(),
    uploadDocument: vi.fn(),
    generateLearningUnits: vi.fn(),
  }
})

const getDocumentsMock = vi.mocked(getDocuments)
const getDocumentByIdMock = vi.mocked(getDocumentById)
const getLearningUnitsMock = vi.mocked(getLearningUnits)
const uploadDocumentMock = vi.mocked(uploadDocument)
const generateLearningUnitsMock = vi.mocked(generateLearningUnits)

function docItem(overrides: Partial<DocumentListItem> = {}): DocumentListItem {
  return {
    id: 'doc-1',
    title: '实验报告材料',
    fileName: 'lab.pdf',
    pageCount: 3,
    chunkCount: 6,
    status: 'ready',
    createdAt: '2026-12-01T00:00:00Z',
    ...overrides,
  }
}

function unitItem(overrides: Partial<LearningUnitResponse> = {}): LearningUnitResponse {
  return {
    id: 'unit-1',
    documentId: 'doc-1',
    title: '第一章：子网划分',
    summary: '掩码与网络地址',
    keyPoints: ['掩码'],
    difficulties: [],
    status: 'active',
    sourceRefs: [
      { chunkId: 'chunk-1', page: 2, excerpt: '使用 /24 掩码时前 24 位是网络位。' },
    ],
    ...overrides,
  }
}

beforeEach(() => {
  vi.resetAllMocks()
})

describe('SourcePicker (#1061)', () => {
  it('supports selecting existing document, unit, and optional chunk with clear disabled state', async () => {
    getDocumentsMock.mockResolvedValue({ documents: [docItem()], total: 1 })
    getLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-1',
      units: [unitItem()],
      total: 1,
    })
    const onConfirm = vi.fn()
    const onCancel = vi.fn()

    render(<SourcePicker confirmVariant="primary" onConfirm={onConfirm} onCancel={onCancel} />)

    const confirmBtn = await screen.findByRole('button', { name: '确认绑定资料' })
    expect(confirmBtn).toBeDisabled()
    expect(screen.getByTestId('source-picker-selection-status')).toHaveTextContent('未选择资料文档')

    fireEvent.change(screen.getByLabelText('资料文档'), { target: { value: 'doc-1' } })
    const unitSelect = await screen.findByLabelText('学习单元')
    expect(confirmBtn).toBeDisabled()
    expect(screen.getByTestId('source-picker-selection-status')).toHaveTextContent('请选择一个学习单元')

    fireEvent.change(unitSelect, { target: { value: 'unit-1' } })
    expect(confirmBtn).toBeEnabled()
    expect(screen.getByTestId('source-picker-selection-status')).toHaveTextContent('整节单元')

    const chunkSelect = screen.getByLabelText('定位段落（可选）')
    fireEvent.change(chunkSelect, { target: { value: 'chunk-1' } })
    expect(screen.getByTestId('source-picker-selection-status')).toHaveTextContent('P.2')

    fireEvent.click(confirmBtn)
    expect(onConfirm).toHaveBeenCalledWith({
      documentId: 'doc-1',
      learningUnitId: 'unit-1',
      chunkId: 'chunk-1',
    })
  })

  it('handles empty library inline upload success, refreshes documents, and auto-selects uploaded doc', async () => {
    getDocumentsMock
      .mockResolvedValueOnce({ documents: [], total: 0 })
      .mockResolvedValueOnce({
        documents: [docItem({ id: 'doc-new', title: '新讲义', fileName: 'notes.md' })],
        total: 1,
      })
    uploadDocumentMock.mockResolvedValue({
      documentId: 'doc-new',
      title: '新讲义',
      fileName: 'notes.md',
      status: 'ready',
      pageCount: 1,
      chunkCount: 2,
      errorMessage: null,
    })
    getLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-new',
      units: [unitItem({ id: 'unit-new', documentId: 'doc-new', title: '核心概念' })],
      total: 1,
    })

    render(<SourcePicker confirmVariant="primary" onConfirm={vi.fn()} onCancel={vi.fn()} />)

    const uploadBtn = await screen.findByRole('button', { name: '上传资料' })
    expect(uploadBtn.className).toContain('bg-[var(--primary)]')
    expect(screen.queryByRole('link', { name: '前往资料库上传资料' })).not.toBeInTheDocument()

    const fileInput = screen.getByTestId('source-picker-file-input')
    const file = new File(['# 标题\n正文'], 'notes.md', { type: 'text/markdown' })
    fireEvent.change(fileInput, { target: { files: [file] } })

    const docSelect = (await screen.findByLabelText('资料文档')) as HTMLSelectElement
    expect(docSelect.value).toBe('doc-new')
    expect(await screen.findByTestId('source-picker-upload-notice')).toHaveTextContent('新讲义')
    expect(await screen.findByLabelText('学习单元')).toBeInTheDocument()
    expect(uploadDocumentMock).toHaveBeenCalledWith(file)
  })

  it('reports inline upload error and unsupported format, keeping cancel available', async () => {
    getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
    uploadDocumentMock.mockRejectedValue(new Error('后端解析失败'))
    const onCancel = vi.fn()

    render(<SourcePicker confirmVariant="primary" onConfirm={vi.fn()} onCancel={onCancel} />)
    await screen.findByRole('button', { name: '上传资料' })

    const fileInput = screen.getByTestId('source-picker-file-input')
    fireEvent.change(fileInput, {
      target: { files: [new File(['hello'], 'notes.txt', { type: 'text/plain' })] },
    })
    expect(await screen.findByTestId('source-picker-upload-error')).toHaveTextContent('支持的格式')
    expect(uploadDocumentMock).not.toHaveBeenCalled()

    fireEvent.change(fileInput, {
      target: { files: [new File(['# hi'], 'notes.md', { type: 'text/markdown' })] },
    })
    expect(await screen.findByTestId('source-picker-upload-error')).toHaveTextContent('后端解析失败')

    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(onCancel).toHaveBeenCalledOnce()
  })

  it('organizes learning units inline when document has 0 units and auto-selects the first generated unit', async () => {
    getDocumentsMock.mockResolvedValue({
      documents: [docItem({ id: 'doc-empty', title: '未组织资料' })],
      total: 1,
    })
    getLearningUnitsMock
      .mockResolvedValueOnce({ documentId: 'doc-empty', units: [], total: 0 })
      .mockResolvedValueOnce({
        documentId: 'doc-empty',
        units: [unitItem({ id: 'unit-gen-1', documentId: 'doc-empty', title: '自动拆出的第一节' })],
        total: 1,
      })
    generateLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-empty',
      generated: 1,
      units: [unitItem({ id: 'unit-gen-1', documentId: 'doc-empty', title: '自动拆出的第一节' })],
    })
    const onConfirm = vi.fn()

    render(<SourcePicker onConfirm={onConfirm} onCancel={vi.fn()} />)

    fireEvent.change(await screen.findByLabelText('资料文档'), { target: { value: 'doc-empty' } })
    expect(await screen.findByTestId('source-picker-no-units')).toHaveTextContent(
      '还没有组织学习单元',
    )
    const confirmBtn = screen.getByRole('button', { name: '确认绑定资料' })
    expect(confirmBtn).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: '组织教学并生成单元' }))

    await waitFor(() => expect(generateLearningUnitsMock).toHaveBeenCalledWith('doc-empty'))
    expect(await screen.findByTestId('source-picker-organize-notice')).toHaveTextContent(
      '自动拆出的第一节',
    )
    expect(confirmBtn).toBeEnabled()

    fireEvent.click(confirmBtn)
    expect(onConfirm).toHaveBeenCalledWith({
      documentId: 'doc-empty',
      learningUnitId: 'unit-gen-1',
    })
  })

  it('shows organize error and keeps cancel working when generating units fails', async () => {
    getDocumentsMock.mockResolvedValue({ documents: [docItem({ id: 'doc-zero' })], total: 1 })
    getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-zero', units: [], total: 0 })
    generateLearningUnitsMock.mockRejectedValue(new Error('组织服务暂不可用'))
    const onCancel = vi.fn()

    render(<SourcePicker onConfirm={vi.fn()} onCancel={onCancel} />)
    fireEvent.change(await screen.findByLabelText('资料文档'), { target: { value: 'doc-zero' } })
    await screen.findByTestId('source-picker-no-units')

    fireEvent.click(screen.getByRole('button', { name: '组织教学并生成单元' }))
    expect(await screen.findByTestId('source-picker-organize-error')).toHaveTextContent(
      '组织服务暂不可用',
    )
    expect(screen.getByRole('button', { name: '确认绑定资料' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(onCancel).toHaveBeenCalledOnce()
  })

  it('explains processing and failed document states without offering unit organization', async () => {
    getDocumentsMock.mockResolvedValue({
      documents: [
        docItem({ id: 'doc-proc', title: '解析中文档', status: 'processing' }),
        docItem({ id: 'doc-fail', title: '失败文档', status: 'failed' }),
      ],
      total: 2,
    })

    render(<SourcePicker onConfirm={vi.fn()} onCancel={vi.fn()} />)
    const docSelect = await screen.findByLabelText('资料文档')

    fireEvent.change(docSelect, { target: { value: 'doc-proc' } })
    expect(screen.getByTestId('source-picker-doc-processing')).toHaveTextContent('仍在解析中')
    expect(screen.queryByRole('button', { name: '组织教学并生成单元' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '确认绑定资料' })).toBeDisabled()

    fireEvent.change(docSelect, { target: { value: 'doc-fail' } })
    expect(screen.getByTestId('source-picker-doc-failed')).toHaveTextContent('解析失败')
    expect(screen.queryByRole('button', { name: '组织教学并生成单元' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '确认绑定资料' })).toBeDisabled()
    expect(getDocumentByIdMock).not.toHaveBeenCalled()
  })
})
