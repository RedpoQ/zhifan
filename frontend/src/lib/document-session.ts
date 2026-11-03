import type { CurrentDocumentResponse, UploadDocumentResponse } from '@/lib/api-types'

const STORAGE_KEY = 'zhifan.current-document'
const UNIT_SELECTION_KEY = 'zhifan.current-learning-unit'

type CurrentDocumentListener = () => void

// Module-level listener set: the session lives in localStorage, which has no
// change notification of its own. Subscribers (useCurrentDocumentId) re-read on
// every write. No state library is involved.
const currentDocumentListeners = new Set<CurrentDocumentListener>()

function canUseStorage() {
  return typeof window !== 'undefined' && typeof window.localStorage !== 'undefined'
}

/**
 * Subscribe to current-document writes. Returns the unsubscribe function that
 * React's `useSyncExternalStore` expects.
 */
export function subscribeCurrentDocument(listener: CurrentDocumentListener) {
  currentDocumentListeners.add(listener)
  return () => {
    currentDocumentListeners.delete(listener)
  }
}

function notifyCurrentDocumentChanged() {
  for (const listener of currentDocumentListeners) {
    listener()
  }
}

export function mapUploadToCurrentDocument(result: UploadDocumentResponse): CurrentDocumentResponse {
  const isReady = result.status === 'ready'

  return {
    id: result.documentId ?? result.fileName,
    title: result.title,
    fileName: result.fileName,
    totalPages: result.pageCount,
    parsedPages: isReady ? result.pageCount : 0,
    chunkCount: isReady ? result.chunkCount : 0,
    status: isReady ? 'ready' : 'processing',
  }
}

export function saveCurrentDocument(document: CurrentDocumentResponse) {
  if (!canUseStorage()) return
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(document))
  notifyCurrentDocumentChanged()
}

/** A minimal session record for a document we know only by id. */
function placeholderCurrentDocument(documentId: string): CurrentDocumentResponse {
  return {
    id: documentId,
    title: '',
    totalPages: 0,
    parsedPages: 0,
    chunkCount: 0,
    status: 'processing',
  }
}

export function saveCurrentDocumentId(documentId: string) {
  if (!canUseStorage()) return

  const current = getCurrentDocumentFromStorage()
  // Only the same document may keep its cached metadata. A different id must
  // not inherit the previous document's title, file name or status, otherwise
  // the session becomes a spliced record ("{id: B, title: A.title}").
  const nextDocument =
    current && current.id === documentId ? current : placeholderCurrentDocument(documentId)

  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(nextDocument))
  notifyCurrentDocumentChanged()
}

export function getCurrentDocumentFromStorage() {
  if (!canUseStorage()) return null

  const raw = window.localStorage.getItem(STORAGE_KEY)
  if (!raw) return null

  try {
    return JSON.parse(raw) as CurrentDocumentResponse
  } catch {
    return null
  }
}

export function saveCurrentLearningUnit(documentId: string, unitId: string) {
  if (!canUseStorage()) return
  window.localStorage.setItem(
    UNIT_SELECTION_KEY,
    JSON.stringify({ documentId, unitId }),
  )
}

export function clearCurrentLearningUnit(documentId: string) {
  if (!canUseStorage()) return

  const raw = window.localStorage.getItem(UNIT_SELECTION_KEY)
  if (!raw) return

  try {
    const parsed = JSON.parse(raw) as { documentId?: unknown }
    if (parsed.documentId === documentId) {
      window.localStorage.removeItem(UNIT_SELECTION_KEY)
    }
  } catch {
    window.localStorage.removeItem(UNIT_SELECTION_KEY)
  }
}

export function getCurrentLearningUnit(documentId: string) {
  if (!canUseStorage()) return null

  const raw = window.localStorage.getItem(UNIT_SELECTION_KEY)
  if (!raw) return null

  try {
    const parsed = JSON.parse(raw) as { documentId?: unknown; unitId?: unknown }
    return parsed.documentId === documentId && typeof parsed.unitId === 'string'
      ? parsed.unitId
      : null
  } catch {
    return null
  }
}
