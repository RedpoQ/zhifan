import { Navigate, useParams } from 'react-router-dom'

/**
 * 旧写法 `/reading/:documentId` 的兼容重定向。
 *
 * 旧链接把“阅读”当作资料级入口；现在资料级入口是学习地图，所以带上资料上下文
 * 跳到 `/analysis/:documentId`，而不是把用户丢回没有上下文的列表。
 */
export function ReadingMapAliasPage() {
  const { documentId } = useParams()
  return <Navigate to={documentId ? `/analysis/${encodeURIComponent(documentId)}` : '/analysis'} replace />
}
