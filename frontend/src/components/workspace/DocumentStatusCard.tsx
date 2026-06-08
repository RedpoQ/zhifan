import { Database, FileStack, ScanSearch } from 'lucide-react'

import type { CurrentDocumentResponse } from '@/lib/api-types'

type DocumentStatusCardProps = {
  document: CurrentDocumentResponse
}

const pipelineItems = [
  {
    title: '本地解析',
    description: '正在读取页数并抽取原始文本结构。',
    icon: ScanSearch,
    state: '进行中',
    tone: 'active',
  },
  {
    title: '原文切分',
    description: '根据章节与段落切分为后续可引用片段。',
    icon: FileStack,
    state: '等待中',
    tone: 'pending',
  },
  {
    title: '本地索引',
    description: '保留本地索引占位，不接入真实检索逻辑。',
    icon: Database,
    state: '等待中',
    tone: 'pending',
  },
] as const

export function DocumentStatusCard({ document }: DocumentStatusCardProps) {
  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-[var(--border)] pb-4">
        <div>
          <p className="text-lg font-semibold text-[var(--ink)]">当前文档处理摘要</p>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            {document.status === 'ready'
              ? '当前文档已完成解析'
              : '当前文档仍在处理或等待处理'}
          </p>
        </div>
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3 text-sm text-[var(--secondary)]">
          <p>{document.title}</p>
          {document.fileName && (
            <p className="mt-1 text-xs text-[var(--muted)]">文件名: {document.fileName}</p>
          )}
          <p className="mt-1 text-xs text-[var(--muted)]">文档编号: {document.id}</p>
        </div>
      </div>

      <div className="mt-5 grid gap-4 lg:grid-cols-3">
        {pipelineItems.map((item) => {
          const Icon = item.icon
          const isActive = item.tone === 'active'

          return (
            <article
              key={item.title}
              className="rounded-[24px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-white text-[var(--primary-dark)] shadow-sm">
                  <Icon className="h-5 w-5" />
                </div>
                <span
                  className={[
                    'rounded-full px-3 py-1 text-xs',
                    isActive
                      ? 'bg-[var(--success-bg)] text-[var(--primary-dark)]'
                      : 'bg-white text-[var(--muted)]',
                  ].join(' ')}
                >
                  {item.state}
                </span>
              </div>
              <p className="mt-4 text-base font-semibold text-[var(--ink)]">{item.title}</p>
              <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{item.description}</p>
            </article>
          )
        })}
      </div>
    </section>
  )
}
