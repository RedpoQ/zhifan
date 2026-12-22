import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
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
  groupSources,
  originLabel,
  relationTypeLabel,
  uncertaintyBasisLabel,
  uncertaintyStateLabel,
} from './concept-map-labels'
import {
  resolveSourceNavigation,
  studyThreadTargets,
  type LearningUnitMountView,
  type StudyThreadTarget,
} from './source-navigation'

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
        没有资料来源；无来源候选仍然合法，并保持未确认。
      </p>
    )
  }
  const groups = groupSources(sources)
  return (
    <div className="space-y-2">
      <p data-testid="concept-map-source-summary" className="text-xs font-medium text-[var(--secondary)]">
        跨 {groups.length} 类来源 · 共 {sources.length} 条
      </p>
      {groups.map((group) => (
        <div
          key={group.sourceType}
          data-testid="concept-map-source-group"
          data-source-type={group.sourceType}
          className="rounded-control border border-[var(--border-soft)] bg-[var(--surface-soft)] p-2"
        >
          <p className="flex flex-wrap items-center gap-2 text-xs font-medium text-[var(--ink)]">
            <span>{group.label}</span>
            <code className="text-xs text-[var(--secondary)]">{group.sourceType}</code>
            <span className="text-[var(--secondary)]">· {group.items.length} 条</span>
          </p>
          <ul className="mt-1 space-y-1">
            {group.items.map((source, index) => {
              const navigation = resolveSourceNavigation(source, mounts)
              return (
                <li
                  key={`${group.sourceType}-${index}-${String(source.revision)}`}
                  data-testid="concept-map-source-item"
                  data-source-type={source.sourceType}
                  data-source-status={navigation.status}
                  data-source-kind={navigation.kind}
                  className="space-y-1 break-all text-xs leading-relaxed text-[var(--secondary)]"
                >
                  <span>
                    {formatRevision(source.revision)} · {formatLocator(source.locator)}
                  </span>
                  <span
                    data-testid="concept-map-source-status"
                    data-source-status={navigation.status}
                    className="ml-2 inline-flex rounded-full border border-[var(--border)] px-2 py-0.5 text-[11px]"
                  >
                    {navigation.statusLabel}
                  </span>
                  {navigation.kind === 'reading' && navigation.status === 'available' ? (
                    <Link
                      to={navigation.to}
                      data-testid="concept-map-source-reading-link"
                      data-source-status={navigation.status}
                      className="ml-2 inline-flex min-h-7 items-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 text-[11px] font-medium text-[var(--ink)]"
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
                      className="ml-2 inline-flex min-h-7 items-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 text-[11px] font-medium text-[var(--ink)]"
                      onClick={() => onOpenNote(navigation.noteId, navigation.noteRevision)}
                    >
                      {navigation.actionLabel}
                    </button>
                  ) : null}
                  {navigation.reason ? (
                    <span
                      data-testid="concept-map-source-reason"
                      className="block text-[11px] text-[var(--secondary)]"
                    >
                      {navigation.reason}
                    </span>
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
    <p data-testid="concept-map-detail-uncertainty" className="text-xs text-[var(--secondary)]">
      不确定性：{uncertaintyStateLabel(state, confirmed)}（{uncertaintyBasisLabel(basis)}）
    </p>
  )
}

export function ConceptMapDetail({
  concept,
  relation,
  overlay,
  threadId,
  mounts = [],
}: {
  concept: ConceptCandidate | null
  relation: ConceptRelationCandidate | null
  overlay?: ConceptOverlay | null
  threadId?: string
  mounts?: readonly LearningUnitMountView[]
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
            : '进入学习线程失败，请重试。'
        setThreadError({ target, message })
      }
    },
    [navigate],
  )

  if (concept) {
    const stateLabel = uncertaintyStateLabel(concept.uncertainty.state, concept.confirmed)
    const threadTargets = studyThreadTargets(concept.sources)
    const threadActionState =
      threadTargets.length === 0
        ? 'unavailable'
        : threadError
          ? 'failed'
          : threadBusyKey
            ? 'pending'
            : 'idle'
    return (
      <section
        aria-label="概念节点详情"
        data-testid="concept-map-detail"
        className="space-y-3 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4"
      >
        <header className="space-y-1">
          <p className="text-xs font-medium uppercase tracking-wide text-[var(--secondary)]">
            Concept 候选
          </p>
          <h3 className="text-base font-semibold text-[var(--ink)]">{concept.label}</h3>
          {concept.description ? (
            <p className="text-xs leading-relaxed text-[var(--secondary)]">{concept.description}</p>
          ) : null}
        </header>
        <div className="flex flex-wrap gap-2 text-xs">
          <span
            data-testid="concept-map-detail-status"
            className="rounded-full border border-[var(--border)] px-2 py-1 font-medium text-[var(--ink)]"
          >
            {stateLabel}
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            {originLabel(concept.origin)}
          </span>
          {concept.proposedBy.length > 0 ? (
            <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
              提议方：{concept.proposedBy.join('、')}
            </span>
          ) : null}
        </div>
        <UncertaintyBlock
          state={concept.uncertainty.state}
          basis={concept.uncertainty.basis}
          confirmed={concept.confirmed}
        />
        {overlay && threadId ? (
          <ConceptOverlayDetail overlay={overlay} threadId={threadId} />
        ) : (
          <p
            data-testid="concept-map-overlay-unavailable"
            data-overlay-state="unavailable"
            className="rounded-control border border-dotted border-[var(--border)] px-2 py-1 text-xs leading-relaxed text-[var(--secondary)]"
          >
            覆盖状态不可用：当前投影没有该 Concept 的活动与观察事实，不表示未掌握。
          </p>
        )}
        <div className="space-y-1">
          <h4 className="text-xs font-medium text-[var(--ink)]">来源</h4>
          <SourceList sources={concept.sources} mounts={mounts} onOpenNote={openNote} />
        </div>
        <div
          className="space-y-2 border-t border-[var(--border-soft)] pt-3"
          data-testid="concept-map-thread-actions"
          data-thread-action-state={threadActionState}
        >
          <h4 className="text-xs font-medium text-[var(--ink)]">学习线程</h4>
          {threadTargets.length === 0 ? (
            <p
              data-testid="concept-map-thread-unavailable"
              data-thread-status="unavailable"
              className="text-xs leading-relaxed text-[var(--secondary)]"
            >
              没有可定位的学习单元（缺少 learningUnitId），无法进入 StudyThread。
            </p>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              {threadTargets.map((target) => {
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
                    {busy ? '正在进入 StudyThread…' : '进入 StudyThread'}
                  </Button>
                )
              })}
            </div>
          )}
          {threadError ? (
            <div
              role="alert"
              data-testid="concept-map-thread-error"
              data-thread-status="failed"
              className="space-y-1 rounded-control border border-[var(--error-border,var(--border))] p-2 text-xs text-[var(--error-text)]"
            >
              <p>{threadError.message}</p>
              <Button
                type="button"
                variant="secondary"
                className="min-h-7 px-2 text-xs"
                data-testid="concept-map-thread-retry"
                disabled={threadBusyKey !== null}
                onClick={() => {
                  void enterThread(threadError.target)
                }}
              >
                重试进入 StudyThread
              </Button>
            </div>
          ) : null}
        </div>
      </section>
    )
  }

  if (relation) {
    const stateLabel = uncertaintyStateLabel(relation.uncertainty.state, relation.confirmed)
    return (
      <section
        aria-label="关系边详情"
        data-testid="concept-map-detail"
        className="space-y-3 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4"
      >
        <header className="space-y-1">
          <p className="text-xs font-medium uppercase tracking-wide text-[var(--secondary)]">
            Relation 候选
          </p>
          <h3 className="text-base font-semibold text-[var(--ink)]">
            {relation.fromLabel} → {relation.toLabel}
          </h3>
          <p className="text-xs leading-relaxed text-[var(--secondary)]">{relation.expression}</p>
        </header>
        <div className="flex flex-wrap gap-2 text-xs">
          <span
            data-testid="concept-map-detail-status"
            className="rounded-full border border-[var(--border)] px-2 py-1 font-medium text-[var(--ink)]"
          >
            {stateLabel}
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            关系类型：{relationTypeLabel(relation.relationType)}（{relation.relationType}）
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            {originLabel(relation.origin)}
          </span>
          {relation.proposedBy.length > 0 ? (
            <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
              提议方：{relation.proposedBy.join('、')}
            </span>
          ) : null}
        </div>
        <UncertaintyBlock
          state={relation.uncertainty.state}
          basis={relation.uncertainty.basis}
          confirmed={relation.confirmed}
        />
        <div className="space-y-1">
          <h4 className="text-xs font-medium text-[var(--ink)]">来源</h4>
          <SourceList sources={relation.sources} mounts={mounts} onOpenNote={openNote} />
        </div>
      </section>
    )
  }

  return (
    <section
      aria-label="概念地图详情"
      data-testid="concept-map-detail"
      className="rounded-card border border-[var(--border-soft)] bg-[var(--surface-soft)] p-4"
    >
      <p className="text-xs leading-relaxed text-[var(--secondary)]">
        选择一个 Concept 节点或 Relation 边，查看跨来源、来源数量与不确定性。
      </p>
    </section>
  )
}
