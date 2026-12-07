import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  enterFirstUnitWorkbench,
  importMaterialToWorkbench,
} from '@/components/workspace/import-material'
import { generateLearningUnits, uploadDocument } from '@/lib/api'
import { createStudyThread, listStudyThreads } from '@/lib/clients/study-threads'
import { resetUnitsPolicyCache } from '@/lib/units-policy'

const { getUnitsPolicyMock } = vi.hoisted(() => ({ getUnitsPolicyMock: vi.fn() }))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    uploadDocument: vi.fn(),
    getDocumentById: vi.fn(),
    generateLearningUnits: vi.fn(),
    getUnitsPolicy: getUnitsPolicyMock,
  }
})

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    createStudyThread: vi.fn(),
    listStudyThreads: vi.fn(),
  }
})

const uploadDocumentMock = vi.mocked(uploadDocument)
const generateLearningUnitsMock = vi.mocked(generateLearningUnits)
const createStudyThreadMock = vi.mocked(createStudyThread)
const listStudyThreadsMock = vi.mocked(listStudyThreads)

function file(name = 'note.md') {
  return new File(['# 标题\n\n正文'], name, { type: 'text/markdown' })
}

const READY_UPLOAD = {
  documentId: 'doc-1',
  status: 'ready',
  fileName: 'note.md',
  title: 'note',
  pageCount: 1,
  chunkCount: 2,
  errorMessage: null,
}

beforeEach(() => {
  vi.clearAllMocks()
  resetUnitsPolicyCache()
  window.localStorage.clear()
})

describe('import produces readable material only when teaching organization is on demand', () => {
  beforeEach(() => {
    getUnitsPolicyMock.mockResolvedValue({ onDemand: true })
    uploadDocumentMock.mockResolvedValue(READY_UPLOAD)
  })

  it('does not generate teaching units and does not create a study thread', async () => {
    const target = await importMaterialToWorkbench(file())

    expect(generateLearningUnitsMock).not.toHaveBeenCalled()
    expect(createStudyThreadMock).not.toHaveBeenCalled()
    expect(target).toEqual({
      path: '/analysis/doc-1',
      threadId: null,
      learningUnitId: null,
    })
    // The document session remembers where the reader is, which is not a learning fact.
    expect(JSON.parse(window.localStorage.getItem('zhifan.current-document')!).id).toBe('doc-1')
  })

  it('reaches the learning map even when a previous thread exists for the document', async () => {
    listStudyThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })

    const target = await enterFirstUnitWorkbench('doc-1', { reuseExistingThread: true })

    expect(target.path).toBe('/analysis/doc-1')
    expect(generateLearningUnitsMock).not.toHaveBeenCalled()
    expect(listStudyThreadsMock).not.toHaveBeenCalled()
  })
})

describe('the rollback path keeps the previous behaviour when the switch is off', () => {
  beforeEach(() => {
    getUnitsPolicyMock.mockResolvedValue({ onDemand: false })
    uploadDocumentMock.mockResolvedValue(READY_UPLOAD)
    generateLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-1',
      generated: 1,
      units: [
        {
          id: 'unit-1',
          documentId: 'doc-1',
          title: '第一章',
          summary: '摘要',
          keyPoints: [],
          difficulties: [],
          sourceRefs: [],
          status: 'active',
        },
      ],
    })
    createStudyThreadMock.mockResolvedValue({
      status: 'applied',
      bundle: { thread: { id: 'thread-1' } },
    } as never)
  })

  it('joins two concurrent requests for the same imported document', async () => {
    const first = enterFirstUnitWorkbench('doc-1')
    const second = enterFirstUnitWorkbench('doc-1')
    const [target, duplicate] = await Promise.all([first, second])

    expect(duplicate).toBe(target)
    expect(generateLearningUnitsMock).toHaveBeenCalledOnce()
    expect(createStudyThreadMock).toHaveBeenCalledOnce()
  })

  it('generates units and creates the first thread as before', async () => {
    const target = await importMaterialToWorkbench(file())

    expect(generateLearningUnitsMock).toHaveBeenCalledOnce()
    expect(createStudyThreadMock).toHaveBeenCalledOnce()
    expect(target.threadId).toBe('thread-1')
    expect(target.path).toBe('/threads/thread-1')
  })
})

describe('an unreadable switch never silently changes behaviour', () => {
  it('falls back to the previous behaviour when the policy read fails', async () => {
    getUnitsPolicyMock.mockRejectedValue(new Error('backend down'))
    uploadDocumentMock.mockResolvedValue(READY_UPLOAD)
    generateLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-1',
      generated: 0,
      units: [],
    })

    const target = await importMaterialToWorkbench(file())

    expect(generateLearningUnitsMock).toHaveBeenCalledOnce()
    expect(target.path).toBe('/analysis/doc-1')
    expect(createStudyThreadMock).not.toHaveBeenCalled()
  })
})
