import { useCallback, useEffect, useRef, useState } from 'react'

import { ThreadChallengeSection } from '@/components/study-thread/ThreadChallengeSection'
import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import type { TabRendererProps } from '@/components/workspace-host/registry'
import {
  getStudyThreadBundle,
  peekStudyThreadBootstrap,
  type StudyThreadBootstrap,
  type StudyThreadBundle,
} from '@/lib/clients/study-threads'
import { StudyThreadBootstrapContext } from '@/lib/study-thread/bootstrap-context'
import { snapshotFromSaved, visibleChallengeSnapshot, type ChallengeSnapshot } from '@/lib/study-thread/challenge-snapshot'
import { studyThreadDraftStore, useStudyThreadDraft } from '@/lib/study-thread/draft-persistence'
import {
  appendPracticePitfallToNote,
  practiceNoteSyncFromDraft,
} from '@/lib/study-thread/practice-note-sync'
import { useModelReadiness } from '@/lib/use-model-readiness'
import { openContent } from '@/lib/workspace/open-content'

export function PracticeTabContent({ content, reportTitle }: TabRendererProps) {
  const threadId = content.kind === 'practice' ? content.id : ''
  const [bundle, setBundle] = useState<StudyThreadBundle | null>(null)
  const [bootstrap, setBootstrap] = useState<StudyThreadBootstrap | null>(null)
  const [challengeSnapshot, setChallengeSnapshot] = useState<ChallengeSnapshot | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const { blockedReason: modelBlockedReason, loading: modelCapabilityLoading } = useModelReadiness()

  const activeNoteId =
    bundle?.artifactNoteState.status === 'ready' ? bundle.artifactNoteState.note.id : null
  const draft = useStudyThreadDraft(activeNoteId)

  const loadBundle = useCallback(async (options?: { fresh?: boolean }) => {
    if (!threadId) return
    setLoading(true)
    setError(null)
    try {
      const next = options?.fresh
        ? await getStudyThreadBundle(threadId, { fresh: true })
        : await getStudyThreadBundle(threadId)
      if (!mountedRef.current) return
      setBootstrap(peekStudyThreadBootstrap(threadId))
      if (next.artifactNoteState.status === 'ready') {
        studyThreadDraftStore.hydrateFromServer(next.thread.id, next.artifactNoteState.note)
      }
      setBundle(next)
      if (next.latestSubmission) {
        const persisted = visibleChallengeSnapshot(
          snapshotFromSaved(next.latestSubmission),
          next.activeChallenge,
        )
        if (persisted) setChallengeSnapshot(persisted)
      }
      reportTitle?.(next.thread.title ? `练习 · ${next.thread.title}` : '练习')
    } catch (reason: unknown) {
      if (!mountedRef.current) return
      setError(reason instanceof Error ? reason.message : '读取练习上下文失败')
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [threadId, reportTitle])

  useEffect(() => {
    mountedRef.current = true
    const timer = window.setTimeout(() => {
      void loadBundle()
    }, 0)
    return () => {
      window.clearTimeout(timer)
      mountedRef.current = false
    }
  }, [loadBundle])

  function handleAppendToNote(text: string): boolean {
    if (!bundle || !activeNoteId) return false
    return appendPracticePitfallToNote({
      store: studyThreadDraftStore,
      threadId: bundle.thread.id,
      noteId: activeNoteId,
      text,
    })
  }

  function handleFlushDraftSave(): Promise<number | null> {
    if (!activeNoteId) return Promise.resolve(null)
    return studyThreadDraftStore.flush(activeNoteId)
  }

  if (loading) {
    return (
      <div className="p-5 text-sm text-[var(--secondary)]" data-testid="practice-tab-loading">
        正在加载本节练习…
      </div>
    )
  }

  if (error || !bundle) {
    return (
      <div className="p-5 text-sm text-[var(--error-text)]" role="alert" data-testid="practice-tab-error">
        {error ?? '未找到学习线程'}
      </div>
    )
  }

  const noteSync = practiceNoteSyncFromDraft({
    available:
      bundle.artifactNoteState.status === 'ready' &&
      activeNoteId !== null &&
      draft.noteId === activeNoteId,
    draft,
    onRetrySave: activeNoteId
      ? () => {
          void studyThreadDraftStore.retrySave(activeNoteId)
        }
      : undefined,
  })

  return (
    <StudyThreadBootstrapContext.Provider value={bootstrap}>
    <div
      className="h-full min-h-0 space-y-4 overflow-y-auto bg-[var(--panel-bg)] p-5"
      data-testid="practice-tab-content"
    >
      <ThreadPracticePackPane
        threadId={bundle.thread.id}
        threadRevision={bundle.thread.revision}
        checkpoints={bundle.checkpoints}
        onAppendToNote={handleAppendToNote}
        noteSync={noteSync}
        onSubmitted={() => {
          void loadBundle({ fresh: true })
        }}
        onRefreshThread={() => loadBundle({ fresh: true })}
        inFlightGeneration={bundle.practicePackGeneration ?? null}
        modelBlockedReason={modelBlockedReason}
        modelCapabilityLoading={modelCapabilityLoading}
      />
      <ThreadChallengeSection
        thread={bundle.thread}
        activeChallenge={bundle.activeChallenge}
        schedule={bundle.schedule}
        isPrimaryFocus={false}
        onFlushDraftSave={handleFlushDraftSave}
        onRefreshBundle={() => loadBundle({ fresh: true })}
        snapshot={challengeSnapshot}
        setSnapshot={setChallengeSnapshot}
        onOpenExplainer={() => {
          openContent({ kind: 'lesson', id: bundle.thread.id })
        }}
        modelBlockedReason={modelBlockedReason}
        modelCapabilityLoading={modelCapabilityLoading}
      />
    </div>
    </StudyThreadBootstrapContext.Provider>
  )
}
