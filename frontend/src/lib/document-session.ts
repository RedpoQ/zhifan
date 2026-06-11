import type { CurrentDocumentResponse, UploadDocumentResponse } from '@/lib/api-types'

const STORAGE_KEY = 'zhifan.current-document'

function canUseStorage() {
  return typeof window !== 'undefined' && typeof window.localStorage !== 'undefined'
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
}

export function saveCurrentDocumentId(documentId: string) {
  if (!canUseStorage()) return

  const current = getCurrentDocumentFromStorage()
  const nextDocument: CurrentDocumentResponse = current
    ? { ...current, id: documentId }
    : {
        id: documentId,
        title: '',
        totalPages: 0,
        parsedPages: 0,
        chunkCount: 0,
        status: 'processing',
      }

  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(nextDocument))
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
