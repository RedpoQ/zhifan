import { useState } from 'react'

import { SourcePanel } from '@/components/source/SourcePanel'
import type { SourcePanelStatus } from '@/components/source/SourcePanel'
import { DocumentStatusCard } from '@/components/workspace/DocumentStatusCard'
import { ProcessingCard } from '@/components/workspace/ProcessingCard'
import { QuestionAnswerCard } from '@/components/workspace/QuestionAnswerCard'
import { UploadCard } from '@/components/workspace/UploadCard'
import type { AnswerCitation, UploadDocumentResponse } from '@/lib/api-types'

type WorkspaceState = 'idle' | 'uploading' | 'processing' | 'ready'

type UploadedDocument = {
  id: string
  title: string
  fileName: string
  status: 'ready' | 'processing'
  totalPages: number
  parsedPages: number
  chunkCount: number
}

function mapUploadResultToDocument(result: UploadDocumentResponse): UploadedDocument {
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

function getSourcePanelStatus(
  workspaceState: WorkspaceState,
  docStatus: 'ready' | 'processing' | null,
  hasAsked: boolean,
  hasCitations: boolean,
): SourcePanelStatus {
  if (workspaceState === 'idle') return 'no_document'
  if (workspaceState === 'uploading' || workspaceState === 'processing') return 'uploading'
  if (docStatus !== 'ready') return 'uploading'
  if (!hasAsked) return 'no_question'
  if (hasCitations) return 'has_citations'
  return 'no_citations'
}

export function WorkspaceProcessingPage() {
  const [workspaceState, setWorkspaceState] = useState<WorkspaceState>('idle')
  const [document, setDocument] = useState<UploadedDocument | null>(null)
  const [citations, setCitations] = useState<AnswerCitation[]>([])
  const [hasAsked, setHasAsked] = useState(false)

  function handleUploadStart() {
    setWorkspaceState('uploading')
  }

  function handleUploadSuccess(result: UploadDocumentResponse) {
    const doc = mapUploadResultToDocument(result)
    setDocument(doc)
    setWorkspaceState(doc.status === 'ready' ? 'ready' : 'processing')
    setCitations([])
    setHasAsked(false)
  }

  function handleAnswered(newCitations: AnswerCitation[]) {
    setCitations(newCitations)
    setHasAsked(true)
  }

  const sourcePanelStatus = getSourcePanelStatus(
    workspaceState,
    document?.status ?? null,
    hasAsked,
    citations.length > 0,
  )

  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1 space-y-6">
        <UploadCard
          onUploadStart={handleUploadStart}
          onUploadSuccess={handleUploadSuccess}
        />

        {workspaceState === 'idle' && (
          <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-sm leading-7 text-[var(--secondary)]">
              尚未上传资料。上传一份文本型 PDF 后，系统会解析资料，并支持基于资料追问。
            </p>
          </section>
        )}

        {workspaceState === 'uploading' && (
          <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-sm leading-7 text-[var(--secondary)]">
              正在上传并解析文档，请稍候...
            </p>
          </section>
        )}

        {(workspaceState === 'processing' || workspaceState === 'ready') && document && (
          <>
            <ProcessingCard document={document} />
            <DocumentStatusCard document={document} />
            {document.status === 'ready' && document.id && (
              <QuestionAnswerCard
                documentId={document.id}
                onAnswered={handleAnswered}
              />
            )}
          </>
        )}
      </div>
      <SourcePanel
        status={sourcePanelStatus}
        sources={citations.map((c) => ({
          id: c.chunkId,
          documentTitle: document?.title ?? '',
          page: c.pageNumber,
          excerpt: c.quote,
        }))}
      />
    </div>
  )
}
