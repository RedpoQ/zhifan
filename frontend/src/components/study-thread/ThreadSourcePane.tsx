import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertCircle, BookOpen, Quote } from 'lucide-react'

import {
  ReadingBlocks,
  ReadingErrorAlert,
  ReadingSkeleton,
  ReadingUnlocatableAlert,
} from '@/components/reading'
import { ReadingMicroBlank } from '@/components/study-thread/ReadingMicroBlank'
import { SourcePicker } from '@/components/study-thread/SourcePicker'
import { StepCard } from '@/components/workspace-host/openui/local-learning'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { getLearningUnitReading } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'
import {
  getStudyThreadSourceRecovery,
  type SourceRecoveryCandidate,
  type SourceState,
  type StudyThreadSourceRecovery,
  type StudyThreadSourceRef,
} from '@/lib/clients/study-threads'
import { useStudyThreadEntryExtras } from '@/lib/study-thread/entry-extras-context'
import {
  THREAD_SOURCE_COPY,
  threadSourceBindingKey,
} from '@/lib/study-thread/thread-source-state'

export type SourceJump = { chunkId: string; request: number }

type ThreadSourcePaneProps = {
  threadId: string
  sourceState: SourceState
  sourceJump?: SourceJump
  savingSource?: boolean
  defaultEditingSource?: boolean
  editingSource?: boolean
  onEditingSourceChange?: (editing: boolean) => void
  onBindSource: (sourceRef: StudyThreadSourceRef | null) => Promise<void>
  onBindComplete?: (sourceRef: StudyThreadSourceRef | null) => void
  onBindCancel?: () => void
  onQuoteEvidence: (payload: { evidenceQuote: string; sourceRef: StudyThreadSourceRef }) => void
  onExplainExcerpt?: (payload: { excerpt: string; sourceTitle: string }) => void
}

function sourceDetailLabel(detail: string | null): string {
  switch (detail) {
    case 'document_not_found':
      return '关联的原资料已不在资料库中，但你之前确认的学习经过与作品笔记不受影响。'
    case 'learning_unit_not_in_document':
      return '该学习单元已从资料中移除或重新划分，请重新选择原文位置。'
    case 'chunk_not_in_document':
    case 'chunk_not_in_learning_unit':
      return '原段落位置已不存在，请重新选择当前版本中的位置。'
    case 'document_revision_changed':
    case 'learning_unit_revision_changed':
      return '资料已被重新解析，历史定位不再指向最新修订。重新确认位置后即可继续对照原文。'
    default:
      return '当前原文位置暂时无法打开，可重新绑定最新资料位置。'
  }
}

function oldReferenceReasonLabel(reason: string | null): string {
  switch (reason) {
    case 'source_revision_unrecorded':
      return '旧引用没有记录内容修订，无法证明它指向哪一版'
    case 'revision_not_retained':
      return '旧版正文已不再保留'
    case 'revision_unreadable':
      return '旧版来源结构缺失或不匹配'
    case 'paragraph_unreadable':
      return '旧段落没有可核验的原文'
    case 'paragraph_reference_missing':
      return '原引用没有可读取的段落锚点'
    case 'document_not_found':
      return '关联资料已不在资料库中'
    default:
      return '旧版正文暂时无法可靠读取'
  }
}

function candidateKey(candidate: SourceRecoveryCandidate): string {
  return `${candidate.learningUnitId}:${candidate.chunkId}`
}

export function ThreadSourcePane({
  threadId,
  sourceState,
  sourceJump,
  savingSource = false,
  defaultEditingSource = false,
  editingSource: editingSourceProp,
  onEditingSourceChange,
  onBindSource,
  onBindComplete,
  onBindCancel,
  onQuoteEvidence,
  onExplainExcerpt,
}: ThreadSourcePaneProps) {
  const [internalEditingSource, setInternalEditingSource] = useState(defaultEditingSource)
  const editingSource = editingSourceProp ?? internalEditingSource
  const setEditingSource = useCallback(
    (next: boolean | ((prev: boolean) => boolean)) => {
      const value = typeof next === 'function' ? next(editingSource) : next
      if (editingSourceProp === undefined) {
        setInternalEditingSource(value)
      }
      onEditingSourceChange?.(value)
    },
    [editingSource, editingSourceProp, onEditingSourceChange],
  )
  const [reading, setReading] = useState<ReadingResponse | null>(null)
  const [readingError, setReadingError] = useState<string | null>(null)
  const [loadingReading, setLoadingReading] = useState(false)

  const boundSource = sourceState.source
  const documentId = boundSource?.documentId
  const learningUnitId = boundSource?.learningUnitId
  const chunkId = sourceJump?.chunkId ?? boundSource?.chunkId ?? null
  const [reloadTick, setReloadTick] = useState(0)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [bindNotice, setBindNotice] = useState<{ tone: 'success' | 'info'; text: string } | null>(
    null,
  )
  const needsRecovery = sourceState.status === 'missing' || sourceState.status === 'unlocatable'
  const recoveryKey = threadSourceBindingKey(threadId, sourceState)
  const { extras, pending: extrasPending } = useStudyThreadEntryExtras()
  const seededReading =
    extras?.sourceReading &&
    extras.sourceReading.documentId === documentId &&
    extras.sourceReading.learningUnitId === learningUnitId
      ? extras.sourceReading
      : null
  const seededRecovery =
    extras?.sourceRecovery && extras.sourceRecovery.threadId === threadId
      ? extras.sourceRecovery
      : null
  const [recoveryState, setRecoveryState] = useState<{
    key: string
    data: StudyThreadSourceRecovery | null
    error: string | null
  } | null>(null)
  const [stagedSelection, setStagedSelection] = useState<{
    key: string
    candidate: SourceRecoveryCandidate
  } | null>(null)
  const recovery = needsRecovery && recoveryState?.key === recoveryKey ? recoveryState.data : null
  const recoveryError =
    needsRecovery && recoveryState?.key === recoveryKey ? recoveryState.error : null
  const recoveryLoading = needsRecovery && recoveryState?.key !== recoveryKey
  const stagedCandidate =
    needsRecovery && stagedSelection?.key === recoveryKey ? stagedSelection.candidate : null

  useEffect(() => {
    if (!needsRecovery) return
    if (extrasPending) return
    let cancelled = false
    if (seededRecovery) {
      const timer = window.setTimeout(() => {
        if (cancelled) return
        setRecoveryState({ key: recoveryKey, data: seededRecovery, error: null })
      }, 0)
      return () => {
        cancelled = true
        window.clearTimeout(timer)
      }
    }
    getStudyThreadSourceRecovery(threadId)
      .then((data) => {
        if (cancelled) return
        setRecoveryState({ key: recoveryKey, data, error: null })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setRecoveryState({
          key: recoveryKey,
          data: null,
          error: reason instanceof Error ? reason.message : '读取旧版出处失败',
        })
      })
    return () => {
      cancelled = true
    }
  }, [needsRecovery, threadId, recoveryKey, seededRecovery, extrasPending])

  const handleRetryReading = useCallback(() => {
    setReadingError(null)
    setLoadingReading(true)
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    if (sourceState.status !== 'ready' || !documentId || !learningUnitId) {
      return
    }
    // The entry read already answers this section: wait for it instead of asking
    // the server for the same text twice.
    if (extrasPending) return
    let cancelled = false
    if (reloadTick === 0 && seededReading) {
      const timer = window.setTimeout(() => {
        if (cancelled) return
        setReading(seededReading)
        setReadingError(null)
        setLoadingReading(false)
      }, 0)
      return () => {
        cancelled = true
        window.clearTimeout(timer)
      }
    }
    getLearningUnitReading(documentId, learningUnitId)
      .then((data) => {
        if (cancelled) return
        setReading(data)
        setReadingError(null)
        setLoadingReading(false)
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setReading(null)
        setReadingError(reason instanceof Error ? reason.message : '读取正文失败')
        setLoadingReading(false)
      })
    return () => {
      cancelled = true
    }
  }, [sourceState.status, documentId, learningUnitId, reloadTick, seededReading, extrasPending])

  useEffect(() => {
    if (reading && chunkId) {
      document.getElementById(`chunk-${chunkId}`)?.scrollIntoView?.({ block: 'start' })
    }
  }, [reading, chunkId, sourceJump])

  const activeReading = reading?.documentId === documentId && reading?.learningUnitId === learningUnitId
    ? reading
    : null
  const targetIndex = activeReading?.blocks.findIndex((block) => chunkId !== null && block.chunkIds.includes(chunkId)) ?? -1

  async function handleConfirmBind(nextSource: StudyThreadSourceRef | null) {
    setSaveError(null)
    setBindNotice(null)
    try {
      await onBindSource(nextSource)
      setEditingSource(false)
      setStagedSelection(null)
      setBindNotice({
        tone: 'success',
        text: nextSource ? '已更新资料绑定。' : '已解除资料绑定，可继续无资料学习。',
      })
      onBindComplete?.(nextSource)
    } catch (reason: unknown) {
      setSaveError(reason instanceof Error ? reason.message : '更新资料位置失败，原绑定保持不变')
    }
  }

  function handleCancelBind() {
    setSaveError(null)
    setEditingSource(false)
    setBindNotice({ tone: 'info', text: '已取消绑定，可继续当前学习。' })
    onBindCancel?.()
  }

  async function handleConfirmCandidate() {
    if (!stagedCandidate) return
    await handleConfirmBind({
      documentId: stagedCandidate.documentId,
      learningUnitId: stagedCandidate.learningUnitId,
      chunkId: stagedCandidate.chunkId,
      contentRevisionId: stagedCandidate.contentRevisionId,
    })
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs text-[var(--secondary)]">
          <Icon icon={BookOpen} className="h-5 w-5 text-[var(--primary)]" />
          {sourceState.status === 'ready' && reading ? (
            <span>
              {reading.documentTitle} · {reading.unitTitle}
            </span>
          ) : sourceState.status === 'none' ? (
            <span>未绑定资料位置</span>
          ) : (
            <span className="text-[var(--warning-text)]">原文定位需要更新</span>
          )}
        </div>
        <Button
          type="button"
          variant="ghost"
          disabled={savingSource}
          onClick={() => {
            setBindNotice(null)
            setEditingSource((prev) => !prev)
          }}
        >
          {editingSource ? '收起' : boundSource ? '调整位置' : THREAD_SOURCE_COPY.bindAction}
        </Button>
      </div>

      {editingSource && (
        <SourcePicker
          initialSource={boundSource}
          saving={savingSource}
          confirmVariant={sourceState.status === 'none' ? 'primary' : 'secondary'}
          onConfirm={handleConfirmBind}
          onCancel={handleCancelBind}
        />
      )}

      {bindNotice && (
        <p
          role="status"
          data-testid="source-bind-notice"
          className={
            bindNotice.tone === 'success'
              ? 'text-xs leading-relaxed text-[var(--success-text)]'
              : 'text-xs leading-relaxed text-[var(--secondary)]'
          }
        >
          {bindNotice.text}
        </p>
      )}

      {saveError && (
        <p role="alert" className="text-xs leading-relaxed text-[var(--error-text)]">
          {saveError}
        </p>
      )}

      {sourceState.status === 'missing' || sourceState.status === 'unlocatable' ? (
        <>
          <div
            role="alert"
            className="space-y-2 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] p-4 text-sm text-[var(--warning-text)]"
          >
            <div className="flex items-center gap-2 font-medium">
              <Icon icon={AlertCircle} />
              <span>{sourceState.status === 'missing' ? '关联资料已缺失' : '原文段落定位已失效'}</span>
            </div>
            <p className="text-xs leading-relaxed">{sourceDetailLabel(sourceState.detail)}</p>
            {!editingSource && (
              <Button
                type="button"
                variant="secondary"
                onClick={() => setEditingSource(true)}
              >
                重新选择资料位置
              </Button>
            )}
          </div>

          {recoveryLoading && (
            <p className="text-xs text-[var(--secondary)]" data-testid="source-recovery-loading">
              正在读取旧版出处与新版内容…
            </p>
          )}
          {recoveryError && (
            <p role="alert" className="text-xs text-[var(--error-text)]">
              {recoveryError}
            </p>
          )}
          {recovery?.oldReference.status === 'readable' && (
            <section
              aria-label="旧版出处"
              data-testid="source-old-reference"
              className="space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface)] p-3"
            >
              <h3 className="text-xs font-medium text-[var(--secondary)]">旧版出处（保留）</h3>
              <p className="text-xs text-[var(--secondary)]">
                {[recovery.oldReference.documentTitle, recovery.oldReference.section]
                  .filter(Boolean)
                  .join(' · ') || '旧版资料'}
                {' · '}
                修订 {recovery.oldReference.contentRevisionId}
              </p>
              <blockquote className="whitespace-pre-line border-l-2 border-[var(--border)] pl-3 text-sm leading-relaxed text-[var(--ink)]">
                {recovery.oldReference.excerpt}
              </blockquote>
              {recovery.oldReference.canOpenOriginal &&
                recovery.oldReference.documentId &&
                recovery.oldReference.learningUnitId && (
                  <Link
                    to={`/read/${encodeURIComponent(recovery.oldReference.documentId)}/${encodeURIComponent(
                      recovery.oldReference.learningUnitId,
                    )}${
                      recovery.oldReference.chunkId
                        ? `?chunkId=${encodeURIComponent(recovery.oldReference.chunkId)}`
                        : ''
                    }`}
                    className="inline-flex text-xs font-medium text-[var(--primary)]"
                  >
                    查看旧版原文
                  </Link>
                )}
            </section>
          )}
          {recovery?.oldReference.status === 'unavailable' && (
            <p
              role="status"
              data-testid="source-old-unavailable"
              className="text-xs leading-relaxed text-[var(--secondary)]"
            >
              旧版出处无法可靠读取：{oldReferenceReasonLabel(recovery.oldReference.reason)}。之前确认的学习经过与笔记仍保留。
            </p>
          )}
          {!editingSource && recovery?.currentVersion?.status === 'unorganized' && (
            <section
              aria-label="回到新版"
              data-testid="source-new-version-unorganized"
              className="space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface)] p-3"
            >
              <h3 className="text-xs font-medium text-[var(--secondary)]">回到新版</h3>
              <p className="text-xs leading-relaxed text-[var(--secondary)]">
                资料已有新版本，但当前版本还没有组织学习单元。请先到学习地图组织教学，再回来选择新版内容。
              </p>
              {recovery.currentVersion.documentId && (
                <Link
                  to={`/analysis/${encodeURIComponent(recovery.currentVersion.documentId)}`}
                  className="inline-flex text-xs font-medium text-[var(--primary)]"
                >
                  前往学习地图
                </Link>
              )}
            </section>
          )}
          {!editingSource &&
            recovery?.currentVersion?.status === 'ready' &&
            recovery.candidates.length > 0 && (
              <section
                aria-label="回到新版"
                data-testid="source-new-version"
                className="space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface)] p-3"
              >
                <h3 className="text-xs font-medium text-[var(--secondary)]">回到新版</h3>
                <p className="text-xs leading-relaxed text-[var(--secondary)]">
                  以下内容来自资料当前版本；只有确认后才会更换这条线程的原文绑定。
                </p>
                <label
                  htmlFor="source-new-version-candidate"
                  className="block text-xs font-medium text-[var(--secondary)]"
                >
                  新版内容
                </label>
                <select
                  id="source-new-version-candidate"
                  value={stagedCandidate ? candidateKey(stagedCandidate) : ''}
                  onChange={(event) => {
                    const next =
                      recovery.candidates.find(
                        (candidate) => candidateKey(candidate) === event.target.value,
                      ) ?? null
                    setStagedSelection(next ? { key: recoveryKey, candidate: next } : null)
                  }}
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                >
                  <option value="">请选择新版段落</option>
                  {recovery.candidates.map((candidate) => (
                    <option key={candidateKey(candidate)} value={candidateKey(candidate)}>
                      {candidate.unitTitle}
                      {candidate.section ? ` · ${candidate.section}` : ''} · P.{candidate.pageStart} ·{' '}
                      {candidate.excerpt.slice(0, 36)}
                    </option>
                  ))}
                </select>
                {stagedCandidate && (
                  <div
                    data-testid="source-new-version-selection"
                    className="space-y-2 rounded-card bg-[var(--panel-bg)] p-3"
                  >
                    <p className="text-xs text-[var(--secondary)]">
                      将绑定到：{stagedCandidate.unitTitle}
                      {stagedCandidate.section ? ` · ${stagedCandidate.section}` : ''} · 修订{' '}
                      {stagedCandidate.contentRevisionId}
                    </p>
                    <p className="whitespace-pre-line text-sm leading-relaxed text-[var(--ink)]">
                      {stagedCandidate.excerpt}
                    </p>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={savingSource}
                        onClick={() => void handleConfirmCandidate()}
                      >
                        确认选择新版内容
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        disabled={savingSource}
                        onClick={() => setStagedSelection(null)}
                      >
                        取消
                      </Button>
                    </div>
                  </div>
                )}
              </section>
            )}
        </>
      ) : sourceState.status === 'none' ? (
        !editingSource && (
          <p className="py-2 text-sm text-[var(--secondary)]">
            {THREAD_SOURCE_COPY.freeTopicContinue}
          </p>
        )
      ) : readingError ? (
        <ReadingErrorAlert error={readingError} documentId={documentId} onRetry={handleRetryReading} />
      ) : loadingReading || !activeReading ? (
        <ReadingSkeleton />
      ) : activeReading.status === 'UNLOCATABLE' ? (
        <ReadingUnlocatableAlert documentId={documentId} />
      ) : activeReading.blocks.length === 0 ? (
        <ReadingBlocks reading={activeReading} chunkId={chunkId} />
      ) : (
        <StepCard
          key={`${activeReading.documentId}:${activeReading.learningUnitId}:${activeReading.contentRevisionId}:${chunkId}:${sourceJump?.request}`}
          count={activeReading.blocks.length}
          initialIndex={Math.max(0, targetIndex)}
        >
          {(index) => {
            const block = activeReading.blocks[index]
            return (
              <>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    className="h-8 min-h-0 px-2 text-xs"
                    onClick={() => {
                      const targetChunk = block.chunkIds[0] ?? chunkId ?? undefined
                      onQuoteEvidence({
                        evidenceQuote: block.text.slice(0, 220),
                        sourceRef: {
                          documentId: activeReading.documentId,
                          learningUnitId: activeReading.learningUnitId,
                          ...(targetChunk ? { chunkId: targetChunk } : {}),
                          ...(activeReading.contentRevisionId
                            ? { contentRevisionId: activeReading.contentRevisionId }
                            : {}),
                        },
                      })
                    }}
                  >
                    <Icon icon={Quote} className="h-5 w-5" />
                    引第 {index + 1} 段
                  </Button>
                  {onExplainExcerpt && (
                    <Button
                      type="button"
                      variant="ghost"
                      className="h-8 min-h-0 px-2 text-xs"
                      onClick={() =>
                        onExplainExcerpt({
                          excerpt: block.text.slice(0, 400),
                          sourceTitle: `${activeReading.documentTitle} · ${activeReading.unitTitle}`,
                        })
                      }
                    >
                      解释第 {index + 1} 段
                    </Button>
                  )}
                </div>
                <ReadingBlocks
                  reading={{ ...activeReading, blocks: [block] }}
                  chunkId={targetIndex === -1 || targetIndex === index ? chunkId : null}
                />
                <ReadingMicroBlank key={block.id} text={block.text} />
              </>
            )
          }}
        </StepCard>
      )}
    </div>
  )
}
