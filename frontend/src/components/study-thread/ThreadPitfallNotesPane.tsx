/**
 * 视图 3「坑点笔记」的呈现层（#216 P4）。
 *
 * 组成（自上而下）：候选条 → 扁平笔记流 → 自由输入（Markdown）。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2）：
 * - 笔记正文的唯一写入点是页面的草稿 store；本组件只回调 `onBodyChange` 等动作，
 *   不直接写 store、不发请求；
 * - 条目结构、锚点行格式、追加/删除算法归 `lib/study-thread/pitfall-notes.ts`；
 * - 候选来源标签归 `lib/study-thread/pitfall-candidates.ts`（`DEF-04`：不把用户
 *   自己划的句子说成 AI 提炼）；
 * - 「加入复查」与「按我的笔记考我」是页面动作（它们在页面里调用既有 client /
 *   教练会话），本组件只负责意图与文案。
 */
import { useState } from 'react'
import { AlertCircle, Check, ChevronDown, Cpu, FileText, RotateCcw, Trash2, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import type { ArtifactNoteState } from '@/lib/clients/study-threads'
import type { StudyThreadDraftSnapshot } from '@/lib/study-thread/draft-persistence'
import {
  candidateOriginLabel,
  type PitfallCandidate,
} from '@/lib/study-thread/pitfall-candidates'
import { parsePitfallEntries } from '@/lib/study-thread/pitfall-notes'
import { anchorLabel, type PitfallAnchor } from '@/lib/study-thread/selection'

export type PitfallReviewGuide = {
  /** 当前只有线程内「巩固测验」能创建并绑定复查会话，因此 guide 是动作而不是外链。 */
  target: 'quiz'
  label: string
}

export type PitfallReviewAvailability =
  | { status: 'available' }
  | {
      status: 'unavailable'
      reason: string
      guide?: PitfallReviewGuide | null
    }

export type ThreadPitfallNotesPaneProps = {
  noteState: ArtifactNoteState
  draft: StudyThreadDraftSnapshot
  candidates: PitfallCandidate[]
  showEmptyHint: boolean
  reviewNotice: string | null
  reviewAvailability: PitfallReviewAvailability
  onBodyChange: (body: string) => void
  onTitleChange?: (title: string) => void
  onFlush: () => void
  onRetrySave: () => void
  onSaveOverConflict: () => void
  onDiscardLocal: () => void
  onReloadNote: () => void
  onAcceptCandidate: (candidateId: string, text: string) => void
  onDismissCandidate: (candidateId: string) => void
  onRemoveEntry: (entryId: string) => void
  onOpenAnchor: (anchor: PitfallAnchor) => void
  onAddToReview: (entryText: string) => void
  onQuizMe: () => void
  onOpenQuizForReview: () => void
  recoveringNote: boolean
  recoverNoteError: string | null
  onRecoverNote: () => void
}

function SaveStatus({ draft }: { draft: StudyThreadDraftSnapshot }) {
  return (
    <span
      role="status"
      aria-live="polite"
      aria-atomic="true"
      data-testid="draft-save-status"
      title={
        !draft.saving && !draft.dirty && draft.revision ? `已保存 rev.${draft.revision}` : undefined
      }
    >
      {draft.saving
        ? '保存中…'
        : draft.dirty
          ? draft.recoveredFromLocal && !draft.saveError
            ? '已从本地恢复未保存草稿'
            : '有未保存更改'
          : draft.revision && draft.body.trim()
            ? '已自动保存'
            : '未写'}
    </span>
  )
}

function CandidateRow({
  candidate,
  onAccept,
  onDismiss,
}: {
  candidate: PitfallCandidate
  onAccept: (candidateId: string, text: string) => void
  onDismiss: (candidateId: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(candidate.quote)
  const location = anchorLabel(candidate.anchor)

  return (
    <li
      data-testid={`pitfall-candidate-${candidate.id}`}
      className="space-y-2 border-l-2 border-[var(--primary)] bg-[var(--surface)] px-3 py-2 text-xs"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 font-medium text-[var(--secondary)]">
          {candidateOriginLabel(candidate.origin)}
        </span>
        {location && <span className="tabular-nums text-[var(--muted)]">{location}</span>}
      </div>

      {editing ? (
        <textarea
          aria-label="微调候选文字"
          value={text}
          rows={3}
          onChange={(event) => setText(event.target.value)}
          className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        />
      ) : (
        <p className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--ink)]">
          {candidate.quote}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="secondary"
          className="h-8 min-h-0 px-3 text-xs"
          data-testid={`pitfall-candidate-accept-${candidate.id}`}
          onClick={() => onAccept(candidate.id, text)}
        >
          <Icon icon={Check} className="h-4 w-4" />
          采纳
        </Button>
        {editing ? (
          <Button
            type="button"
            variant="secondary"
            className="h-8 min-h-0 px-3 text-xs"
            disabled={!text.trim()}
            onClick={() => onAccept(candidate.id, text)}
          >
            <Icon icon={Check} className="h-4 w-4" />
            微调后采纳
          </Button>
        ) : (
          <Button
            type="button"
            variant="ghost"
            className="h-8 min-h-0 px-3 text-xs"
            data-testid={`pitfall-candidate-edit-${candidate.id}`}
            onClick={() => setEditing(true)}
          >
            <Icon icon={FileText} className="h-4 w-4" />
            微调后采纳
          </Button>
        )}
        <Button
          type="button"
          variant="ghost"
          className="h-8 min-h-0 px-3 text-xs"
          data-testid={`pitfall-candidate-dismiss-${candidate.id}`}
          onClick={() => onDismiss(candidate.id)}
        >
          <Icon icon={X} className="h-4 w-4" />
          忽略
        </Button>
      </div>
    </li>
  )
}

export function ThreadPitfallNotesPane({
  noteState,
  draft,
  candidates,
  showEmptyHint,
  reviewNotice,
  reviewAvailability,
  onBodyChange,
  onFlush,
  onRetrySave,
  onSaveOverConflict,
  onDiscardLocal,
  onReloadNote,
  onAcceptCandidate,
  onDismissCandidate,
  onRemoveEntry,
  onOpenAnchor,
  onAddToReview,
  onQuizMe,
  onOpenQuizForReview,
  recoveringNote,
  recoverNoteError,
  onRecoverNote,
}: ThreadPitfallNotesPaneProps) {
  const ready = noteState.status === 'ready'
  const entries = ready ? parsePitfallEntries(draft.body) : []
  const reviewUnavailable = reviewAvailability.status === 'unavailable'

  return (
    <section className="flex min-h-full flex-1 flex-col gap-3" aria-label="坑点笔记内容">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2">
        <div className="flex items-center gap-2">
          <Icon icon={FileText} className="h-5 w-5 text-[var(--primary)]" />
          <h2 className="text-base font-semibold text-[var(--ink)]">坑点与个人理解</h2>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--muted)]">
          {ready && (
            <>
              <SaveStatus draft={draft} />
              {draft.dirty && !draft.saving && !draft.hasConflict && (
                <Button
                  type="button"
                  variant="ghost"
                  className="h-8 min-h-0 px-2 text-xs"
                  onClick={onFlush}
                >
                  立即保存
                </Button>
              )}
              <Button
                type="button"
                variant="secondary"
                className="h-8 min-h-0 gap-1 px-3 text-xs"
                data-testid="pitfall-quiz-me"
                onClick={onQuizMe}
              >
                <Icon icon={Cpu} className="h-4 w-4" />
                按我的笔记考我
              </Button>
            </>
          )}
        </div>
      </div>

      {showEmptyHint && (
        <p
          role="status"
          data-testid="draft-coach-empty-hint"
          className="border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
        >
          笔记正文还是空的：先写下一条坑点或你的理解，再让教练按它考你。
        </p>
      )}

      {candidates.length > 0 && (
        <ul aria-label="坑点候选" className="space-y-2" data-testid="pitfall-candidate-strip">
          {candidates.map((candidate) => (
            <CandidateRow
              key={candidate.id}
              candidate={candidate}
              onAccept={onAcceptCandidate}
              onDismiss={onDismissCandidate}
            />
          ))}
        </ul>
      )}

      {ready ? (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          {/* 自由输入：Markdown，静默自动保存。始终置顶——它是这份笔记的正文本身。 */}
          <div className="flex min-h-0 flex-1 flex-col gap-2">
            <label
              htmlFor="artifact-note-body"
              className="text-xs font-medium text-[var(--secondary)]"
            >
              自由输入（Markdown，自动保存）
            </label>
            <textarea
              id="artifact-note-body"
              aria-label="坑点笔记正文"
              rows={3}
              value={draft.body}
              onChange={(event) => onBodyChange(event.target.value)}
              placeholder="一条一条写下坑点与你的理解（支持 Markdown）。写完自动保存。"
              className="min-h-[240px] w-full flex-1 resize-y rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 py-2 text-sm leading-relaxed text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            />
          </div>

          {draft.localFallbackError && (
            <p
              role="status"
              className="border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
            >
              {draft.localFallbackError}
            </p>
          )}

          {draft.saveError && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
            >
              <span>{draft.saveError}</span>
              <div className="flex flex-wrap items-center gap-2">
                {draft.hasConflict ? (
                  <>
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={draft.saving}
                      onClick={onSaveOverConflict}
                    >
                      用当前笔记保存为新版本
                    </Button>
                    <Button type="button" variant="ghost" disabled={draft.saving} onClick={onReloadNote}>
                      重新载入最新笔记
                    </Button>
                  </>
                ) : (
                  <>
                    <Button type="button" variant="secondary" disabled={draft.saving} onClick={onRetrySave}>
                      重试保存
                    </Button>
                    {draft.recoveredFromLocal && (
                      <Button type="button" variant="ghost" disabled={draft.saving} onClick={onDiscardLocal}>
                        放弃本地恢复
                      </Button>
                    )}
                  </>
                )}
              </div>
            </div>
          )}

          {reviewNotice && (
            <p
              role="status"
              aria-live="polite"
              data-testid="pitfall-review-notice"
              className="border-l-2 border-[var(--primary)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--secondary)]"
            >
              {reviewNotice}
            </p>
          )}

          {reviewAvailability.status === 'unavailable' && (
            <div
              id="pitfall-review-restriction"
              role="status"
              aria-live="polite"
              data-testid="pitfall-review-restriction"
              className="space-y-1 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
            >
              <p>{reviewAvailability.reason}</p>
              {reviewAvailability.guide && (
                <Button
                  type="button"
                  variant="secondary"
                  className="h-8 min-h-0 px-3 text-xs"
                  data-testid="pitfall-review-guide"
                  onClick={onOpenQuizForReview}
                >
                  {reviewAvailability.guide.label}
                </Button>
              )}
            </div>
          )}

          {entries.length > 0 && (
            <details
              data-testid="pitfall-entries-disclosure"
              className="group rounded-control border border-[var(--border-soft)] bg-[var(--surface)]"
            >
              <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2 text-xs text-[var(--secondary)] select-none hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden">
                <span className="font-medium">逐条操作（{entries.length} 条）</span>
                <span className="flex items-center gap-2 text-[var(--muted)]">
                  <span>回跳原文 · 加入复查 · 删除</span>
                  <Icon
                    icon={ChevronDown}
                    className="size-4 shrink-0 transition-transform duration-[var(--duration-micro)] group-open:rotate-180"
                    iconClassName="size-4"
                  />
                </span>
              </summary>
              <ul
                aria-label="坑点流"
                className="divide-y divide-[var(--border-soft)] border-t border-[var(--border-soft)]"
                data-testid="pitfall-entry-flow"
              >
                {entries.map((entry) => {
                  const location = entry.anchor ? anchorLabel(entry.anchor) : null
                  return (
                    <li
                      key={entry.id}
                      data-testid={`pitfall-entry-${entry.id}`}
                      className="flex flex-wrap items-center gap-2 px-3 py-2"
                    >
                      <div className="min-w-0 flex-1">
                        <p className="line-clamp-1 text-xs text-[var(--ink)]">
                          {entry.text}
                        </p>
                        {entry.anchor && location && (
                          <button
                            type="button"
                            data-testid={`pitfall-anchor-${entry.id}`}
                            onClick={() => onOpenAnchor(entry.anchor!)}
                            className="mt-1 min-h-8 rounded-control px-1 text-xs text-[var(--secondary)] underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                          >
                            回到原文（{location}）
                          </button>
                        )}
                      </div>
                      <span className="ml-auto flex shrink-0 items-center gap-1">
                        <Button
                          type="button"
                          variant="ghost"
                          className="h-8 min-h-0 px-2 text-xs"
                          data-testid={`pitfall-add-review-${entry.id}`}
                          disabled={reviewUnavailable}
                          aria-describedby={reviewUnavailable ? 'pitfall-review-restriction' : undefined}
                          title={reviewAvailability.status === 'unavailable' ? reviewAvailability.reason : undefined}
                          onClick={() => onAddToReview(entry.text)}
                        >
                          <Icon icon={RotateCcw} className="h-4 w-4" />
                          加入复查
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          className="h-8 min-h-0 px-2 text-xs"
                          data-testid={`pitfall-remove-${entry.id}`}
                          onClick={() => onRemoveEntry(entry.id)}
                        >
                          <Icon icon={Trash2} className="h-4 w-4" />
                          删除
                        </Button>
                      </span>
                    </li>
                  )
                })}
              </ul>
            </details>
          )}

          <div className="flex items-center justify-end border-t border-[var(--border-soft)] pt-2 text-xs tabular-nums text-[var(--muted)]">
            <span>{draft.body.trim().length} 字 · {entries.length} 条</span>
          </div>
        </div>
      ) : (
        <div
          role="alert"
          className="space-y-3 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-4 py-3 text-sm text-[var(--warning-text)]"
        >
          <div className="flex items-center gap-2 font-medium">
            <Icon icon={AlertCircle} />
            <span>
              {noteState.status === 'deleted' ? '绑定的坑点笔记已被删除' : '绑定的坑点笔记不存在'}
            </span>
          </div>
          <p className="text-xs leading-relaxed">
            当前学习线程的历史经过与教练对话仍然完好保留；你可以新建一份笔记重新绑定到此线程。
          </p>
          {recoverNoteError && <p className="text-xs text-[var(--error-text)]">{recoverNoteError}</p>}
          <Button type="button" variant="secondary" disabled={recoveringNote} onClick={onRecoverNote}>
            {recoveringNote ? '新建绑定中…' : '新建并绑定笔记'}
          </Button>
        </div>
      )}
    </section>
  )
}
