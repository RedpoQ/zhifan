import { useState } from 'react'
import { ChevronDown, ChevronUp, SlidersHorizontal } from 'lucide-react'

import type { SettingsResponse } from '@/lib/api-types'

type AdvancedRetrievalSettingsProps = {
  retrieval: SettingsResponse['retrieval']['advancedRetrieval']
}

function maskSecret(secret: string) {
  if (!secret) {
    return '••••••••••••••••'
  }

  return `${secret.slice(0, 2)}${'•'.repeat(Math.max(secret.length - 2, 6))}`
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid gap-2 rounded-2xl border border-[var(--border)] bg-white px-4 py-3 md:grid-cols-[180px_minmax(0,1fr)] md:items-center">
      <span className="text-sm text-[var(--muted)]">{label}</span>
      <span className="text-sm text-[var(--ink)]">{value}</span>
    </div>
  )
}

export function AdvancedRetrievalSettings({ retrieval }: AdvancedRetrievalSettingsProps) {
  const [expanded, setExpanded] = useState(retrieval.advancedExpandedByDefault)

  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.04)] sm:p-8">
      <div className="flex flex-col gap-4 border-b border-[var(--border)] pb-5 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <div className="mt-0.5 flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--muted)]">
            <SlidersHorizontal className="h-5 w-5" />
          </div>
          <div className="space-y-2">
            <div>
              <h2 className="text-[1.15rem] font-semibold text-[var(--ink)]">高级设置：资料检索增强</h2>
              <p className="text-sm leading-7 text-[var(--muted)]">
                资料较长、概念复杂或检索不准时，可开启语义检索。
                <br />
                开启后可能需要额外 API Key，并产生少量调用费用。
                <br />
                普通用户可保持关闭。
              </p>
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="inline-flex items-center gap-2 self-start rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-2 text-sm font-medium text-[var(--primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-white"
        >
          <span>{expanded ? '收起设置' : '展开设置'}</span>
          {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </button>
      </div>

      {expanded ? (
        <div className="mt-6 space-y-3">
          <DetailRow label="开启语义检索" value={retrieval.semanticRetrievalEnabled ? '开启' : '关闭'} />
          <DetailRow label="检索模型提供方" value={retrieval.provider} />
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4">
            <p className="text-sm font-medium text-[var(--ink)]">可选提供方</p>
            <div className="mt-3 flex flex-wrap gap-2">
              {retrieval.providerOptions.map((option) => (
                <span
                  key={option.id}
                  className={`rounded-full border px-3 py-1 text-sm ${
                    option.label === retrieval.provider
                      ? 'border-[var(--border-green)] bg-[var(--success-bg)] text-[var(--success-text)]'
                      : 'border-[var(--border)] bg-white text-[var(--secondary)]'
                  }`}
                >
                  {option.label}
                </span>
              ))}
            </div>
          </div>
          <DetailRow label="API 地址" value={retrieval.apiBaseUrl} />
          <DetailRow label="API 密钥" value={maskSecret(retrieval.apiKey)} />
          <DetailRow label="检索模型名称" value={retrieval.modelName} />
          <DetailRow label="检索数量上限（top_k）" value={String(retrieval.topK)} />
          <DetailRow label="分片大小（chunk size）" value={String(retrieval.chunkSize)} />
          <DetailRow label="分片重叠（chunk overlap）" value={String(retrieval.chunkOverlap)} />
        </div>
      ) : null}
    </section>
  )
}
