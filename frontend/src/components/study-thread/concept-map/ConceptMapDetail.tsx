import { useCallback, useEffect, useRef, useState, type Ref } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Disclosure } from '@/components/ui/collapse'
import { Icon } from '@/components/ui/icon'
import { SURFACE_FLAT } from '@/components/ui/surface'
import type {
  ConceptCandidate,
  ConceptCandidateSource,
  ConceptOverlay,
  ConceptRelationCandidate,
} from '@/lib/clients/study-threads'
import { studyThreadPath, WORKSPACE_PATH } from '@/lib/routes'
import { learnHereInUnit } from '@/lib/study-thread/learn-here'
import { openContent } from '@/lib/workspace/open-content'
import { ConceptOverlayDetail } from './ConceptOverlayDetail'
import {
  formatLocator,
  formatRevision,
  formatSourceSummary,
  groupSources,
  originLabel,
  relationTypeLabel,
  sourceTypeTone,
  UNAVAILABLE_OVERLAY_NOTE,
  uncertaintyBasisLabel,
  uncertaintyStateLabel,
  uncertaintyTone,
  type SourceTypeTone,
} from './concept-map-labels'
import {
  nextActivityPath,
  resolveSourceNavigation,
  studyThreadTargets,
  type LearningUnitMountView,
  type StudyThreadTarget,
} from './source-navigation'

function sourceAccentClass(tone: SourceTypeTone, status: string): string {
  if (status === 'stale-revision') return 'border-l-2 border-[var(--border-strong)]'
  switch (tone) {
    case 'material':
      return 'border-l-2 border-[var(--primary)]'
    case 'note':
      return 'border-l-2 border-[var(--info-text)]'
    case 'inference':
      return 'border-l-2 border-dashed border-[var(--warning-text)]'
    case 'record':
      return 'border-l-2 border-[var(--secondary)]'
    default:
      return 'border-l-2 border-[var(--border-strong)]'
  }
}

function SourceList({
  sources,
  mounts,
  onOpenNote,
}: {
  sources: readonly ConceptCandidateSource[]
  mounts: readonly LearningUnitMountView[]
  onOpenNote: (noteId: string, revision: number | null) => void
}) {
  if (sources.length === 0) {
    return (
      <p className="text-xs leading-relaxed text-[var(--secondary)]">
        暂无关联来源；没有来源的候选概念依然有效，并保持未确认。
      </p>
    )
  }
  const groups = groupSources(sources)
  return (
    <div className="space-y-3">
      <p data-testid="concept-map-source-summary" className="text-xs font-medium text-[var(--secondary)]">
        跨 {groups.length} 类来源 · 共 {sources.length} 条
      </p>
      {groups.map((group) => (
        <div
          key={group.sourceType}
          data-testid="concept-map-source-group"
          data-source-type={group.sourceType}
          data-source-tone={group.tone}
          className={`${SURFACE_FLAT} space-y-2 p-3`}
        >
          <p className="flex flex-wrap items-center gap-2 text-xs font-medium text-[var(--ink)]">
            <span className={`concept-map-source-dot concept-map-source-dot--${group.tone}`} aria-hidden="true" />
            <span>{group.label}</span>
            <span className="text-[var(--secondary)]">· {group.items.length} 条</span>
          </p>
          <ul className="space-y-2">
            {group.items.map((source, index) => {
              const navigation = resolveSourceNavigation(source, mounts)
              const tone = sourceTypeTone(source.sourceType)
              const stale = navigation.status === 'stale-revision'
              return (
                <li
                  key={`${group.sourceType}-${index}-${String(source.revision)}`}
                  data-testid="concept-map-source-item"
                  data-source-type={source.sourceType}
                  data-source-status={navigation.status}
                  data-source-kind={navigation.kind}
                  className={`${sourceAccentClass(tone, navigation.status)} space-y-2 pl-3 text-xs leading-relaxed text-[var(--secondary)]`}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={stale ? 'text-[var(--secondary)] line-through' : 'text-[var(--ink)]'}>
                      {formatSourceSummary(source)}
                    </span>
                    <span
                      data-testid="concept-map-source-status"
                      data-source-status={navigation.status}
                      className={`concept-map-source-badge concept-map-source-badge--${stale ? 'stale' : tone}`}
                    >
                      {navigation.statusLabel}
                    </span>
                  </div>

                  {navigation.kind === 'reading' && navigation.status === 'available' ? (
                    <Link
                      to={navigation.to}
                      data-testid="concept-map-source-reading-link"
                      data-source-status={navigation.status}
                      className="inline-flex min-h-8 items-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--ink)] transition-[background-color,border-color] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                    >
                      {navigation.actionLabel}
                    </Link>
                  ) : null}

                  {navigation.kind === 'note' && navigation.status === 'available' ? (
                    <button
                      type="button"
                      data-testid="concept-map-source-note-action"
                      data-source-status={navigation.status}
                      data-note-id={navigation.noteId}
                      className="inline-flex min-h-8 items-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--ink)] transition-[background-color,border-color] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                      onClick={() => onOpenNote(navigation.noteId, navigation.noteRevision)}
                    >
                      {navigation.actionLabel}
                    </button>
                  ) : null}

                  {navigation.reason ? (
                    <p data-testid="concept-map-source-reason" className="text-xs text-[var(--secondary)]">
                      {navigation.reason}
                    </p>
                  ) : null}
                </li>
              )
            })}
          </ul>
        </div>
      ))}
    </div>
  )
}

function UncertaintyBlock({
  state,
  basis,
  confirmed,
}: {
  state: string
  basis: string
  confirmed: boolean
}) {
  return (
    <p data-testid="concept-map-detail-uncertainty" className="text-xs leading-relaxed text-[var(--secondary)]">
      可信度：{uncertaintyStateLabel(state, confirmed)}（{uncertaintyBasisLabel(basis)}）
    </p>
  )
}

function TechnicalDetails({
  sources,
  proposedBy,
  entityId,
}: {
  sources: readonly ConceptCandidateSource[]
  proposedBy: readonly string[]
  entityId: string
}) {
  return (
    <Disclosure
      title="查看技术详情"
      data-testid="concept-map-tech-details"
      summaryClassName="text-xs text-[var(--secondary)]"
      contentClassName="space-y-2 pt-2 break-all text-xs text-[var(--secondary)]"
    >
      <p>条目 ID：{entityId}</p>
      {proposedBy.length > 0 ? <p>提议来源：{proposedBy.join('、')}</p> : null}
      {sources.length > 0 ? (
        <ul className="space-y-1">
          {sources.map((source, index) => (
            <li key={`tech-${source.sourceType}-${index}`}>
              <code>{source.sourceType}</code> · {formatRevision(source.revision)} ·{' '}
              <span>{formatLocator(source.locator)}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </Disclosure>
  )
}

export function ConceptMapDetail({
  concept,
  relation,
  overlay,
  threadId,
  mounts = [],
  focused = false,
  onEnterLocalFocus,
  onExitLocalFocus,
  onClose,
  closeButtonRef,
  closeLabel = '收起详情',
}: {
  concept: ConceptCandidate | null
  relation: ConceptRelationCandidate | null
  overlay?: ConceptOverlay | null
  threadId?: string
  mounts?: readonly LearningUnitMountView[]
  focused?: boolean
  onEnterLocalFocus?: () => void
  onExitLocalFocus?: () => void
  onClose?: () => void
  closeButtonRef?: Ref<HTMLButtonElement>
  closeLabel?: string
}) {
  const navigate = useNavigate()
  const [threadBusyKey, setThreadBusyKey] = useState<string | null>(null)
  const [threadError, setThreadError] = useState<{
    target: StudyThreadTarget
    message: string
  } | null>(null)
  const threadAbortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    return () => {
      threadAbortRef.current?.abort()
    }
  }, [])

  const openNote = useCallback(
    (noteId: string, revision: number | null) => {
      openContent({
        kind: 'note',
        id: noteId,
        ...(revision !== null ? { revision } : {}),
      })
      void navigate(WORKSPACE_PATH)
    },
    [navigate],
  )

  const enterThread = useCallback(
    async (target: StudyThreadTarget) => {
      threadAbortRef.current?.abort()
      const controller = new AbortController()
      threadAbortRef.current = controller
      setThreadBusyKey(`${target.documentId}:${target.learningUnitId}`)
      setThreadError(null)
      try {
        const openedThreadId = await learnHereInUnit(
          { documentId: target.documentId, unitId: target.learningUnitId },
          controller.signal,
        )
        if (controller.signal.aborted) return
        setThreadBusyKey(null)
        void navigate(studyThreadPath(openedThreadId))
      } catch (reason: unknown) {
        if (controller.signal.aborted) return
        setThreadBusyKey(null)
        const message =
          reason instanceof Error && reason.message.trim()
            ? reason.message.trim()
            : '进入学习空间失败，请重试。'
        setThreadError({ target, message })
      }
    },
    [navigate],
  )

  const closeControl = onClose ? (
    <button
      ref={closeButtonRef}
      type="button"
      onClick={onClose}
      aria-label={closeLabel}
      data-testid="concept-map-detail-close"
      className="inline-flex size-8 shrink-0 items-center justify-center rounded-control text-[var(--secondary)] transition-[color,background-color] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
    >
      <Icon icon={X} iconClassName="size-4" />
    </button>
  ) : null

  if (concept) {
    const stateLabel = uncertaintyStateLabel(concept.uncertainty.state, concept.confirmed)
    const tone = uncertaintyTone(concept.uncertainty.state, concept.confirmed)
    const threadTargets = studyThreadTargets(concept.sources)
    const primaryTarget = threadTargets[0] ?? null
    const extraTargets = threadTargets.slice(1)
    const overlayContinueTo =
      overlay?.nextActivity && threadId ? nextActivityPath(threadId, overlay.nextActivity) : null
    const threadActionState =
      !overlayContinueTo && threadTargets.length === 0
        ? 'unavailable'
        : threadError
          ? 'failed'
          : threadBusyKey
            ? 'pending'
            : 'idle'

    return (
      <section
        aria-label="概念详情"
        data-testid="concept-map-detail"
        className="space-y-4 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4"
      >
        <header className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <p className="text-xs font-medium text-[var(--secondary)]">概念</p>
            <h3 className="break-words text-base font-semibold text-[var(--ink)]">{concept.label}</h3>
            {concept.description ? (
              <p className="break-words text-xs leading-relaxed text-[var(--secondary)]">
                {concept.description}
              </p>
            ) : null}
          </div>
          {closeControl}
        </header>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span
            data-testid="concept-map-detail-status"
            data-uncertainty-tone={tone}
            className={`concept-map-trust-chip concept-map-trust-chip--${tone}`}
          >
            {stateLabel}
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            {originLabel(concept.origin)}
          </span>
        </div>

        <UncertaintyBlock
          state={concept.uncertainty.state}
          basis={concept.uncertainty.basis}
          confirmed={concept.confirmed}
        />

        <div
          className="space-y-2 border-t border-[var(--border-soft)] pt-3"
          data-testid="concept-map-thread-actions"
          data-thread-action-state={threadActionState}
        >
          <div className="flex flex-wrap items-center gap-2">
            {overlayContinueTo ? (
              <Button
                asChild
                variant="primary"
                className="min-h-8 px-3 text-xs"
              >
                <Link to={overlayContinueTo} data-testid="concept-map-continue-learning">
                  继续学习
                </Link>
              </Button>
            ) : primaryTarget ? (
              <Button
                type="button"
                variant="primary"
                className="min-h-8 px-3 text-xs"
                data-testid="concept-map-continue-learning"
                data-thread-unit-id={primaryTarget.learningUnitId}
                data-thread-document-id={primaryTarget.documentId}
                data-thread-status={
                  threadBusyKey === `${primaryTarget.documentId}:${primaryTarget.learningUnitId}`
                    ? 'pending'
                    : 'idle'
                }
                disabled={threadBusyKey !== null}
                onClick={() => {
                  void enterThread(primaryTarget)
                }}
              >
                {threadBusyKey === `${primaryTarget.documentId}:${primaryTarget.learningUnitId}`
                  ? '正在进入…'
                  : '继续学习'}
              </Button>
            ) : (
              <p
                data-testid="concept-map-thread-unavailable"
                data-thread-status="unavailable"
                className="text-xs leading-relaxed text-[var(--secondary)]"
              >
                当前没有可进入的学习单元，暂不能继续学习。
              </p>
            )}

            {focused && onExitLocalFocus ? (
              <Button
                type="button"
                variant="secondary"
                className="min-h-8 px-3 text-xs"
                data-testid="concept-map-detail-exit-focus"
                onClick={onExitLocalFocus}
              >
                返回全图
              </Button>
            ) : onEnterLocalFocus ? (
              <Button
                type="button"
                variant="secondary"
                className="min-h-8 px-3 text-xs"
                data-testid="concept-map-enter-local-focus"
                onClick={onEnterLocalFocus}
              >
                局部聚焦
              </Button>
            ) : null}
          </div>

          {!overlayContinueTo && extraTargets.length > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              {extraTargets.map((target, index) => {
                const busyKey = `${target.documentId}:${target.learningUnitId}`
                const busy = threadBusyKey === busyKey
                return (
                  <Button
                    key={busyKey}
                    type="button"
                    variant="secondary"
                    className="min-h-8 px-3 text-xs"
                    data-testid="concept-map-enter-thread"
                    data-thread-unit-id={target.learningUnitId}
                    data-thread-document-id={target.documentId}
                    data-thread-status={busy ? 'pending' : 'idle'}
                    disabled={threadBusyKey !== null}
                    onClick={() => {
                      void enterThread(target)
                    }}
                  >
                    {busy ? '正在进入…' : `打开关联单元 ${index + 2}`}
                  </Button>
                )
              })}
            </div>
          ) : null}

          {threadError ? (
            <div
              role="alert"
              data-testid="concept-map-thread-error"
              data-thread-status="failed"
              className={`${SURFACE_FLAT} space-y-2 border-l-2 border-[var(--warning-text)] p-3 text-xs text-[var(--ink)]`}
            >
              <p>{threadError.message}</p>
              <Button
                type="button"
                variant="secondary"
                className="min-h-8 px-3 text-xs"
                data-testid="concept-map-thread-retry"
                disabled={threadBusyKey !== null}
                onClick={() => {
                  void enterThread(threadError.target)
                }}
              >
                重试
              </Button>
            </div>
          ) : null}
        </div>

        {overlay ? (
          <ConceptOverlayDetail overlay={overlay} />
        ) : (
          <p
            data-testid="concept-map-overlay-unavailable"
            data-overlay-state="unavailable"
            className="rounded-control border border-dotted border-[var(--border-strong)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
          >
            {UNAVAILABLE_OVERLAY_NOTE}
          </p>
        )}

        <div className="space-y-2 border-t border-[var(--border-soft)] pt-3">
          <h4 className="text-xs font-medium text-[var(--ink)]">来源</h4>
          <SourceList sources={concept.sources} mounts={mounts} onOpenNote={openNote} />
        </div>

        <TechnicalDetails
          sources={concept.sources}
          proposedBy={concept.proposedBy}
          entityId={concept.id}
        />
      </section>
    )
  }

  if (relation) {
    const stateLabel = uncertaintyStateLabel(relation.uncertainty.state, relation.confirmed)
    const tone = uncertaintyTone(relation.uncertainty.state, relation.confirmed)
    return (
      <section
        aria-label="关系详情"
        data-testid="concept-map-detail"
        className="space-y-4 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4"
      >
        <header className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <p className="text-xs font-medium text-[var(--secondary)]">关系</p>
            <h3 className="break-words text-base font-semibold text-[var(--ink)]">
              {relation.fromLabel} → {relation.toLabel}
            </h3>
            {relation.expression ? (
              <p className="break-words text-xs leading-relaxed text-[var(--secondary)]">
                {relation.expression}
              </p>
            ) : null}
          </div>
          {closeControl}
        </header>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span
            data-testid="concept-map-detail-status"
            data-uncertainty-tone={tone}
            className={`concept-map-trust-chip concept-map-trust-chip--${tone}`}
          >
            {stateLabel}
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            关系类型：{relationTypeLabel(relation.relationType)}
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            {originLabel(relation.origin)}
          </span>
        </div>

        <UncertaintyBlock
          state={relation.uncertainty.state}
          basis={relation.uncertainty.basis}
          confirmed={relation.confirmed}
        />

        <div className="space-y-2 border-t border-[var(--border-soft)] pt-3">
          <h4 className="text-xs font-medium text-[var(--ink)]">来源</h4>
          <SourceList sources={relation.sources} mounts={mounts} onOpenNote={openNote} />
        </div>

        <TechnicalDetails
          sources={relation.sources}
          proposedBy={relation.proposedBy}
          entityId={relation.id}
        />
      </section>
    )
  }

  return (
    <section
      aria-label="学习地图详情"
      data-testid="concept-map-detail"
      className={`${SURFACE_FLAT} space-y-2 p-4`}
    >
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs leading-relaxed text-[var(--secondary)]">
          选择一个概念节点或关系连线，查看学习状态、来源与可信度说明。
        </p>
        {closeControl}
      </div>
    </section>
  )
}
