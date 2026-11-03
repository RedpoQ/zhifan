import { useSyncExternalStore } from 'react'
import { useLocation } from 'react-router-dom'

import { getCurrentDocumentFromStorage, subscribeCurrentDocument } from '@/lib/document-session'

const DOCUMENT_ID_ROUTES = ['/analysis/', '/study/', '/read/', '/recall/', '/history/', '/weakness/document/']
const WEAKNESS_DETAIL_ROUTE = '/weakness/detail/'

function getStoredDocumentId(): string | null {
  return getCurrentDocumentFromStorage()?.id ?? null
}

// No window during SSR/hydration: the session fallback simply has no value there.
function getServerDocumentId(): string | null {
  return null
}

/**
 * 从当前 URL 路径提取 documentId。
 * URL 中的资料身份优先于会话；阅读、回忆、历史及旧工作台共享此规则。
 *
 * 路由优先规则不变；只有 localStorage 那一层现在经 useSyncExternalStore
 * 订阅 document-session 的写入通知，写入后组件会重新读取。
 */
export function useCurrentDocumentId(): string | null {
  const location = useLocation()
  const sessionDocumentId = useSyncExternalStore(
    subscribeCurrentDocument,
    getStoredDocumentId,
    getServerDocumentId,
  )
  const routeDocumentId = extractDocumentId(location.pathname)

  if (routeDocumentId) {
    return routeDocumentId
  }

  if (location.pathname.startsWith(WEAKNESS_DETAIL_ROUTE)) {
    const stateDocumentId = readDocumentIdFromState(location.state)
    if (stateDocumentId) {
      return stateDocumentId
    }
  }

  return sessionDocumentId
}

export function extractDocumentId(pathname: string): string | null {
  for (const prefix of DOCUMENT_ID_ROUTES) {
    if (pathname.startsWith(prefix)) {
      const rest = pathname.slice(prefix.length)
      const id = rest.split('/')[0]
      if (id) {
        try { return decodeURIComponent(id) } catch { return id }
      }
    }
  }
  return null
}

function readDocumentIdFromState(state: unknown): string | null {
  if (!state || typeof state !== 'object') return null

  const maybeDocumentId = (state as { documentId?: unknown }).documentId
  return typeof maybeDocumentId === 'string' && maybeDocumentId ? maybeDocumentId : null
}
