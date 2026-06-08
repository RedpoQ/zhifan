import { FileText } from 'lucide-react'

import type { CurrentDocumentResponse } from '@/lib/api-types'

type ProcessingCardProps = {
  document: CurrentDocumentResponse
}

export function ProcessingCard({ document }: ProcessingCardProps) {
  const isReady = document.status === 'ready'

  return (
    <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-8 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8 sm:py-10">
      <div className="mx-auto flex max-w-3xl flex-col items-center text-center">
        <div className="flex h-28 w-28 items-center justify-center rounded-full border-[6px] border-[var(--border-green)] text-[var(--primary)]">
          <div className="flex h-20 w-20 items-center justify-center rounded-full border-2 border-[var(--primary)] bg-[var(--surface-soft)]">
            <FileText className="h-9 w-9" />
          </div>
        </div>

        <p className="mt-8 text-[2rem] font-semibold tracking-[0.02em] text-[var(--ink)]">
          {isReady ? '文档已就绪' : '正在处理文档'}
        </p>
        <p className="mt-3 text-lg text-[var(--secondary)]">
          {isReady
            ? '资料已解析完成，可以基于资料追问'
            : '系统正在解析资料内容'}
        </p>
        {document.fileName && (
          <p className="mt-2 text-sm text-[var(--muted)]">文件名: {document.fileName}</p>
        )}

        {isReady ? (
          <div className="mt-10 flex flex-wrap items-center justify-center gap-x-8 gap-y-3 text-sm sm:text-base">
            <span className="inline-flex items-center gap-2 rounded-full border border-[var(--border-green)] bg-[var(--success-bg)] px-4 py-2 text-[var(--primary-dark)]">
              <span className="h-2.5 w-2.5 rounded-full bg-[var(--primary)]" />
              已完成
            </span>
            <span className="text-[var(--secondary)]">
              已解析页数: {document.parsedPages} / {document.totalPages}
            </span>
            <span className="text-[var(--secondary)]">已生成片段数: {document.chunkCount}</span>
          </div>
        ) : (
          <div className="mt-10 w-full">
            <div className="flex items-center justify-center">
              <span className="inline-flex items-center gap-2 rounded-full border border-[var(--border-green)] bg-[var(--success-bg)] px-4 py-2 text-sm text-[var(--primary-dark)]">
                <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-[var(--primary)]" />
                处理中，暂无进度信息
              </span>
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
