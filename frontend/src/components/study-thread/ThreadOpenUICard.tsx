import { useEffect, useMemo, useRef } from 'react'

import { onSubmit, resolveArtifact } from '@/components/layout/openui-host'
import { createOpenUIAdapter, OpenUIView } from '@/components/workspace-host/openui'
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

export type ThreadOpenUICardProps = {
  artifactId: string
  threadId?: string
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
  threadId,
  localArtifact,
  store = workspaceStore,
  onSchedulePersist = scheduleWorkspaceSnapshotSave,
  onFlushPersist = flushWorkspaceSnapshot,
}: ThreadOpenUICardProps) {
  const paneId = threadId ? `thread:${threadId}` : 'thread-center'
  const tabId = `openui-${artifactId}`
  const viewKey = viewStateKey(paneId, tabId)

  const adapter = useMemo(
    () =>
      createOpenUIAdapter(
        { paneId, tabId },
        localArtifact
          ? { resolveArtifact: async () => localArtifact }
          : { resolveArtifact, onSubmit },
      ),
    [localArtifact, paneId, tabId],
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

    const saved = store.getViewState(viewKey)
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
      applyingRemoteState = true
      try {
        adapter.restoreState?.(nextSaved)
      } finally {
        applyingRemoteState = false
      }
      syncBaselineFromSnapshot()
    })

    void adapter.load({ kind: 'openui', id: artifactId })

    return () => {
      unsubscribeStore()
      unsubscribeOpenUI?.()
      if (hasLocalChange) {
        const finalState = adapter.serializeState?.() ?? null
        if (finalState !== null) {
          store.setViewState(viewKey, finalState)
          schedulePersistRef.current()
        }
      }
    }
  }, [adapter, artifactId, store, viewKey])

  // release() 留在最后的 effect cleanup：保证先写回 view state 再释放适配器。
  useEffect(() => {
    return () => {
      adapter.release()
    }
  }, [adapter])

  return (
    <OpenUIView
      content={{ kind: 'openui', id: artifactId }}
      paneId={paneId}
      tabId={tabId}
      active
      adapter={adapter}
    />
  )
}
