import { useCallback, useEffect, useRef, useState } from 'react'

import { getDocumentById } from '@/lib/api'
import { isDocumentNotFoundError } from '@/lib/api-errors'
import type { CurrentDocumentResponse, DocumentDetailResponse } from '@/lib/api-types'
import { clearCurrentDocument, saveCurrentDocument } from '@/lib/document-session'

/**
 * The single reader and owner of a Document's read state.
 *
 * Pages no longer call `getDocumentById` or keep their own loading/error pair:
 * they ask this hook for `document` / `loading` / `error` and call `refresh()`
 * when they need the state invalidated. Page-specific timing (`processing`
 * polling in the upload flow) is expressed through `poll`, so no page carries
 * its own polling loop.
 *
 * The hook is also the only place that projects a server Document into the
 * current-document session (see {@link syncDocumentSession}), so every caller
 * agrees on what "ready" and "processing" mean.
 */

/** Session projection: only parseable statuses describe a usable document. */
export function toCurrentDocumentRecord(
  document: DocumentDetailResponse,
): CurrentDocumentResponse | null {
  if (document.status !== 'ready' && document.status !== 'processing') return null
  return {
    id: document.id,
    title: document.title,
    fileName: document.fileName,
    totalPages: document.pageCount,
    parsedPages: document.status === 'ready' ? document.pageCount : 0,
    chunkCount: document.chunkCount,
    status: document.status,
  }
}

/**
 * Persist the document as the current session.
 *
 * A document the server can no longer parse (`failed`, or a status this client
 * cannot describe) invalidates the pointer instead of being skipped: skipping
 * left the stale `processing` record in place, so the overview kept offering
 * "继续学习" backed by a document that will never become readable (D-09).
 * Only the pointer that names this document is cleared; another document's
 * session is none of this read's business.
 */
export function syncDocumentSession(document: DocumentDetailResponse): void {
  const record = toCurrentDocumentRecord(document)
  if (record) {
    saveCurrentDocument(record)
    return
  }
  clearCurrentDocument(document.id)
}

/**
 * 读失败时的会话投影：资料已经被服务端判为不存在（`DOCUMENT_NOT_FOUND`）时，
 * 指针不能再指向它，否则概览的「继续学习」会深链到一个不存在的资料。
 * 只清指向这个 id 的指针；失败是无声的，页面自己照常显示错误。
 */
function syncDocumentSessionFailure(documentId: string, error: unknown): void {
  if (isDocumentNotFoundError(error)) clearCurrentDocument(documentId)
}

/**
 * Polling is a parameter of the read, not a loop each page writes for itself.
 * `continueWhile` decides whether another attempt is worth making; a document
 * that fails it reports through `onSettled` and a spent budget reports through
 * `onExhausted`. A failed attempt reports through `onError` and stops polling.
 */
export type DocumentPollOptions = {
  intervalMs?: number
  startDelayMs?: number
  maxAttempts?: number
  continueWhile?: (document: DocumentDetailResponse) => boolean
  onSettled?: (document: DocumentDetailResponse) => void
  onExhausted?: (document: DocumentDetailResponse) => void
  onError?: (message: string) => void
}

export type UseDocumentOptions = {
  /** Skip all reading (for example while a page has no document identity yet). */
  enabled?: boolean
  /** Force a re-read when this value changes, in addition to `refresh()`. */
  refreshToken?: number | string
  poll?: DocumentPollOptions
  fallbackErrorMessage?: string
}

export type DocumentRead = {
  document: DocumentDetailResponse | null
  loading: boolean
  error: string | null
  /** The explicit invalidation entry point: re-read now (and restart polling). */
  refresh: () => void
}

const DEFAULT_POLL_INTERVAL_MS = 2000
const DEFAULT_POLL_MAX_ATTEMPTS = 15

function messageOf(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

/**
 * One completed read. `key` identifies the request it belongs to, so a stale
 * result can never be rendered for a newer document, refresh token or
 * invalidation. Keeping the outcome in one snapshot lets `loading` / `document`
 * / `error` be derived during render instead of being reset by an effect.
 */
type ReadSnapshot = {
  key: string
  document: DocumentDetailResponse | null
  error: string | null
}

export function useDocument(
  documentId: string | null | undefined,
  options: UseDocumentOptions = {},
): DocumentRead {
  const {
    enabled = Boolean(documentId),
    refreshToken = 0,
    poll,
    fallbackErrorMessage = '加载文档信息失败',
  } = options

  const polling = Boolean(poll)
  const intervalMs = poll?.intervalMs ?? DEFAULT_POLL_INTERVAL_MS
  const startDelayMs = poll?.startDelayMs ?? intervalMs
  const maxAttempts = poll?.maxAttempts ?? DEFAULT_POLL_MAX_ATTEMPTS

  const [revision, setRevision] = useState(0)
  const [snapshot, setSnapshot] = useState<ReadSnapshot | null>(null)

  const refresh = useCallback(() => setRevision((value) => value + 1), [])

  const active = enabled && Boolean(documentId)
  const key = `${String(documentId)}|${String(refreshToken)}|${revision}`
  const current = active && snapshot?.key === key ? snapshot : null
  const document = current?.document ?? null
  const error = current?.error ?? null
  // Polling drives its own progress through the poll callbacks, so it never
  // reports a page-level loading state.
  const loading = !polling && active && current === null

  // Callbacks live in a ref that is refreshed after every commit: a page's
  // inline arrow must not restart the fetch or the polling timer.
  const callbacks = useRef(poll)
  useEffect(() => {
    callbacks.current = poll
  })

  useEffect(() => {
    if (polling || !active) return

    let cancelled = false

    void (async () => {
      try {
        const document = await getDocumentById(documentId as string)
        if (cancelled) return
        syncDocumentSession(document)
        setSnapshot({ key, document, error: null })
      } catch (caught) {
        if (cancelled) return
        syncDocumentSessionFailure(documentId as string, caught)
        setSnapshot({ key, document: null, error: messageOf(caught, fallbackErrorMessage) })
      }
    })()

    return () => {
      cancelled = true
    }
  }, [active, documentId, fallbackErrorMessage, key, polling])

  useEffect(() => {
    if (!polling || !active) return

    let cancelled = false
    let attempts = 0
    let timer: ReturnType<typeof setTimeout> | undefined

    const run = async () => {
      attempts += 1
      try {
        const document = await getDocumentById(documentId as string)
        if (cancelled) return
        syncDocumentSession(document)
        setSnapshot({ key, document, error: null })
        const continueWhile = callbacks.current?.continueWhile ?? (() => false)
        if (!continueWhile(document)) {
          callbacks.current?.onSettled?.(document)
          return
        }
        if (attempts >= maxAttempts) {
          callbacks.current?.onExhausted?.(document)
          return
        }
      } catch (caught) {
        if (cancelled) return
        syncDocumentSessionFailure(documentId as string, caught)
        callbacks.current?.onError?.(messageOf(caught, '查询失败'))
        return
      }
      timer = setTimeout(() => void run(), intervalMs)
    }

    timer = setTimeout(() => void run(), startDelayMs)

    return () => {
      cancelled = true
      if (timer !== undefined) clearTimeout(timer)
    }
  }, [active, documentId, intervalMs, key, maxAttempts, polling, startDelayMs])

  return { document, loading, error, refresh }
}
