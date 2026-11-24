import { useEffect, useState } from 'react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import type { TabRendererProps } from '@/components/workspace-host/registry'
import {
  getExternalLearningRecord,
  GoalApiError,
  type ExternalReportRecord,
} from '@/lib/clients/goals'

type LoadState =
  | { key: string; status: 'loading' }
  | { key: string; status: 'ready'; record: ExternalReportRecord }
  | { key: string; status: 'missing' }
  | { key: string; status: 'error'; message: string }

function formatRecordTitle(record: ExternalReportRecord): string {
  const datePart = record.occurredOn ? `${record.occurredOn} · ` : ''
  const preview = record.rawText.trim().split(/\r?\n/)[0]?.slice(0, 18)
  return preview ? `外部原文：${datePart}${preview}` : `外部原文 · ${record.id.slice(0, 8)}`
}

/**
 * 外部学习原文独立内容视图（`ContentKind = 'external'`）。
 *
 * 按确切 `recordId` 回读 `GET /api/external-learning-records/{record_id}`，
 * 完整保留首尾空白、换行与 Unicode 原文；严格区分 `404 missing` 与网络/服务失败。
 */
export function ExternalSourceTabContent({ content, reportTitle }: TabRendererProps) {
  const recordId = content.kind === 'external' ? content.id : ''
  const [reloadToken, setReloadToken] = useState(0)
  const [state, setState] = useState<LoadState>({ key: '', status: 'loading' })
  const requestKey = `${recordId}|${reloadToken}`

  useEffect(() => {
    if (!recordId) return
    const controller = new AbortController()
    let cancelled = false
    void (async () => {
      try {
        const record = await getExternalLearningRecord(recordId, controller.signal)
        if (cancelled) return
        setState({ key: requestKey, status: 'ready', record })
        reportTitle?.(formatRecordTitle(record))
      } catch (error) {
        if (cancelled) return
        if (error instanceof GoalApiError && (error.status === 404 || error.code === 'RESOURCE_NOT_FOUND')) {
          setState({ key: requestKey, status: 'missing' })
          reportTitle?.('外部原文（已缺失）')
          return
        }
        const message = error instanceof Error && error.message ? error.message : '网络或服务异常，请稍后重试。'
        setState({ key: requestKey, status: 'error', message })
        reportTitle?.(null)
      }
    })()
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [recordId, reportTitle, requestKey])

  if (content.kind !== 'external') {
    return (
      <p role="status" className="px-4 py-6 text-sm text-[var(--secondary)]">
        这里只能显示外部学习原文。
      </p>
    )
  }

  const active = state.key === requestKey ? state : { key: requestKey, status: 'loading' as const }

  if (active.status === 'loading') {
    return (
      <div className="p-6 text-sm text-[var(--secondary)]" data-testid="external-source-loading">
        正在读取外部学习原文…
      </div>
    )
  }

  if (active.status === 'missing') {
    return (
      <div className="p-6" data-testid="external-source-missing" role="status">
        <div className={`${SURFACE_SECTION} space-y-2 p-5`}>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-[var(--ink)]">外部学习原文不可用</h2>
            <Badge variant="outline">missing</Badge>
          </div>
          <p className="text-sm text-[var(--secondary)]">
            该条外部学习原文已缺失或不存在，无法继续回读原文。
          </p>
          <p className="font-mono text-xs text-[var(--muted)]">Record ID: {recordId}</p>
        </div>
      </div>
    )
  }

  if (active.status === 'error') {
    return (
      <div className="p-6" data-testid="external-source-error" role="alert">
        <div className={`${SURFACE_SECTION} space-y-3 p-5`}>
          <h2 className="text-base font-semibold text-[var(--ink)]">读取外部学习原文失败</h2>
          <p className="text-sm text-[var(--secondary)]">{active.message}</p>
          <p className="font-mono text-xs text-[var(--muted)]">Record ID: {recordId}</p>
          <Button variant="secondary" onClick={() => setReloadToken((n) => n + 1)}>
            重试读取
          </Button>
        </div>
      </div>
    )
  }

  const { record } = active
  const parsedEntries = Object.entries(record.parsed ?? {}).filter(
    ([, value]) => value !== null && value !== undefined && value !== '' && !(Array.isArray(value) && value.length === 0),
  )

  return (
    <div className="space-y-4 p-6" data-testid="external-source-view" data-record-id={record.id}>
      <div className={`${SURFACE_SECTION} space-y-3 p-5`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-[var(--ink)]">外部学习原文</h2>
            <Badge variant="outline">自报 · 未验证</Badge>
            <Badge variant="outline">available</Badge>
          </div>
          <span className="font-mono text-xs text-[var(--muted)]" data-testid="external-source-record-id">
            {record.id}
          </span>
        </div>

        <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--secondary)]">
          <div>
            <dt className="inline text-[var(--muted)]">记录时间：</dt>
            <dd className="inline">{record.reportedAt}</dd>
          </div>
          {record.occurredOn ? (
            <div>
              <dt className="inline text-[var(--muted)]">发生日期：</dt>
              <dd className="inline">{record.occurredOn}</dd>
            </div>
          ) : null}
          {record.activityId ? (
            <div>
              <dt className="inline text-[var(--muted)]">关联活动：</dt>
              <dd className="inline font-mono">{record.activityId}</dd>
            </div>
          ) : null}
        </dl>

        <div className="space-y-1.5">
          <p className="text-xs font-medium text-[var(--secondary)]">原文内容（完整保留空白、换行与符号）</p>
          <pre
            data-testid="external-source-raw-text"
            className="overflow-x-auto whitespace-pre-wrap break-words rounded-card border border-[var(--border)] bg-[var(--surface)] p-4 font-mono text-sm leading-relaxed text-[var(--ink)]"
          >
            {record.rawText}
          </pre>
        </div>
      </div>

      {parsedEntries.length > 0 ? (
        <div className={`${SURFACE_BLOCK} space-y-2 p-4 text-xs`}>
          <p className="font-medium text-[var(--ink)]">来源元数据（解析参考，不替代原文）</p>
          <dl className="grid gap-1.5 sm:grid-cols-2">
            {parsedEntries.map(([key, value]) => (
              <div key={key} className="flex gap-1.5">
                <dt className="font-mono text-[var(--muted)]">{key}:</dt>
                <dd className="text-[var(--secondary)]">{typeof value === 'string' ? value : JSON.stringify(value)}</dd>
              </div>
            ))}
          </dl>
        </div>
      ) : null}
    </div>
  )
}
