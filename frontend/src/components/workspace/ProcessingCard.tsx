import { FileText } from 'lucide-react'

import type { CurrentDocumentResponse } from '@/lib/api-types'

type ProcessingCardProps = {
  document: CurrentDocumentResponse
}

function getStatusLabel(status: CurrentDocumentResponse['status']) {
  return status === 'ready' ? '已完成' : '解析中'
}

export function ProcessingCard({ document }: ProcessingCardProps) {
  const progress = Math.min(
    100,
    Math.max(0, Math.round((document.parsedPages / document.totalPages) * 100)),
  )

  return (
    <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-8 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8 sm:py-10">
      <div className="mx-auto flex max-w-3xl flex-col items-center text-center">
        <div className="flex h-28 w-28 items-center justify-center rounded-full border-[6px] border-[var(--border-green)] text-[var(--primary)]">
          <div className="flex h-20 w-20 items-center justify-center rounded-full border-2 border-[var(--primary)] bg-[var(--surface-soft)]">
            <FileText className="h-9 w-9" />
          </div>
        </div>

        <p className="mt-8 text-[2rem] font-semibold tracking-[0.02em] text-[var(--ink)]">
          {document.status === 'ready' ? '文档已就绪' : '正在处理文档'}
        </p>
        <p className="mt-3 text-lg text-[var(--secondary)]">
          {document.status === 'ready'
            ? '资料已解析完成，可以进入下一步问答'
            : '系统正在解析资料内容'}
        </p>
        {document.fileName && (
          <p className="mt-2 text-sm text-[var(--muted)]">文件名: {document.fileName}</p>
        )}

        <div className="mt-10 w-full">
          <div className="h-3 overflow-hidden rounded-full bg-[var(--track)]">
            <div
              className="h-full rounded-full bg-[var(--primary)] transition-[width]"
              style={{ width: `${progress}%` }}
            />
          </div>

          <div className="mt-8 flex flex-wrap items-center justify-center gap-x-8 gap-y-3 text-sm sm:text-base">
            <span className="inline-flex items-center gap-2 rounded-full border border-[var(--border-green)] bg-[var(--success-bg)] px-4 py-2 text-[var(--primary-dark)]">
              <span className="h-2.5 w-2.5 rounded-full bg-[var(--primary)]" />
              {getStatusLabel(document.status)}
            </span>
            <span className="text-[var(--secondary)]">
              已解析页数: {document.parsedPages} / {document.totalPages}
            </span>
            <span className="text-[var(--secondary)]">已生成片段数: {document.chunkCount}</span>
          </div>
        </div>
      </div>
    </section>
  )
}
