import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { DocumentStatusCard } from '@/components/workspace/DocumentStatusCard'
import { ProcessingCard } from '@/components/workspace/ProcessingCard'
import { UploadCard } from '@/components/workspace/UploadCard'
import { mapUploadToCurrentDocument, saveCurrentDocument } from '@/lib/document-session'
import type { CurrentDocumentResponse, UploadDocumentResponse } from '@/lib/api-types'

type UploadState = 'idle' | 'uploading' | 'processing' | 'ready'

export function UploadPage() {
  const navigate = useNavigate()
  const [pageState, setPageState] = useState<UploadState>('idle')
  const [document, setDocument] = useState<CurrentDocumentResponse | null>(null)

  function handleUploadStart() {
    setPageState('uploading')
  }

  function handleUploadSuccess(result: UploadDocumentResponse) {
    const nextDocument = mapUploadToCurrentDocument(result)
    setDocument(nextDocument)
    setPageState(nextDocument.status === 'ready' ? 'ready' : 'processing')
    saveCurrentDocument(nextDocument)
    navigate(`/analysis/${nextDocument.id}`)
  }

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <p className="text-sm font-medium text-[var(--primary-dark)]">主路径</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">上传资料，进入学习闭环</h1>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          当前版本先围绕单份资料完成最小训练链路：上传资料、生成学习单元、进入学习工作台、完成主动检查与判定，再把遗漏点沉淀到未掌握点。
        </p>
      </section>

      <UploadCard onUploadStart={handleUploadStart} onUploadSuccess={handleUploadSuccess} />

      {pageState === 'idle' && (
        <section className="grid gap-4 xl:grid-cols-3">
          {[
            ['1. 解析结构', '识别章节、重点、难点与可引用原文。'],
            ['2. 生成学习单元', '把资料拆成可学习、可检测的小单元。'],
            ['3. 主动检查与复习', '系统出题、用户作答、AI 判定并记录未掌握点。'],
          ].map(([title, description]) => (
            <article
              key={title}
              className="rounded-[24px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
            >
              <p className="text-base font-semibold text-[var(--ink)]">{title}</p>
              <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{description}</p>
            </article>
          ))}
        </section>
      )}

      {(pageState === 'uploading' || pageState === 'processing' || pageState === 'ready') && document && (
        <div className="space-y-6">
          <ProcessingCard document={document} />
          <DocumentStatusCard document={document} />
        </div>
      )}
    </div>
  )
}
