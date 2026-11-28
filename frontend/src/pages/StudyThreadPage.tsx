import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  AlertCircle,
  Calendar,
  FileText,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react'

import { useTopNavSlot } from '@/components/layout/TopNavSlotContext'

import { ReleaseBadge } from '@/components/study-thread/ReleaseBadge'
import { SelectionToolbar } from '@/components/study-thread/SelectionToolbar'
import { ThreadChallengeSection } from '@/components/study-thread/ThreadChallengeSection'
import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import { WorkbenchViewBar } from '@/components/study-thread/WorkbenchViewBar'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { WORKBENCH_HEADER_TITLE } from '@/components/ui/typography'
import { agentSession } from '@/lib/agent/session-store'
import { openAgentAndFocus } from '@/lib/chrome/layout-preferences'
import { getAgentCapability } from '@/lib/clients/agent'
import { createNote } from '@/lib/clients/notes'
import {
  getStudyThreadBundle,
  isStudyThreadCode,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
  updateStudyThread,
  type StudyThreadBundle,
  type StudyThreadSourceRef,
} from '@/lib/clients/study-threads'
import { THREADS_PATH } from '@/lib/routes'
import {
  snapshotFromSaved,
  type ChallengeSnapshot,
} from '@/lib/study-thread/challenge-snapshot'
import {
  studyThreadDraftStore,
  useStudyThreadDraft,
} from '@/lib/study-thread/draft-persistence'
import {
  deriveNotePanePhase,
  panePhaseLabel,
  usePaneContent,
} from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { openCoachWith } from '@/lib/study-thread/coach-quote'
import {
  pitfallCandidateStore,
} from '@/lib/study-thread/pitfall-candidates'
import {
  centralTabForView,
  useWorkbenchView,
  viewForCentralTab,
  viewFromShortcutEvent,
  viewSpecOf,
  workbenchViewStore,
  type WorkbenchViewId,
} from '@/lib/study-thread/workbench-view'

function formatDueLabel(iso: string | null): string | null {
  if (!iso) return null
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(
    date.getDate(),
  ).padStart(2, '0')}`
}

function sourceSummaryLabel(bundle: StudyThreadBundle): string | null {
  const src = bundle.sourceState.source
  if (!src) return null
  return src.chunkId ? `已定位段落` : '已绑定资料'
}

async function isModelReadyForCoachSend(): Promise<boolean> {
  try {
    const cap = await getAgentCapability()
    return Boolean(
      cap.runtime_ready &&
        cap.profile_ready &&
        cap.reason !== 'no_active_provider' &&
        cap.selectionReady !== false &&
        cap.credential_configured !== false,
    )
  } catch {
    return true
  }
}

export function StudyThreadPage() {
  const { threadId = '' } = useParams<{ threadId: string }>()
  return <StudyThreadWorkspace key={threadId} threadId={threadId} />
}

function StudyThreadWorkspace({ threadId }: { threadId: string }) {
  const [searchParams] = useSearchParams()
  const explicitTab = searchParams.get('tab')

  const [bundle, setBundle] = useState<StudyThreadBundle | null>(null)
  const [loading, setLoading] = useState(true)
  const [notFound, setNotFound] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  /**
   * 中央工作台同一时刻只有一个视图（`1. 建模理解` / `2. 巩固测验` / `3. 坑点笔记`）。
   * 顺序、文案与快捷键的唯一所有者是 `lib/study-thread/workbench-view.ts`。
   */
  const view = useWorkbenchView(threadId)

  const agentSnapshot = useSyncExternalStore(
    agentSession.subscribe,
    agentSession.getSnapshot,
    agentSession.getSnapshot,
  )
  const topNavSlot = useTopNavSlot()

  const [challengeSnapshot, setChallengeSnapshot] = useState<ChallengeSnapshot | null>(null)

  // Bound artifact draft state (owned by studyThreadDraftStore across unmounts/reloads)
  const [recoveringNote, setRecoveringNote] = useState(false)
  const [recoverNoteError, setRecoverNoteError] = useState<string | null>(null)

  const mountedRef = useRef(true)
  const loadSeqRef = useRef(0)

  const activeNoteId =
    bundle?.artifactNoteState.status === 'ready' ? bundle.artifactNoteState.note.id : null
  const activeNoteIdRef = useRef<string | null>(null)

  useEffect(() => {
    activeNoteIdRef.current = activeNoteId
  }, [activeNoteId])

  const draft = useStudyThreadDraft(activeNoteId)
  // 讲解/练习的内容相位来自唯一 store；笔记相位由既有 owner 派生（#189）。
  const paneContent = usePaneContent(threadId)
  const [emptyDraftCoachHint, setEmptyDraftCoachHint] = useState(false)
  /** 划词「记进坑点」之后的确认提示（aria-live），不是持久状态。 */
  const [pitfallNotice, setPitfallNotice] = useState<string | null>(null)
  const draftBodyRef = useRef<HTMLTextAreaElement | null>(null)

  const selectView = useCallback(
    (next: WorkbenchViewId) => {
      workbenchViewStore.setView(threadId, next)
      // 让桥接的「当前中央内容」跟着视图走，AgentDock 的「返回上一处」不会指回
      // 一个用户已经离开的视图。
      threadWorkbenchBridge.switchTab(threadId, centralTabForView(next))
    },
    [threadId],
  )

  // 视图快捷键：⌘1/2/3（Windows/Linux 为 Ctrl+1/2/3）。数字到视图的映射在 store 里。
  useEffect(() => {
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]')) return
      const next = viewFromShortcutEvent(event)
      if (!next) return
      event.preventDefault()
      selectView(next)
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [selectView])

  const appendToNote = useCallback(
    (snippet: string) => {
      if (!bundle || !activeNoteId || !snippet.trim()) return
      const current = draft.body ?? ''
      const nextBody = current.trim() ? `${current.trimEnd()}\n\n${snippet.trim()}` : snippet.trim()
      studyThreadDraftStore.edit(bundle.thread.id, activeNoteId, { body: nextBody })
    },
    [activeNoteId, bundle, draft.body],
  )

  // Task metadata quick edit
  const [editingMeta, setEditingMeta] = useState(false)
  const [metaTitle, setMetaTitle] = useState('')
  const [metaProblem, setMetaProblem] = useState('')
  const [metaNextAction, setMetaNextAction] = useState('')
  const [savingMeta, setSavingMeta] = useState(false)
  const [metaError, setMetaError] = useState<string | null>(null)

  /**
   * One saved answer survives a reload: `bundle.latestSubmission` is the same
   * snapshot the submit receipt returned, so the校验区, the OpenUI card and the
   * HTML export all read the persisted answer instead of an empty state after
   * every refresh. A different saved answer replaces the in-memory one; the same
   * answer keeps the newer in-memory commentary.
   */
  const syncChallengeSnapshot = useCallback((nextBundle: StudyThreadBundle) => {
    if (!nextBundle.latestSubmission) return
    const persisted = snapshotFromSaved(nextBundle.latestSubmission)
    if (!persisted) return
    setChallengeSnapshot((current) =>
      current && current.submission.response.id === persisted.submission.response.id
        ? current
        : persisted,
    )
  }, [])

  const applyLoadedBundle = useCallback(
    (nextBundle: StudyThreadBundle) => {
      if (nextBundle.artifactNoteState.status === 'ready') {
        studyThreadDraftStore.hydrateFromServer(
          nextBundle.thread.id,
          nextBundle.artifactNoteState.note,
        )
        activeNoteIdRef.current = nextBundle.artifactNoteState.note.id
      } else {
        activeNoteIdRef.current = null
      }
      setBundle(nextBundle)
      syncChallengeSnapshot(nextBundle)
      setMetaTitle(nextBundle.thread.title ?? '')
      setMetaProblem(nextBundle.thread.problemStatement)
      setMetaNextAction(nextBundle.thread.nextAction ?? '')
      setRecoverNoteError(null)
    },
    [syncChallengeSnapshot],
  )

  const loadBundle = useCallback(
    async () => {
      if (!threadId) return
      const seq = ++loadSeqRef.current
      setNotFound(false)
      setLoadError(null)
      try {
        const nextBundle = await getStudyThreadBundle(threadId)
        if (!mountedRef.current || seq !== loadSeqRef.current) return
        applyLoadedBundle(nextBundle)
        await agentSession.bindStudyThread({
          studyThreadId: nextBundle.thread.id,
          conversationId: nextBundle.thread.conversationId,
          forceRefresh: true,
        })
      } catch (reason: unknown) {
        if (!mountedRef.current || seq !== loadSeqRef.current) return
        if (isStudyThreadCode(reason, 'RESOURCE_NOT_FOUND')) {
          setNotFound(true)
        } else {
          setLoadError(reason instanceof Error ? reason.message : '读取学习线程失败')
        }
      } finally {
        if (mountedRef.current && seq === loadSeqRef.current) {
          setLoading(false)
        }
      }
    },
    [threadId, applyLoadedBundle],
  )

  useEffect(() => {
    mountedRef.current = true
    const flushActiveNote = () => {
      const noteId = activeNoteIdRef.current
      if (noteId) {
        void studyThreadDraftStore.flushIfDirty(noteId)
      }
    }
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'hidden') {
        flushActiveNote()
      }
    }
    window.addEventListener('pagehide', flushActiveNote)
    window.addEventListener('beforeunload', flushActiveNote)
    document.addEventListener('visibilitychange', handleVisibilityChange)
    return () => {
      mountedRef.current = false
      window.removeEventListener('pagehide', flushActiveNote)
      window.removeEventListener('beforeunload', flushActiveNote)
      document.removeEventListener('visibilitychange', handleVisibilityChange)
      flushActiveNote()
    }
  }, [])

  useEffect(() => {
    let active = true
    if (threadId) {
      const seq = ++loadSeqRef.current
      getStudyThreadBundle(threadId)
        .then(async (nextBundle) => {
          if (!active || !mountedRef.current || seq !== loadSeqRef.current) return
          applyLoadedBundle(nextBundle)
          // 刷新后回到上次视图：视图状态自己从 localStorage 读，这里只处理深链。
          const deepLink = explicitTab
            ? viewForCentralTab(
                explicitTab === 'source' ||
                  explicitTab === 'draft' ||
                  explicitTab === 'challenge' ||
                  explicitTab === 'explainer'
                  ? explicitTab
                  : null,
              )
            : null
          if (deepLink) workbenchViewStore.setView(threadId, deepLink)
          setLoading(false)
          await agentSession.bindStudyThread({
            studyThreadId: nextBundle.thread.id,
            conversationId: nextBundle.thread.conversationId,
            forceRefresh: true,
          })
        })
        .catch((reason: unknown) => {
          if (!active || !mountedRef.current || seq !== loadSeqRef.current) return
          if (isStudyThreadCode(reason, 'RESOURCE_NOT_FOUND')) {
            setNotFound(true)
          } else {
            setLoadError(reason instanceof Error ? reason.message : '读取学习线程失败')
          }
          setLoading(false)
        })
    }
    return () => {
      active = false
    }
  }, [threadId, explicitTab, applyLoadedBundle])

  // 桥接请求（AgentDock / 工作区）翻译成视图；映射只有一份。
  useEffect(() => {
    return threadWorkbenchBridge.subscribe(() => {
      const next = viewForCentralTab(threadWorkbenchBridge.getTabForThread(threadId))
      if (next) workbenchViewStore.setView(threadId, next)
    })
  }, [threadId])

  const flushDraftSave = useCallback((): Promise<number | null> => {
    const noteId = activeNoteIdRef.current
    if (!noteId) return Promise.resolve(null)
    return studyThreadDraftStore.flush(noteId)
  }, [])

  function handleDraftChange(patch: { title?: string; body?: string }) {
    if (!bundle || bundle.artifactNoteState.status !== 'ready' || !activeNoteId) return
    studyThreadDraftStore.edit(bundle.thread.id, activeNoteId, patch)
  }

  const handlePrepareAgentSend = useCallback(async () => {
    if (!bundle) return
    const prevSnapshotRev = agentSession.getSnapshot().context.preview?.thread?.note?.revision ?? null
    const committedRev = await flushDraftSave()
    if (committedRev !== null && committedRev !== prevSnapshotRev) {
      await agentSession.confirmContext()
    }
  }, [bundle, flushDraftSave])

  useEffect(() => {
    const unregister = agentSession.setBeforeSendHook(handlePrepareAgentSend)
    return () => {
      unregister()
    }
  }, [handlePrepareAgentSend])

  const openCheckpointComposer = useCallback(
    (quote: string) => {
      appendToNote(quote)
    },
    [appendToNote],
  )

  const jumpToSourceChunk = useCallback(() => {
    const chunkId = bundle?.sourceState.source?.chunkId
    if (!chunkId) return
    selectView('model')
    requestAnimationFrame(() => {
      document.getElementById(`chunk-${chunkId}`)?.scrollIntoView?.({ block: 'start' })
    })
  }, [bundle, selectView])

  useEffect(() => {
    if (!bundle) return
    threadWorkbenchBridge.setActiveThread({
      threadId: bundle.thread.id,
      title: bundle.thread.title || bundle.thread.problemStatement,
      sourceLabel: sourceSummaryLabel(bundle),
      hasReadySource: bundle.sourceState.status === 'ready',
      challengePromptId:
        bundle.activeChallenge?.state === 'active' ? bundle.activeChallenge.promptId : null,
      challengePromptBody:
        bundle.activeChallenge?.state === 'active' ? bundle.activeChallenge.promptBody : null,
      challengeHintUsed: Boolean(challengeSnapshot?.submission.hintUsed),
      challengeSnapshot,
      onCaptureCheckpoint: openCheckpointComposer,
      onJumpToSourceChunk: jumpToSourceChunk,
    })
  }, [bundle, challengeSnapshot, openCheckpointComposer, jumpToSourceChunk])

  useEffect(() => {
    return () => {
      threadWorkbenchBridge.clearActiveThread(threadId)
    }
  }, [threadId])

  useEffect(() => {
    if (view === 'model' && agentSnapshot.pendingArtifactIds.length > 0) {
      agentSession.markArtifactsViewed()
    }
  }, [view, agentSnapshot.pendingArtifactIds.length])

  async function handleSaveMeta(event: React.FormEvent) {
    event.preventDefault()
    if (!bundle || savingMeta) return
    setSavingMeta(true)
    setMetaError(null)
    try {
      await updateStudyThread(bundle.thread.id, {
        idempotencyKey: nextIdempotencyKey('update-thread'),
        expectedThreadRevision: bundle.thread.revision,
        title: metaTitle.trim() || null,
        problemStatement: metaProblem.trim(),
        nextAction: metaNextAction.trim() || null,
      })
      notifyStudyThreadsChanged()
      setEditingMeta(false)
      await loadBundle()
    } catch (reason: unknown) {
      setMetaError(reason instanceof Error ? reason.message : '更新线程信息失败')
    } finally {
      setSavingMeta(false)
    }
  }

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

  async function handleRecoverMissingNote() {
    if (!bundle || recoveringNote) return
    setRecoveringNote(true)
    setRecoverNoteError(null)
    try {
      const created = await createNote({
        title: bundle.thread.title || bundle.thread.problemStatement.slice(0, 40) || '学习作品草稿',
        bodyMarkdown: '',
        idempotencyKey: nextIdempotencyKey('recover-note'),
      })
      await updateStudyThread(bundle.thread.id, {
        idempotencyKey: nextIdempotencyKey('rebind-note'),
        expectedThreadRevision: bundle.thread.revision,
        noteId: created.note.id,
      })
      await loadBundle()
    } catch (reason: unknown) {
      setRecoverNoteError(reason instanceof Error ? reason.message : '重建并绑定作品笔记失败')
    } finally {
      setRecoveringNote(false)
    }
  }

  async function handleAskCoachAboutDraft() {
    if (!bundle) return
    if (!draft.body.trim()) {
      setEmptyDraftCoachHint(true)
      draftBodyRef.current?.focus()
      return
    }
    setEmptyDraftCoachHint(false)
    openAgentAndFocus()
    if (!(await isModelReadyForCoachSend())) return
    await agentSession.send(
      '请对照我当前已保存的作品草稿，指出最关键的表达漏洞或条件边界问题，并告诉我先改哪一处。',
    )
  }

  async function handleAskCoachAboutExcerpt(payload: { excerpt: string; sourceTitle: string }) {
    openAgentAndFocus()
    if (!(await isModelReadyForCoachSend())) return
    await agentSession.send(
      `请结合资料「${payload.sourceTitle}」解释下面这段内容的核心条件与容易误判的边界：\n\n「${payload.excerpt}」`,
    )
  }

  if (loading && !bundle) {
    return (
      <div className="mx-auto max-w-5xl space-y-4 p-4 sm:p-6">
        <div
          role="status"
          className="rounded-card bg-[var(--panel-bg)] p-6 text-sm text-[var(--muted)]"
        >
          正在读取学习线程…
        </div>
      </div>
    )
  }

  if (notFound) {
    return (
      <div className="mx-auto max-w-2xl space-y-4 p-6">
        <section className={`${SURFACE_SECTION} space-y-3 p-6`}>
          <h1 className="text-lg font-semibold text-[var(--ink)]">找不到这个学习线程</h1>
          <p className="text-sm text-[var(--secondary)]">
            该线程可能尚未创建或已被移除。你可以返回学习线程列表重新开始，或回到概览。
          </p>
          <div className="flex flex-wrap gap-2 pt-1">
            <Button variant="primary" asChild>
              <Link to={THREADS_PATH}>查看学习线程</Link>
            </Button>
            <Button variant="secondary" asChild>
              <Link to="/">返回首页</Link>
            </Button>
          </div>
        </section>
      </div>
    )
  }

  if (loadError || !bundle) {
    return (
      <div className="mx-auto max-w-2xl space-y-4 p-6">
        <section className={`${SURFACE_SECTION} space-y-3 p-6`} role="alert">
          <h1 className="text-lg font-semibold text-[var(--error-text)]">读取学习线程失败</h1>
          <p className="text-sm text-[var(--secondary)]">{loadError ?? '未知错误'}</p>
          <Button type="button" variant="primary" onClick={() => void loadBundle()}>
            重新读取
          </Button>
        </section>
      </div>
    )
  }

  const { thread, artifactNoteState, sourceState, activeChallenge, schedule } = bundle
  const dueDateLabel = formatDueLabel(schedule?.dueAt ?? null)
  const showEmptyDraftCoachHint = emptyDraftCoachHint && !draft.body.trim()
  const learningUnitId = sourceState.source?.learningUnitId ?? null
  const viewSpec = viewSpecOf(view)
  /**
   * 视图 → 内容相位的对应：视图 1 是讲解、2 是练习、3 是笔记。
   * 相位与状态词都来自 `pane-content-state.ts`，这里只是把三份读数按视图排一下。
   */
  const notePhase = deriveNotePanePhase(artifactNoteState, draft)
  // 练习的内容相位由 `ThreadPracticePackPane` 在自己的挂载期读取：没打开过视图 2 时
  // 它还是初始值 `loading`，那时给一个「读取中」是假状态，所以不显示状态词。
  const quizPhaseKnown = view === 'quiz' || paneContent.practice.phase !== 'loading'
  const viewStatuses = {
    model: {
      text: panePhaseLabel('explain', paneContent.explain.phase),
      phase: paneContent.explain.phase,
    },
    ...(quizPhaseKnown
      ? {
          quiz: {
            text: panePhaseLabel('practice', paneContent.practice.phase),
            phase: paneContent.practice.phase,
          },
        }
      : {}),
    pitfall: { text: panePhaseLabel('note', notePhase), phase: notePhase },
  }

  const topbarToolbar = (
    <div className="flex min-w-0 flex-1 items-center justify-between gap-2">
      <div className="flex min-w-0 flex-1 items-center gap-2">
        <h1
          className={`min-w-0 truncate ${WORKBENCH_HEADER_TITLE}`}
          title={`${thread.title || '学习线程'} · rev.${thread.revision}`}
          data-thread-revision={thread.revision}
        >
          {thread.title || '学习线程'}
        </h1>
        {dueDateLabel && (
          <span className="hidden shrink-0 items-center gap-1 rounded-full bg-[var(--surface-soft)] px-2 py-1 text-xs tabular-nums text-[var(--secondary)] sm:inline-flex">
            <Icon icon={Calendar} className="h-5 w-5" />
            {dueDateLabel}
          </span>
        )}
        <ReleaseBadge learningUnitId={learningUnitId} />
        <Button
          type="button"
          variant="secondary"
          aria-expanded={editingMeta}
          className="h-8 min-h-8 shrink-0 gap-1 whitespace-nowrap px-3 text-xs"
          onClick={() => setEditingMeta((prev) => !prev)}
        >
          <Icon icon={SlidersHorizontal} className="h-5 w-5 text-[var(--secondary)]" />
          <span>{editingMeta ? '收起' : '调整任务'}</span>
        </Button>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <WorkbenchViewBar active={view} onSelect={selectView} statuses={viewStatuses} />
        {!topNavSlot && (
          <Button
            type="button"
            variant="ghost"
            className="h-8 min-h-8 shrink-0 whitespace-nowrap px-3 text-xs"
            onClick={() => openAgentAndFocus()}
          >
            <Icon icon={Sparkles} className="h-5 w-5" />
            教练
          </Button>
        )}
      </div>
    </div>
  )

  return (
    <div className="flex h-full min-h-0 w-full flex-col bg-[var(--paper)]">
      {topNavSlot ? createPortal(topbarToolbar, topNavSlot) : null}
      {(!topNavSlot || editingMeta) && (
        <header className="shrink-0 border-b border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 sm:px-4">
          {!topNavSlot ? topbarToolbar : null}

          {editingMeta && (
            <form
              onSubmit={handleSaveMeta}
              className="mt-3 space-y-3 border-t border-[var(--border-soft)] pt-3 text-sm"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <label htmlFor="meta-title" className="block text-xs font-medium text-[var(--secondary)]">
                    线程标题
                  </label>
                  <input
                    id="meta-title"
                    type="text"
                    value={metaTitle}
                    onChange={(event) => setMetaTitle(event.target.value)}
                    className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="meta-next" className="block text-xs font-medium text-[var(--secondary)]">
                    下一步约定
                  </label>
                  <input
                    id="meta-next"
                    type="text"
                    value={metaNextAction}
                    onChange={(event) => setMetaNextAction(event.target.value)}
                    className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  />
                </div>
              </div>
              <div className="space-y-1">
                <label htmlFor="meta-problem" className="block text-xs font-medium text-[var(--secondary)]">
                  核心问题 / 任务目标
                </label>
                <textarea
                  id="meta-problem"
                  rows={2}
                  value={metaProblem}
                  onChange={(event) => setMetaProblem(event.target.value)}
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-2 text-sm focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                />
              </div>
              {metaError && (
                <p role="alert" className="text-xs text-[var(--error-text)]">
                  {metaError}
                </p>
              )}
              <div className="flex justify-end gap-2">
                <Button type="button" variant="ghost" onClick={() => setEditingMeta(false)}>
                  取消
                </Button>
                <Button type="submit" variant="secondary" disabled={savingMeta || !metaProblem.trim()}>
                  {savingMeta ? '保存中…' : '保存线程目标'}
                </Button>
              </div>
            </form>
          )}
        </header>
      )}

      <div
        data-testid="workbench-view-body"
        data-view={view}
        className="flex min-h-0 flex-1 flex-col overflow-y-auto bg-[var(--panel-bg)] p-3 sm:p-4"
      >
        <section aria-label={viewSpec.label} className="flex min-h-full w-full flex-col gap-4">
          {view === 'model' && (
            <>
              {/* 视图 1：建模理解（AI 精讲 + 可交互模型 + 就地看原文） */}
              <SelectionToolbar
                sourceTitle={thread.title}
                onAskCoach={({ quote, anchor }) => {
                  openCoachWith({
                    quote,
                    anchor,
                    sourceTitle: thread.title,
                    sourceRef: sourceState.source,
                  })
                }}
                onSavePitfall={({ quote, anchor }) => {
                  const added = pitfallCandidateStore.propose(thread.id, {
                    quote,
                    anchor,
                    sourceTitle: thread.title,
                    origin: 'selection',
                  })
                  setPitfallNotice(
                    added
                      ? '已加入坑点候选（待确认）：到「3. 坑点笔记」确认或忽略。'
                      : '这段已经记过一次了：到「3. 坑点笔记」确认或忽略。',
                  )
                }}
              >
                <ThreadExplainPane
                  thread={thread}
                  sourceState={sourceState}
                  onBindSource={handleBindSource}
                  onAppendToNote={appendToNote}
                  onExplainExcerpt={(payload) => {
                    void handleAskCoachAboutExcerpt(payload)
                  }}
                />
              </SelectionToolbar>

              {pitfallNotice && (
                <p
                  role="status"
                  data-testid="pitfall-candidate-notice"
                  className="mx-auto w-full max-w-[68ch] border-l-2 border-[var(--primary)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--secondary)]"
                >
                  {pitfallNotice}
                </p>
              )}

              <div
                data-testid="thread-task-overview"
                className="max-w-[68ch] space-y-3 border-t border-[var(--border-soft)] pt-4 text-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-xs font-semibold tracking-wide text-[var(--secondary)]">
                    当前课题目标
                  </h2>
                  <Button
                    type="button"
                    variant="ghost"
                    className="h-8 min-h-0 px-2 text-xs"
                    onClick={() => setEditingMeta(true)}
                  >
                    修改目标
                  </Button>
                </div>
                <p className="text-sm leading-relaxed text-[var(--ink)]">
                  {thread.problemStatement}
                </p>
                {thread.nextAction && (
                  <p className="text-xs leading-relaxed text-[var(--secondary)]">
                    下一步约定：{thread.nextAction}
                  </p>
                )}
              </div>

              {/* 读完这一节之后自然衔接：直接去视图 2 巩固测验。 */}
              <div className="mx-auto flex w-full max-w-[68ch] justify-end border-t border-[var(--border-soft)] pt-3">
                <Button
                  type="button"
                  variant="primary"
                  data-testid="workbench-go-quiz"
                  className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
                  onClick={() => selectView('quiz')}
                >
                  看懂了，测一下这一节 →
                </Button>
              </div>
            </>
          )}

          {view === 'quiz' && (
            <>
              {/* 视图 2：巩固测验（低摩擦结构化题包 + 深度挑战） */}
              <ThreadPracticePackPane
                threadId={thread.id}
                checkpoints={bundle.checkpoints}
                onAppendToNote={appendToNote}
                onSubmitted={() => {
                  void loadBundle()
                }}
              />
              <ThreadChallengeSection
                thread={thread}
                activeChallenge={activeChallenge}
                schedule={schedule}
                isPrimaryFocus={false}
                onFlushDraftSave={flushDraftSave}
                onRefreshBundle={() => loadBundle()}
                snapshot={challengeSnapshot}
                setSnapshot={setChallengeSnapshot}
                onOpenExplainer={() => selectView('model')}
              />
            </>
          )}

          {view === 'pitfall' && (
            <section className="flex min-h-full flex-1 flex-col gap-3" aria-label="作品草稿笔记">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2">
                <div className="flex items-center gap-2">
                  <Icon icon={FileText} className="h-5 w-5 text-[var(--primary)]" />
                  <h2 className="text-base font-semibold text-[var(--ink)]">我的作品草稿</h2>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--muted)]">
                  {artifactNoteState.status === 'ready' && (
                    <>
                      {/* #140：内部版本号只放悬停提示，默认视觉流只给轻量保存状态。 */}
                      <span
                        role="status"
                        aria-live="polite"
                        aria-atomic="true"
                        data-testid="draft-save-status"
                        title={
                          !draft.saving && !draft.dirty && draft.revision
                            ? `已保存 rev.${draft.revision}`
                            : undefined
                        }
                      >
                        {draft.saving
                          ? '保存中…'
                          : draft.dirty
                            ? draft.recoveredFromLocal && !draft.saveError
                              ? '已从本地恢复未保存草稿'
                              : '有未保存更改'
                            : draft.revision
                              ? '已自动保存'
                              : '就绪'}
                      </span>
                      {draft.dirty && !draft.saving && !draft.hasConflict && (
                        <Button
                          type="button"
                          variant="ghost"
                          className="h-8 min-h-0 px-2 text-xs"
                          onClick={() => {
                            void flushDraftSave()
                          }}
                        >
                          立即保存
                        </Button>
                      )}
                      <Button
                        type="button"
                        variant="ghost"
                        className="h-8 min-h-0 px-3 text-xs"
                        onClick={() => {
                          void handleAskCoachAboutDraft()
                        }}
                      >
                        <Icon icon={Sparkles} className="h-5 w-5" />
                        请教练检查这稿
                      </Button>
                    </>
                  )}
                </div>
              </div>

              {artifactNoteState.status === 'ready' ? (
                <div className="flex flex-1 flex-col gap-3">
                  {showEmptyDraftCoachHint && (
                    <p
                      role="status"
                      data-testid="draft-coach-empty-hint"
                      className="border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
                    >
                      草稿正文还是空的：先写下你的核心想法、提纲或卡点，再请教练对照检查。
                    </p>
                  )}
                  <label htmlFor="artifact-note-title" className="sr-only">
                    作品笔记标题
                  </label>
                  <input
                    id="artifact-note-title"
                    type="text"
                    value={draft.title}
                    onChange={(event) => handleDraftChange({ title: event.target.value })}
                    placeholder="草稿标题"
                    className="w-full rounded-control border-0 border-b border-[var(--border-soft)] bg-transparent px-1 py-2 text-base font-semibold text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  />
                  <label htmlFor="artifact-note-body" className="sr-only">
                    作品笔记正文
                  </label>
                  <textarea
                    id="artifact-note-body"
                    ref={draftBodyRef}
                    rows={3}
                    value={draft.body}
                    onChange={(event) => {
                      if (emptyDraftCoachHint && event.target.value.trim()) {
                        setEmptyDraftCoachHint(false)
                      }
                      handleDraftChange({ body: event.target.value })
                    }}
                    placeholder="在这里撰写你的核心稿件、汇报提纲或理解表达…"
                    className="min-h-[88px] w-full resize-y rounded-control border-0 bg-transparent px-1 py-2 text-sm leading-relaxed text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] lg:min-h-[340px] lg:flex-1"
                  />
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
                              onClick={() => {
                                if (activeNoteId) {
                                  void studyThreadDraftStore.saveLocalOverConflict(activeNoteId)
                                }
                              }}
                            >
                              用当前草稿保存为新版本
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              disabled={draft.saving}
                              onClick={() => {
                                if (activeNoteId) {
                                  studyThreadDraftStore.discardLocal(activeNoteId)
                                }
                                void loadBundle()
                              }}
                            >
                              重新载入最新草稿
                            </Button>
                          </>
                        ) : (
                          <>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={draft.saving}
                              onClick={() => {
                                if (activeNoteId) {
                                  void studyThreadDraftStore.retrySave(activeNoteId)
                                }
                              }}
                            >
                              重试保存
                            </Button>
                            {draft.recoveredFromLocal && (
                              <Button
                                type="button"
                                variant="ghost"
                                disabled={draft.saving}
                                onClick={() => {
                                  if (activeNoteId) {
                                    studyThreadDraftStore.discardLocal(activeNoteId)
                                  }
                                }}
                              >
                                放弃本地恢复
                              </Button>
                            )}
                          </>
                        )}
                      </div>
                    </div>
                  )}
                  <div className="mt-auto flex items-center justify-end border-t border-[var(--border-soft)] pt-2 text-xs tabular-nums text-[var(--muted)]">
                    <span>{draft.body.trim().length} 字</span>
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
                      {artifactNoteState.status === 'deleted'
                        ? '绑定的作品笔记已被删除'
                        : '绑定的作品笔记不存在'}
                    </span>
                  </div>
                  <p className="text-xs leading-relaxed">
                    当前学习线程的历史经过与教练对话仍然完好保留；你可以新建一份作品笔记重新绑定到此线程。
                  </p>
                  {recoverNoteError && (
                    <p className="text-xs text-[var(--error-text)]">{recoverNoteError}</p>
                  )}
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={recoveringNote}
                    onClick={() => {
                      void handleRecoverMissingNote()
                    }}
                  >
                    {recoveringNote ? '新建绑定中…' : '新建并绑定作品笔记'}
                  </Button>
                </div>
              )}
            </section>
          )}
        </section>
      </div>
    </div>
  )
}
