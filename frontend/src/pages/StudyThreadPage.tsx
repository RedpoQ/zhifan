import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { ArrowRight, Calendar, Cpu, GitBranch, SlidersHorizontal } from 'lucide-react'

import { useTopNavSlot } from '@/components/layout/TopNavSlotContext'

import { ModelGuidance } from '@/components/model/ModelGuidance'
import { ReleaseBadge } from '@/components/study-thread/ReleaseBadge'
import { SelectionToolbar } from '@/components/study-thread/SelectionToolbar'
import {
  ThreadPitfallNotesPane,
  type PitfallReviewAvailability,
} from '@/components/study-thread/ThreadPitfallNotesPane'
import { ThreadChallengeSection } from '@/components/study-thread/ThreadChallengeSection'
import { ThreadContinuitySection } from '@/components/study-thread/ThreadContinuitySection'
import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import { ThreadObjectiveSection } from '@/components/study-thread/ThreadObjectiveSection'
import type { SourceJump } from '@/components/study-thread/ThreadSourcePane'
import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import { WorkbenchViewBar } from '@/components/study-thread/WorkbenchViewBar'
import { KnowledgeMapDialog } from '@/components/study-thread/knowledge-map/KnowledgeMapDialog'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { WORKBENCH_HEADER_TITLE } from '@/components/ui/typography'
import { agentSession } from '@/lib/agent/session-store'
import { agentReadiness, isAgentSendable } from '@/lib/agent-status'
import { openAgentAndFocus } from '@/lib/chrome/layout-preferences'
import { getAgentCapability } from '@/lib/clients/agent'
import { createNote } from '@/lib/clients/notes'
import {
  DEFAULT_SHELL_THREAD_LIMIT,
  getStudyThreadBundle,
  invalidateStudyThreadBootstrap,
  getStudyThreadEntryExtras,
  isStudyThreadCode,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
  reuseStudyThreadBootstrap,
  updateStudyThread,
  type StudyThreadBootstrap,
  type StudyThreadBundle,
  type StudyThreadSourceRef,
} from '@/lib/clients/study-threads'
import { releaseEntryReads } from '@/lib/clients/thread-read-seed'
import { StudyThreadBootstrapContext } from '@/lib/study-thread/bootstrap-context'
import {
  StudyThreadEntryExtrasContext,
  type StudyThreadEntryExtrasState,
} from '@/lib/study-thread/entry-extras-context'
import { THREADS_PATH, studyThreadMapPath, studyThreadPath } from '@/lib/routes'
import { useModelReadiness } from '@/lib/use-model-readiness'
import {
  snapshotFromSaved,
  visibleChallengeSnapshot,
  type ChallengeSnapshot,
} from '@/lib/study-thread/challenge-snapshot'
import {
  studyThreadDraftStore,
  useStudyThreadDraft,
} from '@/lib/study-thread/draft-persistence'
import {
  deriveNotePanePhase,
  explainerReadFailureReason,
  paneContentStore,
  panePhaseLabel,
  usePaneContent,
  type PaneContentPhase,
} from '@/lib/study-thread/pane-content-state'
import {
  threadWorkbenchBridge,
  type CentralPracticeRequest,
} from '@/lib/study-thread/thread-workbench-bridge'
import { recordReviewPrompt } from '@/lib/clients/review'
import { pitfallReviewDedupeKey } from '@/lib/review/review-facts'
import { openCoachWith } from '@/lib/study-thread/coach-quote'
import {
  pitfallCandidateStore,
  usePitfallCandidates,
} from '@/lib/study-thread/pitfall-candidates'
import {
  appendPitfallEntry,
  noteQuizPrompt,
  removePitfallEntry,
} from '@/lib/study-thread/pitfall-notes'
import {
  appendPracticePitfallToNote,
  practiceNoteSyncFromDraft,
} from '@/lib/study-thread/practice-note-sync'
import { notifyUnitReleaseChanged } from '@/lib/study-thread/release-badge'
import { useOperationGate } from '@/lib/single-flight'
import type { PitfallAnchor } from '@/lib/study-thread/selection'
import { isThreadSourceReady } from '@/lib/study-thread/thread-source-state'
import { useExplainerCache } from '@/lib/study-thread/use-explainer-cache'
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

/**
 * #782：线程自己的讲解是否已成为普通练习目标。
 *
 * `explainerState` 缺省（旧后端、旧 fixture）按「没有讲解」处理：那时仍然只有
 * 资料单元或已密封能力目标这两条练习路径。
 */
function hasExplainerPracticeTarget(bundle: StudyThreadBundle): boolean {
  return bundle.explainerState?.status === 'ready'
}

function sourceSummaryLabel(bundle: StudyThreadBundle): string | null {
  const src = bundle.sourceState.source
  if (!src) return null
  return src.chunkId ? `已定位段落` : '已绑定资料'
}

/**
 * 「加入复查」在这一份 bundle 下能不能直接执行。
 *
 * 线程的 `reviewSessionId` 只在启动挑战时由后端写入（`study_thread_challenge.py`
 * 的 `_ensure_review_session`），所以没有会话时的可达下一步是线程内「巩固测验」：
 * 打开「换题 / 进阶检验」开始一次挑战。资料单元仍有效时优先走本单元标准题，
 * 没有绑定单元或没有可用标准题时走手动出题；自由课题只能手动出题。资料失效时
 * 只说明限制，不给出任何链接或无法执行的指引。
 */
function pitfallReviewAvailabilityOf(bundle: StudyThreadBundle): PitfallReviewAvailability {
  if (bundle.thread.reviewSessionId) return { status: 'available' }
  const { sourceState } = bundle
  const source = sourceState.source
  if (
    sourceState.status === 'ready' &&
    source &&
    source.documentId &&
    source.learningUnitId
  ) {
    const boundUnitLabel = `绑定资料 ${source.documentId} · 学习单元 ${source.learningUnitId}`
    const steps = bundle.thread.sourceRef?.learningUnitId
      ? '请切到「2. 巩固测验」，展开「换题 / 进阶检验」，点「用本单元标准题检验」选一道本单元的题开始（没有可绑定标准题时，点「手动出题继续」写题面并启动）'
      : '请切到「2. 巩固测验」，展开「换题 / 进阶检验」，点「手动出题继续」写题面并启动'
    return {
      status: 'unavailable',
      reason: `这次学习还没有关联复习会话（${boundUnitLabel}）。${steps}；开始一次挑战后本线程会关联复查会话，再回到「3. 坑点笔记」加入这条坑点。笔记会保留。`,
      guide: { target: 'quiz', label: '去「2. 巩固测验」开始一次挑战' },
    }
  }
  if (sourceState.status === 'missing' || sourceState.status === 'unlocatable') {
    return {
      status: 'unavailable',
      reason:
        sourceState.status === 'missing'
          ? '这次学习还没有关联复习会话，而且原资料已缺失，暂时不能从这里开始复习；笔记会保留。'
          : '这次学习还没有关联复习会话，而且原文段落定位已失效，暂时不能从这里开始复习；笔记会保留。',
    }
  }
  return {
    status: 'unavailable',
    reason:
      '这是自由课题，还没有关联复习会话，所以暂时不能直接加入复查。请切到「2. 巩固测验」，展开「换题 / 进阶检验」，点「手动出题继续」写题面并启动；开始一次挑战后本线程会关联复查会话，再回到「3. 坑点笔记」加入这条坑点。笔记会保留，不会自动创建会话或排期。',
    guide: { target: 'quiz', label: '去「2. 巩固测验」开始一次挑战' },
  }
}

/**
 * 能不能替用户把这句话发出去。判据只在 `lib/agent-status.ts`（D-30）：
 * 本页不重新组合 `runtime_ready` / `profile_ready` / `credential_configured`，
 * 否则服务端已判定发不出去时，这里会替用户发一条注定被拒的请求。
 * 读不到能力事实时不挡路：面板会重读并把真实原因说给人听。
 */
async function isModelReadyForCoachSend(): Promise<boolean> {
  try {
    return isAgentSendable(agentReadiness(await getAgentCapability()))
  } catch {
    return true
  }
}

export function StudyThreadPage() {
  const { threadId = '' } = useParams<{ threadId: string }>()
  return <StudyThreadWorkspace key={threadId} threadId={threadId} />
}

/**
 * URL 的 `?tab=` → 中央视图。只认识四种深链取值；其余一律按「没写」处理，
 * 不抛错、也不参与数据拉取依赖。
 */
function deepLinkViewOf(tab: string | null): WorkbenchViewId | null {
  switch (tab) {
    case 'source':
    case 'explainer':
    case 'challenge':
    case 'draft':
      return viewForCentralTab(tab)
    default:
      return null
  }
}

function StudyThreadWorkspace({ threadId }: { threadId: string }) {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const [mapOpen, setMapOpen] = useState(false)
  const closeMap = useCallback(() => setMapOpen(false), [])
  const openThreadFromMap = useCallback((id: string) => navigate(studyThreadPath(id)), [navigate])
  const explicitTab = searchParams.get('tab')
  /**
   * 能力目标版本的身份：URL 的 `objective` 参数优先（刷新、分享、显式旧版本回读都靠它），
   * URL 没写时用线程服务端保存的指针（#153）。不存 localStorage 副本，也不猜
   * 「最后一个全局版本」或按标题匹配。
   */
  const urlObjectiveVersionId = searchParams.get('objective')
  /** 「换一个能力目标」只在本屏生效：线程保存的指针不动，刷新后仍回到它。 */
  const [objectiveDismissed, setObjectiveDismissed] = useState(false)
  const setObjectiveVersionId = useCallback(
    (next: string | null) => {
      // 清空 URL 参数 = 用户当场要换一个目标，不是删掉线程保存的那个版本。
      setObjectiveDismissed(next === null)
      setSearchParams(
        (current) => {
          const params = new URLSearchParams(current)
          if (next) params.set('objective', next)
          else params.delete('objective')
          return params
        },
        { replace: true },
      )
    },
    [setSearchParams],
  )

  const [bundle, setBundle] = useState<StudyThreadBundle | null>(null)
  const [bootstrap, setBootstrap] = useState<StudyThreadBootstrap | null>(null)
  const [entryExtras, setEntryExtras] = useState<StudyThreadEntryExtrasState>({
    extras: null,
    pending: true,
  })
  const [loading, setLoading] = useState(true)
  const [notFound, setNotFound] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const savedObjectiveVersionId = bundle?.thread.objectiveVersionId ?? null
  const objectiveVersionId =
    urlObjectiveVersionId ?? (objectiveDismissed ? null : savedObjectiveVersionId)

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
  const shownChallengeSnapshot = visibleChallengeSnapshot(challengeSnapshot, bundle?.activeChallenge ?? null)
  const [practiceRequest, setPracticeRequest] = useState<CentralPracticeRequest | null>(null)
  const [practiceFocusRequest, setPracticeFocusRequest] = useState<{
    id: number
    itemId: string | null
    summary: boolean
  } | null>(null)
  const practiceFocusSeqRef = useRef(0)
  const consumedPracticeFocusRef = useRef<string | null>(null)
  const [acceptedChallengeFocus, setAcceptedChallengeFocus] = useState<{
    id: number
    threadId: string
    challengeId: string
  } | null>(() => {
    const current = threadWorkbenchBridge.getSnapshot().acceptedChallengeFocus
    return current?.threadId === threadId ? current : null
  })
  const challengeSectionRef = useRef<HTMLDivElement | null>(null)

  // Bound artifact draft state (owned by studyThreadDraftStore across unmounts/reloads)
  const [recoveringNote, setRecoveringNote] = useState(false)
  const [recoverNoteError, setRecoverNoteError] = useState<string | null>(null)

  const mountedRef = useRef(true)
  const loadSeqRef = useRef(0)
  const { blockedReason: modelBlockedReason, loading: modelCapabilityLoading } = useModelReadiness({
    onLoaded: () => paneContentStore.clearModelFailures(threadId),
  })

  const activeNoteId =
    bundle?.artifactNoteState.status === 'ready' ? bundle.artifactNoteState.note.id : null
  const activeNoteIdRef = useRef<string | null>(null)

  useEffect(() => {
    activeNoteIdRef.current = activeNoteId
  }, [activeNoteId])

  const draft = useStudyThreadDraft(activeNoteId)
  // 讲解/练习的内容相位来自唯一 store；笔记相位由既有 owner 派生（#189）。
  const paneContent = usePaneContent(threadId)
  // 从设置返回时，即使当前在测验或笔记，也要刷新右栏依赖的上一次模型失败。
  const explainerBlocked = explainerReadFailureReason(paneContent.explain) !== null
  const needsExplainerRead = view === 'model' || explainerBlocked
  useExplainerCache(
    needsExplainerRead ? bundle?.thread.id : undefined,
    true,
    bundle?.sourceState,
    modelCapabilityLoading,
  )
  const [emptyDraftCoachHint, setEmptyDraftCoachHint] = useState(false)
  /** 划词「记进坑点」之后的确认提示（aria-live），不是持久状态。 */
  const [pitfallNotice, setPitfallNotice] = useState<string | null>(null)
  /** 视图 3 的「加入复查」结果提示。 */
  const [reviewNotice, setReviewNotice] = useState<string | null>(null)
  /** 视图 1 的原文对照开合：页面持有，锚点回跳要能把它打开。 */
  const [sourceCompareOpen, setSourceCompareOpen] = useState(false)
  const [sourceEditingOpen, setSourceEditingOpen] = useState(false)
  const [savingSource, setSavingSource] = useState(false)
  const [sourceJump, setSourceJump] = useState<(SourceJump & { threadId: string }) | undefined>()
  const [summaryExpanded, setSummaryExpanded] = useState(false)
  const pitfallCandidates = usePitfallCandidates(threadId)
  const reviewOperations = useOperationGate()

  const selectView = useCallback(
    (next: WorkbenchViewId) => {
      workbenchViewStore.setView(threadId, next)
      // 让桥接的「当前中央内容」跟着视图走，AgentDock 的「返回上一处」不会指回
      // 一个用户已经离开的视图。
      threadWorkbenchBridge.switchTab(threadId, centralTabForView(next))
    },
    [threadId],
  )

  useEffect(() => {
    if (!threadId) return
    threadWorkbenchBridge.setCentralTab(threadId, centralTabForView(view))
  }, [threadId, view])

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
    (snippet: string): boolean => {
      if (!bundle || !activeNoteId) return false
      return appendPracticePitfallToNote({
        store: studyThreadDraftStore,
        threadId: bundle.thread.id,
        noteId: activeNoteId,
        text: snippet,
      })
    },
    [activeNoteId, bundle],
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
    const persisted = visibleChallengeSnapshot(
      snapshotFromSaved(nextBundle.latestSubmission),
      nextBundle.activeChallenge,
    )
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
    async (options?: { fresh?: boolean }) => {
      if (!threadId) return
      const seq = ++loadSeqRef.current
      setNotFound(false)
      setLoadError(null)
      try {
        const nextBundle = options?.fresh
          ? await getStudyThreadBundle(threadId, { fresh: true })
          : await getStudyThreadBundle(threadId)
        if (!mountedRef.current || seq !== loadSeqRef.current) return
        setBootstrap(reuseStudyThreadBootstrap(threadId, nextBundle.thread.revision))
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
          setLoadError(reason instanceof Error ? reason.message : '读取学习记录失败')
        }
      } finally {
        if (mountedRef.current && seq === loadSeqRef.current) {
          setLoading(false)
        }
      }
    },
    [threadId, applyLoadedBundle],
  )

  /**
   * Read this navigation's auxiliary projection (#1226).
   *
   * The scope itself is bound by the shell, which renders on every navigation:
   * the sidebar's thread list and the workspace snapshot are read there, before
   * a lazily loaded page exists, so binding here would arrive after the race had
   * already been lost. The page only consumes what the scope resolves and lets
   * it go on the way out.
   */
  useEffect(() => {
    if (!threadId) return
    if (loadError || notFound) {
      releaseEntryReads(threadId)
      return
    }
    if (bundle?.thread.id !== threadId) return
    const controller = new AbortController()
    const start = () => {
      window.cancelAnimationFrame(frame)
      releaseEntryReads(threadId)
      const { signal } = controller
      void getStudyThreadEntryExtras(threadId, { threadLimit: DEFAULT_SHELL_THREAD_LIMIT, signal })
        .then((extras) => {
          if (!signal.aborted) setEntryExtras({ extras, pending: false })
        })
        .catch(() => {
          if (!signal.aborted) setEntryExtras({ extras: null, pending: false })
        })
    }
    let timer = window.setTimeout(start, 250)
    const frame = window.requestAnimationFrame(() => {
      window.clearTimeout(timer)
      timer = window.setTimeout(start, 0)
    })
    return () => {
      window.cancelAnimationFrame(frame)
      window.clearTimeout(timer)
      controller.abort()
      setEntryExtras({ extras: null, pending: true })
    }
  }, [threadId, bundle, loadError, notFound])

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
    let opened = false
    if (threadId) {
      const seq = ++loadSeqRef.current
      getStudyThreadBundle(threadId)
        .then(async (nextBundle) => {
          if (!active || !mountedRef.current || seq !== loadSeqRef.current) return
          opened = true
          setBootstrap(reuseStudyThreadBootstrap(threadId, nextBundle.thread.revision))
          applyLoadedBundle(nextBundle)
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
            setLoadError(reason instanceof Error ? reason.message : '读取学习记录失败')
          }
          setLoading(false)
        })
    }
    return () => {
      active = false
      if (opened && threadId) invalidateStudyThreadBootstrap(threadId)
    }
    // 只依赖线程身份：`?tab=` 是纯视图状态，换 tab 不得重读整份 bundle（R-11）。
  }, [threadId, applyLoadedBundle])

  /**
   * 深链只改视图，不碰数据。
   *
   * `?tab=` 是纯视图状态（R-11）：它映射到哪个中央视图由
   * `viewForCentralTab` 唯一决定，不认识的取值按没写处理；这条 effect 不发起
   * 任何读取，所以换 tab 不会让 `getStudyThreadBundle` 整页重载。刷新后回到上次
   * 视图仍然靠 `workbenchViewStore` 自己的 localStorage 记忆。
   */
  useEffect(() => {
    if (!threadId) return
    const deepLink = deepLinkViewOf(explicitTab)
    if (deepLink) selectView(deepLink)
  }, [threadId, explicitTab, selectView])

  /**
   * 首页续学深链的初始定位（#949）：`item=` 指向真正的未答 itemId，`summary=1`
   * 指向已完成小结。它只改变视图内的初始定位与焦点，不参与数据读取依赖（R-11）；
   * 明确的 `?tab=` 指向其它视图时不去抢占焦点。
   */
  const practiceItemParam = searchParams.get('item')
  const practiceSummaryParam = searchParams.get('summary') === '1'
  useEffect(() => {
    if (!threadId) return
    if (!practiceItemParam && !practiceSummaryParam) return
    if (explicitTab && deepLinkViewOf(explicitTab) !== 'quiz') return
    const token = `${practiceItemParam ?? ''}|${practiceSummaryParam ? '1' : '0'}`
    if (consumedPracticeFocusRef.current === token) return
    consumedPracticeFocusRef.current = token
    setPracticeFocusRequest({
      id: ++practiceFocusSeqRef.current,
      itemId: practiceItemParam,
      summary: practiceSummaryParam,
    })
  }, [threadId, explicitTab, practiceItemParam, practiceSummaryParam])

  /**
   * 用户离开巩固测验视图即放弃尚未执行的深链自动定位（#971）：
   * 读取完成前切到其它标签后，新数据到达或再切回来都不抢回焦点。
   */
  const previousViewRef = useRef(view)
  useEffect(() => {
    const previous = previousViewRef.current
    previousViewRef.current = view
    if (previous === 'quiz' && view !== 'quiz') {
      setPracticeFocusRequest(null)
    }
  }, [view])

  // 桥接请求（AgentDock / 工作区）翻译成视图；映射只有一份。
  useEffect(() => {
    let lastTab = threadWorkbenchBridge.getTabForThread(threadId)
    return threadWorkbenchBridge.subscribe(() => {
      const tab = threadWorkbenchBridge.getTabForThread(threadId)
      if (tab !== lastTab) {
        lastTab = tab
        const next = viewForCentralTab(tab)
        if (next) workbenchViewStore.setView(threadId, next)
      }
      const bridgeSnapshot = threadWorkbenchBridge.getSnapshot()
      const request = bridgeSnapshot.practiceRequest
      if (request?.threadId === threadId) {
        setPracticeRequest(request)
        threadWorkbenchBridge.clearPracticeRequest(request.id)
      }
      const focus = bridgeSnapshot.acceptedChallengeFocus
      setAcceptedChallengeFocus(focus?.threadId === threadId ? focus : null)
    })
  }, [threadId])

  useEffect(() => {
    if (!acceptedChallengeFocus || acceptedChallengeFocus.threadId !== threadId) return
    if (view !== 'quiz') return
    if (bundle?.activeChallenge?.id !== acceptedChallengeFocus.challengeId) return
    const container = challengeSectionRef.current
    if (container) {
      if (typeof container.scrollIntoView === 'function') {
        container.scrollIntoView({ block: 'start' })
      }
      container.focus({ preventScroll: true })
    }
    threadWorkbenchBridge.clearAcceptedChallengeFocus(acceptedChallengeFocus.id)
  }, [acceptedChallengeFocus, bundle?.activeChallenge?.id, threadId, view])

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

  const openSourceAtChunk = useCallback((chunkId: string | null | undefined) => {
    selectView('model')
    setSourceCompareOpen(true)
    if (chunkId && bundle) {
      setSourceJump((previous) => ({ threadId: bundle.thread.id, chunkId, request: (previous?.request ?? 0) + 1 }))
    }
  }, [bundle, selectView])

  const jumpToSourceChunk = useCallback(() => {
    const chunkId = bundle?.sourceState.source?.chunkId
    if (chunkId) openSourceAtChunk(chunkId)
  }, [bundle, openSourceAtChunk])

  useEffect(() => {
    if (!bundle) return
    threadWorkbenchBridge.setActiveThread({
      threadId: bundle.thread.id,
      threadRevision: bundle.thread.revision,
      title: bundle.thread.title || bundle.thread.problemStatement,
      sourceLabel: sourceSummaryLabel(bundle),
      hasReadySource: bundle.sourceState.status === 'ready',
      challengePromptId:
        bundle.activeChallenge?.state === 'active' ? bundle.activeChallenge.promptId : null,
      challengePromptBody:
        bundle.activeChallenge?.state === 'active' ? bundle.activeChallenge.promptBody : null,
      challengeHintUsed: Boolean(shownChallengeSnapshot?.submission.hintUsed),
      challengeSnapshot: shownChallengeSnapshot,
      onCaptureCheckpoint: openCheckpointComposer,
      onJumpToSourceChunk: jumpToSourceChunk,
      onRefreshBundle: () => loadBundle({ fresh: true }),
    })
  }, [bundle, shownChallengeSnapshot, loadBundle, openCheckpointComposer, jumpToSourceChunk])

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
      await loadBundle({ fresh: true })
    } catch (reason: unknown) {
      setMetaError(reason instanceof Error ? reason.message : '更新学习信息失败')
    } finally {
      setSavingMeta(false)
    }
  }

  async function handleBindSource(sourceRef: StudyThreadSourceRef | null) {
    if (!bundle) return
    setSavingSource(true)
    try {
      await updateStudyThread(bundle.thread.id, {
        idempotencyKey: nextIdempotencyKey('bind-source'),
        expectedThreadRevision: bundle.thread.revision,
        sourceRef,
      })
      paneContentStore.resetExplainerForSourceChange(bundle.thread.id)
      notifyStudyThreadsChanged()
      await loadBundle({ fresh: true })
    } finally {
      setSavingSource(false)
    }
  }

  const handleOpenBindMaterial = useCallback(() => {
    selectView('model')
    setSourceCompareOpen(true)
    setSourceEditingOpen(true)
  }, [selectView])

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
      await loadBundle({ fresh: true })
    } catch (reason: unknown) {
      setRecoverNoteError(reason instanceof Error ? reason.message : '重建并绑定作品笔记失败')
    } finally {
      setRecoveringNote(false)
    }
  }

  /** 采纳候选：直接写进笔记正文（带锚点行），并从候选队列里移除。 */
  function handleAcceptCandidate(candidateId: string, text: string) {
    if (!bundle) return
    const candidate = pitfallCandidates.find((item) => item.id === candidateId)
    handleDraftChange({
      body: appendPitfallEntry(draft.body, { text, anchor: candidate?.anchor ?? null }),
    })
    pitfallCandidateStore.accept(bundle.thread.id, candidateId)
  }

  function handleRemovePitfallEntry(entryId: string) {
    handleDraftChange({ body: removePitfallEntry(draft.body, entryId) })
  }

  /** 锚点回跳：切回视图 1、展开原文对照，并滚到那个 chunk。 */
  function handleOpenAnchor(anchor: PitfallAnchor) {
    openSourceAtChunk(anchor.chunkId)
  }

  /**
   * 「加入复查」= 在既有复查会话里记一条 recall prompt（后端唯一写入口
   * `POST /api/review-sessions/{id}/prompts`）。没有会话时不写入，限制与可达入口
   * 由面板在点击前呈现；在飞请求与失败重试共用 single-flight 的幂等键。
   */
  async function handleAddPitfallToReview(text: string) {
    if (!bundle) return
    const sessionId = bundle.thread.reviewSessionId
    if (!sessionId) {
      const availability = pitfallReviewAvailabilityOf(bundle)
      setReviewNotice(
        availability.status === 'unavailable'
          ? availability.reason
          : '当前学习还没有关联复习会话，暂时不能加入复查。',
      )
      return
    }
    setReviewNotice('正在加入复查…')
    try {
      const normalizedBody = text.trim()
      const receipt = await reviewOperations.run(
        'pitfall-review',
        JSON.stringify([sessionId, normalizedBody]),
        () =>
          recordReviewPrompt(sessionId, {
            interaction: 'recall',
            body: normalizedBody,
            origin: 'user',
            dedupeKey: pitfallReviewDedupeKey(sessionId, normalizedBody),
          }),
      )
      if (!mountedRef.current) return
      const status = String(receipt.status)
      if (status !== 'applied' && status !== 'already_applied') {
        throw new Error('服务端没有确认这条复查记录')
      }
      setReviewNotice(
        status === 'already_applied'
          ? '已加入复查（服务端已有这条记录）：下次复查会问到这条坑点。'
          : '已加入复查：下次复查会问到这条坑点。',
      )
    } catch (reason: unknown) {
      if (!mountedRef.current) return
      setReviewNotice(
        `加入复查失败：${reason instanceof Error && reason.message ? reason.message : '未知错误'}`,
      )
    }
  }

  /**
   * 「按我的笔记考我」：把已保存的笔记正文交给教练，让模型挑漏洞反向出题。没有可用
   * 模型时只打开面板（`isModelReadyForCoachSend`），由面板说明原因，不报假成功。
   */
  async function handleQuizMeWithNotes() {
    if (!bundle) return
    if (!draft.body.trim()) {
      setEmptyDraftCoachHint(true)
      return
    }
    setEmptyDraftCoachHint(false)
    openAgentAndFocus()
    if (!(await isModelReadyForCoachSend())) return
    await agentSession.send(noteQuizPrompt(draft.body))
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
          正在读取学习记录…
        </div>
      </div>
    )
  }

  if (notFound) {
    return (
      <div className="mx-auto max-w-2xl space-y-4 p-6">
        <section className={`${SURFACE_SECTION} space-y-3 p-6`}>
          <h1 className="text-lg font-semibold text-[var(--ink)]">找不到这个学习记录</h1>
          <p className="text-sm text-[var(--secondary)]">
            该学习记录可能尚未创建或已被移除。你可以返回学习记录列表重新开始，或回到首页。
          </p>
          <div className="flex flex-wrap gap-2 pt-1">
            <Button variant="primary" asChild>
              <Link to={THREADS_PATH}>查看学习记录</Link>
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
          <h1 className="text-lg font-semibold text-[var(--error-text)]">读取学习记录失败</h1>
          <p className="text-sm text-[var(--secondary)]">{loadError ?? '未知错误'}</p>
          <Button type="button" variant="primary" onClick={() => void loadBundle({ fresh: true })}>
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
  /**
   * 题包练什么：#718 之后是有资料线程的单元，或无资料线程里已密封的能力目标版本。
   * #782 补上第三个：线程自己的讲解。讲解在就有普通练习入口——不需要用户先上传
   * 资料，也不需要填写或密封能力目标。
   */
  const hasPracticePackTarget =
    sourceState.status !== 'none' ||
    Boolean(objectiveVersionId) ||
    hasExplainerPracticeTarget(bundle) ||
    Boolean(bundle.hasPracticePack) ||
    paneContent.practice.pack !== null
  const viewSpec = viewSpecOf(view)
  /**
   * 视图 → 内容相位的对应：视图 1 是讲解、2 是练习、3 是笔记。
   * 相位与状态词都来自 `pane-content-state.ts`，这里只是把三份读数按视图排一下。
   */
  const notePhase = deriveNotePanePhase(artifactNoteState, draft)
  /**
   * 视图 1/2 的内容相位由各自的 pane 在**挂载期**读取：没打开过的视图还停在初始值
   * `loading`，那时显示「读取中」是假状态（没有任何请求在跑）。所以未打开过的视图
   * 不给状态词，打开过（或正在看）才显示。
   */
  const phaseKnown = (viewIsOpen: boolean, phase: PaneContentPhase) =>
    viewIsOpen || phase !== 'loading'
  const viewStatuses = {
    ...(phaseKnown(view === 'model', paneContent.explain.phase)
      ? {
          model: {
            text: panePhaseLabel('explain', paneContent.explain.phase),
            phase: paneContent.explain.phase,
            showInCompact: explainerBlocked,
          },
        }
      : {}),
    // #303: without a source unit *or* a sealed objective the pack is not
    // rendered, so a practice phase would describe a pane nobody mounted. Say
    // nothing instead of "未生成".
    ...(hasPracticePackTarget && phaseKnown(view === 'quiz', paneContent.practice.phase)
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
    <div className="@container flex min-w-0 flex-1 items-center justify-between gap-2 overflow-hidden">
      <div className="flex min-w-0 flex-1 items-center gap-2 overflow-hidden">
        <h1
          className={`min-w-0 flex-1 truncate ${WORKBENCH_HEADER_TITLE}`}
          title={thread.title || '学习记录'}
          data-thread-revision={thread.revision}
        >
          {thread.title || '学习记录'}
        </h1>
        {dueDateLabel && (
          <span className="hidden shrink-0 items-center gap-1 rounded-full bg-[var(--surface-soft)] px-2 py-1 text-xs tabular-nums text-[var(--secondary)] @[760px]:inline-flex">
            <Icon icon={Calendar} className="h-4 w-4" />
            {dueDateLabel}
          </span>
        )}
        <span className="hidden shrink-0 @[640px]:inline-flex">
          <ReleaseBadge learningUnitId={learningUnitId} />
        </span>
        <Button
          type="button"
          variant="secondary"
          aria-expanded={editingMeta}
          aria-label={editingMeta ? '收起任务调整' : '调整任务'}
          title={editingMeta ? '收起' : '调整任务'}
          className="h-8 min-h-8 shrink-0 gap-1 whitespace-nowrap px-2 text-xs @[540px]:px-3"
          onClick={() => setEditingMeta((prev) => !prev)}
        >
          <Icon icon={SlidersHorizontal} className="h-4 w-4 text-[var(--secondary)]" />
          <span className="hidden @[540px]:inline">{editingMeta ? '收起' : '调整任务'}</span>
        </Button>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <WorkbenchViewBar active={view} onSelect={selectView} onOpenMap={() => setMapOpen(true)} statuses={viewStatuses} />
        <Link
          to={studyThreadMapPath(threadId)}
          aria-label="概念地图"
          data-testid="thread-concept-map-link"
          className="inline-flex h-8 min-h-8 shrink-0 items-center gap-1 whitespace-nowrap rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 text-xs font-medium text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] @[720px]:px-3"
        >
          <Icon icon={GitBranch} className="size-3.5" iconClassName="size-3.5" />
          <span className="hidden @[520px]:inline">概念地图</span>
        </Link>
        {!topNavSlot && (
          <Button
            type="button"
            variant="ghost"
            className="h-8 min-h-8 shrink-0 whitespace-nowrap px-3 text-xs"
            onClick={() => openAgentAndFocus()}
          >
            <Icon icon={Cpu} className="h-4 w-4" />
            教练
          </Button>
        )}
      </div>
    </div>
  )

  return (
    <StudyThreadBootstrapContext.Provider value={bootstrap}>
    <StudyThreadEntryExtrasContext.Provider value={entryExtras}>
    <div className="flex h-full min-h-0 w-full flex-col bg-[var(--paper)]">
      {topNavSlot ? createPortal(topbarToolbar, topNavSlot) : null}
      {mapOpen && (
        <KnowledgeMapDialog
          key={sourceState.source?.documentId}
          documentId={isThreadSourceReady(sourceState) ? sourceState.source?.documentId ?? null : null}
          currentUnitId={learningUnitId}
          onClose={closeMap}
          onOpenThread={openThreadFromMap}
          onBindMaterial={handleOpenBindMaterial}
        />
      )}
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
                    学习标题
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
                  {savingMeta ? '保存中…' : '保存目标'}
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
        <section aria-label={viewSpec.label} className="flex min-h-full w-full flex-1 flex-col gap-4">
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
                  showModelBlocker
                  syncCentralContext
                  modelBlockedReason={modelBlockedReason}
                  modelCapabilityLoading={modelCapabilityLoading}
                  onOpenNote={() => selectView('pitfall')}
                  onBindSource={handleBindSource}
                  savingSource={savingSource}
                  editingSource={sourceEditingOpen}
                  onEditingSourceChange={setSourceEditingOpen}
                  onAppendToNote={appendToNote}
                  onExplainExcerpt={(payload) => {
                    void handleAskCoachAboutExcerpt(payload)
                  }}
                  sourceOpen={sourceCompareOpen}
                  sourceJump={sourceJump?.threadId === thread.id ? sourceJump : undefined}
                  onSourceOpenChange={(open) => {
                    setSourceCompareOpen(open)
                    if (!open) {
                      setSourceJump(undefined)
                      setSourceEditingOpen(false)
                    }
                  }}
                  onRefreshThread={() => loadBundle({ fresh: true })}
                  inFlightGeneration={bundle.explainerGeneration}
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
                className="mx-auto w-full max-w-[68ch] space-y-3 border-t border-[var(--border-soft)] pt-4 text-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-xs font-semibold tracking-wide text-[var(--secondary)]">
                    {sourceState.status !== 'none' ? '本节摘要' : '当前课题目标'}
                  </h2>
                </div>
                <p
                  className={
                    sourceState.status !== 'none' && !summaryExpanded
                      ? 'line-clamp-4 text-sm leading-relaxed text-[var(--ink)]'
                      : 'text-sm leading-relaxed text-[var(--ink)]'
                  }
                >
                  {thread.problemStatement}
                </p>
                {sourceState.status !== 'none' &&
                  (thread.problemStatement.length > 80 || thread.problemStatement.includes('\n')) && (
                    <button
                      type="button"
                      onClick={() => setSummaryExpanded((prev) => !prev)}
                      className="text-xs font-medium text-[var(--secondary)] transition-colors hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                    >
                      {summaryExpanded ? '收起摘要' : '展开全文'}
                    </button>
                  )}
                {thread.nextAction && (
                  <p className="text-xs leading-relaxed text-[var(--secondary)]">
                    下一步约定：{thread.nextAction}
                  </p>
                )}
              </div>

              <ThreadContinuitySection
                thread={thread}
                continuity={bundle.continuityState}
                onRefreshBundle={() => loadBundle({ fresh: true })}
              />

              {/* 读完这一节之后自然衔接：直接去视图 2 巩固测验。 */}
              <div className="mx-auto flex w-full max-w-[68ch] justify-end border-t border-[var(--border-soft)] pt-3">
                <Button
                  type="button"
                  variant="secondary"
                  data-testid="workbench-go-quiz"
                  className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
                  onClick={() => selectView('quiz')}
                >
                  <span>
                    {paneContent.explain.explainer ? '看懂了，测一下这一节' : '进入巩固测验'}
                  </span>
                  <Icon icon={ArrowRight} className="h-4 w-4" />
                </Button>
              </div>
            </>
          )}

          {view === 'quiz' && (
            <>
              {/*
                视图 2：巩固测验（低摩擦结构化题包 + 深度挑战）。
                首屏优先聚焦当前巩固题包与挑战；无来源且尚未生成讲解时，才在下方折叠条提供自定义自测标准入口。
              */}
              {hasPracticePackTarget ? (
                // #718: a thread without material still practises — against the
                // Objective version it sealed below, whose card is
                // `release:objective:<version>`.
                <ThreadPracticePackPane
                  threadId={thread.id}
                  threadRevision={thread.revision}
                  checkpoints={bundle.checkpoints}
                  modelBlockedReason={modelBlockedReason}
                  modelCapabilityLoading={modelCapabilityLoading}
                  hasMaterial={isThreadSourceReady(sourceState)}
                  sourceState={sourceState}
                  onBindMaterial={handleOpenBindMaterial}
                  onOpenSource={() => {
                    selectView('model')
                    setSourceCompareOpen(true)
                  }}
                  onAppendToNote={appendToNote}
                  noteSync={practiceNoteSyncFromDraft({
                    available:
                      artifactNoteState.status === 'ready' &&
                      activeNoteId !== null &&
                      draft.noteId === activeNoteId,
                    draft,
                    onRetrySave: activeNoteId
                      ? () => {
                          void studyThreadDraftStore.retrySave(activeNoteId)
                        }
                      : undefined,
                  })}
                  onSubmitted={({ item, result }) => {
                    if (learningUnitId) notifyUnitReleaseChanged(learningUnitId)
                    void loadBundle({ fresh: true })
                    if (!result.wrongOrHint) return
                    const quote = `${item.prompt}\n${result.noteTakeaway || result.correctExplanation}`.trim()
                    pitfallCandidateStore.propose(thread.id, { origin: 'wrong_answer', quote })
                    setPitfallNotice(
                      '这条错题或提示依赖已加入坑点候选（待确认）：到「3. 坑点笔记」确认、微调或忽略。',
                    )
                  }}
                  onOpenExplainer={() => selectView('model')}
                  onOpenNote={() => selectView('pitfall')}
                  onContinueLearning={() => selectView('model')}
                  onRefreshThread={() => loadBundle({ fresh: true })}
                  inFlightGeneration={bundle.practicePackGeneration ?? null}
                  focusRequest={practiceFocusRequest}
                  onFocusRequestHandled={(requestId) => {
                    setPracticeFocusRequest((current) =>
                      current?.id === requestId ? null : current,
                    )
                  }}
                />
              ) : (
                // #303: a thread with neither a source unit nor a sealed
                // objective has one practice entry, the custom criterion below.
                // Showing the pack offered a second entry that always explained
                // itself away with `thread_has_no_source_unit`.
                <>
                  <p
                    data-testid="practice-pack-needs-source"
                    className="rounded-control bg-[var(--surface-soft)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
                  >
                    {modelBlockedReason
                      ? '当前学习尚未绑定资料或生成讲解：模型暂不可用，下方的手动题面与能力目标可直接进行本地练习。'
                      : '当前学习尚未绑定资料或生成讲解：可先在「1. 讲解」生成本节讲解，或在下方展开「自定义自测标准（可选）」自建练习。'}
                  </p>
                  {modelBlockedReason && (
                    <div
                      data-testid="practice-model-blocked"
                      className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--secondary)]"
                    >
                      <ModelGuidance reason={modelBlockedReason} />
                    </div>
                  )}
                </>
              )}
              {pitfallNotice && (
                <p
                  role="status"
                  data-testid="practice-pitfall-candidate-notice"
                  className="border-l-2 border-[var(--primary)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--secondary)]"
                >
                  {pitfallNotice}
                </p>
              )}
              <div
                ref={challengeSectionRef}
                tabIndex={-1}
                data-testid="thread-challenge-container"
                className="focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              >
                <ThreadChallengeSection
                  thread={thread}
                  sourceState={sourceState}
                  onBindMaterial={handleOpenBindMaterial}
                  activeChallenge={activeChallenge}
                  schedule={schedule}
                  isPrimaryFocus={false}
                  modelBlockedReason={modelBlockedReason}
                  modelCapabilityLoading={modelCapabilityLoading}
                  onFlushDraftSave={flushDraftSave}
                  onRefreshBundle={() => loadBundle({ fresh: true })}
                  snapshot={shownChallengeSnapshot}
                  setSnapshot={setChallengeSnapshot}
                  onOpenExplainer={() => selectView('model')}
                  practiceRequest={practiceRequest}
                  onPracticeRequestHandled={(requestId) => {
                    setPracticeRequest((current) => current?.id === requestId ? null : current)
                  }}
                />
              </div>
              {sourceState.status === 'none' && (
                <ThreadObjectiveSection
                  threadId={thread.id}
                  objectiveVersionId={objectiveVersionId}
                  onObjectiveVersionChange={setObjectiveVersionId}
                />
              )}
            </>
          )}

          {view === 'pitfall' && (
            <ThreadPitfallNotesPane
              noteState={artifactNoteState}
              draft={draft}
              candidates={pitfallCandidates}
              showEmptyHint={showEmptyDraftCoachHint}
              reviewNotice={reviewNotice}
              reviewAvailability={pitfallReviewAvailabilityOf(bundle)}
              onBodyChange={(body) => handleDraftChange({ body })}
              onTitleChange={(title) => handleDraftChange({ title })}
              onFlush={() => {
                void flushDraftSave()
              }}
              onRetrySave={() => {
                if (activeNoteId) void studyThreadDraftStore.retrySave(activeNoteId)
              }}
              onSaveOverConflict={() => {
                if (activeNoteId) void studyThreadDraftStore.saveLocalOverConflict(activeNoteId)
              }}
              onDiscardLocal={() => {
                if (activeNoteId) studyThreadDraftStore.discardLocal(activeNoteId)
              }}
              onReloadNote={() => {
                if (activeNoteId) studyThreadDraftStore.discardLocal(activeNoteId)
                void loadBundle({ fresh: true })
              }}
              onAcceptCandidate={handleAcceptCandidate}
              onDismissCandidate={(candidateId) => {
                pitfallCandidateStore.dismiss(thread.id, candidateId)
              }}
              onRemoveEntry={handleRemovePitfallEntry}
              onOpenAnchor={handleOpenAnchor}
              onAddToReview={(entryText) => {
                void handleAddPitfallToReview(entryText)
              }}
              onQuizMe={() => {
                void handleQuizMeWithNotes()
              }}
              onOpenQuizForReview={() => selectView('quiz')}
              recoveringNote={recoveringNote}
              recoverNoteError={recoverNoteError}
              onRecoverNote={() => {
                void handleRecoverMissingNote()
              }}
            />
          )}
        </section>
      </div>
    </div>
    </StudyThreadEntryExtrasContext.Provider>
    </StudyThreadBootstrapContext.Provider>
  )
}
