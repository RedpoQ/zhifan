import { useEffect, useState } from 'react'

import { getCurrentDocument } from '@/lib/api'
import { SourcePanel } from '@/components/source/SourcePanel'
import { DocumentStatusCard } from '@/components/workspace/DocumentStatusCard'
import { ProcessingCard } from '@/components/workspace/ProcessingCard'
import { UploadCard } from '@/components/workspace/UploadCard'
import type { CurrentDocumentResponse } from '@/lib/api-types'

export function WorkspaceProcessingPage() {
  const [document, setDocument] = useState<CurrentDocumentResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true

    async function loadDocument() {
      try {
        const response = await getCurrentDocument()

        if (active) {
          setDocument(response)
          setError(false)
        }
      } catch {
        if (active) {
          setError(true)
        }
      } finally {
        if (active) {
          setLoading(false)
        }
      }
    }

    void loadDocument()

    return () => {
      active = false
    }
  }, [])

  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1 space-y-6">
        <UploadCard />

        {loading && (
          <p className="text-sm text-[var(--secondary)]">正在加载数据...</p>
        )}

        {!loading && (error || !document) && (
          <p className="text-sm text-[var(--error-text)]">数据加载失败，请确认后端服务已启动。</p>
        )}

        {!loading && document && (
          <>
            <ProcessingCard document={document} />
            <DocumentStatusCard document={document} />
          </>
        )}
      </div>
      <SourcePanel
        empty
        description="文档解析完成后，这里将显示可追溯的原文出处。"
      />
    </div>
  )
}
