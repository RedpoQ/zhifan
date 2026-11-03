import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type { DocumentDetailResponse } from '@/lib/api-types'
import { getCurrentDocumentFromStorage } from '@/lib/document-session'
import { useDocument } from '@/lib/use-document'

vi.mock('@/lib/api', () => ({ getDocumentById: vi.fn() }))

const ready: DocumentDetailResponse = {
  id: 'doc-1',
  title: '资料一',
  fileName: 'one.md',
  pageCount: 4,
  chunkCount: 9,
  status: 'ready',
  createdAt: '2026-01-01T00:00:00Z',
}

function documentWith(overrides: Partial<DocumentDetailResponse>): DocumentDetailResponse {
  return { ...ready, ...overrides }
}

beforeEach(() => {
  window.localStorage.clear()
  vi.mocked(api.getDocumentById).mockReset()
})

describe('useDocument owns the document read', () => {
  it('reads once per id, exposes loading then the document, and syncs the session', async () => {
    vi.mocked(api.getDocumentById).mockResolvedValue(ready)

    const { result } = renderHook(() => useDocument('doc-1'))

    expect(result.current.loading).toBe(true)
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.document).toEqual(ready)
    expect(result.current.error).toBeNull()
    expect(api.getDocumentById).toHaveBeenCalledTimes(1)
    expect(getCurrentDocumentFromStorage()).toEqual({
      id: 'doc-1',
      title: '资料一',
      fileName: 'one.md',
      totalPages: 4,
      parsedPages: 4,
      chunkCount: 9,
      status: 'ready',
    })
  })

  it('keeps a processing document in the session without claiming parsed pages', async () => {
    vi.mocked(api.getDocumentById).mockResolvedValue(documentWith({ status: 'processing' }))

    const { result } = renderHook(() => useDocument('doc-1'))

    await waitFor(() => expect(result.current.document?.status).toBe('processing'))
    expect(getCurrentDocumentFromStorage()).toMatchObject({ parsedPages: 0, status: 'processing' })
  })

  it('does not project an unparseable status into the session', async () => {
    vi.mocked(api.getDocumentById).mockResolvedValue(documentWith({ status: 'failed' }))

    const { result } = renderHook(() => useDocument('doc-1'))

    await waitFor(() => expect(result.current.document?.status).toBe('failed'))
    expect(getCurrentDocumentFromStorage()).toBeNull()
  })

  it('reports the exact API error and re-reads on refresh', async () => {
    const message = 'TechnicalErrorIdentifier_'.repeat(10)
    vi.mocked(api.getDocumentById).mockRejectedValueOnce(new Error(message)).mockResolvedValueOnce(ready)

    const { result } = renderHook(() => useDocument('doc-1'))

    await waitFor(() => expect(result.current.error).toBe(message))
    expect(result.current.document).toBeNull()

    act(() => result.current.refresh())

    await waitFor(() => expect(result.current.document).toEqual(ready))
    expect(result.current.error).toBeNull()
    expect(api.getDocumentById).toHaveBeenCalledTimes(2)
  })

  it('never reads while disabled', async () => {
    const { result } = renderHook(() => useDocument(null, { enabled: false }))

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(api.getDocumentById).not.toHaveBeenCalled()
    expect(result.current.document).toBeNull()
  })
})

describe('useDocument owns document polling', () => {
  it('stops at the attempt budget and reports the last document', async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(api.getDocumentById).mockResolvedValue(documentWith({ status: 'processing' }))
      const exhausted = vi.fn()
      const settled = vi.fn()

      renderHook(() =>
        useDocument('doc-1', {
          poll: {
            continueWhile: (document) => document.status === 'processing',
            onExhausted: exhausted,
            onSettled: settled,
          },
        }),
      )

      await act(async () => { await vi.advanceTimersByTimeAsync(30_000) })

      expect(api.getDocumentById).toHaveBeenCalledTimes(15)
      expect(exhausted).toHaveBeenCalledTimes(1)
      expect(settled).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('stops as soon as the document settles and reports it once', async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(api.getDocumentById)
        .mockResolvedValueOnce(documentWith({ status: 'processing' }))
        .mockResolvedValueOnce(documentWith({ status: 'ready' }))
      const settled = vi.fn()

      renderHook(() =>
        useDocument('doc-1', {
          poll: {
            continueWhile: (document) => document.status === 'processing',
            onSettled: settled,
          },
        }),
      )

      await act(async () => { await vi.advanceTimersByTimeAsync(4_000) })

      expect(api.getDocumentById).toHaveBeenCalledTimes(2)
      expect(settled).toHaveBeenCalledTimes(1)
      expect(settled.mock.calls[0][0].status).toBe('ready')
    } finally {
      vi.useRealTimers()
    }
  })

  it('stops polling on a read error and reports the message', async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(api.getDocumentById).mockRejectedValue(new Error('服务断开'))
      const onError = vi.fn()

      renderHook(() =>
        useDocument('doc-1', {
          poll: { onError },
        }),
      )

      await act(async () => { await vi.advanceTimersByTimeAsync(10_000) })

      expect(api.getDocumentById).toHaveBeenCalledTimes(1)
      expect(onError).toHaveBeenCalledWith('服务断开')
    } finally {
      vi.useRealTimers()
    }
  })
})
