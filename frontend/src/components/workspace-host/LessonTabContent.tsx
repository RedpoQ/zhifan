import { useCallback, useEffect, useRef, useState } from 'react'

import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import type { TabRendererProps } from '@/components/workspace-host/registry'
import { agentSession } from '@/lib/agent/session-store'
import {
  getStudyThreadBundle,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
  updateStudyThread,
  type StudyThreadBundle,
  type StudyThreadSourceRef,
} from '@/lib/clients/study-threads'
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { useModelReadiness } from '@/lib/use-model-readiness'
import { useExplainerCache } from '@/lib/study-thread/use-explainer-cache'

export function LessonTabContent({ content, reportTitle }: TabRendererProps) {
  const threadId = content.kind === 'lesson' ? content.id : ''
  const [bundle, setBundle] = useState<StudyThreadBundle | null>(null)
  // 工作区标签是独立宿主：它自己的「原文对照」开合不会跟线程页互相牵动。
  const [sourceOpen, setSourceOpen] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const { blockedReason: modelBlockedReason, loading: modelCapabilityLoading } = useModelReadiness()
  useExplainerCache(!loading && !error ? bundle?.thread.id : undefined)

  const loadBundle = useCallback(async () => {
    if (!threadId) return
    setLoading(true)
    setError(null)
    try {
      const next = await getStudyThreadBundle(threadId)
      if (!mountedRef.current) return
      setBundle(next)
      reportTitle?.(next.thread.title ? `讲解 · ${next.thread.title}` : '讲解')
    } catch (reason: unknown) {
      if (!mountedRef.current) return
      setError(reason instanceof Error ? reason.message : '读取讲解上下文失败')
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

  async function handleBindSource(sourceRef: StudyThreadSourceRef | null) {
    if (!bundle) return
    await updateStudyThread(bundle.thread.id, {
      idempotencyKey: nextIdempotencyKey('bind-source'),
      expectedThreadRevision: bundle.thread.revision,
      sourceRef,
    })
    notifyStudyThreadsChanged()
    await loadBundle()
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
    <div className="h-full min-h-0 overflow-y-auto bg-[var(--panel-bg)] p-5" data-testid="lesson-tab-content">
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
      />
    </div>
  )
}
