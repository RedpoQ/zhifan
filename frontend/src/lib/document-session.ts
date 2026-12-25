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

/**
 * Project an upload response into the session record.
 *
 * 客户端不认识的解析状态（含 `failed`）返回 `null`：会话记录只能声称
 * `ready`/`processing`，把 `failed` 写成 `processing` 会让「继续学习」指向一份已经
 * 解析失败的资料（D-09）。调用方据此进入 issue 分支。
 */
export function mapUploadToCurrentDocument(
  result: UploadDocumentResponse,
): CurrentDocumentResponse | null {
  if (result.status !== 'ready' && result.status !== 'processing') return null
  const isReady = result.status === 'ready'

  return {
    id: result.documentId ?? result.fileName,
    title: result.title,
    fileName: result.fileName,
    totalPages: result.pageCount,
    parsedPages: isReady ? result.pageCount : 0,
    chunkCount: isReady ? result.chunkCount : 0,
    status: result.status,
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

/**
 * 清除「当前资料」指针：会话回到「没有当前资料」。
 *
 * 这是原 {@link saveCurrentDocumentId} 的对称操作，指针的写入与删除都只在这个
 * 模块里发生。传 `documentId` 时只在指针确实是它时才清：某个页面读到别的资料
 * 的 `DOCUMENT_NOT_FOUND`，不应该顺手清掉另一份资料的会话。
 *
 * 不传参数 = “不管指针是谁，清掉”（显式重来）。目前只有
 * `document-session.subscription.test.tsx` 使用它固定语义，生产调用点都传 id；
 * 保留它是因为传 id 的版本表达不了“清任意指针”，删掉会让需要这个语义的调用方
 * 自己去 `localStorage.removeItem`，把指针所有权拆出本模块（违反单一所有者）。
 *
 * 清除是无声的：不弹提示、不改路由。清除的触发点由读入口决定（概览拿资料列表
 * 校验、`use-document` 在 `DOCUMENT_NOT_FOUND` 时调用），这里只管状态。
 */
export function clearCurrentDocument(documentId?: string) {
  if (!canUseStorage()) return

  if (documentId !== undefined) {
    const current = getCurrentDocumentFromStorage()
    if (!current || current.id !== documentId) return
  }

  window.localStorage.removeItem(STORAGE_KEY)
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
