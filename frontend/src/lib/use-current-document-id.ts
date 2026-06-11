import { useLocation } from 'react-router-dom'

import { getCurrentDocumentFromStorage } from '@/lib/document-session'

const DOCUMENT_ID_ROUTES = ['/analysis/', '/study/', '/weakness/document/']
const WEAKNESS_DETAIL_ROUTE = '/weakness/detail/'

/**
 * 从当前 URL 路径提取 documentId。
 * 支持 /analysis/:id、/study/:id、/weakness/document/:id 路由。
 */
export function useCurrentDocumentId(): string | null {
  const location = useLocation()
  const routeDocumentId = extractDocumentId(location.pathname)

  if (routeDocumentId) {
    return routeDocumentId
  }

  if (location.pathname.startsWith(WEAKNESS_DETAIL_ROUTE)) {
    const stateDocumentId = readDocumentIdFromState(location.state)
    if (stateDocumentId) {
      return stateDocumentId
    }

    return getCurrentDocumentFromStorage()?.id ?? null
  }

  return null
}

function extractDocumentId(pathname: string): string | null {
  for (const prefix of DOCUMENT_ID_ROUTES) {
    if (pathname.startsWith(prefix)) {
      const rest = pathname.slice(prefix.length)
      const id = rest.split('/')[0]
      if (id) return id
    }
  }
  return null
}

function readDocumentIdFromState(state: unknown): string | null {
  if (!state || typeof state !== 'object') return null

  const maybeDocumentId = (state as { documentId?: unknown }).documentId
  return typeof maybeDocumentId === 'string' && maybeDocumentId ? maybeDocumentId : null
}
