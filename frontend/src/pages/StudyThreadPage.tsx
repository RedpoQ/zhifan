import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  AlertCircle,
  BookOpen,
  Bot,
  Calendar,
  Check,
  FileText,
  HelpCircle,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react'

import { useTopNavSlot } from '@/components/layout/TopNavSlotContext'

import { ThreadChallengeSection } from '@/components/study-thread/ThreadChallengeSection'
import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import { ThreadPaneResizer, type ThreadPaneId } from '@/components/study-thread/ThreadPaneResizer'
import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import {
  CARD_TITLE,
  WORKBENCH_HEADER_TITLE,
  WORKBENCH_HEADER_TITLE_DESKTOP,
} from '@/components/ui/typography'
import { agentSession } from '@/lib/agent/session-store'
import {
  getChromeLayout,
  openAgentAndFocus,
  subscribeChromeLayout,
  useChromeLayout,
} from '@/lib/chrome/layout-preferences'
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
  type PaneContentPhase,
} from '@/lib/study-thread/pane-content-state'
import {
  threadWorkbenchBridge,
  useThreadWorkbenchBridge,
  type CentralStageTab,
} from '@/lib/study-thread/thread-workbench-bridge'

function isCentralTab(value: string | null): value is CentralStageTab {
  return value === 'source' || value === 'draft' || value === 'challenge' || value === 'explainer'
}

function resolveDefaultTab(
  nextBundle: StudyThreadBundle,
  explicitTab: string | null,
  savedTab: CentralStageTab | null,
): CentralStageTab {
  if (isCentralTab(explicitTab)) return explicitTab
  if (savedTab) return savedTab
  if (nextBundle.activeChallenge?.state === 'active') return 'challenge'
  const noteEmpty =
    nextBundle.artifactNoteState.status !== 'ready' ||
    !nextBundle.artifactNoteState.note.bodyMarkdown.trim()
  if (nextBundle.sourceState.status === 'ready' && noteEmpty) return 'source'
  return 'draft'
}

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

function useCompactViewport(): boolean {
  const getMatch = () => {
    if (typeof window === 'undefined') return false
    if (typeof window.matchMedia === 'function') {
      return window.matchMedia('(max-width: 1023px)').matches
    }
    return window.innerWidth > 0 && window.innerWidth < 1024
  }
  const [compact, setCompact] = useState(getMatch)

  useEffect(() => {
    if (typeof window === 'undefined') return
    if (typeof window.matchMedia === 'function') {
      const mq = window.matchMedia('(max-width: 1023px)')
      const onChange = () => setCompact(mq.matches)
      onChange()
      mq.addEventListener?.('change', onChange)
      return () => mq.removeEventListener?.('change', onChange)
    }
    const onResize = () => setCompact(window.innerWidth > 0 && window.innerWidth < 1024)
    onResize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  return compact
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

const PANE_WEIGHTS_KEY = 'zhifan.thread.pane-weights:v1'
const COACH_ENTRY_HINT_SEEN_KEY = 'zhifan.thread.coach-entry-hint-seen:v1'
const DEFAULT_PANE_WEIGHTS: Record<ThreadPaneId, number> = { explain: 1, note: 1, practice: 1 }
const DEFAULT_OPEN_PANES: ThreadPaneId[] = ['explain', 'note']

/**
 * 顶部 pane 标签的状态词配色。相位本身与文案归
 * `lib/study-thread/pane-content-state.ts`，这里只决定用哪个 token。
 */
const PANE_STATUS_TONE: Record<PaneContentPhase, string> = {
  idle: 'text-[var(--muted)]',
  loading: 'text-[var(--primary)]',
  generating: 'text-[var(--primary)]',
  ready: 'text-[var(--secondary)]',
  failed: 'text-[var(--error-text)]',
}

/**
 * 标签里的内容状态词（#189）。
 *
 * 可访问名仍是「讲解 / 笔记 / 练习」——状态通过 `aria-describedby` 读出来，
 * 这样「展开与否」（`aria-pressed` / `aria-selected`）和「有没有内容」是两件事。
 */
function PaneStatusText({
  pane,
  phase,
  surface,
}: {
  pane: ThreadPaneId
  phase: PaneContentPhase
  surface: 'toolbar' | 'tabs'
}) {
  return (
    <span
      id={`thread-pane-status-${surface}-${pane}`}
      data-testid={`thread-pane-status-${surface}-${pane}`}
      data-state={phase}
      className={`whitespace-nowrap text-[10px] font-normal leading-tight ${PANE_STATUS_TONE[phase]}`}
    >
      {panePhaseLabel(pane, phase)}
    </span>
  )
}

function readCoachHintSeen(): boolean {
  if (typeof window === 'undefined') return true
  try {
    return window.localStorage.getItem(COACH_ENTRY_HINT_SEEN_KEY) === '1'
  } catch {
    return false
  }
}

function markCoachHintSeen() {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(COACH_ENTRY_HINT_SEEN_KEY, '1')
  } catch {
    // ignore storage failure
  }
}

function readOpenPanes(threadId: string): ThreadPaneId[] {
  if (!threadId) return [...DEFAULT_OPEN_PANES]
  try {
    const raw = localStorage.getItem(`zhifan.thread.open-panes:${threadId}`)
    if (!raw) return [...DEFAULT_OPEN_PANES]
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return [...DEFAULT_OPEN_PANES]
    const valid = parsed.filter(
      (id): id is ThreadPaneId => id === 'explain' || id === 'note' || id === 'practice',
    )
    return valid.length > 0 ? valid : [...DEFAULT_OPEN_PANES]
  } catch {
    return [...DEFAULT_OPEN_PANES]
  }
}

function writeOpenPanes(threadId: string, panes: ThreadPaneId[]) {
  if (!threadId) return
  try {
    localStorage.setItem(`zhifan.thread.open-panes:${threadId}`, JSON.stringify(panes))
  } catch {
    // ignore storage failure
  }
}

function readPaneWeights(): Record<ThreadPaneId, number> {
  try {
    const raw = localStorage.getItem(PANE_WEIGHTS_KEY)
    if (!raw) return { ...DEFAULT_PANE_WEIGHTS }
    const parsed = JSON.parse(raw) as Partial<Record<ThreadPaneId, number>>
    return {
      explain: typeof parsed.explain === 'number' && parsed.explain >= 0.35 && parsed.explain <= 3 ? parsed.explain : 1,
      note: typeof parsed.note === 'number' && parsed.note >= 0.35 && parsed.note <= 3 ? parsed.note : 1,
      practice: typeof parsed.practice === 'number' && parsed.practice >= 0.35 && parsed.practice <= 3 ? parsed.practice : 1,
    }
  } catch {
    return { ...DEFAULT_PANE_WEIGHTS }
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

  const bridge = useThreadWorkbenchBridge()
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
  const isCompactViewport = useCompactViewport()
  const { agentOpen } = useChromeLayout()
  const [coachHintDismissed, setCoachHintDismissed] = useState<boolean>(
    () => readCoachHintSeen() || getChromeLayout().agentOpen,
  )
  const showCoachHint = !coachHintDismissed && !agentOpen
  const [openPanes, setOpenPanes] = useState<ThreadPaneId[]>(() => readOpenPanes(threadId))
  const [activeCompactPane, setActiveCompactPane] = useState<ThreadPaneId>(() => openPanes[0] ?? 'explain')
  const [emptyDraftCoachHint, setEmptyDraftCoachHint] = useState(false)
  const draftBodyRef = useRef<HTMLTextAreaElement | null>(null)

  useEffect(() => {
    if (!bundle || !showCoachHint) return
    markCoachHintSeen()
  }, [bundle, showCoachHint])

  useEffect(() => {
    return subscribeChromeLayout(() => {
      if (getChromeLayout().agentOpen) {
        markCoachHintSeen()
        setCoachHintDismissed(true)
      }
    })
  }, [])

  function handleDismissCoachHint() {
    markCoachHintSeen()
    setCoachHintDismissed(true)
  }

  useEffect(() => {
    const el = draftBodyRef.current
    if (!el) return
    if (!isCompactViewport) {
      el.style.height = ''
      return
    }
    el.style.height = 'auto'
    if (el.scrollHeight > 0) {
      el.style.height = `${Math.min(el.scrollHeight, 480)}px`
    }
  }, [draft.body, activeCompactPane, isCompactViewport, openPanes])
  const [paneWeights, setPaneWeights] = useState<Record<ThreadPaneId, number>>(readPaneWeights)
  const paneWeightsRef = useRef<Record<ThreadPaneId, number>>(paneWeights)
  const panesContainerRef = useRef<HTMLDivElement | null>(null)
  const paneRefs = useRef<Record<ThreadPaneId, HTMLElement | null>>({
    explain: null,
    note: null,
    practice: null,
  })

  function applyPaneFlexWeights(next: Record<ThreadPaneId, number>) {
    paneWeightsRef.current = next
    for (const id of ['explain', 'note', 'practice'] as const) {
      const el = paneRefs.current[id]
      if (el) el.style.flex = `${next[id]} 1 0%`
    }
  }

  function handlePaneResizePreview(left: ThreadPaneId, right: ThreadPaneId, deltaPx: number) {
    const containerWidth = panesContainerRef.current?.clientWidth || 1000
    const visibleSum = openPanes.reduce((sum, id) => sum + paneWeightsRef.current[id], 0) || 1
    const deltaWeight = (deltaPx / containerWidth) * visibleSum
    const totalPair = paneWeightsRef.current[left] + paneWeightsRef.current[right]
    const nextLeft = Math.max(0.35, Math.min(totalPair - 0.35, paneWeightsRef.current[left] + deltaWeight))
    const nextRight = Math.max(0.35, totalPair - nextLeft)
    applyPaneFlexWeights({
      ...paneWeightsRef.current,
      [left]: nextLeft,
      [right]: nextRight,
    })
  }

  function handlePaneResizeCommit() {
    const committed = { ...paneWeightsRef.current }
    setPaneWeights(committed)
    try {
      localStorage.setItem(PANE_WEIGHTS_KEY, JSON.stringify(committed))
    } catch {
      // ignore storage failure
    }
  }

  function handlePaneResizeStep(left: ThreadPaneId, right: ThreadPaneId, direction: -1 | 1) {
    const totalPair = paneWeightsRef.current[left] + paneWeightsRef.current[right]
    const nextLeft = Math.max(0.35, Math.min(totalPair - 0.35, paneWeightsRef.current[left] + direction * 0.15))
    const next = {
      ...paneWeightsRef.current,
      [left]: nextLeft,
      [right]: Math.max(0.35, totalPair - nextLeft),
    }
    applyPaneFlexWeights(next)
    setPaneWeights(next)
    try {
      localStorage.setItem(PANE_WEIGHTS_KEY, JSON.stringify(next))
    } catch {
      // ignore
    }
  }

  function handlePaneResizeReset() {
    const reset = { ...DEFAULT_PANE_WEIGHTS }
    applyPaneFlexWeights(reset)
    setPaneWeights(reset)
    try {
      localStorage.setItem(PANE_WEIGHTS_KEY, JSON.stringify(reset))
    } catch {
      // ignore
    }
  }

  function togglePane(pane: 'explain' | 'note' | 'practice') {
    setOpenPanes((prev) => {
      let next: ThreadPaneId[]
      if (prev.includes(pane)) {
        if (prev.length === 1) return prev
        next = prev.filter((p) => p !== pane)
      } else {
        const order: ThreadPaneId[] = ['explain', 'note', 'practice']
        next = order.filter((item) => item === pane || prev.includes(item))
      }
      writeOpenPanes(threadId, next)
      return next
    })
  }

  const appendToNote = useCallback(
    (snippet: string) => {
      if (!bundle || !activeNoteId || !snippet.trim()) return
      const current = draft.body ?? ''
      const nextBody = current.trim() ? `${current.trimEnd()}\n\n${snippet.trim()}` : snippet.trim()
      studyThreadDraftStore.edit(bundle.thread.id, activeNoteId, { body: nextBody })
      setOpenPanes((prev) => (prev.includes('note') ? prev : [...prev, 'note']))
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
          const initialTab = resolveDefaultTab(
            nextBundle,
            explicitTab,
            threadWorkbenchBridge.getTabForThread(nextBundle.thread.id),
          )
          threadWorkbenchBridge.switchTab(nextBundle.thread.id, initialTab)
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

  useEffect(() => {
    if (!explicitTab || !isCentralTab(explicitTab) || !threadId) return
    threadWorkbenchBridge.switchTab(threadId, explicitTab)
  }, [explicitTab, threadId])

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
    requestAnimationFrame(() => {
      document.getElementById(`chunk-${chunkId}`)?.scrollIntoView?.({ block: 'start' })
    })
  }, [bundle])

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

  const activeTab: CentralStageTab =
    bridge.activeTabByThread[threadId] ??
    (bundle
      ? resolveDefaultTab(bundle, explicitTab, null)
      : 'draft')

  useEffect(() => {
    if (activeTab === 'explainer' && agentSnapshot.pendingArtifactIds.length > 0) {
      agentSession.markArtifactsViewed()
    }
  }, [activeTab, agentSnapshot.pendingArtifactIds.length])

  useEffect(() => {
    return threadWorkbenchBridge.subscribe(() => {
      const bridged = threadWorkbenchBridge.getTabForThread(threadId)
      if (bridged === 'explainer') {
        setActiveCompactPane('explain')
        setOpenPanes((prev) => {
          if (prev.includes('explain')) return prev
          const next: ThreadPaneId[] = ['explain', ...prev]
          writeOpenPanes(threadId, next)
          return next
        })
      } else if (bridged === 'challenge') {
        setActiveCompactPane('practice')
        setOpenPanes((prev) => {
          if (prev.includes('practice')) return prev
          const next: ThreadPaneId[] = [...prev, 'practice']
          writeOpenPanes(threadId, next)
          return next
        })
      }
    })
  }, [threadId])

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
          className="rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-6 text-sm text-[var(--muted)]"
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
  const panePhases: Record<ThreadPaneId, PaneContentPhase> = {
    explain: paneContent.explain.phase,
    note: deriveNotePanePhase(artifactNoteState, draft),
    practice: paneContent.practice.phase,
  }
  const dueDateLabel = formatDueLabel(schedule?.dueAt ?? null)
  const showEmptyDraftCoachHint = emptyDraftCoachHint && !draft.body.trim()
  const isPaneVisible = (pane: ThreadPaneId) =>
    isCompactViewport ? activeCompactPane === pane : openPanes.includes(pane)

  const paneOptions = [
    { id: 'explain', label: '讲解', icon: BookOpen },
    { id: 'note', label: '笔记', icon: FileText },
    { id: 'practice', label: '练习', icon: HelpCircle },
  ] as const

  const topbarToolbar = isCompactViewport ? (
    <div
      className="flex min-w-0 flex-1 items-center gap-1.5"
      data-testid="thread-topbar-compact"
      data-thread-revision={thread.revision}
    >
      <h1
        className={`min-w-0 flex-1 truncate ${WORKBENCH_HEADER_TITLE}`}
        title={`${thread.title || '学习线程'} · rev.${thread.revision}`}
      >
        {thread.title || '学习线程'}
      </h1>
    </div>
  ) : (
    <div className="flex min-w-0 flex-1 items-center justify-between gap-2">
      <div className="flex min-w-0 flex-1 items-center gap-2" data-thread-revision={thread.revision}>
        <h1
          className={`truncate ${WORKBENCH_HEADER_TITLE_DESKTOP}`}
          title={`${thread.title || '学习线程'} · rev.${thread.revision}`}
        >
          {thread.title || '学习线程'}
        </h1>
        {dueDateLabel && (
          <span className="hidden shrink-0 items-center gap-1 rounded-full bg-[var(--surface-soft)] px-2 py-0.5 text-xs tabular-nums text-[var(--secondary)] sm:inline-flex">
            <Calendar className="h-3 w-3" />
            {dueDateLabel}
          </span>
        )}
        <Button
          type="button"
          variant="secondary"
          aria-expanded={editingMeta}
          className="h-8 min-h-8 shrink-0 gap-1.5 whitespace-nowrap px-2.5 text-xs sm:px-3"
          onClick={() => setEditingMeta((prev) => !prev)}
        >
          <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--secondary)]" aria-hidden="true" />
          <span>{editingMeta ? '收起' : '调整任务/下一步'}</span>
        </Button>
      </div>

      <div className="flex shrink-0 items-center gap-1.5">
        <div className="flex items-center gap-1 rounded-control bg-[var(--surface-soft)] p-0.5" role="group" aria-label="学习视图分栏切换">
          {paneOptions.map((pane) => {
            const Icon = pane.icon
            const active = openPanes.includes(pane.id)
            return (
              <Button
                key={pane.id}
                type="button"
                aria-pressed={active}
                aria-label={pane.label}
                aria-describedby={`thread-pane-status-toolbar-${pane.id}`}
                variant={active ? 'secondary' : 'ghost'}
                className="h-8 min-h-8 shrink-0 whitespace-nowrap px-3 text-xs"
                onClick={() => togglePane(pane.id)}
              >
                {active ? (
                  <Check className="h-3 w-3 text-[var(--primary)]" aria-hidden="true" />
                ) : (
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>{pane.label}</span>
                <PaneStatusText
                  pane={pane.id}
                  phase={panePhases[pane.id]}
                  surface="toolbar"
                />
              </Button>
            )
          })}
        </div>

        {!topNavSlot && (
          <Button
            type="button"
            variant="ghost"
            className="h-8 min-h-8 shrink-0 whitespace-nowrap px-3 text-xs"
            onClick={() => openAgentAndFocus()}
          >
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            教练
          </Button>
        )}
      </div>
    </div>
  )

  return (
    <div className="flex h-full min-h-0 w-full flex-col bg-[var(--paper)]">
      {topNavSlot ? createPortal(topbarToolbar, topNavSlot) : null}
      {(!topNavSlot || editingMeta || isCompactViewport) && (
        <header className="shrink-0 border-b border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 sm:px-4">
          {!topNavSlot ? topbarToolbar : null}

          {isCompactViewport && (
            <div
              data-testid="thread-compact-controls"
              className={`flex items-center justify-between gap-2 ${!topNavSlot ? 'mt-2 border-t border-[var(--border-soft)] pt-2' : ''}`}
            >
              <div
                className="flex min-w-0 items-center gap-1 rounded-control bg-[var(--surface-soft)] p-0.5"
                role="tablist"
                aria-label="学习视图切换"
              >
                {paneOptions.map((pane) => {
                  const Icon = pane.icon
                  const selected = activeCompactPane === pane.id
                  return (
                    <Button
                      key={pane.id}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      aria-label={pane.label}
                      aria-describedby={`thread-pane-status-tabs-${pane.id}`}
                      variant={selected ? 'secondary' : 'ghost'}
                      className="min-h-11 shrink-0 whitespace-nowrap px-2.5 text-xs"
                      onClick={() => setActiveCompactPane(pane.id)}
                    >
                      {/* 窄屏宽度不变：状态词换行放在标签下方，而不是追加在右侧。 */}
                      <span className="flex flex-col items-center gap-0.5 leading-tight">
                        <span className="flex items-center gap-1">
                          <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{pane.label}</span>
                        </span>
                        <PaneStatusText
                          pane={pane.id}
                          phase={panePhases[pane.id]}
                          surface="tabs"
                        />
                      </span>
                    </Button>
                  )
                })}
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <Button
                  type="button"
                  variant="secondary"
                  className="min-h-11 shrink-0 gap-1.5 whitespace-nowrap px-2.5 text-xs"
                  aria-expanded={editingMeta}
                  onClick={() => setEditingMeta((prev) => !prev)}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--secondary)]" aria-hidden="true" />
                  <span>{editingMeta ? '收起' : '调整任务'}</span>
                </Button>
                {!topNavSlot && (
                  <Button
                    type="button"
                    variant="ghost"
                    className="min-h-11 shrink-0 whitespace-nowrap px-2.5 text-xs"
                    onClick={() => openAgentAndFocus()}
                  >
                    <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                    教练
                  </Button>
                )}
              </div>
            </div>
          )}

          {editingMeta && (
          <form onSubmit={handleSaveMeta} className="mt-2.5 space-y-3 border-t border-[var(--border-soft)] pt-3 text-sm">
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
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2.5 py-1.5 text-sm"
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
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2.5 py-1.5 text-sm"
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
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-2 text-sm"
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

      {showCoachHint && (
        <div
          role="note"
          aria-label="教练入口提示"
          data-testid="coach-entry-hint"
          className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--brand-border)] bg-[var(--brand-blue-soft)] px-3 py-1.5 text-xs text-[var(--ink)] sm:gap-3 sm:px-4 md:py-2"
        >
          <div className="flex min-w-0 items-center gap-2">
            <Bot aria-hidden="true" className="h-4 w-4 shrink-0 text-[var(--primary)]" />
            <p className="min-w-0 leading-relaxed text-[var(--ink)]">
              需要查漏草稿、追问概念或整理要点时，可随时点右上角「教练」展开辅助面板。
            </p>
          </div>
          <Button
            type="button"
            variant="ghost"
            aria-label="知道了，关闭教练入口提示"
            onClick={handleDismissCoachHint}
            className="min-h-11 shrink-0 gap-1 whitespace-nowrap px-2 text-xs text-[var(--primary)] hover:bg-[var(--primary-fixed)]/70 md:h-8 md:min-h-8"
          >
            <span>知道了</span>
            <X aria-hidden="true" className="h-3.5 w-3.5" />
          </Button>
        </div>
      )}

      <div
        ref={panesContainerRef}
        className={
          isCompactViewport
            ? 'flex min-h-0 flex-1 flex-col overflow-hidden'
            : 'flex min-h-0 flex-1 flex-col divide-y divide-[var(--border)] overflow-x-auto overflow-y-hidden lg:flex-row lg:divide-y-0'
        }
      >
        {/* Pane 1: 讲解 (AI 精讲 + 可交互模拟 + 就地看原文) */}
        <section
          ref={(el) => {
            paneRefs.current.explain = el
          }}
          aria-label="讲解"
          hidden={!isPaneVisible('explain')}
          style={isPaneVisible('explain') && !isCompactViewport ? { flex: `${paneWeights.explain} 1 0%` } : undefined}
          className={
            !isPaneVisible('explain')
              ? 'hidden'
              : isCompactViewport
                ? 'flex min-h-0 min-w-0 flex-1 flex-col gap-4 overflow-y-auto bg-[var(--panel-bg)] p-3'
                : 'flex min-h-0 min-w-0 flex-col gap-4 overflow-y-auto bg-[var(--panel-bg)] p-3 lg:min-w-[260px] xl:p-5'
          }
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

          <div
            data-testid="thread-task-overview"
            className={`${SURFACE_BLOCK} space-y-3 p-4 text-sm`}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-xs font-semibold tracking-wide text-[var(--secondary)]">
                当前课题目标
              </h2>
              <Button
                type="button"
                variant="ghost"
                className="h-7 min-h-0 px-2 text-xs"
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
            {sourceState.status === 'none' && (
              <div className="space-y-2 border-t border-[var(--border-soft)] pt-2.5">
                <p className="text-xs font-medium text-[var(--secondary)]">
                  没有绑定资料时，也可以按这三步推进：
                </p>
                <ol className="list-inside list-decimal space-y-1 text-xs leading-relaxed text-[var(--secondary)]">
                  <li>点上方「生成本节讲解」，先梳理核心概念与边界框架</li>
                  <li>在右侧作品草稿写下自己的解释，再请教练对照查漏</li>
                  <li>打开练习分栏，用检验题确认是否真正掌握</li>
                </ol>
                {(isCompactViewport || !openPanes.includes('practice')) && (
                  <div className="pt-0.5">
                    <Button
                      type="button"
                      variant="secondary"
                      className="h-8 min-h-0 px-2.5 text-xs"
                      onClick={() => {
                        if (isCompactViewport) {
                          setActiveCompactPane('practice')
                        } else if (!openPanes.includes('practice')) {
                          togglePane('practice')
                        }
                      }}
                    >
                      展开练习分栏
                    </Button>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>

        {!isCompactViewport && openPanes.includes('explain') && (openPanes.includes('note') || openPanes.includes('practice')) && (
          <ThreadPaneResizer
            leftPane="explain"
            rightPane={openPanes.includes('note') ? 'note' : 'practice'}
            onPreview={handlePaneResizePreview}
            onCommit={handlePaneResizeCommit}
            onStep={handlePaneResizeStep}
            onReset={handlePaneResizeReset}
          />
        )}

        {/* Pane 2: 笔记 (单章节统一笔记) */}
        <div
          ref={(el) => {
            paneRefs.current.note = el
          }}
          aria-label="笔记"
          hidden={!isPaneVisible('note')}
          style={isPaneVisible('note') && !isCompactViewport ? { flex: `${paneWeights.note} 1 0%` } : undefined}
          className={
            !isPaneVisible('note')
              ? 'hidden'
              : isCompactViewport
                ? 'flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto bg-[var(--paper)] p-3'
                : 'flex min-h-0 min-w-0 flex-col overflow-y-auto bg-[var(--paper)] p-3 lg:min-w-[260px] xl:p-5'
          }
        >
        <section className="flex min-h-full flex-1 flex-col gap-3" aria-label="作品草稿笔记">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-[var(--primary)]" />
              <h2 className={CARD_TITLE}>我的作品草稿</h2>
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
                      onClick={() => {
                        void flushDraftSave()
                      }}
                    >
                      立即保存
                    </Button>
                  )}
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => {
                      void handleAskCoachAboutDraft()
                    }}
                  >
                    <Sparkles className="mr-1.5 h-3.5 w-3.5" />
                    请教练检查这稿
                  </Button>
                </>
              )}
            </div>
          </div>

          {artifactNoteState.status === 'ready' ? (
            <div className="flex flex-1 flex-col gap-2.5 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-3 sm:p-4">
              {showEmptyDraftCoachHint && (
                <p
                  role="status"
                  data-testid="draft-coach-empty-hint"
                  className="rounded-control border border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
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
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 py-1.5 text-sm font-medium text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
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
                placeholder="在这里撰写你的核心稿件、汇报提纲或理解表达，教练和检验都会基于这里已经保存的最新版本…"
                className="min-h-[88px] max-h-[480px] w-full resize-y overflow-y-auto rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-3 text-sm leading-relaxed text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] lg:min-h-[340px] lg:max-h-none lg:flex-1"
              />
              {draft.localFallbackError && (
                <p
                  role="status"
                  className="rounded-control border border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
                >
                  {draft.localFallbackError}
                </p>
              )}
              {draft.saveError && (
                <div
                  role="alert"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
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
              <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-soft)] pt-2 text-xs text-[var(--muted)]">
                <span>{draft.body.trim().length} 字</span>
                <span>写完关键思路后，可点右上角「请教练检查这稿」</span>
              </div>
            </div>
          ) : (
            <div
              role="alert"
              className="space-y-2.5 rounded-control border border-[var(--warning-border)] bg-[var(--warning-bg)] p-3.5 text-sm text-[var(--warning-text)]"
            >
              <div className="flex items-center gap-2 font-medium">
                <AlertCircle className="h-4 w-4 shrink-0" />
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

        </div>

        {!isCompactViewport && openPanes.includes('note') && openPanes.includes('practice') && (
          <ThreadPaneResizer
            leftPane="note"
            rightPane="practice"
            onPreview={handlePaneResizePreview}
            onCommit={handlePaneResizeCommit}
            onStep={handlePaneResizeStep}
            onReset={handlePaneResizeReset}
          />
        )}

        {/* Pane 3: 练习 (低摩擦结构化题包 + 深度挑战) */}
        <section
          ref={(el) => {
            paneRefs.current.practice = el
          }}
          aria-label="练习"
          hidden={!isPaneVisible('practice')}
          style={isPaneVisible('practice') && !isCompactViewport ? { flex: `${paneWeights.practice} 1 0%` } : undefined}
          className={
            !isPaneVisible('practice')
              ? 'hidden'
              : isCompactViewport
                ? 'min-h-0 min-w-0 flex-1 space-y-4 overflow-y-auto bg-[var(--panel-bg)] p-3'
                : 'min-h-0 min-w-0 space-y-4 overflow-y-auto bg-[var(--panel-bg)] p-3 lg:min-w-[260px] xl:p-5'
          }
        >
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
            onOpenExplainer={() => {
              setActiveCompactPane('explain')
              setOpenPanes((prev) => (prev.includes('explain') ? prev : ['explain', ...prev]))
            }}
          />
        </section>
      </div>
    </div>
  )
}
