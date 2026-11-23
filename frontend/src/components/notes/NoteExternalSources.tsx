import { useState } from 'react'
import { ExternalLink, Link2, Trash2 } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  attachNoteExternalSource,
  detachNoteExternalSource,
  NotesApiError,
  type NoteExternalSource,
} from '@/lib/clients/notes'
import { openContent } from '@/lib/workspace/open-content'

type NoteExternalSourcesProps = {
  noteId: string
  revision: number
  sources: NoteExternalSource[]
  onSourcesChanged: () => void
  onConflict: (currentRevision: number | null) => void
}

function formatSourceError(error: unknown): string {
  if (error instanceof NotesApiError) {
    if (error.code === 'RESOURCE_NOT_FOUND' || error.status === 404) {
      return '未找到该外部学习记录或笔记，请核对 Record ID。'
    }
    return error.message
  }
  return error instanceof Error && error.message ? error.message : '操作失败，请稍后重试。'
}

/**
 * 笔记详情页中的「外部学习来源」区块。
 *
 * - 只展示后端返回的引用与 `available` / `missing` 状态，不把原文复制到笔记正文；
 * - 点击来源用确切 `recordId` 在中央工作区打开独立 `external` 内容标签；
 * - 增删来源传 `expectedRevision`（不推进正文 revision），冲突时保留本地草稿并上抛给 `NoteView`。
 */
export function NoteExternalSources({
  noteId,
  revision,
  sources,
  onSourcesChanged,
  onConflict,
}: NoteExternalSourcesProps) {
  const [recordIdInput, setRecordIdInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<string | null>(null)

  async function handleAttach() {
    const trimmed = recordIdInput.trim()
    if (!trimmed || busy) return
    setBusy(true)
    setError(null)
    setFeedback(null)
    try {
      const result = await attachNoteExternalSource(noteId, trimmed, revision)
      setRecordIdInput('')
      setFeedback(
        result.status === 'already_applied'
          ? `来源 ${result.recordId} 已关联。`
          : `已关联外部来源 ${result.recordId}。`,
      )
      onSourcesChanged()
    } catch (reason) {
      if (reason instanceof NotesApiError && reason.code === 'REVISION_CONFLICT') {
        onConflict(reason.details?.currentRevision ?? null)
        return
      }
      setError(formatSourceError(reason))
    } finally {
      setBusy(false)
    }
  }

  async function handleDetach(recordId: string) {
    if (busy) return
    setBusy(true)
    setError(null)
    setFeedback(null)
    try {
      await detachNoteExternalSource(noteId, recordId, revision)
      setFeedback(`已移除外部来源 ${recordId}。`)
      onSourcesChanged()
    } catch (reason) {
      if (reason instanceof NotesApiError && reason.code === 'REVISION_CONFLICT') {
        onConflict(reason.details?.currentRevision ?? null)
        return
      }
      setError(formatSourceError(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-label="外部学习来源"
      data-testid="note-external-sources"
      className="border-t border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-medium text-[var(--ink)]">
          <Link2 className="h-3.5 w-3.5 text-[var(--secondary)]" aria-hidden="true" />
          <span>外部学习来源</span>
          <span className="text-[var(--muted)]">（{sources.length}）</span>
        </div>

        <form
          className="flex flex-wrap items-center gap-1.5"
          onSubmit={(event) => {
            event.preventDefault()
            void handleAttach()
          }}
        >
          <Input
            aria-label="关联外部记录 ID"
            data-testid="attach-external-source-input"
            placeholder="输入外部 Record ID"
            value={recordIdInput}
            onChange={(event) => setRecordIdInput(event.target.value)}
            className="h-7 w-44 text-xs"
          />
          <Button
            type="submit"
            variant="secondary"
            data-testid="attach-external-source-submit"
            disabled={busy || !recordIdInput.trim()}
            className="h-7 px-2.5 text-xs"
          >
            关联来源
          </Button>
        </form>
      </div>

      {error ? (
        <p role="alert" data-testid="note-external-source-error" className="mt-2 text-[var(--error-text)]">
          {error}
        </p>
      ) : null}

      {feedback ? (
        <p role="status" data-testid="note-external-source-status" className="mt-2 text-[var(--secondary)]">
          {feedback}
        </p>
      ) : null}

      {sources.length === 0 ? (
        <p className="mt-2 text-[var(--muted)]">暂未关联外部学习原文。</p>
      ) : (
        <ul className="mt-2 space-y-1.5">
          {sources.map((source) => (
            <li
              key={source.recordId}
              data-testid={`note-external-source-${source.recordId}`}
              data-source-status={source.status}
              className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2.5 py-1.5"
            >
              <div className="flex min-w-0 items-center gap-2">
                <Badge
                  variant="outline"
                  className={
                    source.status === 'missing'
                      ? 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                      : 'border-[var(--border)] text-[var(--success-text)]'
                  }
                >
                  {source.status === 'missing' ? 'missing · 原文缺失' : 'available · 可用'}
                </Badge>
                <span className="truncate font-mono text-[var(--ink)]">{source.recordId}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <Button
                  type="button"
                  variant="ghost"
                  data-testid={`open-external-source-${source.recordId}`}
                  onClick={() => openContent({ kind: 'external', id: source.recordId })}
                  className="h-6 gap-1 px-2 text-xs"
                >
                  <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  查看原文
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  data-testid={`detach-external-source-${source.recordId}`}
                  disabled={busy}
                  onClick={() => void handleDetach(source.recordId)}
                  className="h-6 gap-1 px-2 text-xs text-[var(--secondary)] hover:text-[var(--error-text)]"
                >
                  <Trash2 className="h-3 w-3" aria-hidden="true" />
                  移除
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
