import { useCallback, useEffect, useRef, useState } from 'react'

import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import type { TabRendererProps } from '@/components/workspace-host/registry'
import { agentSession } from '@/lib/agent/session-store'
import {
  getStudyThreadBundle,
  DEFAULT_SHELL_THREAD_LIMIT,
  getStudyThreadEntryExtras,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
  updateStudyThread,
  reuseStudyThreadBootstrap,
  type StudyThreadBootstrap,
  type StudyThreadBundle,
  type StudyThreadSourceRef,
} from '@/lib/clients/study-threads'
import {
  StudyThreadEntryExtrasContext,
  type StudyThreadEntryExtrasState,
} from '@/lib/study-thread/entry-extras-context'
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { useModelReadiness } from '@/lib/use-model-readiness'
import { useExplainerCache } from '@/lib/study-thread/use-explainer-cache'

export function LessonTabContent({ content, reportTitle }: TabRendererProps) {
  const threadId = content.kind === 'lesson' ? content.id : ''
  const [bundle, setBundle] = useState<StudyThreadBundle | null>(null)
  const [entryExtras, setEntryExtras] = useState<StudyThreadEntryExtrasState>({
    extras: null,
    pending: true,
  })
  const [bootstrap, setBootstrap] = useState<StudyThreadBootstrap | null>(null)
  // 工作区标签是独立宿主：它自己的「原文对照」开合不会跟线程页互相牵动。
  const [sourceOpen, setSourceOpen] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [refreshError, setRefreshError] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const loadedThreadIdRef = useRef<string | null>(null)
  const { blockedReason: modelBlockedReason, loading: modelCapabilityLoading } = useModelReadiness()
  useExplainerCache(
    !loading && !error ? bundle?.thread.id : undefined,
    false,
    bundle?.sourceState,
    bootstrap,
    modelCapabilityLoading,
    modelBlockedReason,
  )

  const loadBundle = useCallback(async (options?: { fresh?: boolean }) => {
    if (!threadId) return
    const isInitialLoad = loadedThreadIdRef.current !== threadId
    if (isInitialLoad) {
      setLoading(true)
      setError(null)
    }
    setRefreshError(null)
    try {
      const next = options?.fresh
        ? await getStudyThreadBundle(threadId, { fresh: true })
        : await getStudyThreadBundle(threadId)
      if (!mountedRef.current) return
      loadedThreadIdRef.current = threadId
      setBundle(next)
      setBootstrap(reuseStudyThreadBootstrap(threadId, next.thread.revision))
      reportTitle?.(next.thread.title ? `讲解 · ${next.thread.title}` : '讲解')
    } catch (reason: unknown) {
      if (!mountedRef.current) return
      const message = reason instanceof Error ? reason.message : '读取讲解上下文失败'
      if (isInitialLoad) {
        setError(message)
      } else {
        setRefreshError(message)
      }
    } finally {
      if (mountedRef.current && isInitialLoad) setLoading(false)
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

  // The explainer seed lives in the auxiliary projection, not the bundle, so this
  // host reads it after the bundle instead of taking it from the first screen.
  useEffect(() => {
    if (!threadId) return
    let cancelled = false
    // `pending` starts true and is only ever cleared here, so the read below is
    // the only thing that has to happen in this effect.
    void getStudyThreadEntryExtras(threadId, { threadLimit: DEFAULT_SHELL_THREAD_LIMIT })
      .then((extras) => {
        if (cancelled || !mountedRef.current) return
        setEntryExtras({ extras, pending: false })
      })
      .catch(() => {
        if (cancelled || !mountedRef.current) return
        setEntryExtras({ extras: null, pending: false })
      })
    return () => {
      cancelled = true
    }
  }, [threadId])

  async function handleBindSource(sourceRef: StudyThreadSourceRef | null) {
    if (!bundle) return
    await updateStudyThread(bundle.thread.id, {
      idempotencyKey: nextIdempotencyKey('bind-source'),
      expectedThreadRevision: bundle.thread.revision,
      sourceRef,
    })
    notifyStudyThreadsChanged()
    paneContentStore.resetExplainerForSourceChange(bundle.thread.id)
    await loadBundle({ fresh: true })
  }

  const handleAppendToNote = useCallback(
    (text: string): boolean => {
      if (!bundle || bundle.artifactNoteState.status !== 'ready' || !text.trim()) return false
      const note = bundle.artifactNoteState.note
      studyThreadDraftStore.hydrateFromServer(bundle.thread.id, note)
      const snap = studyThreadDraftStore.getSnapshot(note.id)
      const base = snap?.body ?? note.bodyMarkdown
      const nextBody = base.trim() ? `${base.trimEnd()}\n\n${text.trim()}` : text.trim()
      studyThreadDraftStore.edit(bundle.thread.id, note.id, { body: nextBody })
      return true
    },
    [bundle],
  )

  function handleExplainExcerpt(payload: { excerpt: string; sourceTitle: string }) {
    void agentSession.send(`请结合「${payload.sourceTitle}」解释这段内容：\n${payload.excerpt}`)
  }

  if (loading) {
    return (
      <div className="p-5 text-sm text-[var(--secondary)]" data-testid="lesson-tab-loading">
        正在加载本节讲解…
      </div>
    )
  }

  if (error || !bundle) {
    return (
      <div className="p-5 text-sm text-[var(--error-text)]" role="alert" data-testid="lesson-tab-error">
        {error ?? '未找到学习线程'}
      </div>
    )
  }

  return (
    <StudyThreadEntryExtrasContext.Provider value={entryExtras}>
    <div className="h-full min-h-0 overflow-y-auto bg-[var(--panel-bg)] p-5" data-testid="lesson-tab-content">
      {refreshError && (
        <p role="alert" data-testid="lesson-tab-refresh-error" className="mb-3 text-xs text-[var(--error-text)]">
          {refreshError}
        </p>
      )}
      <ThreadExplainPane
        thread={bundle.thread}
        sourceState={bundle.sourceState}
        onBindSource={handleBindSource}
        onAppendToNote={handleAppendToNote}
        onExplainExcerpt={handleExplainExcerpt}
        sourceOpen={sourceOpen}
        onSourceOpenChange={setSourceOpen}
        modelBlockedReason={modelBlockedReason}
        modelCapabilityLoading={modelCapabilityLoading}
        onRefreshThread={loadBundle}
        inFlightGeneration={bundle.explainerGeneration}
      />
    </div>
    </StudyThreadEntryExtrasContext.Provider>
  )
}
