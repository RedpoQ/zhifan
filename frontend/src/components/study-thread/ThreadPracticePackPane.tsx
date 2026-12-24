import { useOperationGate } from '@/lib/single-flight'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  HelpCircle,
  Lightbulb,
  NotebookPen,
  RefreshCw,
  Cpu,
  StickyNote,
  XCircle,
} from 'lucide-react'

import { ModelGuidance } from '@/components/model/ModelGuidance'
import type { ModelUnavailableReason } from '@/lib/model-guidance'
import { CoachReviewAction } from '@/components/study-thread/CoachReviewAction'
import { PracticePackSummary } from '@/components/study-thread/PracticePackSummary'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Icon } from '@/components/ui/icon'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import {
  getPracticePack,
  correctKeysOf,
  recordPracticePackCoachReveal,
  recordPracticePackHintExposure,
  requestPracticePackRetestVariant,
  selectedKeysOf,
  StudyThreadApiError,
  submitPracticePackItem,
  submitPracticePackRetestVariant,
  type PracticePack,
  type PracticePackItem,
  type PracticePackItemKind,
  type PracticePackRetestVariantResult,
  type SourceState,
  type StudyThreadCheckpoint,
  type StudyThreadPracticePackGeneration,
  type SubmitPracticePackItemResult,
  type SubmitPracticePackRetestVariantResult,
} from '@/lib/clients/study-threads'
import {
  paneContentStore,
  practicePackKey,
  usePaneContent,
  type PracticePaneState,
} from '@/lib/study-thread/pane-content-state'
import { useStudyThreadEntryExtras } from '@/lib/study-thread/entry-extras-context'
import type { PracticePackPreview } from '@/lib/clients/practice-pack-sessions'
import {
  cancelPracticePackGeneration,
  isPackRetryableWithSameKey,
  resumePracticePackGeneration,
  runPracticePackGeneration,
  type PracticePackSessionResolution,
} from '@/lib/study-thread/practice-pack-generation'
import { packResponseMatchesThread } from '@/lib/study-thread/practice-pack-progress'
import { hasPitfallEntry, practicePitfallEntryText } from '@/lib/study-thread/pitfall-notes'
import type { PracticeNoteSyncState } from '@/lib/study-thread/practice-note-sync'
import { THREAD_SOURCE_COPY, threadSourceMode } from '@/lib/study-thread/thread-source-state'
import {
  threadWorkbenchBridge,
  useThreadWorkbenchBridge,
} from '@/lib/study-thread/thread-workbench-bridge'
import { agentSession } from '@/lib/agent/session-store'
import { openAgentAndFocus } from '@/lib/chrome/layout-preferences'

interface ThreadPracticePackPaneProps {
  threadId: string
  threadRevision?: number
  checkpoints: StudyThreadCheckpoint[]
  onAppendToNote: (text: string) => boolean | void
  noteSync?: PracticeNoteSyncState
  onSubmitted?: (payload: {
    item: PracticePackItem
    result: SubmitPracticePackItemResult
  }) => void
  onOpenExplainer?: () => void
  onOpenNote?: () => void
  onContinueLearning?: () => void
  onRefreshThread?: () => Promise<void> | void
  modelBlockedReason?: ModelUnavailableReason | null
  modelCapabilityLoading?: boolean
  hasMaterial?: boolean
  sourceState?: SourceState
  onBindMaterial?: () => void
  onOpenSource?: () => void
  focusRequest?: { id: number; itemId: string | null; summary: boolean } | null
  onFocusRequestHandled?: (requestId: number) => void
  /**
   * 这个线程当前正在进行的出题（#1229），没有则为 `null`/缺省。
   *
   * 刷新会丢掉面板的本地相位，但丢不掉后端那次尝试：会话行在结算之前一直是
   * `running`。随 bundle 一起读出来，重新挂载的面板才能**继续观察**一次不是自己
   * 发起的出题——不额外发请求，更不新开一次（读接口绝不造出用户没要的工作）。
   */
  inFlightGeneration?: StudyThreadPracticePackGeneration | null
}

/**
 * #782：选择题的显示顺序按题目稳定打乱，正确性只跟选项内容绑定。
 *
 * 打乱的目的不是随机感，而是让「正确答案总在第几项」这个位置线索失效。种子是
 * `itemId` + 选项 `key`，所以同一题包重渲染、重新读取都不会跳位；显示字母是打乱
 * 后的位置（A/B/C…），提交时发回的是选项自己的 `key` —— 顺序变了，「哪个 key
 * 正确」没变，所以回执里的对错仍绑在原选项内容上。
 */
function stableOptionRank(itemId: string, key: string): number {
  const seed = `${itemId}:${key}`
  let hash = 2166136261
  for (let index = 0; index < seed.length; index += 1) {
    hash ^= seed.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  return hash >>> 0
}

function displayedOptions(
  item: PracticePackItem,
): Array<{ key: string; label: string; letter: string }> {
  const ordered =
    item.kind === 'true_false'
      ? item.options
      : [...item.options].sort(
          (left, right) =>
            stableOptionRank(item.itemId, left.key) -
            stableOptionRank(item.itemId, right.key),
        )
  return ordered.map((option, index) => ({
    ...option,
    letter: String.fromCharCode(65 + index),
  }))
}

function findNextUnansweredItem(
  items: PracticePackItem[],
  results: Record<string, SubmitPracticePackItemResult>,
  currentIndex: number,
): PracticePackItem | null {
  const unanswered = (item: PracticePackItem) => !results[item.itemId]
  return items.slice(currentIndex + 1).find(unanswered)
    ?? items.slice(0, currentIndex).find(unanswered)
    ?? null
}

/**
 * 题目是否已暴露为需回看（#1075）：服务端派生的 `coachRevealed` 是事实源，
 * sessionStorage 的本地记录只是同页点击后的即时反馈；切换题组时按当前题包的
 * 服务端状态重新判定。
 */
function isCoachRevealed(
  item: PracticePackItem,
  packKey: string | null,
  localReveals: Record<string, boolean>,
): boolean {
  if (item.needsReview === true || item.coachRevealed === true) return true
  if (
    typeof item.needsReview === 'boolean' ||
    typeof item.coachRevealed === 'boolean'
  ) {
    return false
  }
  return Boolean(localReveals[`${packKey ?? 'pack'}:${item.itemId}`])
}

function coachRevealIdempotencyKey(
  threadId: string,
  item: PracticePackItem,
): string {
  const cleared =
    item.needsReview === false &&
    item.coachRevealed === false &&
    Boolean(item.lastRevealedAt)
  const epoch = cleared
    ? `cleared-${item.lastRevealedAt}`
    : (item.lastRevealedAt ?? 'initial')
  return `coach-reveal-${threadId}-${item.itemId}-${epoch}`
}

function retestVariantFailureMessage(error: unknown): string {
  if (error instanceof StudyThreadApiError) {
    const message = error.message.trim()
    if (message) return message
  }
  return '独立复测题生成失败，请稍后重试。'
}

function retestSubmitFailureMessage(error: unknown): string {
  if (error instanceof StudyThreadApiError) {
    const message = error.message.trim()
    if (message) return message
  }
  return '提交复测答案失败，请稍后重试。'
}

function verdictHintStatusText(verdict: SubmitPracticePackItemResult): string | null {
  const hintState = verdict.hintState
  if (hintState) {
    if (hintState.state === 'shown') {
      return hintState.scope?.kind === 'practice_pack_group'
        ? '本组已展示提示，这次提交按提示辅助记录。'
        : '这次作答用过提示。'
    }
    if (hintState.state === 'unknown') {
      return '本次提示状态未知（旧记录未保存提示字段）。'
    }
    return '本次未记录使用提示。'
  }
  return verdict.hintUsed ? '这次作答用过提示。' : null
}

const LEARNING_RECORD_LABELS: Record<string, string> = {
  learning_record: '学习记录',
  open_question: '待解决问题',
  correction: '修正',
  next_action: '下一步',
  challenge_result: '已作答',
}

function formatCheckpointTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const now = new Date()
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  if (sameDay) return `今天 ${hh}:${mm}`
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${month}-${day} ${hh}:${mm}`
}

function summarizeCheckpoint(
  checkpoint: StudyThreadCheckpoint,
  pack: PracticePack | null,
  results: Record<string, SubmitPracticePackItemResult>,
): {
  statusLabel: string
  statusTone: 'correct' | 'wrong' | 'neutral'
  summary: string
  timeText: string
} {
  const matchedItem = pack?.items.find(
    (entry) =>
      (checkpoint.promptId &&
        (entry.questionId === checkpoint.promptId || entry.itemId === checkpoint.promptId)) ||
      (checkpoint.learnerQuote &&
        (results[entry.itemId]?.selectedLabel === checkpoint.learnerQuote ||
          results[entry.itemId]?.answerText === checkpoint.learnerQuote)),
  )
  const matchedResult = matchedItem ? results[matchedItem.itemId] : undefined

  let statusLabel = LEARNING_RECORD_LABELS[checkpoint.entryKind] ?? checkpoint.entryKind
  let statusTone: 'correct' | 'wrong' | 'neutral' = 'neutral'
  if (matchedResult) {
    if (matchedResult.result === 'correct') {
      statusLabel = '答对'
      statusTone = 'correct'
    } else if (matchedResult.result === 'wrong') {
      statusLabel = '待补'
      statusTone = 'wrong'
    } else {
      statusLabel = '已作答'
      statusTone = 'neutral'
    }
  } else if (checkpoint.entryKind === 'challenge_result') {
    const raw = checkpoint.checkpointSummary ?? ''
    if (raw.includes('通过') || raw.includes('答对') || raw.includes('正确')) {
      statusLabel = '答对'
      statusTone = 'correct'
    } else if (raw.includes('错') || raw.includes('未通过') || raw.includes('待补')) {
      statusLabel = '待补'
      statusTone = 'wrong'
    } else {
      statusLabel = '已作答'
      statusTone = 'neutral'
    }
  }

  const summary =
    matchedItem?.prompt ||
    checkpoint.checkpointSummary ||
    checkpoint.learnerQuote ||
    checkpoint.evidenceQuote ||
    checkpoint.nextAction ||
    '已保存记录'

  return {
    statusLabel,
    statusTone,
    summary,
    timeText: formatCheckpointTime(checkpoint.createdAt),
  }
}

/**
 * 题型标签与输入方式。
 *
 * 判断/单选/多选是闭集：选项就是全部答案空间，由服务端逐键判定；简答题把
 * 作答文本交给服务端存档，回执里给固定参考要点，并明确写 `judged: false`。这里
 * 不自己判对错，也不把简答题假装成判定题。
 */
const KIND_LABELS: Record<PracticePackItemKind, string> = {
  true_false: '判断',
  single_choice: '单选',
  multiple_choice: '多选',
  short_answer: '简答',
}

/**
 * 题型标签；本界面不认识的 kind 返回 null。
 *
 * 后端的准入清单是第一道闸，但题包是**已存数据**：旧快照、或被缩小的 `PACK_KINDS`
 * 都可能让一个这里没有登记的 kind 出现在界面上。那时不能给一张没有控件、没有提交
 * 入口的空白卡——它看起来像「这题坏了」。调用点拿到 null 时给一句显式说明。
 */
function kindLabelOf(kind: PracticePackItemKind): string | null {
  return KIND_LABELS[kind] ?? null
}

function hasUnsubmittedPracticeDraft(practice: PracticePaneState): boolean {
  const pack = practice.pack
  if (!pack) return false
  return pack.items.some(
    (item) =>
      (practice.draftPicks[item.itemId]?.length ?? 0) > 0 ||
      (practice.draftTexts[item.itemId] ?? '').length > 0,
  )
}

/**
 * 一次出题尝试。取消意图记在这里而不是一个全局键：点一次取消之后，再点一次生成
 * 不能把上一个还没送达的取消意图抹掉——那一次出题还在后端跑。
 */
type PackAttempt = {
  token: number
  idempotencyKey: string
  sessionId: string | null
  /** 用户已经点了取消，还没拿到终态。 */
  cancelRequested: boolean
  /** 这次请求的取消已经发给后端（每张尝试只发一次）。 */
  cancelSent: boolean
}

/** 取消生效时客户端抛的是 AbortError：它不是失败，不能当成「这次出题失败」。 */
function isAbortLike(reason: unknown): boolean {
  return (reason as { name?: unknown } | null)?.name === 'AbortError'
}

type RegenerateConfirmState = {
  hasDraft: boolean
  hasAnsweredProgress: boolean
  answeredCount: number
  totalItems: number
}

export function ThreadPracticePackPane({
  threadId,
  threadRevision,
  checkpoints,
  onAppendToNote,
  noteSync,
  onSubmitted,
  onOpenExplainer,
  onOpenNote,
  onContinueLearning,
  onRefreshThread,
  modelBlockedReason = null,
  modelCapabilityLoading = false,
  hasMaterial = false,
  sourceState,
  onBindMaterial,
  onOpenSource,
  focusRequest = null,
  onFocusRequestHandled,
  inFlightGeneration = null,
}: ThreadPracticePackPaneProps) {
  const hasExplicitSourceState = sourceState !== undefined
  const sourceMode = hasExplicitSourceState
    ? threadSourceMode(sourceState)
    : hasMaterial
      ? 'ready'
      : 'none'
  const materialReady = sourceMode === 'ready'
  const operations = useOperationGate()
  const bridge = useThreadWorkbenchBridge()
  const effectiveRevision =
    typeof threadRevision === 'number'
      ? threadRevision
      : bridge.threadId === threadId && typeof bridge.threadRevision === 'number'
        ? bridge.threadRevision
        : null
  const effectiveRefresh =
    onRefreshThread ?? (bridge.threadId === threadId ? bridge.onRefreshBundle ?? undefined : undefined)
  // 题包内容、作答判定与内容相位只有一份，归 `paneContentStore`（#189）。
  // 本组件只剩纯 UI 状态（提示是否展开、哪道题在看）。
  const { extras, pending: extrasPending } = useStudyThreadEntryExtras()
  const seededPack =
    extras && extras.practicePack.threadId === threadId ? extras.practicePack : null
  const pane = usePaneContent(threadId).practice
  const pack = pane.pack
  const results = pane.submissions
  const loading = pane.phase === 'loading'
  const generating = pane.phase === 'generating'
  const failure = pane.failure
  const submitFailure = pane.submitFailure
  const generateModelFailure = failure?.kind === 'model' ? failure : null
  const modelBlockReason: ModelUnavailableReason | null =
    generateModelFailure?.reason === 'no_credential' && modelBlockedReason === 'credential_unreadable'
      ? 'credential_unreadable'
      : generateModelFailure?.reason ?? modelBlockedReason ?? null
  const modelBlocked = modelBlockReason !== null
  const modelPending = modelCapabilityLoading && !modelBlocked
  // 展开与否是本地 UI 状态；「看过提示」记在 paneContentStore，收起与重挂载都不清。
  const [hintView, setHintView] = useState<{ packKey: string | null; shown: boolean }>({
    packKey: null,
    shown: false,
  })
  const [activeView, setActiveView] = useState<{ packKey: string | null; itemId: string | null }>({
    packKey: null,
    itemId: null,
  })
  const [regenerateConfirm, setRegenerateConfirm] = useState<RegenerateConfirmState | null>(null)
  const [retestVariant, setRetestVariant] = useState<{
    packKey: string | null
    sourceItemId: string
    result: PracticePackRetestVariantResult
  } | null>(null)
  const [retestLoadingItemId, setRetestLoadingItemId] = useState<string | null>(null)
  const [retestFailures, setRetestFailures] = useState<Record<string, string>>({})
  const [retestPicks, setRetestPicks] = useState<string[]>([])
  const [retestText, setRetestText] = useState('')
  const [retestVerdictState, setRetestVerdictState] = useState<{
    packKey: string | null
    variantId: string
    result: SubmitPracticePackRetestVariantResult
  } | null>(null)
  const [retestSubmitting, setRetestSubmitting] = useState(false)
  const [retestSubmitFailures, setRetestSubmitFailures] = useState<Record<string, string>>({})
  const pickedKeys = pane.draftPicks
  const answerTexts = pane.draftTexts
  // 单题聚焦容器：切换题号时把键盘焦点移入当前题卡，不改动任何已保存的作答。
  const activeItemRef = useRef<HTMLLIElement | null>(null)
  const retestVariantRef = useRef<HTMLLIElement | null>(null)
  const summarySectionRef = useRef<HTMLElement | null>(null)
  const handledFocusRequestRef = useRef<number | null>(null)
  // 本轮读取的 token：内存旧缓存先渲染出题包时，服务端最新数据还没回来，
  // 定位请求必须等这一轮读取落地再判定，否则会按旧缓存提前消费（#971）。
  const ownPracticeReadTokenRef = useRef<number | null>(null)
  // 正在跑的那次出题的 AbortController：只在卸载时中止本地等待，会话本身不因此
  // 被后端取消（用户没有取消，只是离开了这个面板）。
  const generationAbortRef = useRef<AbortController | null>(null)
  // 本次出题尝试：取消、切换和第二次点击都靠它判断「这个回调还属于当前这一次」。
  // 「已请求取消」也绑在这里，而不是一个全局的键：第二次点击不能把上一次还没
  // 送达的取消意图清掉。
  const attemptRef = useRef<PackAttempt | null>(null)
  const attemptSeqRef = useRef(0)
  const [cancelRequested, setCancelRequested] = useState(false)
  const [cancelFailure, setCancelFailure] = useState<string | null>(null)
  // 这次出题已经完整的第一道题（#1231）。只活在这一次挂载里：会话收敛、失败、
  // 取消和刷新都会清掉它——它从来不是一个可以恢复的事实，也不是正式题组。
  const [firstQuestion, setFirstQuestion] = useState<PracticePackPreview | null>(null)

  // 用户在本轮读取完成前已手动跳题/聚焦别的题时，新数据到达不得抢回焦点。
  const noticedFocusRequestRef = useRef<{ id: number; manualSeq: number } | null>(null)
  const manualNavigationSeqRef = useRef(0)
  // IME 组合状态记在 ref 里：composition 事件与 keyDown 可能不同步，
  // 组合期间 Enter 不能绕过提交守卫。
  const composingRef = useRef(false)
  const packKey = practicePackKey(pack)
  const activeRetestVariant =
    retestVariant !== null && retestVariant.packKey === packKey ? retestVariant : null
  const activeRetestVariantId = activeRetestVariant?.result.variantId ?? null
  const activeRetestVerdict =
    retestVerdictState !== null &&
    activeRetestVariant !== null &&
    retestVerdictState.packKey === packKey &&
    retestVerdictState.variantId === activeRetestVariant.result.variantId
      ? retestVerdictState.result
      : null
  const pendingSubmission = pane.pendingSubmission
  const submitInFlight = pendingSubmission !== null
  const submittingItemId =
    pendingSubmission && pendingSubmission.packKey === packKey
      ? pendingSubmission.itemId
      : null
  const hintShown = hintView.packKey === packKey && hintView.shown
  const resultShowsHint = Object.values(results).some((result) =>
    result.hintState ? result.hintState.state === 'shown' : result.hintUsed,
  )
  const [revealedItems, setRevealedItems] = useState<Record<string, boolean>>(() => {
    if (typeof window === 'undefined') return {}
    try {
      const raw = window.sessionStorage.getItem('zhifan.practice-coach-reveals')
      if (!raw) return {}
      const parsed = JSON.parse(raw) as unknown
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
        ? (parsed as Record<string, boolean>)
        : {}
    } catch {
      return {}
    }
  })

  const hintUsed = packKey !== null && (
    pane.hintExposedPackKey === packKey || resultShowsHint
  )

  useEffect(() => {
    if (!pack || pack.items.length === 0) return
    if (activeRetestVariant) {
      const variant = activeRetestVariant.result.variant
      threadWorkbenchBridge.setCentralWorkbench(threadId, {
        tab: 'challenge',
        artifact: null,
        practiceItem: {
          itemId: variant.itemId,
          kind: variant.kind,
          prompt: null,
          visibleOptions: [],
          attemptCount: 0,
          hintViewed: false,
          revealRequested: false,
        },
      })
      return
    }
    const currentItem =
      (activeView.packKey === packKey && activeView.itemId
        ? pack.items.find((entry) => entry.itemId === activeView.itemId)
        : null) ??
      pack.items.find((entry) => !results[entry.itemId]) ??
      pack.items[0]
    if (!currentItem) return
    const validKind =
      currentItem.kind === 'true_false' ||
      currentItem.kind === 'single_choice' ||
      currentItem.kind === 'multiple_choice' ||
      currentItem.kind === 'short_answer'
    if (!validKind) return
    const attemptCount = results[currentItem.itemId] ? 1 : 0
    const revealRequested = isCoachRevealed(currentItem, packKey, revealedItems)
    const allowStem = attemptCount >= 1 || revealRequested
    threadWorkbenchBridge.setCentralWorkbench(threadId, {
      tab: 'challenge',
      artifact: null,
      practiceItem: {
        itemId: currentItem.itemId,
        kind: currentItem.kind,
        prompt: allowStem ? currentItem.prompt : null,
        visibleOptions: allowStem
          ? displayedOptions(currentItem).map(({ key, label }) => ({
              key,
              label,
            }))
          : [],
        attemptCount,
        hintViewed: hintUsed || revealRequested,
        revealRequested,
      },
    })
  }, [activeRetestVariant, activeView.itemId, activeView.packKey, hintUsed, pack, packKey, results, revealedItems, threadId])

  function handleAskCoachDirectReveal(item: PracticePackItem) {
    if (generating) return
    const revealKey = `${packKey ?? 'pack'}:${item.itemId}`
    const nextRevealed = { ...revealedItems, [revealKey]: true }
    setRevealedItems(nextRevealed)
    try {
      window.sessionStorage.setItem(
        'zhifan.practice-coach-reveals',
        JSON.stringify(nextRevealed),
      )
    } catch {
      // 忽略受限存储环境。
    }
    paneContentStore.markPracticeHintExposed(threadId)
    const validKind =
      item.kind === 'true_false' ||
      item.kind === 'single_choice' ||
      item.kind === 'multiple_choice' ||
      item.kind === 'short_answer'
    if (validKind) {
      threadWorkbenchBridge.setCentralWorkbench(threadId, {
        tab: 'challenge',
        artifact: null,
        practiceItem: {
          itemId: item.itemId,
          kind: item.kind,
          prompt: item.prompt,
          visibleOptions: displayedOptions(item).map(({ key, label }) => ({
            key,
            label,
          })),
          attemptCount: results[item.itemId] ? 1 : 0,
          hintViewed: true,
          revealRequested: true,
        },
      })
    }
    void recordPracticePackCoachReveal(
      threadId,
      item.itemId,
      coachRevealIdempotencyKey(threadId, item),
    )
      .then(() => {
        paneContentStore.markPracticeItemRevealed(threadId, item.itemId, packKey)
      })
      .catch(() => {})
    agentSession.setDraft(
      '这道题我不太会，请直接给我讲清正确答案、核心原理和容易错的地方。',
    )
    openAgentAndFocus()
  }

  async function handleRequestRetestVariant(item: PracticePackItem) {
    if (generating || retestLoadingItemId !== null) return
    const itemId = item.itemId
    setRetestFailures((prev) => {
      const next = { ...prev }
      delete next[itemId]
      return next
    })
    setRetestLoadingItemId(itemId)
    const key = `retest-variant-${threadId}-${packKey ?? 'pack'}-${itemId}`
    try {
      const result = await requestPracticePackRetestVariant(threadId, itemId, key)
      setRetestVariant({ packKey, sourceItemId: itemId, result })
      setRetestPicks([])
      setRetestText('')
      setRetestVerdictState(null)
      setRetestSubmitFailures((prev) => {
        const next = { ...prev }
        delete next[result.variantId]
        return next
      })
    } catch (error) {
      setRetestFailures((prev) => ({
        ...prev,
        [itemId]: retestVariantFailureMessage(error),
      }))
    } finally {
      setRetestLoadingItemId(null)
    }
  }

  async function handleSubmitRetestVariant(answer: {
    selectedKeys?: string[]
    text?: string
  }) {
    const active = activeRetestVariant
    if (!active || generating || retestSubmitting) return
    const variantId = active.result.variantId
    const sourceItemId = active.result.sourceItemId
    const submittedPackKey = packKey
    const intent = JSON.stringify([
      threadId,
      submittedPackKey,
      variantId,
      answer,
      hintUsed,
    ])
    return operations.run(
      'practice-retest-variant-answer',
      intent,
      async (idempotencyKey) => {
        if (
          paneContentStore.read(threadId).practice.phase === 'generating' ||
          paneContentStore.read(threadId).practice.pendingSubmission
        ) {
          return
        }
        setRetestSubmitting(true)
        setRetestSubmitFailures((prev) => {
          const next = { ...prev }
          delete next[variantId]
          return next
        })
        try {
          const res = await submitPracticePackRetestVariant(
            threadId,
            sourceItemId,
            variantId,
            {
              idempotencyKey,
              ...answer,
              hintUsed,
            },
          )
          setRetestVerdictState({ packKey: submittedPackKey, variantId, result: res })
          paneContentStore.applyPracticeRetestVariantResult(
            threadId,
            sourceItemId,
            res,
            submittedPackKey,
          )
        } catch (error) {
          setRetestSubmitFailures((prev) => ({
            ...prev,
            [variantId]: retestSubmitFailureMessage(error),
          }))
        } finally {
          setRetestSubmitting(false)
        }
      },
    )
  }

  const handleFocusItem = useCallback((itemId: string) => {
    setRetestVariant(null)
    setRetestVerdictState(null)
    setRetestPicks([])
    setRetestText('')
    setActiveView({ packKey, itemId })
    const element = activeItemRef.current
    if (!element) return
    element.focus({ preventScroll: true })
    if (typeof element.scrollIntoView === 'function') {
      element.scrollIntoView({ block: 'nearest' })
    }
  }, [packKey])

  useEffect(() => {
    if (!activeRetestVariantId) return
    const element = retestVariantRef.current
    if (!element) return
    element.focus({ preventScroll: true })
    if (typeof element.scrollIntoView === 'function') {
      element.scrollIntoView({ block: 'nearest' })
    }
  }, [activeRetestVariantId])

  const handleManualFocusItem = useCallback((itemId: string) => {
    manualNavigationSeqRef.current += 1
    handleFocusItem(itemId)
  }, [handleFocusItem])

  useEffect(() => {
    if (!focusRequest) return
    if (handledFocusRequestRef.current === focusRequest.id) return
    if (noticedFocusRequestRef.current?.id !== focusRequest.id) {
      noticedFocusRequestRef.current = {
        id: focusRequest.id,
        manualSeq: manualNavigationSeqRef.current,
      }
    }
    const markHandled = () => {
      noticedFocusRequestRef.current = null
      handledFocusRequestRef.current = focusRequest.id
      onFocusRequestHandled?.(focusRequest.id)
    }
    // 用户已经手动跳题/聚焦别的题：放弃这次自动定位，不抢回焦点也不重复聚焦。
    if (noticedFocusRequestRef.current?.manualSeq !== manualNavigationSeqRef.current) {
      markHandled()
      return
    }
    // 内存旧缓存渲染出来时本轮读取还没完成，等最新数据落地再决定落点。
    const ownReadToken = ownPracticeReadTokenRef.current
    const readSettled =
      ownReadToken !== null && pane.practiceReadSettledToken >= ownReadToken
    if (!readSettled) return
    if (pane.phase === 'loading' || pane.phase === 'generating') return
    if (pane.phase === 'idle' || pane.phase === 'failed' || !pack || pack.items.length === 0) {
      markHandled()
      return
    }
    if (focusRequest.summary) {
      const summary = summarySectionRef.current
      if (summary) {
        summary.focus({ preventScroll: true })
        if (typeof summary.scrollIntoView === 'function') {
          summary.scrollIntoView({ block: 'start' })
        }
      }
      // 小结确实不存在（本组未完成）时同样终止：不等待、不重读、不重复聚焦。
      markHandled()
      return
    }
    if (focusRequest.itemId) {
      const target = pack.items.find((item) => item.itemId === focusRequest.itemId)
      if (target) {
        const targetId = target.itemId
        void Promise.resolve().then(() => handleFocusItem(targetId))
      }
      // 目标 itemId 不在最新题包里（换组/失效）时终止，绝不落到别的题上。
      markHandled()
      return
    }
    markHandled()
  }, [
    focusRequest,
    handleFocusItem,
    onFocusRequestHandled,
    pack,
    pane.phase,
    pane.practiceReadSettledToken,
  ])

  function handleToggleHint() {
    if (paneContentStore.read(threadId).practice.phase === 'generating') return
    const next = !hintShown
    setHintView({ packKey, shown: next })
    if (next) {
      paneContentStore.markPracticeHintExposed(threadId)
      const packIdentity = pack?.packId?.trim() || packKey || 'current'
      void recordPracticePackHintExposure(
        threadId,
        `practice-pack-hint-exposure:${threadId}:${packIdentity}`,
      ).catch(() => {})
    }
  }

  const resolveCached = useCallback(
    (
      nextPack: PracticePack | null,
      submissions: Record<string, SubmitPracticePackItemResult>,
      readToken: number,
    ) => {
      paneContentStore.resolvePracticeRead(threadId, nextPack, submissions, readToken)
    },
    [threadId],
  )

  useEffect(() => {
    // The entry read already answers this pack: wait for it rather than asking
    // the server for the same content a second time.
    if (extrasPending) return
    const controller = new AbortController()
    const readToken = paneContentStore.beginPracticeRead(threadId)
    ownPracticeReadTokenRef.current = readToken
    async function readCached() {
      try {
        const res = await getPracticePack(threadId, controller.signal)
        if (controller.signal.aborted) return
        if (res && !packResponseMatchesThread({ id: threadId }, res)) {
          resolveCached(null, {}, readToken)
          return
        }
        resolveCached(res?.status === 'ready' ? res.pack : null, res?.submissions ?? {}, readToken)
      } catch {
        // 读不到（含主动取消）不是「生成失败」：没有题包就是「未生成」。
        if (controller.signal.aborted) return
        resolveCached(null, {}, readToken)
      }
    }
    const timer = window.setTimeout(() => {
      if (seededPack) {
        if (!packResponseMatchesThread({ id: threadId }, seededPack)) {
          resolveCached(null, {}, readToken)
          return
        }
        resolveCached(
          seededPack.status === 'ready' ? seededPack.pack : null,
          seededPack.submissions ?? {},
          readToken,
        )
        return
      }
      void readCached()
    }, 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [threadId, resolveCached, seededPack, extrasPending])

  /** 每一次出题尝试的序号：用来判断一个异步回调是否还属于当前这一次。 */
  const beginAttempt = useCallback(
    (idempotencyKey: string, sessionId: string | null = null): PackAttempt => {
      attemptSeqRef.current += 1
      const attempt: PackAttempt = {
        token: attemptSeqRef.current,
        idempotencyKey,
        sessionId,
        cancelRequested: false,
        cancelSent: false,
      }
      attemptRef.current = attempt
      setCancelRequested(false)
      setCancelFailure(null)
      setFirstQuestion(null)
      return attempt
    },
    [],
  )

  /** 这个回调是否仍然属于「当前这一次」出题；取消或新一次之后都不是。 */
  const attemptIsCurrent = useCallback(
    (token: number, forThreadId: string) =>
      attemptRef.current?.token === token && forThreadId === threadId,
    [threadId],
  )

  /**
   * 一次出题的收尾：把读到的题包交给 store，或把失败交回面板。
   *
   * 会话链与恢复链都走这里，所以「成功后切到新题组」与「失败保留旧题组」只有
   * 一份判定（`paneContentStore` 的相位 token 仍然是唯一所有者）。
   */
  const settleGeneration = useCallback((
    generationToken: number,
    resolution: PracticePackSessionResolution,
  ) => {
    if (!paneContentStore.resolvePracticeGeneration(
      threadId,
      resolution.pack,
      generationToken,
    )) {
      return
    }
    const nextPackKey = practicePackKey(resolution.pack)
    setHintView({ packKey: nextPackKey, shown: false })
    setActiveView({
      packKey: nextPackKey,
      itemId: resolution.pack?.items[0]?.itemId ?? null,
    })
  }, [threadId])

  /**
   * 重新挂载时继续观察一次在途出题（刷新、切走再回来、第二个窗口）。
   *
   * 依据只有一个：bundle 说这个线程有在途尝试。没有就什么都不做——一次普通挂载
   * 不该产生任何请求，更不该替用户开一次出题（DEF-07）。已经结束的尝试也不走
   * 这里：它的题包由正常的题包读接口给出。
   */
  const inFlightSessionId = inFlightGeneration?.sessionId ?? null
  const recoveryStartRef = useRef<string | null>(null)
  useEffect(() => {
    if (!inFlightSessionId) return
    if (recoveryStartRef.current === inFlightSessionId) return
    if (paneContentStore.read(threadId).practice.phase === 'generating') return
    recoveryStartRef.current = inFlightSessionId
    const generationToken = paneContentStore.beginPracticeGeneration(threadId)
    const controller = new AbortController()
    generationAbortRef.current = controller
    const attempt = beginAttempt(`resume:${inFlightSessionId}`, inFlightSessionId)
    resumePracticePackGeneration(threadId, inFlightSessionId, {
      signal: controller.signal,
      onSession: (session) => {
        if (!attemptIsCurrent(attempt.token, threadId)) return
        if (session.sessionId) attempt.sessionId = session.sessionId
      },
    })
      .then((resolution) => {
        if (controller.signal.aborted) return
        if (!attemptIsCurrent(attempt.token, threadId)) return
        setFirstQuestion(null)
        settleGeneration(generationToken, resolution)
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        if (!attemptIsCurrent(attempt.token, threadId)) return
        paneContentStore.failPractice(threadId, reason, 'generate', generationToken)
      })
      .finally(() => {
        if (generationAbortRef.current === controller) {
          generationAbortRef.current = null
          attemptRef.current = null
        }
      })
    return () => {
      controller.abort()
    }
    // 依赖稳定的标量而不是父组件每次 render 新建的对象：否则父组件一重渲染，
    // 这次恢复就会被中止，出题中的面板无故回到空态。
  }, [inFlightSessionId, threadId, settleGeneration, beginAttempt, attemptIsCurrent])

  /** 本次出题的键作用域：同一个 intent 的重复点击共享一个键。 */
  const intentOf = useCallback(
    (currentPack: PracticePack | null) =>
      JSON.stringify([threadId, practicePackKey(currentPack)]),
    [threadId],
  )

  async function performGenerate() {
    if (paneContentStore.read(threadId).practice.pendingSubmission) return
    if (paneContentStore.read(threadId).practice.phase === 'generating') return
    const current = paneContentStore.read(threadId).practice.pack
    const intent = intentOf(current)
    return operations.run('practice-pack', intent, async (idempotencyKey) => {
      await runOnce(idempotencyKey, current, intent)
    })
  }

  async function runOnce(
    idempotencyKey: string,
    current: PracticePack | null,
    intent: string,
  ) {
    const generationToken = paneContentStore.beginPracticeGeneration(threadId)
    const controller = new AbortController()
    generationAbortRef.current = controller
    const attempt = beginAttempt(idempotencyKey)
    try {
      // 已经有题包时，「换一组 / 重试」要真的出一组新题：后端把
      // `regenerate=true` + 幂等键当作追加一个新版本（失败不覆盖旧题包）。
      // 首次出题仍走内容寻址，已有同内容题包时免费回放。
      //
      // 走会话链（#1229）：后端用一个持久会话行裁决「这次出题由谁跑」，所以
      // 重复点击、刷新、第二个窗口都汇到同一次模型调用；完成后题包仍然从既有
      // 读接口拿（`resolvePracticePackSession` 调用注入的读函数）。
      const resolution = await runPracticePackGeneration(
        threadId,
        current ? { regenerate: true, idempotencyKey } : { idempotencyKey },
        {
          signal: controller.signal,
          onSession: (session) => {
            if (!attemptIsCurrent(attempt.token, threadId)) return
            if (session.sessionId) attempt.sessionId = session.sessionId
            // 取消比会话 id 先到：现在 id 有了，按它精确取消那一次。猜「最近
            // 一次」会取消掉另一个窗口刚发起的那次出题。
            if (attempt.cancelRequested && !attempt.cancelSent) void sendCancel(attempt)
          },
          // 这次尝试自己发起的才读预览：它是一道还没发布的题，只在这一屏先给人看。
          onPreview: (preview) => {
            if (!attemptIsCurrent(attempt.token, threadId)) return
            setFirstQuestion(preview)
          },
        },
      )
      if (controller.signal.aborted) return
      if (!attemptIsCurrent(attempt.token, threadId)) return
      settleGeneration(generationToken, resolution)
    } catch (reason: unknown) {
      if (controller.signal.aborted) return
      if (!attemptIsCurrent(attempt.token, threadId)) return
      setFirstQuestion(null)
      if (attempt.cancelRequested && isAbortLike(reason)) {
        // 取消生效：不是失败，也不是完成。旧题包留在原位可继续作答。
        operations.retire('practice-pack', intent)
        setCancelRequested(false)
        setCancelFailure(null)
        paneContentStore.cancelPracticeGeneration(threadId, generationToken)
        return
      }
      // 后端已经明确答过（失败/中断/取消）：这个键被一个结论占用了，同键再问只会
      // 原样重放那条结论。作废它，下一次点击才是一次新的尝试。结果未知（超时、
      // 连不上后端）时保留这个键：同键重发取回那个可能已经发布的题包。
      if (!isPackRetryableWithSameKey(reason)) {
        operations.retire('practice-pack', intent)
      }
      // 失败保留上一组题；重试按钮再发起一次出题。
      setCancelRequested(false)
      paneContentStore.failPractice(threadId, reason, 'generate', generationToken)
    } finally {
      if (generationAbortRef.current === controller) {
        generationAbortRef.current = null
        attemptRef.current = null
      }
    }
  }

  /**
   * 把这次请求的取消发给后端。
   *
   * 只发一次，且只对**这一次**的会话 id 发：按线程「最近一次」会取消掉另一个窗口
   * 刚发起的那次出题。取消能不能成，由后端返回的终态说了算——它可能已经正式发布
   * 了题包，那就不是一个「已取消」。
   */
  async function sendCancel(attempt: PackAttempt) {
    const sessionId = attempt.sessionId
    if (!sessionId) return
    attempt.cancelSent = true
    try {
      const settled = await cancelPracticePackGeneration(threadId, sessionId)
      if (settled.state === 'cancelled') {
        // 轮询下一拍收敛到 cancelled 后，由 runOnce 的收尾退回旧题包。
        return
      }
      // 服务端给出别的终态（题包已经正式发布）：交给正常收尾读正式题包，不报取消。
      attempt.cancelRequested = false
      setCancelRequested(false)
    } catch {
      // 取消没送达就是没取消：继续追踪这一次出题，并让用户能再点一次。
      attempt.cancelSent = false
      attempt.cancelRequested = false
      setCancelRequested(false)
      setCancelFailure('取消没能送达，这次出题仍在进行。可以再试一次。')
    }
  }

  /**
   * 取消**这一次**出题：只记下意图，等终态再退回。
   *
   * 点了取消就把面板画成「空闲」是伪报——后端可能已经正式发布了题包。所以这里
   * 只标记意图并（在知道会话 id 时）发取消，相位仍停在「生成中」，直到收到
   * `cancelled`（退回旧题）、`completed`（读正式题包）或失败。
   */
  function handleCancelGenerate() {
    const attempt = attemptRef.current
    if (attempt) {
      if (attempt.cancelRequested) return
      attempt.cancelRequested = true
      setCancelRequested(true)
      setCancelFailure(null)
      if (attempt.sessionId && !attempt.cancelSent) void sendCancel(attempt)
      return
    }
    // 没有在跟踪的尝试：中止本地等待，把相位退回读取状态。
    operations.retire(
      'practice-pack',
      intentOf(paneContentStore.read(threadId).practice.pack),
    )
    generationAbortRef.current?.abort()
    generationAbortRef.current = null
    paneContentStore.cancelPracticeGeneration(threadId)
  }

  function handleGenerateRequest() {
    const current = paneContentStore.read(threadId).practice
    if (current.pendingSubmission) return
    const currentPack = current.pack
    if (!currentPack) {
      void performGenerate()
      return
    }
    const totalItems = currentPack.items.length
    const answeredCount = currentPack.items.filter((item) =>
      Boolean(current.submissions[item.itemId]),
    ).length
    const hasDraft = hasUnsubmittedPracticeDraft(current)
    const hasAnsweredProgress = totalItems > 0 && answeredCount > 0
    if (hasDraft || hasAnsweredProgress) {
      setRegenerateConfirm({
        hasDraft,
        hasAnsweredProgress,
        answeredCount,
        totalItems,
      })
      return
    }
    void performGenerate()
  }

  function closeRegenerateConfirm() {
    setRegenerateConfirm(null)
  }

  function confirmRegenerate() {
    if (paneContentStore.read(threadId).practice.pendingSubmission) {
      setRegenerateConfirm(null)
      return
    }
    setRegenerateConfirm(null)
    void performGenerate()
  }

  async function handleSubmitAnswer(
    item: PracticePackItem,
    answer: { selectedKeys?: string[]; text?: string },
  ) {
    const before = paneContentStore.read(threadId).practice
    if (before.phase === 'generating') return
    if (before.pendingSubmission || before.submissions[item.itemId]) return
    const submittedPackKey = packKey
    const intent = JSON.stringify([threadId, submittedPackKey, item.itemId, answer, hintUsed])
    return operations.run('practice-answer', intent, async (idempotencyKey) => {
      if (paneContentStore.read(threadId).practice.phase === 'generating') return
      if (!paneContentStore.beginPracticeSubmission(threadId, item.itemId, submittedPackKey)) {
        return
      }
      setActiveView({ packKey: submittedPackKey, itemId: item.itemId })
      paneContentStore.clearPracticeSubmissionFailure(threadId)
      try {
        const res = await submitPracticePackItem(threadId, item.itemId, {
          idempotencyKey,
          ...answer,
          hintUsed,
        })
        if (
          paneContentStore.recordPracticeSubmission(
            threadId,
            item.itemId,
            res,
            submittedPackKey,
          )
        ) {
          onSubmitted?.({ item, result: res })
        }
      } catch (reason: unknown) {
        paneContentStore.failPracticeSubmission(threadId, reason, submittedPackKey, item.itemId)
      } finally {
        paneContentStore.clearPracticeSubmission(threadId, item.itemId, submittedPackKey)
      }
    })
  }

  function togglePick(itemId: string, key: string) {
    const current = paneContentStore.read(threadId).practice
    if (current.phase === 'generating') return
    const pending = current.pendingSubmission
    if (
      pending &&
      pending.itemId === itemId &&
      (pending.packKey === null || pending.packKey === practicePackKey(current.pack))
    ) {
      return
    }
    paneContentStore.togglePracticeDraftPick(threadId, itemId, key)
  }

  const cancelGenerationButton = (
    <Button
      type="button"
      variant="secondary"
      data-testid="practice-cancel-generate"
      className="h-7 min-h-0 shrink-0 whitespace-nowrap px-2 text-xs"
      disabled={cancelRequested}
      onClick={handleCancelGenerate}
    >
      {cancelRequested ? '正在取消…' : '取消'}
    </Button>
  )
  const cancelFailureNotice = cancelFailure ? (
    <p
      role="alert"
      data-testid="practice-cancel-failed"
      className="text-xs text-[var(--error-text)]"
    >
      {cancelFailure}
    </p>
  ) : null

  return (
    <div data-testid="practice-pack-pane" className="flex flex-1 flex-col gap-4">
      <Dialog
        open={regenerateConfirm !== null}
        onOpenChange={(open) => {
          if (!open) closeRegenerateConfirm()
        }}
        title="换一组练习？"
        description="当前题组的未提交内容与作答进度会受影响"
        data-testid="practice-regenerate-confirm"
        footer={
          <>
            <Button type="button" variant="ghost" onClick={closeRegenerateConfirm}>
              取消
            </Button>
            <Button type="button" variant="primary" onClick={confirmRegenerate} disabled={submitInFlight}>
              继续换组
            </Button>
          </>
        }
      >
        <div className="space-y-2 text-sm leading-relaxed text-[var(--ink)]">
          {regenerateConfirm?.hasDraft && (
            <p>
              当前题组还有未提交的草稿。确认换组后，这些草稿会被清除，且无法恢复。
            </p>
          )}
          {regenerateConfirm?.hasAnsweredProgress && (
            <p>
              当前题组已作答 {regenerateConfirm.answeredCount} / {regenerateConfirm.totalItems}{' '}
              题。换组后，
              {regenerateConfirm.answeredCount < regenerateConfirm.totalItems
                ? '未完成题目的作答进度与草稿会清除；'
                : '本组题目的作答判定与草稿会清除；'}
              已提交的作答记录仍保留。
            </p>
          )}
          <p className="text-xs text-[var(--secondary)]">取消不会发起新的出题请求。</p>
        </div>
      </Dialog>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2">
        <div className="flex items-center gap-2">
          <Icon icon={HelpCircle} className="h-5 w-5 text-[var(--primary)]" />
          <h3 className="text-sm font-semibold text-[var(--ink)]">巩固练习</h3>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {pack?.hint && (
            <Button
              type="button"
              variant="secondary"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
              aria-expanded={hintShown}
              disabled={generating}
              title={generating ? '生成新题组期间当前题目暂时只读' : undefined}
              onClick={handleToggleHint}
            >
              <Icon icon={Lightbulb} className="size-4" iconClassName="size-4" />
              {hintShown ? '收起提示' : '查看提示'}
            </Button>
          )}
          {pack && !modelBlocked && !modelPending && (
            <Button
              type="button"
              variant="secondary"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
              disabled={generating || submitInFlight}
              onClick={() => handleGenerateRequest()}
            >
              <Icon icon={RefreshCw} className="size-4" iconClassName="size-4" />
              换一组练习
            </Button>
          )}
        </div>
      </div>

      {pane.draftSaveFailed && (
        <p
          role="status"
          data-testid="practice-draft-save-failed"
          className="rounded-control border border-[var(--border-soft)] bg-[var(--surface-soft)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          草稿未能暂存到本机，当前进度在本次页面内仍然可用。
        </p>
      )}

      {failure && (
        <div
          role="alert"
          data-testid="practice-failure"
          data-failure-kind={failure.kind}
          className="space-y-2 border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          {failure.kind === 'model' ? (
            <ModelGuidance reason={modelBlockReason ?? failure.reason} />
          ) : (
            <p>{failure.message}</p>
          )}
          {/* 没有可保留的旧题包时，下面的空状态主按钮就是重试入口，不重复给第二个。 */}
          {failure.kind !== 'model' && failure.retry && pack && !modelBlocked && (
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                disabled={generating || submitInFlight}
                onClick={() => handleGenerateRequest()}
              >
                <Icon icon={RefreshCw} className="h-5 w-5" />
                重试出题
              </Button>
            </div>
          )}
        </div>
      )}

      {!generateModelFailure && modelBlockReason && (
        <div
          data-testid="practice-model-blocked"
          className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          <ModelGuidance reason={modelBlockReason} />
        </div>
      )}

      {submitFailure && (
        <div
          role="alert"
          data-testid="practice-submit-failure"
          className="border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          {submitFailure.kind === 'model' ? (
            <ModelGuidance reason={submitFailure.reason} />
          ) : (
            <p>{submitFailure.message}</p>
          )}
        </div>
      )}

      {hintShown && pack?.hint && (
        <div className="border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]">
          提示：{pack.hint}
        </div>
      )}

      {generating && firstQuestion && (
        <div
          data-testid="practice-first-question"
          className="space-y-1 rounded-control border border-dashed border-[var(--border-soft)] bg-[var(--surface-soft)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
        >
          <p className="font-medium text-[var(--ink)]">
            第一道题已经出来，整套题还在生成
          </p>
          <p className="text-[var(--ink)]">{firstQuestion.prompt}</p>
          {firstQuestion.options.length > 0 && (
            <ul className="space-y-1">
              {firstQuestion.options.map((option) => (
                <li key={option.key}>· {option.label}</li>
              ))}
            </ul>
          )}
          <p>这只是预览，不能作答；整套题生成后才可以提交。</p>
        </div>
      )}

      {loading && !pack ? (
        <p className="py-6 text-sm text-[var(--secondary)]">正在读取本节练习…</p>
      ) : !pack || pack.items.length === 0 ? (
        <div className="space-y-3 py-2">
          <p className="text-sm text-[var(--secondary)]">尚未生成本节练习题。</p>
          {!modelBlocked && !modelPending && (
            <Button
              type="button"
              variant="primary"
              className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
              disabled={generating || submitInFlight}
              onClick={() => handleGenerateRequest()}
            >
              <Icon icon={Cpu} className="h-5 w-5" />
              {generating ? '正在出题…' : '生成本节练习'}
            </Button>
          )}
          {modelPending && (
            <p role="status" data-testid="practice-model-loading" className="text-xs text-[var(--secondary)]">
              正在读取模型状态…
            </p>
          )}
          {modelBlocked && materialReady && onOpenSource && (
            <Button
              type="button"
              variant="primary"
              className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
              onClick={onOpenSource}
            >
              <Icon icon={ArrowLeft} className="h-5 w-5" />
              查看原文对照
            </Button>
          )}
          {hasExplicitSourceState && sourceMode === 'invalid' && (
            <div
              role="status"
              data-testid="practice-source-invalid"
              className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
            >
              <p className="min-w-0 flex-1 leading-relaxed">
                {THREAD_SOURCE_COPY.invalidSourceSummary(
                  sourceState.status === 'missing' ? 'missing' : 'unlocatable',
                )}
              </p>
              {onBindMaterial && (
                <Button
                  type="button"
                  variant="secondary"
                  className="h-7 min-h-0 shrink-0 px-2 text-xs"
                  onClick={onBindMaterial}
                >
                  {THREAD_SOURCE_COPY.rebindAction}
                </Button>
              )}
            </div>
          )}
          {hasExplicitSourceState && sourceMode === 'none' && (
            <div
              data-testid="practice-free-topic-hint"
              className="flex flex-wrap items-center justify-between gap-2 rounded-control bg-[var(--surface-soft)] px-3 py-2 text-xs text-[var(--secondary)]"
            >
              <p className="min-w-0 flex-1 leading-relaxed">
                {modelBlocked
                  ? THREAD_SOURCE_COPY.freeTopicPracticeModelBlocked
                  : THREAD_SOURCE_COPY.freeTopicPracticeNotice}
              </p>
              {onBindMaterial && (
                <Button
                  type="button"
                  variant="ghost"
                  className="h-7 min-h-0 shrink-0 px-2 text-xs"
                  onClick={onBindMaterial}
                >
                  {THREAD_SOURCE_COPY.bindAction}
                </Button>
              )}
            </div>
          )}
          {generating && (
            <div
              role="status"
              data-testid="practice-generating"
              className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-[var(--primary)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
            >
              <span>
                {cancelRequested
                  ? '正在取消这次出题，收到后端终态后回到原来的题组…'
                  : '正在出题，通常需要 20–40 秒，请稍候…'}
              </span>
              {cancelGenerationButton}
              {cancelFailureNotice}
            </div>
          )}
        </div>
      ) : (
        <div data-testid="practice-pack-body" className="flex flex-1 flex-col gap-4">
          {(() => {
            const totalItems = pack.items.length
            const answeredCount = pack.items.filter((entry) => Boolean(results[entry.itemId])).length
            const percent = totalItems > 0 ? Math.round((answeredCount / totalItems) * 100) : 0
            const activeItem =
              (activeView.packKey === packKey && activeView.itemId
                ? pack.items.find((entry) => entry.itemId === activeView.itemId)
                : undefined) ??
              pack.items.find((entry) => !results[entry.itemId]) ??
              pack.items[0]
            const activeIdx = pack.items.findIndex((entry) => entry.itemId === activeItem.itemId)
            const verdict = results[activeItem.itemId]
            // null = 已存题包里出现了本界面不支持的 kind，下面给显式说明而不是空卡。
            const kindLabel = kindLabelOf(activeItem.kind)
            const isCorrect = verdict?.result === 'correct'
            // 简答题：服务端只存档、不比较（回执 `judged: false`），不能显示成判错。
            const isUnjudged = verdict?.judged === false
            const isPendingJudgement =
              Boolean(verdict) &&
              (isUnjudged ||
                (verdict?.result !== 'correct' && verdict?.result !== 'wrong'))
            // 未判定是中性的存档回执：中性色 + 存档图标，不用判错的叉号与警告色。
            const verdictTone = isCorrect ? 'correct' : isPendingJudgement ? 'unjudged' : 'wrong'
            const verdictGlyph = isCorrect ? CheckCircle2 : isPendingJudgement ? NotebookPen : XCircle
            const showCoachReview =
              typeof effectiveRevision === 'number' &&
              Boolean(verdict && (verdict.wrongOrHint || verdict.result === 'wrong' || isPendingJudgement))
            const isSubmitting = submittingItemId === activeItem.itemId
            const nextItem = verdict ? findNextUnansweredItem(pack.items, results, activeIdx) : null
            const entryText = verdict
              ? practicePitfallEntryText(
                  activeItem.prompt,
                  verdict.noteTakeaway || verdict.correctExplanation,
                )
              : ''
            const inNote = noteSync
              ? noteSync.available && hasPitfallEntry(noteSync.body, entryText)
              : false
            const isNoted = inNote
            let entryState:
              | 'unavailable'
              | 'ready'
              | 'appended'
              | 'saving'
              | 'failed'
              | 'conflict'
              | 'saved'
            if (!noteSync || !noteSync.available) entryState = 'unavailable'
            else if (!inNote) entryState = 'ready'
            else if (noteSync.saveError) {
              entryState = noteSync.hasConflict ? 'conflict' : 'failed'
            } else if (noteSync.saving) entryState = 'saving'
            else if (noteSync.dirty) entryState = 'appended'
            else entryState = 'saved'
            const entryLabel =
              entryState === 'failed'
                ? '已追加 · 保存失败'
                : entryState === 'conflict'
                  ? '已追加 · 保存冲突'
                  : entryState === 'saving'
                    ? '保存中…'
                    : entryState === 'appended'
                      ? '已记入（待保存）'
                      : entryState === 'saved'
                        ? '已记入 ✓'
                        : '记入笔记'
            const canAppend = entryState === 'ready'
            return (
              <>
                <PracticePackSummary
                  pack={pack}
                  results={results}
                  sectionRef={summarySectionRef}
                  onFocusItem={handleManualFocusItem}
                  onOpenNote={onOpenNote}
                  onContinueLearning={onContinueLearning}
                  onRegenerate={() => handleGenerateRequest()}
                  modelBlocked={modelBlocked}
                  modelPending={modelPending}
                  generating={generating}
                  submitInFlight={submitInFlight}
                />
                <div
                  data-testid="practice-progress-bar"
                  className="space-y-2 rounded-control border border-[var(--border-soft)] bg-[var(--surface)] px-3 py-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-medium text-[var(--ink)] tabular-nums">
                      进度：{answeredCount} / {totalItems} 题已作答
                    </span>
                    <div
                      role="progressbar"
                      aria-label="本组练习完成进度"
                      aria-valuemin={0}
                      aria-valuemax={totalItems}
                      aria-valuenow={answeredCount}
                      className="h-2 w-28 overflow-hidden rounded-full bg-[var(--surface-soft)]"
                    >
                      <div
                        className="h-full bg-[var(--primary)]"
                        style={{ width: `${percent}%` }}
                      />
                    </div>
                  </div>
                  <nav aria-label="题号导航" className="flex flex-wrap gap-2">
                    {pack.items.map((entry, navIndex) => {
                      const entryVerdict = results[entry.itemId]
                      const isCurrent = entry.itemId === activeItem.itemId
                      const entryCorrect = entryVerdict?.result === 'correct'
                      const entryPendingJudgement =
                        Boolean(entryVerdict) &&
                        (entryVerdict?.judged === false ||
                          (entryVerdict?.result !== 'correct' && entryVerdict?.result !== 'wrong'))
                      const statusText = !entryVerdict
                        ? '未作答'
                        : entryCorrect
                          ? '回答正确'
                          : entryPendingJudgement
                            ? '待判断'
                            : '需复盘'
                      const chipClass = !entryVerdict
                        ? isCurrent
                          ? 'border-[var(--primary)] bg-[var(--brand-blue-soft)] text-[var(--primary)]'
                          : 'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)] hover:bg-[var(--state-hover)]'
                        : entryCorrect
                          ? 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]'
                          : entryPendingJudgement
                            ? 'border-[var(--border)] bg-[var(--surface-soft)] text-[var(--ink)]'
                            : 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                      return (
                        <button
                          key={entry.itemId}
                          type="button"
                          aria-current={isCurrent ? 'step' : undefined}
                          aria-label={`跳到第 ${navIndex + 1} 题（${statusText}）`}
                          onClick={() => handleManualFocusItem(entry.itemId)}
                          className={`inline-flex min-h-7 items-center gap-1 rounded-control border px-2 text-xs font-medium tabular-nums transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${chipClass} ${isCurrent ? 'ring-2 ring-[var(--ring)]' : ''}`}
                        >
                          <span>{navIndex + 1}</span>
                          {entryVerdict && (
                            <Icon
                              icon={
                                entryCorrect
                                  ? CheckCircle2
                                  : entryPendingJudgement
                                    ? NotebookPen
                                    : XCircle
                              }
                              className="size-3.5"
                              iconClassName="size-3.5"
                            />
                          )}
                        </button>
                      )
                    })}
                  </nav>
                </div>
                {generating && (
                  <div
                    role="status"
                    data-testid="practice-regenerating"
                    className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-[var(--primary)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
                  >
                    <span>
                      {cancelRequested
                        ? '正在取消这次出题，收到后端终态后回到原来的题组…'
                        : '正在生成新的题组（通常需要 20–40 秒），当前题目暂时只读；生成完成后会切换到新题组，失败则恢复原题可作答。'}
                    </span>
                    {cancelGenerationButton}
                    {cancelFailureNotice}
                  </div>
                )}
                <ol data-testid="practice-item-list" className="flex flex-1 flex-col list-none">
                  <li
                    ref={activeItemRef}
                    tabIndex={-1}
                    data-testid="practice-active-item"
                    className="flex flex-1 flex-col gap-3 rounded-card border border-[var(--border-soft)] bg-[var(--paper)] p-4 focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <p className="text-sm font-medium leading-relaxed text-[var(--ink)]">
                        <span className="mr-2 text-xs font-semibold tabular-nums text-[var(--primary)]">
                          {activeIdx + 1}.
                        </span>
                        {activeItem.prompt}
                        {activeItem.kind === 'multiple_choice' && (
                          <span className="ml-1 text-xs font-normal text-[var(--secondary)]">
                            （可多选）
                          </span>
                        )}
                      </p>
                      {kindLabel === null && (
                        <span className="shrink-0 whitespace-nowrap rounded-control bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]">
                          未知题型
                        </span>
                      )}
                      {isCoachRevealed(activeItem, packKey, revealedItems) && (
                        <span
                          data-testid="practice-needs-review-tag"
                          className="shrink-0 whitespace-nowrap rounded-control border border-[var(--warning-border)] bg-[var(--warning-bg)] px-2 py-1 text-xs font-medium text-[var(--warning-text)]"
                        >
                          教练已讲 · 需回看
                        </span>
                      )}
                    </div>
                    {isCoachRevealed(activeItem, packKey, revealedItems) && kindLabel !== null && (
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          type="button"
                          variant="secondary"
                          data-testid="practice-retest-variant-button"
                          disabled={generating || retestLoadingItemId === activeItem.itemId}
                          className="h-7 min-h-0 shrink-0 whitespace-nowrap px-2 text-xs"
                          onClick={() => void handleRequestRetestVariant(activeItem)}
                        >
                          {retestLoadingItemId === activeItem.itemId
                            ? '正在生成复测题…'
                            : '重新独立测一次'}
                        </Button>
                      </div>
                    )}
                    {retestFailures[activeItem.itemId] && (
                      <p
                        role="alert"
                        data-testid="practice-retest-error"
                        className="border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--warning-text)]"
                      >
                        {retestFailures[activeItem.itemId]}
                      </p>
                    )}
                    {!verdict && kindLabel !== null && (
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          type="button"
                          variant="ghost"
                          data-testid="practice-ask-coach-reveal"
                          disabled={generating}
                          className="h-7 min-h-0 px-2 text-xs text-[var(--secondary)]"
                          onClick={() => handleAskCoachDirectReveal(activeItem)}
                        >
                          不会，请教练直接讲（记为需回看）
                        </Button>
                      </div>
                    )}

                    {kindLabel === null ? (
                      <p
                        data-testid="practice-unsupported-kind"
                        className="border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--warning-text)]"
                      >
                        这道题的题型（{activeItem.kind}）还不在界面支持范围内，所以没有作答控件。本组其它题目照常作答，也可以换一组练习。
                      </p>
                    ) : activeItem.kind === 'short_answer' ? (
                      <div data-testid="practice-short-answer" className="flex flex-1 flex-col gap-2">
                        <textarea
                          aria-label={`第 ${activeIdx + 1} 题作答`}
                          data-testid={`practice-answer-text-${activeItem.itemId}`}
                          value={verdict?.answerText ?? answerTexts[activeItem.itemId] ?? ''}
                          readOnly={Boolean(verdict) || generating || isSubmitting}
                          placeholder="用自己的话写出关键要点…"
                          onCompositionStart={() => {
                            composingRef.current = true
                          }}
                          onCompositionEnd={() => {
                            composingRef.current = false
                          }}
                          onKeyDown={(event) => {
                            if (
                              !verdict &&
                              !isSubmitting &&
                              !generating &&
                              event.key === 'Enter' &&
                              (event.ctrlKey || event.metaKey) &&
                              !event.nativeEvent.isComposing &&
                              !composingRef.current &&
                              event.keyCode !== 229
                            ) {
                              const trimmed = (answerTexts[activeItem.itemId] ?? '').trim()
                              if (trimmed.length > 0) {
                                event.preventDefault()
                                void handleSubmitAnswer(activeItem, { text: trimmed })
                              }
                            }
                          }}
                          onChange={(event) => {
                            if (generating || isSubmitting) return
                            paneContentStore.setPracticeDraftText(
                              threadId,
                              activeItem.itemId,
                              event.target.value,
                            )
                          }}
                          rows={4}
                          className="min-h-24 w-full flex-1 rounded-control border border-[var(--field-border)] bg-[var(--surface)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                        />
                        {!verdict && (
                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              type="button"
                              variant="secondary"
                              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                              disabled={
                                generating ||
                                isSubmitting ||
                                (answerTexts[activeItem.itemId] ?? '').trim().length === 0
                              }
                              onClick={() =>
                                void handleSubmitAnswer(activeItem, {
                                  text: (answerTexts[activeItem.itemId] ?? '').trim(),
                                })
                              }
                            >
                              {isSubmitting ? '正在提交…' : '提交答案'}
                            </Button>
                            <kbd className="text-xs text-[var(--muted)]">{formatPlatformShortcut('Enter')}</kbd>
                          </div>
                        )}
                      </div>
                    ) : (
                      <>
                        <div className="grid gap-2 sm:grid-cols-2">
                          {displayedOptions(activeItem).map((opt) => {
                            const chosen = verdict
                              ? selectedKeysOf(verdict).includes(opt.key)
                              : (pickedKeys[activeItem.itemId] ?? []).includes(opt.key)
                            const correctOpt = verdict
                              ? correctKeysOf(verdict).includes(opt.key)
                              : false
                            let pillClass =
                              'border-[var(--field-border)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--state-hover)]'
                            if (verdict) {
                              if (correctOpt) {
                                pillClass =
                                  'border-[var(--success-border)] bg-[var(--success-bg)] font-semibold text-[var(--success-text)]'
                              } else if (verdict.result !== 'correct' && chosen) {
                                pillClass =
                                  'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]'
                              } else {
                                pillClass =
                                  'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)] opacity-75'
                              }
                            } else if (chosen) {
                              pillClass =
                                'border-[var(--primary)] bg-[var(--surface-soft)] text-[var(--ink)]'
                            }
                            const checkboxClass = verdict
                              ? correctOpt
                                ? 'border-[var(--success-border)] bg-[var(--success-text)] text-[var(--on-primary)]'
                                : chosen
                                  ? 'border-[var(--error-border)] bg-[var(--error-text)] text-[var(--on-primary)]'
                                  : 'border-[var(--border)] bg-[var(--panel-bg)]'
                              : chosen
                                ? 'border-[var(--primary)] bg-[var(--primary)] text-[var(--on-primary)]'
                                : 'border-[var(--field-border)] bg-[var(--paper)]'
                            return (
                              <button
                                key={opt.key}
                                type="button"
                                aria-pressed={activeItem.kind === 'multiple_choice' ? chosen : undefined}
                                disabled={Boolean(verdict) || isSubmitting || generating}
                                onClick={() => {
                                  if (generating) return
                                  if (activeItem.kind === 'multiple_choice') {
                                    togglePick(activeItem.itemId, opt.key)
                                  } else {
                                    void handleSubmitAnswer(activeItem, {
                                      selectedKeys: [opt.key],
                                    })
                                  }
                                }}
                                className={`flex min-h-10 items-center justify-between gap-2 rounded-control border px-3 py-2 text-left text-sm transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${pillClass}`}
                              >
                                <span className="inline-flex items-center gap-2">
                                  {activeItem.kind === 'multiple_choice' && (
                                    <span
                                      aria-hidden="true"
                                      data-testid={`mc-checkbox-${opt.key}`}
                                      className={`inline-flex size-4 shrink-0 items-center justify-center rounded-[3px] border transition-colors ${checkboxClass}`}
                                    >
                                      {(chosen || (verdict && correctOpt)) && (
                                        <Check className="size-3" strokeWidth={2.5} />
                                      )}
                                    </span>
                                  )}
                                  {activeItem.kind === 'single_choice' && (
                                    <span
                                      aria-hidden="true"
                                      data-testid={`sc-radio-${opt.key}`}
                                      className={`inline-flex size-4 shrink-0 items-center justify-center rounded-full border transition-colors ${checkboxClass}`}
                                    >
                                      {(chosen || (verdict && correctOpt)) && (
                                        <span className="size-1.5 rounded-full bg-[var(--on-primary)]" />
                                      )}
                                    </span>
                                  )}
                                  <span>
                                    {activeItem.kind !== 'true_false' && (
                                      <span className="mr-2 font-semibold">{opt.letter}.</span>
                                    )}
                                    {opt.label}
                                  </span>
                                </span>
                                {verdict && correctOpt && (
                                  <span
                                    aria-hidden="true"
                                    className="inline-flex shrink-0 items-center gap-1 text-xs font-medium"
                                  >
                                    <Icon icon={CheckCircle2} className="size-3.5" iconClassName="size-3.5" />
                                    正确
                                  </span>
                                )}
                                {verdict && !correctOpt && chosen && (
                                  <span
                                    aria-hidden="true"
                                    className="inline-flex shrink-0 items-center gap-1 text-xs font-medium"
                                  >
                                    <Icon icon={XCircle} className="size-3.5" iconClassName="size-3.5" />
                                    已选
                                  </span>
                                )}
                              </button>
                            )
                          })}
                        </div>
                        {activeItem.kind === 'multiple_choice' && !verdict && (
                          <Button
                            type="button"
                            variant="secondary"
                            className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                            disabled={
                              generating ||
                              isSubmitting ||
                              (pickedKeys[activeItem.itemId] ?? []).length === 0
                            }
                            onClick={() =>
                              void handleSubmitAnswer(activeItem, {
                                selectedKeys: pickedKeys[activeItem.itemId] ?? [],
                              })
                            }
                          >
                            {isSubmitting ? '正在提交…' : '提交答案'}
                          </Button>
                        )}
                      </>
                    )}

                    {verdict && (
                      <div
                        data-testid="practice-verdict-banner"
                        data-tone={verdictTone}
                        className={`space-y-2 border-l-2 p-3 text-xs ${
                          isCorrect
                            ? 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]'
                            : isPendingJudgement
                              ? 'border-[var(--border)] bg-[var(--surface-soft)] text-[var(--ink)]'
                              : 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="inline-flex items-center gap-1 font-semibold">
                            <Icon icon={verdictGlyph} className="h-5 w-5" />
                            {isCorrect
                              ? '回答正确'
                              : isUnjudged
                                ? '参考要点'
                                : isPendingJudgement
                                  ? '已记录作答'
                                  : `参考答案：${verdict.correctLabel}`}
                            {isPendingJudgement ? (
                              <span
                                data-testid="practice-feedback-pending-judgement"
                                className="ml-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs font-medium text-[var(--ink)]"
                              >
                                {isUnjudged ? '未自动判定' : '待判断'}
                              </span>
                            ) : null}
                          </span>
                          <span className="inline-flex shrink-0 items-center gap-1">
                            {entryState === 'failed' && noteSync?.onRetrySave && (
                              <button
                                type="button"
                                data-testid={`practice-retry-note-save-${activeItem.itemId}`}
                                disabled={generating}
                                onClick={() => {
                                  if (generating) return
                                  noteSync.onRetrySave?.()
                                }}
                                className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-control px-2 py-1 text-xs font-medium text-[var(--error-text)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                              >
                                重试保存
                              </button>
                            )}
                            <button
                              type="button"
                              disabled={!canAppend || generating}
                              data-testid={`practice-append-note-${activeItem.itemId}`}
                              data-noted={isNoted ? 'true' : 'false'}
                              data-note-entry-state={entryState}
                              title={
                                entryState === 'unavailable'
                                  ? '坑点笔记不可用，无法记入。'
                                  : entryState === 'failed' || entryState === 'conflict'
                                    ? noteSync?.saveError ?? undefined
                                    : undefined
                              }
                              onClick={() => {
                                if (!canAppend || generating) return
                                onAppendToNote(entryText)
                              }}
                              className={`inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-control px-2 py-1 text-xs font-medium focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:cursor-default ${
                                isNoted
                                  ? 'text-[var(--success-text)]'
                                  : 'text-[var(--ink)] hover:bg-[var(--state-hover)] disabled:opacity-60'
                              }`}
                            >
                              <Icon
                                icon={isNoted ? Check : StickyNote}
                                className="h-5 w-5"
                                iconClassName="h-5 w-5"
                              />
                              {entryLabel}
                            </button>
                          </span>
                        </div>
                        <p className="leading-relaxed">{verdict.correctExplanation}</p>
                        {isUnjudged && (
                          <p data-testid="practice-not-judged" className="leading-relaxed">
                            这道题只保存你的作答，没有自动判定；对照参考要点自己确认。
                          </p>
                        )}
                        {verdict.wrongOrHint && (
                          <p data-testid="practice-review-receipt" className="leading-relaxed">
                            {verdict.review?.scheduled
                              ? '已按服务端回执排入下次复查。'
                              : '本次没有复查排期回执。'}
                          </p>
                        )}
                        {verdict.wrongOrHint && (
                          <div className="flex flex-wrap items-center gap-2">
                            {onOpenExplainer && (
                              <button
                                type="button"
                                data-testid="practice-back-to-model"
                                onClick={onOpenExplainer}
                                className="inline-flex items-center gap-1 whitespace-nowrap rounded-control px-2 py-1 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                              >
                                <Icon icon={ArrowLeft} className="h-5 w-5" />
                                回到 1. 讲解
                              </button>
                            )}
                            {!modelBlocked && (
                              <button
                                type="button"
                                data-testid="practice-ask-coach"
                                disabled={generating}
                                onClick={() => {
                                  if (generating) return
                                  agentSession.setDraft(
                                    `这道题我卡住了：「${activeItem.prompt}」。${
                                      isPendingJudgement
                                        ? '请帮我看看我的作答思路哪里需要补充。'
                                        : `参考答案是「${verdict.correctLabel}」，请帮我点破可能的直觉盲区。`
                                    }`,
                                  )
                                  openAgentAndFocus()
                                }}
                                className="inline-flex items-center gap-1 whitespace-nowrap rounded-control px-2 py-1 text-xs font-medium text-[var(--primary)] hover:bg-[var(--brand-blue-soft)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:cursor-default disabled:opacity-60"
                              >
                                <Icon icon={Cpu} className="h-4 w-4" />
                                让教练点破盲区
                              </button>
                            )}
                          </div>
                        )}
                        {showCoachReview && !modelBlocked && typeof effectiveRevision === 'number' && (
                          <CoachReviewAction
                            threadId={threadId}
                            threadRevision={effectiveRevision}
                            submissionRef={{ kind: 'practice_pack_item', itemId: activeItem.itemId }}
                            pendingJudgement={isPendingJudgement}
                            disabled={generating}
                            onRefreshThread={effectiveRefresh}
                          />
                        )}
                        {verdict.wrongOrHint ? (
                          <div data-testid="practice-next-step" className="space-y-2">
                            <p className="leading-relaxed">
                              {verdictHintStatusText(verdict)}
                              {nextItem
                                ? hintUsed
                                  ? '本组已展示提示，也可以直接接着做下一题。'
                                  : '上面的解释可以对照着看。本组还有题目没作答，接着判断。'
                                : '本组题目已全部作答。'}
                            </p>
                            {nextItem ? (
                              <Button
                                type="button"
                                variant="primary"
                                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                                onClick={() => handleManualFocusItem(nextItem.itemId)}
                              >
                                下一题
                                <Icon icon={ArrowRight} className="size-4" iconClassName="size-4" />
                              </Button>
                            ) : modelBlocked ? (
                              <p className="text-[var(--secondary)]">配置模型后可换一组练习继续。</p>
                            ) : modelPending ? (
                              <p className="text-[var(--secondary)]">正在读取模型状态…</p>
                            ) : null}
                          </div>
                        ) : (
                          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                            {nextItem ? (
                              <Button
                                type="button"
                                variant="primary"
                                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                                onClick={() => handleManualFocusItem(nextItem.itemId)}
                              >
                                下一题
                                <Icon icon={ArrowRight} className="size-4" iconClassName="size-4" />
                              </Button>
                            ) : (
                              <span className="text-xs text-[var(--secondary)]">本组练习已全部作答。</span>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </li>
                  {activeRetestVariant && (() => {
                    const variant = activeRetestVariant.result.variant
                    const variantVerdict = activeRetestVerdict
                    const variantFailure =
                      retestSubmitFailures[activeRetestVariant.result.variantId]
                    const variantSubmitting = retestSubmitting
                    const isShortVariant = variant.kind === 'short_answer'
                    const variantCorrect = variantVerdict?.result === 'correct'
                    const variantUnjudged = variantVerdict?.judged === false
                    const variantAnswerText = variantVerdict?.answerText ?? retestText
                    const variantTone = variantCorrect
                      ? 'correct'
                      : variantUnjudged
                        ? 'unjudged'
                        : 'wrong'
                    return (
                      <li
                        ref={retestVariantRef}
                        tabIndex={-1}
                        data-testid="practice-retest-variant"
                        className="mt-3 flex flex-col gap-3 rounded-card border border-[var(--primary)] bg-[var(--paper)] p-4 focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-[var(--primary)]">
                            独立复测 · 同概念变体
                          </span>
                          <span className="text-xs text-[var(--secondary)]">
                            来自第{' '}
                            {(pack.items.findIndex(
                              (entry) => entry.itemId === activeRetestVariant.sourceItemId,
                            ) + 1) || activeIdx + 1}{' '}
                            题
                          </span>
                        </div>
                        <p
                          data-testid="practice-retest-variant-prompt"
                          className="text-sm font-medium leading-relaxed text-[var(--ink)]"
                        >
                          {variant.prompt}
                        </p>
                        {isShortVariant ? (
                          <div className="flex flex-col gap-2">
                            <textarea
                              aria-label="复测题作答"
                              data-testid="practice-retest-text-input"
                              value={variantAnswerText}
                              readOnly={Boolean(variantVerdict) || variantSubmitting || generating}
                              placeholder="用自己的话写出关键要点…"
                              onChange={(event) => {
                                if (generating || variantSubmitting) return
                                setRetestText(event.target.value)
                              }}
                              rows={3}
                              className="min-h-20 w-full rounded-control border border-[var(--field-border)] bg-[var(--surface)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                            />
                            {!variantVerdict && (
                              <div className="flex flex-wrap items-center gap-2">
                                <Button
                                  type="button"
                                  variant="secondary"
                                  className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                                  disabled={
                                    generating ||
                                    variantSubmitting ||
                                    retestText.trim().length === 0
                                  }
                                  onClick={() =>
                                    void handleSubmitRetestVariant({
                                      text: retestText.trim(),
                                    })
                                  }
                                >
                                  {variantSubmitting ? '正在提交…' : '提交答案'}
                                </Button>
                              </div>
                            )}
                          </div>
                        ) : (
                          <>
                            <div className="grid gap-2 sm:grid-cols-2">
                              {displayedOptions(variant).map((opt) => {
                                const chosen = variantVerdict
                                  ? selectedKeysOf(variantVerdict).includes(opt.key)
                                  : retestPicks.includes(opt.key)
                                const correctOpt = variantVerdict
                                  ? correctKeysOf(variantVerdict).includes(opt.key)
                                  : false
                                let pillClass =
                                  'border-[var(--field-border)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--state-hover)]'
                                if (variantVerdict) {
                                  if (correctOpt) {
                                    pillClass =
                                      'border-[var(--success-border)] bg-[var(--success-bg)] font-semibold text-[var(--success-text)]'
                                  } else if (variantVerdict.result !== 'correct' && chosen) {
                                    pillClass =
                                      'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]'
                                  } else {
                                    pillClass =
                                      'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)] opacity-75'
                                  }
                                } else if (chosen) {
                                  pillClass =
                                    'border-[var(--primary)] bg-[var(--surface-soft)] text-[var(--ink)]'
                                }
                                return (
                                  <button
                                    key={opt.key}
                                    type="button"
                                    data-testid={`practice-retest-option-${opt.key}`}
                                    disabled={
                                      Boolean(variantVerdict) ||
                                      variantSubmitting ||
                                      generating
                                    }
                                    onClick={() => {
                                      if (generating || variantSubmitting || variantVerdict) {
                                        return
                                      }
                                      if (variant.kind === 'multiple_choice') {
                                        setRetestPicks((prev) =>
                                          prev.includes(opt.key)
                                            ? prev.filter((key) => key !== opt.key)
                                            : [...prev, opt.key],
                                        )
                                      } else {
                                        void handleSubmitRetestVariant({
                                          selectedKeys: [opt.key],
                                        })
                                      }
                                    }}
                                    className={`flex min-h-10 items-center justify-between gap-2 rounded-control border px-3 py-2 text-left text-sm transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${pillClass}`}
                                  >
                                    <span>
                                      {variant.kind !== 'true_false' && (
                                        <span className="mr-2 font-semibold">{opt.letter}.</span>
                                      )}
                                      {opt.label}
                                    </span>
                                    {variantVerdict && correctOpt && (
                                      <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium">
                                        <Icon
                                          icon={CheckCircle2}
                                          className="size-3.5"
                                          iconClassName="size-3.5"
                                        />
                                        正确
                                      </span>
                                    )}
                                    {variantVerdict && !correctOpt && chosen && (
                                      <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium">
                                        <Icon
                                          icon={XCircle}
                                          className="size-3.5"
                                          iconClassName="size-3.5"
                                        />
                                        已选
                                      </span>
                                    )}
                                  </button>
                                )
                              })}
                            </div>
                            {variant.kind === 'multiple_choice' && !variantVerdict && (
                              <div className="flex flex-wrap items-center gap-2">
                                <Button
                                  type="button"
                                  variant="secondary"
                                  className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                                  disabled={
                                    generating ||
                                    variantSubmitting ||
                                    retestPicks.length === 0
                                  }
                                  onClick={() =>
                                    void handleSubmitRetestVariant({
                                      selectedKeys: retestPicks,
                                    })
                                  }
                                >
                                  {variantSubmitting ? '正在提交…' : '提交答案'}
                                </Button>
                              </div>
                            )}
                          </>
                        )}
                        {variantFailure && (
                          <p
                            role="alert"
                            data-testid="practice-retest-submit-error"
                            className="border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--error-text)]"
                          >
                            {variantFailure}
                          </p>
                        )}
                        {variantVerdict && (
                          <div
                            data-testid="practice-retest-verdict"
                            data-tone={variantTone}
                            className={`space-y-1 border-l-2 p-3 text-xs ${
                              variantCorrect
                                ? 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]'
                                : variantUnjudged
                                  ? 'border-[var(--border)] bg-[var(--surface-soft)] text-[var(--ink)]'
                                  : 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                            }`}
                          >
                            <p className="font-semibold">
                              {variantCorrect
                                ? '回答正确'
                                : variantUnjudged
                                  ? '参考要点'
                                  : `参考答案：${variantVerdict.correctLabel}`}
                            </p>
                            <p className="leading-relaxed">{variantVerdict.correctExplanation}</p>
                            <p
                              data-testid="practice-retest-clear-state"
                              className="leading-relaxed"
                            >
                              {variantVerdict.reviewState === 'cleared_independently'
                                ? '已独立答对，需回看已核销。'
                                : variantVerdict.hintUsed
                                  ? '本次使用了提示，需回看保留。'
                                  : '本次未满足独立核销条件，需回看保留。'}
                            </p>
                          </div>
                        )}
                      </li>
                    )
                  })()}
                </ol>
              </>
            )
          })()}
        </div>
      )}
      {checkpoints.length > 0 && (
        <section aria-label="学习记录" className="border-t border-[var(--border-soft)] pt-4">
          <details
            data-testid="practice-learning-records"
            className="group rounded-control border border-[var(--border-soft)] bg-[var(--surface)]"
          >
            <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-[var(--ink)] select-none hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden">
              <span>学习记录（{checkpoints.length} 条）</span>
              <Icon
                icon={ChevronDown}
                className="size-4 shrink-0 text-[var(--secondary)] transition-transform duration-[var(--duration-micro)] group-open:rotate-180"
                iconClassName="size-4"
              />
            </summary>
            <ol className="divide-y divide-[var(--border-soft)] border-t border-[var(--border-soft)] px-3 py-2">
              {checkpoints.map((checkpoint) => {
                const row = summarizeCheckpoint(checkpoint, pack, results)
                const badgeClass =
                  row.statusTone === 'correct'
                    ? 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]'
                    : row.statusTone === 'wrong'
                      ? 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                      : 'border-[var(--border)] bg-[var(--surface-soft)] text-[var(--secondary)]'
                return (
                  <li
                    key={checkpoint.id}
                    data-testid="practice-learning-record-item"
                    className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs first:pt-0 last:pb-0"
                  >
                    <div className="flex min-w-0 flex-1 items-center gap-2">
                      <span
                        className={`inline-flex shrink-0 items-center gap-1 rounded-control border px-2 py-1 text-xs font-medium ${badgeClass}`}
                      >
                        {row.statusTone === 'correct' && (
                          <Icon icon={CheckCircle2} className="size-3.5" iconClassName="size-3.5" />
                        )}
                        {row.statusTone === 'wrong' && (
                          <Icon icon={XCircle} className="size-3.5" iconClassName="size-3.5" />
                        )}
                        {row.statusLabel}
                      </span>
                      <p className="min-w-0 flex-1 truncate text-[var(--ink)]" title={row.summary}>
                        {row.summary}
                      </p>
                    </div>
                    <time
                      dateTime={checkpoint.createdAt}
                      className="shrink-0 tabular-nums text-[var(--muted)]"
                    >
                      {row.timeText}
                    </time>
                  </li>
                )
              })}
            </ol>
          </details>
        </section>
      )}
    </div>
  )
}
