import { useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from 'react'

import { onSubmit, resolveArtifact, resolveSubmissions } from '@/components/layout/openui-host'
import { Button } from '@/components/ui/button'
import { agentSession } from '@/lib/agent/session-store'
import { openAgentAndFocus } from '@/lib/chrome/layout-preferences'
import { CoachReviewAction } from '@/components/study-thread/CoachReviewAction'
import {
  createOpenUIAdapter,
  OpenUIView,
  type OpenUIPracticeFeedbackActionContext,
} from '@/components/workspace-host/openui'
import { useThreadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import type { subnetExplainerArtifact } from '@/lib/study-thread/subnet-explainer'
import {
  flushWorkspaceSnapshot,
  scheduleWorkspaceSnapshotSave,
} from '@/lib/workspace/workspace-persistence'
import {
  viewStateKey,
  workspaceStore,
  type WorkspaceStore,
} from '@/lib/workspace/workspace-store'
import { openUIHistoryStateKey } from '@/lib/workspace/openui/state'

export type ThreadOpenUICardProps = {
  artifactId: string
  /** 指定修订时进入只读回看；省略则跟随 artifact 当前修订。 */
  revision?: number
  threadId?: string
  threadRevision?: number
  onRefreshThread?: () => Promise<void> | void
  localArtifact?: typeof subnetExplainerArtifact
  store?: WorkspaceStore
  onSchedulePersist?: () => void
  onFlushPersist?: () => void | Promise<void>
}

function stableJson(value: unknown): string | null {
  if (value === null || value === undefined) return null
  try {
    return JSON.stringify(value)
  } catch {
    return null
  }
}

export function ThreadOpenUICard({
  artifactId,
  revision: pinnedRevision,
  threadId,
  threadRevision,
  onRefreshThread,
  localArtifact,
  store = workspaceStore,
  onSchedulePersist = scheduleWorkspaceSnapshotSave,
  onFlushPersist = flushWorkspaceSnapshot,
}: ThreadOpenUICardProps) {
  const bridge = useThreadWorkbenchBridge()
  const canQuote = useSyncExternalStore(agentSession.subscribe, () => {
    const session = agentSession.getSnapshot()
    return !session.sending && !!threadId && session.context.selection.studyThreadId === threadId
  })
  const effectiveRevision =
    typeof threadRevision === 'number'
      ? threadRevision
      : threadId && bridge.threadId === threadId && typeof bridge.threadRevision === 'number'
        ? bridge.threadRevision
        : null
  const effectiveRefresh =
    onRefreshThread ??
    (threadId && bridge.threadId === threadId ? bridge.onRefreshBundle ?? undefined : undefined)
  const paneId = threadId ? `thread:${threadId}` : 'thread-center'
  const tabId =
    pinnedRevision === undefined
      ? `openui-${artifactId}`
      : `openui-${artifactId}@r${pinnedRevision}`
  const viewKey =
    pinnedRevision === undefined
      ? viewStateKey(paneId, tabId)
      : openUIHistoryStateKey(paneId, artifactId, pinnedRevision)

  const adapter = useMemo(
    () =>
      createOpenUIAdapter(
        { paneId, tabId },
        localArtifact
          ? { resolveArtifact: async () => localArtifact }
          : {
              resolveArtifact,
              onSubmit,
              ...(typeof pinnedRevision === 'number' ? { resolveSubmissions } : {}),
            },
      ),
    [localArtifact, paneId, pinnedRevision, tabId],
  )

  const schedulePersistRef = useRef(onSchedulePersist)
  const flushPersistRef = useRef(onFlushPersist)
  useEffect(() => {
    schedulePersistRef.current = onSchedulePersist
    flushPersistRef.current = onFlushPersist
  }, [onFlushPersist, onSchedulePersist])

  useEffect(() => {
    let baselineJson: string | null = null
    let readySeen = false
    let hasLocalChange = false
    let applyingRemoteState = false
    let prevSubmissionCount = 0
    let hadSubmitFeedback = false

    const rememberRevisionState = (value: unknown) => {
      if (typeof value !== 'object' || value === null || Array.isArray(value)) return
      const record = value as { artifactRevision?: unknown; interactive?: unknown }
      if (typeof record.artifactRevision !== 'number') return
      if (typeof record.interactive !== 'object' || record.interactive === null) return
      const stateArtifactId = (record.interactive as { artifactId?: unknown }).artifactId
      if (stateArtifactId !== artifactId) return
      const historyKey = openUIHistoryStateKey(paneId, artifactId, record.artifactRevision)
      if (store.getViewState(historyKey) === undefined) {
        store.setViewState(historyKey, value)
      }
    }

    const saved = store.getViewState(viewKey)
    rememberRevisionState(saved)
    let lastAppliedSavedJson = stableJson(saved)
    if (saved !== undefined) {
      applyingRemoteState = true
      try {
        adapter.restoreState?.(saved)
      } finally {
        applyingRemoteState = false
      }
    }

    const syncBaselineFromSnapshot = () => {
      const snap = adapter.openui?.getSnapshot()
      if (!snap || snap.status !== 'ready') return
      readySeen = true
      baselineJson = stableJson(adapter.serializeState?.())
      prevSubmissionCount = Object.keys(snap.interactive.submissions).length
      hadSubmitFeedback = Boolean(snap.submitFeedback)
    }

    const unsubscribeOpenUI = adapter.openui?.subscribe(() => {
      const snap = adapter.openui.getSnapshot()
      if (snap.status !== 'ready') {
        readySeen = false
        baselineJson = null
        return
      }

      if (!readySeen || applyingRemoteState) {
        syncBaselineFromSnapshot()
        return
      }

      const serialized = adapter.serializeState?.() ?? null
      const serializedJson = stableJson(serialized)
      if (serialized === null || serializedJson === baselineJson) return

      const submissionCount = Object.keys(snap.interactive.submissions).length
      const hasFeedbackNow = Boolean(snap.submitFeedback)
      const submittedNow =
        submissionCount > prevSubmissionCount || (hasFeedbackNow && !hadSubmitFeedback)

      baselineJson = serializedJson
      prevSubmissionCount = submissionCount
      hadSubmitFeedback = hasFeedbackNow
      hasLocalChange = true
      lastAppliedSavedJson = serializedJson

      store.setViewState(viewKey, serialized)
      if (pinnedRevision === undefined) {
        store.setViewState(
          openUIHistoryStateKey(paneId, artifactId, snap.artifact.revision),
          serialized,
        )
      }
      if (submittedNow) {
        void flushPersistRef.current()
      } else {
        schedulePersistRef.current()
      }
    })

    // 重启恢复时 workspacePersistence.start() 可能晚于本卡片挂载完成；
    // 在本地尚未交互前，同步写回到当前卡片实例。
    const unsubscribeStore = store.subscribe(() => {
      if (hasLocalChange) return
      const nextSaved = store.getViewState(viewKey)
      if (nextSaved === undefined) return
      const nextSavedJson = stableJson(nextSaved)
      if (nextSavedJson === null || nextSavedJson === lastAppliedSavedJson) return
      lastAppliedSavedJson = nextSavedJson
      rememberRevisionState(nextSaved)
      applyingRemoteState = true
      try {
        adapter.restoreState?.(nextSaved)
      } finally {
        applyingRemoteState = false
      }
      syncBaselineFromSnapshot()
    })

    void adapter.load({
      kind: 'openui',
      id: artifactId,
      ...(pinnedRevision === undefined ? {} : { revision: pinnedRevision }),
    })

    return () => {
      unsubscribeStore()
      unsubscribeOpenUI?.()
      if (hasLocalChange) {
        const finalState = adapter.serializeState?.() ?? null
        if (finalState !== null) {
          store.setViewState(viewKey, finalState)
          if (pinnedRevision === undefined) {
            const snap = adapter.openui?.getSnapshot()
            if (snap?.status === 'ready') {
              store.setViewState(
                openUIHistoryStateKey(paneId, artifactId, snap.artifact.revision),
                finalState,
              )
            }
          }
          schedulePersistRef.current()
        }
      }
    }
  }, [adapter, artifactId, paneId, pinnedRevision, store, viewKey])

  // release() 留在最后的 effect cleanup：保证先写回 view state 再释放适配器。
  useEffect(() => {
    return () => {
      adapter.release()
    }
  }, [adapter])

  const renderPracticeFeedbackAction = useCallback(
    ({ artifactId: cardArtifactId, feedback, hintUsed }: OpenUIPracticeFeedbackActionContext) => {
      const observationId = feedback.observationId
      if (!threadId || !observationId) {
        return null
      }
      const pendingJudgement = feedback.judgement.source !== 'app_judged'
      const shouldOffer =
        pendingJudgement ||
        feedback.judgement.result !== 'correct' ||
        feedback.blindSpot?.kind === 'wrong_answer' ||
        feedback.blindSpot?.kind === 'hint_dependency' ||
        hintUsed
      return (
        <div className="flex flex-wrap items-start gap-2">
          {feedback.review && (
            <Button
              type="button"
              variant="secondary"
              disabled={!canQuote}
              onClick={() => {
                void agentSession.quoteSubmission({
                  threadId, submissionObservationId: observationId, submissionArtifactId: cardArtifactId,
                })
                openAgentAndFocus()
              }}
            >
              引用这次作答提问
            </Button>
          )}
          {shouldOffer && typeof effectiveRevision === 'number' && (
            <CoachReviewAction
              threadId={threadId}
              threadRevision={effectiveRevision}
              submissionRef={{
                kind: 'openui_observation',
                observationId,
                artifactId: cardArtifactId,
              }}
              pendingJudgement={pendingJudgement}
              onRefreshThread={effectiveRefresh}
            />
          )}
        </div>
      )
    },
    [canQuote, effectiveRefresh, effectiveRevision, threadId],
  )

  return (
    <OpenUIView
      content={{
        kind: 'openui',
        id: artifactId,
        ...(pinnedRevision === undefined ? {} : { revision: pinnedRevision }),
      }}
      paneId={paneId}
      tabId={tabId}
      active
      adapter={adapter}
      renderPracticeFeedbackAction={renderPracticeFeedbackAction}
    />
  )
}
