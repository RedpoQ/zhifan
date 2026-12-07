import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import { DocumentNotFoundError } from '@/lib/api-errors'
import type { DocumentDetailResponse } from '@/lib/api-types'
import { getCurrentDocumentFromStorage, saveCurrentDocument } from '@/lib/document-session'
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

  /**
   * D-09: the upload flow leaves a `processing` pointer for the document it just
   * created, and polling later reads the document again. Skipping the write for a
   * `failed` document left that pointer in place, so the overview kept offering
   * "继续学习" on material the server had given up on.
   */
  it('clears the stale processing pointer once the server reports the document failed', async () => {
    saveCurrentDocument({
      id: 'doc-1',
      title: '资料一',
      fileName: 'one.md',
      totalPages: 4,
      parsedPages: 0,
      chunkCount: 0,
      status: 'processing',
    })
    vi.mocked(api.getDocumentById).mockResolvedValue(documentWith({ status: 'failed' }))

    const { result } = renderHook(() => useDocument('doc-1'))

    await waitFor(() => expect(result.current.document?.status).toBe('failed'))
    expect(getCurrentDocumentFromStorage()).toBeNull()
  })

  it('leaves another document\'s session pointer alone when one read fails', async () => {
    saveCurrentDocument({
      id: 'doc-2',
      title: '资料二',
      fileName: 'two.md',
      totalPages: 2,
      parsedPages: 2,
      chunkCount: 3,
      status: 'ready',
    })
    vi.mocked(api.getDocumentById).mockResolvedValue(documentWith({ status: 'failed' }))

    const { result } = renderHook(() => useDocument('doc-1'))

    await waitFor(() => expect(result.current.document?.status).toBe('failed'))
    expect(getCurrentDocumentFromStorage()).toMatchObject({ id: 'doc-2', status: 'ready' })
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

/** A promise the test settles explicitly, so request ordering is under control. */
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

describe('useDocument ignores superseded reads', () => {
  it('keeps the newer refresh result when an older read answers afterwards', async () => {
    const older = deferred<DocumentDetailResponse>()
    const newer = deferred<DocumentDetailResponse>()
    vi.mocked(api.getDocumentById)
      .mockReturnValueOnce(older.promise)
      .mockReturnValueOnce(newer.promise)

    const { result } = renderHook(() => useDocument('doc-1'))

    // refresh() supersedes the read that is still in flight
    act(() => result.current.refresh())
    expect(api.getDocumentById).toHaveBeenCalledTimes(2)

    await act(async () => { newer.resolve(documentWith({ title: '新结果' })) })
    expect(result.current.document?.title).toBe('新结果')
    expect(getCurrentDocumentFromStorage()).toMatchObject({ title: '新结果' })

    // the superseded read answers last: it must not win the render or the session
    await act(async () => { older.resolve(documentWith({ title: '旧结果' })) })
    expect(result.current.document?.title).toBe('新结果')
    expect(result.current.error).toBeNull()
    expect(getCurrentDocumentFromStorage()).toMatchObject({ title: '新结果' })
  })

  it('drops an in-flight read of the previous document after the identity changes', async () => {
    const documentA = documentWith({ id: 'doc-a', title: '资料 A', fileName: 'a.md' })
    const documentB = documentWith({ id: 'doc-b', title: '资料 B', fileName: 'b.md' })
    const lateReadOfA = deferred<DocumentDetailResponse>()
    const readOfB = deferred<DocumentDetailResponse>()
    vi.mocked(api.getDocumentById)
      .mockResolvedValueOnce(documentA)        // initial read of A
      .mockReturnValueOnce(lateReadOfA.promise) // A re-read that stays in flight
      .mockReturnValueOnce(readOfB.promise)     // B read after the switch

    const { result, rerender } = renderHook(
      ({ documentId }: { documentId: string }) => useDocument(documentId),
      { initialProps: { documentId: 'doc-a' } },
    )

    // A is on screen and in the session
    await act(async () => {})
    expect(result.current.document?.id).toBe('doc-a')
    expect(getCurrentDocumentFromStorage()).toMatchObject({ id: 'doc-a' })

    // start a re-read of A, then switch identity while it is still pending
    act(() => result.current.refresh())
    rerender({ documentId: 'doc-b' })

    await act(async () => { readOfB.resolve(documentB) })
    expect(result.current.document?.id).toBe('doc-b')
    expect(getCurrentDocumentFromStorage()).toMatchObject({ id: 'doc-b' })

    await act(async () => { lateReadOfA.resolve(documentA) })
    expect(result.current.document?.id).toBe('doc-b')
    expect(result.current.error).toBeNull()
    expect(getCurrentDocumentFromStorage()).toMatchObject({ id: 'doc-b' })
  })
})

describe('useDocument restarts polling on refresh', () => {
  it('cancels the running loop, drops its read and starts exactly one new loop', async () => {
    vi.useFakeTimers()
    try {
      const cancelledRead = deferred<DocumentDetailResponse>()
      const refreshedRead = deferred<DocumentDetailResponse>()
      const onSettled = vi.fn()
      vi.mocked(api.getDocumentById)
        .mockReturnValueOnce(cancelledRead.promise)
        .mockReturnValueOnce(refreshedRead.promise)

      const { result } = renderHook(() =>
        useDocument('doc-1', {
          poll: {
            intervalMs: 1000,
            startDelayMs: 1000,
            continueWhile: () => false,
            onSettled,
          },
        }),
      )

      // first poll is now in flight
      await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
      expect(api.getDocumentById).toHaveBeenCalledTimes(1)

      act(() => result.current.refresh())

      // the cancelled poll answers afterwards: no render, no session, no callback
      await act(async () => { cancelledRead.resolve(documentWith({ title: '被取消的轮询' })) })
      expect(result.current.document).toBeNull()
      expect(getCurrentDocumentFromStorage()).toBeNull()
      expect(onSettled).not.toHaveBeenCalled()

      // exactly one loop restarted (a leaked timer would make this two calls)
      await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
      expect(api.getDocumentById).toHaveBeenCalledTimes(2)

      await act(async () => { refreshedRead.resolve(documentWith({ title: '刷新后的轮询' })) })
      expect(result.current.document?.title).toBe('刷新后的轮询')
      expect(onSettled).toHaveBeenCalledTimes(1)

      // the cancelled loop must not come back later
      await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
      expect(api.getDocumentById).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('useDocument restarts polling on refresh', () => {
  it('clears the pending poll timer so only one loop survives the restart', async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(api.getDocumentById).mockResolvedValue(documentWith({ status: 'processing' }))

      const { result } = renderHook(() =>
        useDocument('doc-1', {
          poll: {
            intervalMs: 1000,
            startDelayMs: 1000,
            continueWhile: (document) => document.status === 'processing',
            maxAttempts: 99,
          },
        }),
      )

      // first poll resolves as processing and arms the next timer
      await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
      expect(api.getDocumentById).toHaveBeenCalledTimes(1)

      // refresh while a timer (not a request) is pending
      act(() => result.current.refresh())

      // a leaked timer would fire here as well: two loops, three calls
      await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
      expect(api.getDocumentById).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('useDocument session projection for a failed read', () => {
  it('keeps the previous session when the read document is failed', async () => {
    // CURRENT BEHAVIOUR, NOT AN APPROVED PRODUCT CONTRACT.
    // Whether visiting a failed document B should move the current-document
    // session from A to B is an open R1-006 question for the product to decide.
    // This test only pins what the code does today; do not "fix" it here.
    saveCurrentDocument({
      id: 'doc-a',
      title: '资料 A',
      fileName: 'a.md',
      totalPages: 2,
      parsedPages: 2,
      chunkCount: 2,
      status: 'ready',
    })
    vi.mocked(api.getDocumentById).mockResolvedValue(
      documentWith({ id: 'doc-b', title: '资料 B', fileName: 'b.md', status: 'failed' }),
    )

    const { result } = renderHook(() => useDocument('doc-b'))

    await waitFor(() => expect(result.current.document?.id).toBe('doc-b'))
    expect(result.current.document?.status).toBe('failed')
    expect(getCurrentDocumentFromStorage()).toEqual({
      id: 'doc-a',
      title: '资料 A',
      fileName: 'a.md',
      totalPages: 2,
      parsedPages: 2,
      chunkCount: 2,
      status: 'ready',
    })
  })
})

describe('useDocument clears a pointer whose document is gone', () => {
  const staleRecord = {
    id: 'doc-1',
    title: '已删除的资料',
    fileName: 'gone.md',
    totalPages: 2,
    parsedPages: 2,
    chunkCount: 2,
    status: 'ready' as const,
  }

  it('drops the current-document pointer after DOCUMENT_NOT_FOUND for that id', async () => {
    saveCurrentDocument(staleRecord)
    vi.mocked(api.getDocumentById).mockRejectedValue(new DocumentNotFoundError())

    const { result } = renderHook(() => useDocument('doc-1'))

    await waitFor(() => expect(result.current.error).toBe('文档不存在，请重新上传'))
    expect(getCurrentDocumentFromStorage()).toBeNull()
  })

  it('leaves a pointer that belongs to another document alone', async () => {
    saveCurrentDocument({ ...staleRecord, id: 'doc-other', title: '另一份资料' })
    vi.mocked(api.getDocumentById).mockRejectedValue(new DocumentNotFoundError())

    const { result } = renderHook(() => useDocument('doc-1'))

    await waitFor(() => expect(result.current.error).toBe('文档不存在，请重新上传'))
    expect(getCurrentDocumentFromStorage()).toMatchObject({ id: 'doc-other' })
  })
})
