import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ImportOrCreateModal } from '@/components/layout/ImportOrCreateModal'
import { generateLearningUnits, getUnitsPolicy, uploadDocument } from '@/lib/api'
import { resetUnitsPolicyCache } from '@/lib/units-policy'
import { createStudyThread, type CreateStudyThreadResult } from '@/lib/clients/study-threads'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    uploadDocument: vi.fn(),
    getDocumentById: vi.fn(),
    generateLearningUnits: vi.fn(),
    getUnitsPolicy: vi.fn(),
  }
})

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    createStudyThread: vi.fn(),
  }
})

const uploadDocumentMock = vi.mocked(uploadDocument)
const generateLearningUnitsMock = vi.mocked(generateLearningUnits)
const createStudyThreadMock = vi.mocked(createStudyThread)

function LocationProbe() {
  return <output data-testid="modal-route">{useLocation().pathname}</output>
}

function makeThreadResult(threadId: string): CreateStudyThreadResult {
  return {
    status: 'applied',
    bundle: {
      thread: {
        id: threadId,
        title: '单元 1',
        problemStatement: '摘要',
        checkpointSummary: null,
        nextAction: null,
        revision: 1,
        sourceRef: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        noteId: 'note-1',
        conversationId: null,
        reviewSessionId: null,
        objectiveVersionId: null,
        createdAt: '2026-11-28T00:00:00Z',
        updatedAt: '2026-11-28T00:00:00Z',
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

describe('ImportOrCreateModal format validation & 1-step entry (S2)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    resetUnitsPolicyCache()
    vi.mocked(getUnitsPolicy).mockResolvedValue({ onDemand: false })
  })

  it('aligns accepted formats with backend (.pptx included, .txt removed) and rejects .txt before upload', () => {
    render(
      <MemoryRouter>
        <ImportOrCreateModal open onClose={vi.fn()} />
      </MemoryRouter>,
    )

    const fileInput = screen.getByLabelText('选择要导入的资料文件') as HTMLInputElement
    expect(fileInput.accept).toContain('.pptx')
    expect(fileInput.accept).not.toContain('.txt')
    expect(screen.getByText('支持 PDF、Markdown、PPTX、DOCX 资料')).toBeInTheDocument()

    fireEvent.change(fileInput, { target: { files: [new File(['hello'], 'notes.txt')] } })
    expect(screen.getByRole('alert')).toHaveTextContent('支持的格式：PDF / Markdown / PPTX / DOCX')
    expect(screen.getByRole('button', { name: '导入资料' })).toBeDisabled()
    // 导入的产物是可读资料；「自动拆章」不是它做的事（DEF-07、#287）。
    expect(screen.queryByText(/自动拆分/)).toBeNull()
    expect(screen.getByText(/可读资料/)).toHaveTextContent('单独一步')
    expect(uploadDocumentMock).not.toHaveBeenCalled()
  })

  it('粘贴片段新建的是学习线程，文案不冒充「创建章节」', () => {
    render(
      <MemoryRouter>
        <ImportOrCreateModal open onClose={vi.fn()} />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('tab', { name: '粘贴片段' }))
    // 实际发生的是 createStudyThread(problemStatement = 这段文字)：没有资料、没有章节。
    expect(screen.getByRole('button', { name: '新建学习线程' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /章节/ })).toBeNull()
    expect(screen.getByLabelText('粘贴文本片段')).toHaveAttribute(
      'placeholder',
      expect.stringContaining('学习线程'),
    )
  })

  it('accepts .pptx and enters unit 1 workbench directly', async () => {
    const onClose = vi.fn()
    const onImported = vi.fn()
    uploadDocumentMock.mockResolvedValue({
      documentId: 'doc-pptx',
      title: '演示文稿',
      fileName: 'slides.pptx',
      pageCount: 6,
      chunkCount: 6,
      status: 'ready',
      errorMessage: null,
    })
    generateLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-pptx',
      generated: 1,
      units: [
        {
          id: 'unit-1',
          documentId: 'doc-pptx',
          title: '第 1 张 核心架构',
          summary: '架构总览',
          keyPoints: [],
          difficulties: [],
          sourceRefs: [],
          status: 'ready',
        },
      ],
    })
    createStudyThreadMock.mockResolvedValue(makeThreadResult('thread-pptx-1'))

    render(
      <MemoryRouter initialEntries={['/']}>
        <LocationProbe />
        <Routes>
          <Route path="/" element={<ImportOrCreateModal open onClose={onClose} onImported={onImported} />} />
          <Route path="/threads/:threadId" element={<p>工作台</p>} />
        </Routes>
      </MemoryRouter>,
    )

    const fileInput = screen.getByLabelText('选择要导入的资料文件')
    fireEvent.change(fileInput, { target: { files: [new File(['pptx-bytes'], 'slides.pptx')] } })
    fireEvent.click(screen.getByRole('button', { name: '导入资料' }))

    await waitFor(() => expect(uploadDocumentMock).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(generateLearningUnitsMock).toHaveBeenCalledWith('doc-pptx'))
    await waitFor(() => expect(screen.getByTestId('modal-route')).toHaveTextContent('/threads/thread-pptx-1'))
    expect(onImported).toHaveBeenCalledTimes(1)
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
