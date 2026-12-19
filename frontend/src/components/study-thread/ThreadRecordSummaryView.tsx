import { useId, useState } from 'react'
import { Link } from 'react-router-dom'

import type {
  ThreadRecordBucket,
  ThreadRecordSummary,
  ThreadRecordSummaryItem,
} from '@/lib/clients/study-threads'
import { studyThreadPath } from '@/lib/routes'

const BUCKET_SECTIONS: Array<{
  key: ThreadRecordBucket
  field: 'progress' | 'needsHelp' | 'toVerify'
  title: string
  empty: string
}> = [
  { key: 'progress', field: 'progress', title: '有依据的进展', empty: '暂无可核对的进展记录。' },
  { key: 'needs_help', field: 'needsHelp', title: '仍需帮助', empty: '暂无需帮助的记录。' },
  { key: 'to_verify', field: 'toVerify', title: '待验证', empty: '暂无待验证记录。' },
]

function traceLabel(item: ThreadRecordSummaryItem): string {
  const { record } = item
  if (record.kind === 'challenge') {
    if (record.attemptId) return `作答 ${record.attemptId}`
    if (record.promptId) return `演练题 ${record.promptId}`
    return `演练记录 ${item.recordId}`
  }
  if (record.kind === 'practice_pack') {
    return record.observationId
      ? `题包作答 ${item.recordId} · 观察 ${record.observationId}`
      : `题包作答 ${item.recordId}`
  }
  if (record.kind === 'checkpoint') {
    return `学习经过 ${record.checkpointId ?? item.recordId}`
  }
  return `原记录 ${item.recordId}`
}

function traceLink(item: ThreadRecordSummaryItem): { to: string; label: string } {
  const { record } = item
  if (record.kind === 'challenge' && record.documentId && record.attemptId) {
    return {
      to: `/history/${encodeURIComponent(record.documentId)}/${encodeURIComponent(record.attemptId)}`,
      label: '查看原作答记录',
    }
  }
  return {
    to: record.kind === 'challenge' ? `${studyThreadPath(record.threadId)}?tab=challenge` : studyThreadPath(record.threadId),
    label: record.kind === 'checkpoint' ? '打开原学习记录' : '打开原线程记录',
  }
}

function SummaryItem({ item }: { item: ThreadRecordSummaryItem }) {
  const link = traceLink(item)
  return (
    <li className="min-w-0 rounded-card border border-[var(--border-soft)] bg-[var(--panel-bg)] p-3 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="min-w-0 flex-1 text-sm font-medium text-[var(--ink)]">{item.taskLabel}</p>
        <span className="shrink-0 rounded-full bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]">
          {item.categoryLabel}
        </span>
      </div>
      <p className="mt-2 text-sm leading-relaxed text-[var(--secondary)]">{item.basis}</p>
      {item.limitations.length > 0 && (
        <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-relaxed text-[var(--muted)]" aria-label={`${item.taskLabel} 的限制`}>
          {item.limitations.map((limitation) => (
            <li key={limitation}>限制：{limitation}</li>
          ))}
        </ul>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--muted)]">
        <span className="font-mono [overflow-wrap:anywhere]">{traceLabel(item)}</span>
        <Link
          to={link.to}
          className="rounded-control text-[var(--primary)] underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        >
          {link.label}
        </Link>
      </div>
    </li>
  )
}

export function ThreadRecordSummaryView({ summary }: { summary: ThreadRecordSummary }) {
  const [open, setOpen] = useState(false)
  const detailsId = useId()

  if (summary.state === 'withdrawn') {
    return (
      <section className="mt-2 rounded-card border border-[var(--border-soft)] bg-[var(--surface-soft)] p-3 text-xs text-[var(--secondary)]" aria-label="学习记录摘要">
        <p>这条学习记录已撤回，不再显示进展或能力状态。</p>
        {summary.limitations.length > 0 && (
          <ul className="mt-1 list-disc pl-5">
            {summary.limitations.map((limitation) => (
              <li key={limitation}>{limitation}</li>
            ))}
          </ul>
        )}
      </section>
    )
  }

  if (summary.state === 'no_records' || summary.items.length === 0) {
    return (
      <section className="mt-2 rounded-card border border-[var(--border-soft)] bg-[var(--surface-soft)] p-3 text-xs text-[var(--secondary)]" aria-label="学习记录摘要">
        <p>还没有可展示的作答或记录，暂不判断进展或能力状态。</p>
        {summary.withdrawnCount > 0 && <p className="mt-1">有 {summary.withdrawnCount} 条记录已撤回，未计入进展。</p>}
      </section>
    )
  }

  return (
    <section className="mt-2 space-y-3 text-sm" aria-label="学习记录摘要">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
          有依据的进展 {summary.counts.progress}
        </span>
        <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
          仍需帮助 {summary.counts.needsHelp}
        </span>
        <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
          待验证 {summary.counts.toVerify}
        </span>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={detailsId}
          onClick={() => setOpen((value) => !value)}
          className="rounded-control px-2 py-1 text-[var(--primary)] underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        >
          {open ? '收起记录摘要' : `查看记录摘要（${summary.items.length} 条）`}
        </button>
      </div>
      {summary.withdrawnCount > 0 && (
        <p className="text-xs text-[var(--muted)]">有 {summary.withdrawnCount} 条记录已撤回，未计入进展。</p>
      )}
      <div id={detailsId} hidden={!open} className="space-y-4">
        {BUCKET_SECTIONS.map((section) => {
          const items = summary[section.field]
          return (
            <div key={section.key} className="space-y-2">
              <h3 className="text-xs font-semibold text-[var(--secondary)]">
                {section.title}（{items.length}）
              </h3>
              {items.length === 0 ? (
                <p className="text-xs text-[var(--muted)]">{section.empty}</p>
              ) : (
                <ul className="space-y-2">
                  {items.map((item) => (
                    <SummaryItem key={item.taskKey} item={item} />
                  ))}
                </ul>
              )}
            </div>
          )
        })}
        {summary.limitations.length > 0 && (
          <ul className="list-disc space-y-1 pl-5 text-xs leading-relaxed text-[var(--muted)]" aria-label="摘要限制">
            {summary.limitations.map((limitation) => (
              <li key={limitation}>{limitation}</li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}
