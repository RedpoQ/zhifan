import { useLocation } from 'react-router-dom'

const DOCUMENT_ID_ROUTES = ['/analysis/', '/study/', '/weakness/document/']

/**
 * 从当前 URL 路径提取 documentId。
 * 支持 /analysis/:id、/study/:id、/weakness/document/:id 路由。
 */
export function useCurrentDocumentId(): string | null {
  const location = useLocation()
  return extractDocumentId(location.pathname)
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
