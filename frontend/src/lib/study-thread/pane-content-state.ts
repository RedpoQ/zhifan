/**
 * 学习线程三个 pane 的**内容状态**唯一所有者（#189）。
 *
 * 为什么需要它：讲解与练习的内容相位（未生成 / 读取中 / 生成中 / 已就绪 /
 * 失败）以前各自由 `ThreadExplainPane` / `ThreadPracticePackPane` 的局部
 * `useState` 持有。线程页顶部的「讲解 / 笔记 / 练习」开关只知道自己有没有被
 * 展开，看不到内容状态；同一个线程在「工作区标签」里再开一份 pane，又会出现
 * 第二份内容状态。这里把相位、内容、失败原因收到一个按 `threadId` 索引的
 * store，pane 与顶部标签都只订阅它。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2、§5）：
 * - **只拥有前端展示相位**。正文归笔记域（`studyThreadDraftStore` +
 *   `bundle.artifactNoteState`），讲解与练习的持久事实归后端
 *   （`artifacts` / `study_threads`）。本模块不写库、不发请求。
 * - **笔记 pane 不新建状态机**：相位由既有 owner 派生
 *   （`deriveNotePanePhase`），不复制草稿保存逻辑。
 * - **不复制模型未配置文案**：失败归类复用 `lib/api-errors.ts` 的码值与
 *   `lib/model-guidance.ts` 的文案，pane 只渲染 `ModelGuidance`。
 * - 失败时保留上一次内容：`explainer` / `pack` 只在成功时替换。
 */

import { useCallback, useSyncExternalStore } from 'react'

import {
  isModelNotConfiguredError,
  MODEL_NOT_CONFIGURED_CODE,
  ModelNotConfiguredError,
} from '@/lib/api-errors'
import { ArtifactApiError, type UnitExplainerResponse } from '@/lib/clients/artifacts'
import type { ExplainerPreview } from '@/lib/clients/explainer-sessions'
import {
  StudyThreadApiError,
  type ArtifactNoteState,
  type PracticePack,
  type SubmitPracticePackItemResult,
  type SubmitPracticePackRetestVariantResult,
} from '@/lib/clients/study-threads'
import type { StudyThreadDraftSnapshot } from '@/lib/study-thread/draft-persistence'
import { normalizeModelReason, type ModelUnavailableReason } from '@/lib/model-guidance'
import {
  clearAllPracticeDrafts,
  clearPracticeDraft,
  clearPracticeDraftsForThread,
  currentPracticeWorkspaceId,
  readPracticeDraftState,
  writePracticeDraft,
  type PracticeDraftData,
} from '@/lib/study-thread/practice-draft-persistence'

/** 线程页的三个 pane 标识（桌面分栏与窄屏 tab 共用）。 */
export type StudyThreadPaneId = 'explain' | 'note' | 'practice'

/**
 * 内容相位。`loading` 是「读取已有内容」，`generating` 是「生成新内容」，
 * 两者对用户是不同的事，所以不合并。
 */
export type PaneContentPhase = 'idle' | 'loading' | 'generating' | 'ready' | 'failed'

/** 失败后「重试」要重复的那个动作，由 pane 映射成具体请求参数。 */
export type PaneRetryAction = 'generate' | 'regenerate' | 'force-interactive'

/**
 * 失败的用户可见分类。
 *
 * `message` 只接受后端领域错误（`StudyThreadApiError` / `ArtifactApiError` 的
 * `detail.message`，由领域所有者撰写）。传输层错误（超时、连不上、非 JSON
 * 响应）没有领域码，一律落到调用方给的兜底文案，**不把原始 HTTP 文案透传**。
 */
export type PaneContentFailure =
  | { kind: 'model'; reason: ModelUnavailableReason; retry: PaneRetryAction | null }
  | { kind: 'message'; message: string; retry: PaneRetryAction | null }

export type ExplainerPaneState = {
  phase: PaneContentPhase
  explainer: UnitExplainerResponse | null
  failure: PaneContentFailure | null
  /**
   * 生成中已经可读的第一段正文（#1230）。
   *
   * 它与 `explainer` 是两件事：`explainer` 是一次已经**发布**的讲解，`preview` 是
   * 这次生成还在路上时能先读到的开头。所以它只在 `phase === 'generating'` 时有值，
   * 生成一旦有结论（成功/失败/取消），这里清空——结论由相位表达，留着半句正文会
   * 让「这次没成」和「这次成了」看起来一样。
   */
  preview: ExplainerPreview | null
}

export function explainerReadFailureReason(state: ExplainerPaneState): ModelUnavailableReason | null {
  const { phase, failure } = state
  return phase === 'failed' && failure?.kind === 'model' && failure.retry === null
    ? failure.reason
    : null
}

export type PendingPracticeSubmission = {
  itemId: string
  packKey: string | null
}

export type PracticePaneState = {
  phase: PaneContentPhase
  pack: PracticePack | null
  submissions: Record<string, SubmitPracticePackItemResult>
  /**
   * 已发出、尚未收到回执的提交。保存在 store 里，组件卸载/重挂载后
   * 「提交在飞禁止换组」仍然成立；同一时刻只允许一个提交。
   */
  pendingSubmission: PendingPracticeSubmission | null
  /**
   * 已展开过提示的题包身份。单调：看过后不会因收起、重挂载或再次读同一题包
   * 而丢失，只有成功换成另一组题才清掉（出题失败保留旧题包时不清）。
   */
  hintExposedPackKey: string | null
  /**
   * 最近一次已落地读取的 token（或使其失效的生成 token）。组件据此区分
   * 「内存旧缓存先渲染」与「本轮服务端读取完成」，避免深链定位提前消费（#971）。
   */
  practiceReadSettledToken: number
  draftPicks: Record<string, string[]>
  draftTexts: Record<string, string>
  draftWorkspaceId: string | null
  notedItems: Record<string, boolean>
  /** 草稿写本机存储失败（配额/不可用）；只影响提示，不丢当前页面状态。 */
  draftSaveFailed: boolean
  /** 出题/读题的失败。 */
  failure: PaneContentFailure | null
  /** 单题作答的失败；与内容相位无关，内容仍可继续作答。 */
  submitFailure: PaneContentFailure | null
}

export type ThreadPaneContent = {
  explain: ExplainerPaneState
  practice: PracticePaneState
}

/**
 * 三个 pane 的标签文案（唯一副本）。
 *
 * 顶部标签必须回答「有没有内容」，而不是「我展开了没有」：展开状态由
 * `aria-pressed` / `aria-selected` 表达，内容状态由这些词表达。
 */
export const PANE_PHASE_LABELS: Record<
  StudyThreadPaneId,
  Record<PaneContentPhase, string>
> = {
  explain: {
    idle: '未生成',
    loading: '读取中',
    generating: '生成中',
    ready: '已就绪',
    failed: '失败',
  },
  note: {
    idle: '未写',
    loading: '读取中',
    generating: '保存中',
    ready: '已保存',
    failed: '失败',
  },
  practice: {
    idle: '未生成',
    loading: '读取中',
    generating: '生成中',
    ready: '已就绪',
    failed: '失败',
  },
}

export function panePhaseLabel(
  pane: StudyThreadPaneId,
  phase: PaneContentPhase,
): string {
  return PANE_PHASE_LABELS[pane][phase]
}

function modelUnavailableReason(error: unknown): ModelUnavailableReason | null {
  if (isModelNotConfiguredError(error) && error.reason) return error.reason
  // `StudyThreadApiError` / `ArtifactApiError` 只带码值，reason 在 `details` 里；
  // 两者都要读，否则同一条「模型未配置」会在不同 client 下表现不同。
  const code =
    typeof error === 'object' && error !== null && 'code' in error
      ? (error as { code?: unknown }).code
      : undefined
  if (code !== MODEL_NOT_CONFIGURED_CODE) return null
  const details = (error as { details?: unknown }).details
  const reason =
    details && typeof details === 'object' && 'reason' in details
      ? (details as { reason?: unknown }).reason
      : undefined
  return normalizeModelReason(reason)
}

function domainMessage(error: unknown): string | null {
  if (error instanceof StudyThreadApiError || error instanceof ArtifactApiError) {
    const message = error.message.trim()
    return message ? message : null
  }
  return null
}

/**
 * 把任意异常收敛成一条用户能读的失败描述。
 *
 * 三条规则，按顺序：模型未配置 → 交给 `ModelGuidance`；后端领域错误 → 用它的
 * 文案；其它（传输层/解析层）→ 调用方兜底文案。原始 HTTP 文案不进入 UI。
 */
export function describePaneContentFailure(
  error: unknown,
  options: { fallback: string; retry: PaneRetryAction | null },
): PaneContentFailure {
  const reason = modelUnavailableReason(error)
  if (reason) return { kind: 'model', reason, retry: options.retry }
  const message = domainMessage(error)
  if (message) return { kind: 'message', message, retry: options.retry }
  return { kind: 'message', message: options.fallback, retry: options.retry }
}

/**
 * 笔记 pane 的相位：只从既有 owner 派生，不新存一份。
 *
 * 输入是 `bundle.artifactNoteState`（笔记域投影）与
 * `studyThreadDraftStore` 的快照（草稿保存状态机）。这里没有第二套转换规则。
 */
export function deriveNotePanePhase(
  noteState: ArtifactNoteState,
  draft: StudyThreadDraftSnapshot,
): PaneContentPhase {
  if (noteState.status !== 'ready') return 'failed'
  if (draft.saveError) return 'failed'
  if (draft.saving) return 'generating'
  if (!draft.body.trim()) return 'idle'
  return 'ready'
}

const EMPTY_EXPLAINER: ExplainerPaneState = Object.freeze({
  phase: 'loading',
  explainer: null,
  failure: null,
  preview: null,
})

const EMPTY_PRACTICE: PracticePaneState = Object.freeze({
  phase: 'loading',
  pack: null,
  submissions: Object.freeze({}) as Record<string, SubmitPracticePackItemResult>,
  pendingSubmission: null,
  hintExposedPackKey: null,
  practiceReadSettledToken: 0,
  draftPicks: Object.freeze({}) as Record<string, string[]>,
  draftTexts: Object.freeze({}) as Record<string, string>,
  draftWorkspaceId: null,
  notedItems: Object.freeze({}) as Record<string, boolean>,
  draftSaveFailed: false,
  failure: null,
  submitFailure: null,
})

/**
 * 题包身份：正式 `packId` 优先；历史题包没有 packId 时退化为题目 ID 与提示文本，
 * 不把「没有 packId」本身当成看过提示。
 */
export function practicePackKey(pack: PracticePack | null): string | null {
  if (!pack) return null
  if (pack.packId?.trim()) return `id:${pack.packId}`
  const itemIds = pack.items.map((item) => item.itemId).filter((id) => id.trim())
  if (itemIds.length === 0) return null
  return `items:${itemIds.join('|')}|hint:${pack.hint ?? ''}`
}

/**
 * 未知线程的读数：两个 pane 挂载后都会先读一次缓存，所以初始相位是
 * 「读取中」，而不是先闪一下「未生成」再变成「读取中」。
 */
export const EMPTY_THREAD_PANE_CONTENT: ThreadPaneContent = Object.freeze({
  explain: EMPTY_EXPLAINER,
  practice: EMPTY_PRACTICE,
})

const entries = new Map<string, ThreadPaneContent>()
const listeners = new Map<string, Set<() => void>>()
const explainReadSeq = new Map<string, number>()
const practiceReadSeq = new Map<string, number>()
const practiceGenerationSeq = new Map<string, number>()

const EMPTY_PRACTICE_DRAFT: PracticeDraftData = Object.freeze({
  picks: Object.freeze({}) as Record<string, string[]>,
  texts: Object.freeze({}) as Record<string, string>,
})

function nextPracticeSeq(map: Map<string, number>, threadId: string): number {
  const next = (map.get(threadId) ?? 0) + 1
  map.set(threadId, next)
  return next
}

function filterPracticeDraftForPack(
  pack: PracticePack,
  data: PracticeDraftData,
  submissions: Record<string, SubmitPracticePackItemResult>,
): PracticeDraftData {
  const picks: Record<string, string[]> = {}
  const texts: Record<string, string> = {}
  for (const item of pack.items) {
    if (submissions[item.itemId]) continue
    const validKeys = new Set(item.options.map((option) => option.key))
    const rawKeys = data.picks[item.itemId] ?? []
    const keys = [...new Set(rawKeys.filter((key) => validKeys.has(key)))]
    if (keys.length > 0) picks[item.itemId] = keys
    const text = data.texts[item.itemId] ?? ''
    if (text.length > 0) texts[item.itemId] = text
  }
  return { picks, texts }
}

function mergePracticeDraftForPack(
  pack: PracticePack,
  memory: PracticeDraftData,
  persisted: PracticeDraftData | null,
  submissions: Record<string, SubmitPracticePackItemResult>,
): PracticeDraftData {
  const picks: Record<string, string[]> = {}
  const texts: Record<string, string> = {}
  for (const item of pack.items) {
    if (submissions[item.itemId]) continue
    const validKeys = new Set(item.options.map((option) => option.key))
    const hasMemoryPicks = Object.prototype.hasOwnProperty.call(memory.picks, item.itemId)
    const rawKeys = hasMemoryPicks
      ? memory.picks[item.itemId] ?? []
      : persisted?.picks[item.itemId] ?? []
    const keys = [...new Set(rawKeys.filter((key) => validKeys.has(key)))]
    if (keys.length > 0) picks[item.itemId] = keys

    const hasMemoryText = Object.prototype.hasOwnProperty.call(memory.texts, item.itemId)
    const rawText = hasMemoryText
      ? memory.texts[item.itemId] ?? ''
      : persisted?.texts[item.itemId] ?? ''
    if (rawText.length > 0) texts[item.itemId] = rawText
  }
  return { picks, texts }
}

function itemSubmissionInFlight(state: PracticePaneState, itemId: string): boolean {
  const pending = state.pendingSubmission
  if (!pending || pending.itemId !== itemId) return false
  if (pending.packKey === null) return true
  return pending.packKey === practicePackKey(state.pack)
}

function hasPracticeDraftData(data: PracticeDraftData): boolean {
  return Object.keys(data.picks).length > 0 || Object.keys(data.texts).length > 0
}

function persistPracticeDraft(
  threadId: string,
  pack: PracticePack | null,
  workspaceId: string,
  drafts: PracticeDraftData,
  hintExposed: boolean,
): void {
  const packKey = practicePackKey(pack)
  if (!packKey) return
  const filtered = pack ? filterPracticeDraftForPack(pack, drafts, {}) : drafts
  const scope = { workspaceId, threadId, packKey }
  let saved = true
  if (!hasPracticeDraftData(filtered) && !hintExposed) {
    clearPracticeDraft(scope)
  } else {
    saved = writePracticeDraft(scope, filtered, { hintExposed })
  }
  if (read(threadId).practice.draftSaveFailed === !saved) return
  patchPractice(threadId, { draftSaveFailed: !saved })
}

function read(threadId: string): ThreadPaneContent {
  return entries.get(threadId) ?? EMPTY_THREAD_PANE_CONTENT
}

function notify(threadId: string): void {
  const set = listeners.get(threadId)
  if (!set) return
  for (const listener of set) listener()
}

function set(threadId: string, next: ThreadPaneContent): void {
  entries.set(threadId, Object.freeze(next))
  notify(threadId)
}

function patchExplain(threadId: string, patch: Partial<ExplainerPaneState>): void {
  const current = read(threadId)
  set(threadId, { ...current, explain: { ...current.explain, ...patch } })
}

function patchPractice(threadId: string, patch: Partial<PracticePaneState>): void {
  const current = read(threadId)
  set(threadId, { ...current, practice: { ...current.practice, ...patch } })
}

export const paneContentStore = {
  read,

  subscribe(threadId: string, listener: () => void): () => void {
    const set_ = listeners.get(threadId) ?? new Set<() => void>()
    set_.add(listener)
    listeners.set(threadId, set_)
    return () => {
      const current = listeners.get(threadId)
      if (!current) return
      current.delete(listener)
      if (current.size === 0) listeners.delete(threadId)
    }
  },

  /** 读缓存前调用。已有内容时保持相位不变，避免把「已就绪」闪成「读取中」。 */
  beginExplainerRead(threadId: string): number {
    const readToken = nextPracticeSeq(explainReadSeq, threadId)
    const current = read(threadId).explain
    if (current.explainer || current.phase === 'loading' || current.phase === 'generating') {
      return readToken
    }
    if (explainerReadFailureReason(current)) return readToken
    patchExplain(threadId, { phase: 'loading' })
    return readToken
  },

  /** 缓存读结束。空缓存和服务端报告的模型不可用是不同的结果。 */
  resolveExplainerRead(
    threadId: string,
    result: UnitExplainerResponse | ModelNotConfiguredError | 'model-available' | null,
    readToken?: number,
  ): void {
    if (readToken !== undefined && readToken !== explainReadSeq.get(threadId)) return
    const current = read(threadId).explain
    // 生成中的结果更新，不能被另一处（工作区标签 / 线程页）更早发起的缓存读覆盖。
    if (current.phase === 'generating') return
    if (result instanceof ModelNotConfiguredError) {
      if (current.explainer) return
      patchExplain(threadId, {
        phase: 'failed',
        failure: { kind: 'model', reason: result.reason, retry: null },
      })
      return
    }
    if (result === null || result === 'model-available') {
      if (current.explainer || current.phase === 'idle') return
      // 普通缓存未命中不说明模型是否可用。只有带检查的 404 才能解除上一次 503。
      const wasBlocked = explainerReadFailureReason(current) !== null
      if (wasBlocked && result === null) return
      patchExplain(threadId, { phase: 'idle', failure: wasBlocked ? null : current.failure })
      return
    }
    patchExplain(threadId, { phase: 'ready', explainer: result, failure: null })
  },

  beginExplainerGeneration(threadId: string): void {
    nextPracticeSeq(explainReadSeq, threadId)
    patchExplain(threadId, { phase: 'generating', failure: null, preview: null })
  },

  /**
   * 记下这次生成当前可读的开头；`null` 清空（还没有可读的段落，或者已经收敛）。
   *
   * 只在生成中接受：一次已经收敛的生成不该再被一条迟到的预览读取写回正文——
   * 那正是「点了取消，半句正文又冒出来」的形态。
   */
  setExplainerPreview(threadId: string, preview: ExplainerPreview | null): void {
    const current = read(threadId).explain
    if (current.phase !== 'generating') return
    patchExplain(threadId, { preview })
  },

  cancelExplainerGeneration(threadId: string): void {
    nextPracticeSeq(explainReadSeq, threadId)
    const current = read(threadId).explain
    patchExplain(threadId, {
      phase: current.explainer ? 'ready' : 'idle',
      failure: null,
      preview: null,
    })
  },

  resolveExplainerGeneration(threadId: string, explainer: UnitExplainerResponse): void {
    nextPracticeSeq(explainReadSeq, threadId)
    patchExplain(threadId, { phase: 'ready', explainer, failure: null, preview: null })
  },

  resetExplainerForSourceChange(threadId: string): void {
    nextPracticeSeq(explainReadSeq, threadId)
    patchExplain(threadId, { phase: 'idle', explainer: null, failure: null, preview: null })
  },

  /** 生成失败：保留 `explainer`，只记失败与重试动作。 */
  failExplainer(
    threadId: string,
    error: unknown,
    retry: PaneRetryAction | null = null,
  ): void {
    patchExplain(threadId, {
      phase: 'failed',
      preview: null,
      failure: describePaneContentFailure(error, {
        fallback: '生成讲解失败，已有内容已保留，可重试。',
        retry,
      }),
    })
  },

  beginPracticeRead(threadId: string): number {
    const readToken = nextPracticeSeq(practiceReadSeq, threadId)
    const { phase, pack } = read(threadId).practice
    if (pack) return readToken
    if (phase === 'loading' || phase === 'generating') return readToken
    patchPractice(threadId, { phase: 'loading' })
    return readToken
  },

  resolvePracticeRead(
    threadId: string,
    pack: PracticePack | null,
    submissions: Record<string, SubmitPracticePackItemResult> = {},
    readToken?: number,
  ): boolean {
    if (readToken !== undefined && readToken !== practiceReadSeq.get(threadId)) return false
    const settledToken = readToken ?? practiceReadSeq.get(threadId) ?? 0
    const current = read(threadId).practice
    if (current.phase === 'generating') {
      if (current.practiceReadSettledToken !== settledToken) {
        patchPractice(threadId, { practiceReadSettledToken: settledToken })
      }
      return false
    }
    if (!pack) {
      if (current.pack || current.phase === 'idle') {
        if (current.practiceReadSettledToken !== settledToken) {
          patchPractice(threadId, { practiceReadSettledToken: settledToken })
        }
        return false
      }
      patchPractice(threadId, { phase: 'idle', practiceReadSettledToken: settledToken })
      return true
    }
    const packKey = practicePackKey(pack)
    const currentPackKey = practicePackKey(current.pack)
    const samePack = packKey !== null && packKey === currentPackKey
    const workspaceId = currentPracticeWorkspaceId()
    const sameWorkspace =
      current.draftWorkspaceId === null || current.draftWorkspaceId === workspaceId
    const effectiveSubmissions = samePack
      ? { ...submissions, ...current.submissions }
      : { ...submissions }
    const canCarryDraft = samePack && sameWorkspace
    const memoryDrafts: PracticeDraftData = canCarryDraft
      ? { picks: current.draftPicks, texts: current.draftTexts }
      : EMPTY_PRACTICE_DRAFT
    const persistedState = packKey
      ? readPracticeDraftState(
          { workspaceId, threadId, packKey },
          { itemIds: new Set(pack.items.map((item) => item.itemId)) },
        )
      : null
    const persisted = persistedState
      ? { picks: persistedState.picks, texts: persistedState.texts }
      : null
    const drafts = mergePracticeDraftForPack(
      pack,
      memoryDrafts,
      persisted,
      effectiveSubmissions,
    )
    const hintExposed =
      packKey !== null &&
      ((samePack && current.hintExposedPackKey === packKey) ||
        persistedState?.hintExposed === true)
    patchPractice(threadId, {
      phase: 'ready',
      pack,
      // 同题包重读不能抹掉本次已提交、但旧读取快照里还没有的判定。
      submissions: effectiveSubmissions,
      pendingSubmission: samePack ? current.pendingSubmission : null,
      hintExposedPackKey: hintExposed ? packKey : null,
      draftPicks: drafts.picks,
      draftTexts: drafts.texts,
      draftWorkspaceId: packKey ? workspaceId : null,
      notedItems: samePack ? current.notedItems : {},
      draftSaveFailed: samePack ? current.draftSaveFailed : false,
      practiceReadSettledToken: settledToken,
      failure: null,
      submitFailure: samePack ? current.submitFailure : null,
    })
    if (packKey && (persistedState || hasPracticeDraftData(drafts) || hintExposed)) {
      const filtered = filterPracticeDraftForPack(pack, drafts, effectiveSubmissions)
      persistPracticeDraft(threadId, pack, workspaceId, filtered, hintExposed)
    }
    return true
  },

  cancelPracticeGeneration(threadId: string, generationToken?: number): void {
    if (
      generationToken !== undefined &&
      generationToken !== practiceGenerationSeq.get(threadId)
    ) {
      return
    }
    const settledReadToken = nextPracticeSeq(practiceReadSeq, threadId)
    const current = read(threadId).practice
    patchPractice(threadId, {
      phase: current.pack ? 'ready' : 'idle',
      practiceReadSettledToken: settledReadToken,
      failure: null,
    })
  },

  beginPracticeGeneration(threadId: string): number {
    const generationToken = nextPracticeSeq(practiceGenerationSeq, threadId)
    const readToken = nextPracticeSeq(practiceReadSeq, threadId)
    patchPractice(threadId, {
      phase: 'generating',
      failure: null,
      practiceReadSettledToken: readToken,
    })
    return generationToken
  },

  resolvePracticeGeneration(
    threadId: string,
    pack: PracticePack | null,
    generationToken?: number,
  ): boolean {
    if (
      generationToken !== undefined &&
      generationToken !== practiceGenerationSeq.get(threadId)
    ) {
      return false
    }
    // 生成完成瞬间，使生成期间发起的缓存读 token 失效，避免迟到旧题包覆盖新题。
    const settledReadToken = nextPracticeSeq(practiceReadSeq, threadId)
    const current = read(threadId).practice
    const packKey = practicePackKey(pack)
    const samePack = packKey !== null && packKey === practicePackKey(current.pack)
    const workspaceId = currentPracticeWorkspaceId()
    const sameWorkspace =
      current.draftWorkspaceId === null || current.draftWorkspaceId === workspaceId
    if (!samePack) {
      clearPracticeDraftsForThread(workspaceId, threadId)
    }
    const memoryDrafts: PracticeDraftData =
      samePack && sameWorkspace
        ? { picks: current.draftPicks, texts: current.draftTexts }
        : EMPTY_PRACTICE_DRAFT
    const drafts = pack
      ? mergePracticeDraftForPack(
          pack,
          memoryDrafts,
          null,
          samePack ? current.submissions : {},
        )
      : EMPTY_PRACTICE_DRAFT
    patchPractice(threadId, {
      phase: pack ? 'ready' : 'idle',
      pack,
      // 换了一组题，上一组的作答判定与提示暴露不再适用；同一组保留。
      submissions: samePack ? current.submissions : {},
      pendingSubmission: samePack ? current.pendingSubmission : null,
      hintExposedPackKey: samePack ? current.hintExposedPackKey : null,
      draftPicks: drafts.picks,
      draftTexts: drafts.texts,
      draftWorkspaceId: packKey ? workspaceId : null,
      notedItems: samePack ? current.notedItems : {},
      draftSaveFailed: samePack ? current.draftSaveFailed : false,
      practiceReadSettledToken: settledReadToken,
      failure: null,
      submitFailure: samePack ? current.submitFailure : null,
    })
    return true
  },

  /** 组件只在用户真正展开提示时调用；同一题包重复调用不产生额外状态。 */
  markPracticeItemRevealed(
    threadId: string,
    itemId: string,
    expectedPackKey?: string | null,
  ): boolean {
    const current = read(threadId).practice
    if (!current.pack) return false
    if (
      expectedPackKey !== undefined &&
      expectedPackKey !== practicePackKey(current.pack)
    ) {
      return false
    }
    if (!current.pack.items.some((item) => item.itemId === itemId)) return false
    const pack: PracticePack = {
      ...current.pack,
      items: current.pack.items.map((item) =>
        item.itemId === itemId
          ? { ...item, needsReview: true, coachRevealed: true }
          : item,
      ),
    }
    patchPractice(threadId, { pack })
    return true
  },

  applyPracticeRetestVariantResult(
    threadId: string,
    sourceItemId: string,
    result: SubmitPracticePackRetestVariantResult,
    expectedPackKey?: string | null,
  ): boolean {
    const current = read(threadId).practice
    if (current.phase === 'generating') return false
    if (
      expectedPackKey !== undefined &&
      expectedPackKey !== practicePackKey(current.pack)
    ) {
      return false
    }
    if (!current.pack) return false
    const pack: PracticePack = {
      ...current.pack,
      items: current.pack.items.map((item) =>
        item.itemId === sourceItemId
          ? {
              ...item,
              needsReview: result.needsReview,
              coachRevealed: result.coachRevealed,
              lastRevealedAt: result.lastRevealedAt ?? item.lastRevealedAt ?? null,
            }
          : item,
      ),
    }
    patchPractice(threadId, { pack, submitFailure: null })
    return true
  },

  markPracticeHintExposed(threadId: string): void {
    const current = read(threadId).practice
    if (current.phase === 'generating') return
    const packKey = practicePackKey(current.pack)
    if (!packKey || current.hintExposedPackKey === packKey) return
    patchPractice(threadId, { hintExposedPackKey: packKey })
    if (!current.pack) return
    const workspaceId = currentPracticeWorkspaceId()
    const filtered = filterPracticeDraftForPack(
      current.pack,
      { picks: current.draftPicks, texts: current.draftTexts },
      current.submissions,
    )
    persistPracticeDraft(threadId, current.pack, workspaceId, filtered, true)
  },

  togglePracticeDraftPick(threadId: string, itemId: string, key: string): void {
    const current = read(threadId).practice
    if (current.phase === 'generating') return
    if (itemSubmissionInFlight(current, itemId)) return
    const keys = current.draftPicks[itemId] ?? []
    const nextKeys = keys.includes(key)
      ? keys.filter((value) => value !== key)
      : [...keys, key]
    const nextPicks = { ...current.draftPicks, [itemId]: nextKeys }
    patchPractice(threadId, {
      draftPicks: nextPicks,
    })
    const packKey = practicePackKey(current.pack)
    if (!packKey || !current.pack) return
    const workspaceId = currentPracticeWorkspaceId()
    const hintExposed = current.hintExposedPackKey === packKey
    const filtered = filterPracticeDraftForPack(
      current.pack,
      { picks: nextPicks, texts: current.draftTexts },
      current.submissions,
    )
    persistPracticeDraft(threadId, current.pack, workspaceId, filtered, hintExposed)
  },

  setPracticeDraftText(threadId: string, itemId: string, text: string): void {
    const current = read(threadId).practice
    if (current.phase === 'generating') return
    if (itemSubmissionInFlight(current, itemId)) return
    if ((current.draftTexts[itemId] ?? '') === text) return
    const nextTexts = { ...current.draftTexts, [itemId]: text }
    patchPractice(threadId, {
      draftTexts: nextTexts,
    })
    const packKey = practicePackKey(current.pack)
    if (!packKey || !current.pack) return
    const workspaceId = currentPracticeWorkspaceId()
    const hintExposed = current.hintExposedPackKey === packKey
    const filtered = filterPracticeDraftForPack(
      current.pack,
      { picks: current.draftPicks, texts: nextTexts },
      current.submissions,
    )
    persistPracticeDraft(threadId, current.pack, workspaceId, filtered, hintExposed)
  },

  markPracticeItemNoted(threadId: string, itemId: string): void {
    const current = read(threadId).practice
    if (current.phase === 'generating') return
    if (itemSubmissionInFlight(current, itemId)) return
    if (current.notedItems[itemId]) return
    patchPractice(threadId, {
      notedItems: { ...current.notedItems, [itemId]: true },
    })
  },

  failPractice(
    threadId: string,
    error: unknown,
    retry: PaneRetryAction | null = null,
    generationToken?: number,
  ): void {
    if (
      generationToken !== undefined &&
      generationToken !== practiceGenerationSeq.get(threadId)
    ) {
      return
    }
    // 生成失败后同样使生成期间发起的缓存读失效，避免旧读覆盖恢复的旧题/失败状态。
    const settledReadToken = nextPracticeSeq(practiceReadSeq, threadId)
    patchPractice(threadId, {
      phase: 'failed',
      practiceReadSettledToken: settledReadToken,
      failure: describePaneContentFailure(error, {
        fallback: '生成练习失败，已有题目已保留，可重试。',
        retry,
      }),
    })
  },

  beginPracticeSubmission(
    threadId: string,
    itemId: string,
    expectedPackKey?: string | null,
  ): boolean {
    const current = read(threadId).practice
    if (current.phase === 'generating') return false
    if (current.pendingSubmission) return false
    const currentPackKey = practicePackKey(current.pack)
    if (expectedPackKey !== undefined && expectedPackKey !== currentPackKey) {
      return false
    }
    patchPractice(threadId, {
      pendingSubmission: {
        itemId,
        packKey: expectedPackKey === undefined ? currentPackKey : expectedPackKey,
      },
    })
    return true
  },

  clearPracticeSubmission(
    threadId: string,
    itemId?: string,
    expectedPackKey?: string | null,
  ): void {
    const current = read(threadId).practice
    const pending = current.pendingSubmission
    if (!pending) return
    if (itemId !== undefined && pending.itemId !== itemId) return
    if (expectedPackKey !== undefined && pending.packKey !== expectedPackKey) return
    patchPractice(threadId, { pendingSubmission: null })
  },

  recordPracticeSubmission(
    threadId: string,
    itemId: string,
    result: SubmitPracticePackItemResult,
    expectedPackKey?: string | null,
  ): boolean {
    const current = read(threadId).practice
    if (current.phase === 'generating') return false
    if (
      expectedPackKey !== undefined &&
      expectedPackKey !== practicePackKey(current.pack)
    ) {
      return false
    }
    const draftPicks = { ...current.draftPicks }
    const draftTexts = { ...current.draftTexts }
    delete draftPicks[itemId]
    delete draftTexts[itemId]
    const submissions = { ...current.submissions, [itemId]: result }
    patchPractice(threadId, {
      submissions,
      submitFailure: null,
      draftPicks,
      draftTexts,
      pendingSubmission:
        current.pendingSubmission?.itemId === itemId
          ? null
          : current.pendingSubmission,
    })
    const packKey = practicePackKey(current.pack)
    if (!packKey || !current.pack) return true
    const workspaceId = currentPracticeWorkspaceId()
    const hintExposed = current.hintExposedPackKey === packKey
    const filtered = filterPracticeDraftForPack(
      current.pack,
      { picks: draftPicks, texts: draftTexts },
      submissions,
    )
    persistPracticeDraft(threadId, current.pack, workspaceId, filtered, hintExposed)
    return true
  },

  failPracticeSubmission(
    threadId: string,
    error: unknown,
    expectedPackKey?: string | null,
    itemId?: string,
  ): boolean {
    const current = read(threadId).practice
    if (current.phase === 'generating') return false
    if (
      expectedPackKey !== undefined &&
      expectedPackKey !== practicePackKey(current.pack)
    ) {
      return false
    }
    const pending = current.pendingSubmission
    const clearPending =
      pending !== null &&
      (itemId === undefined || pending.itemId === itemId) &&
      (expectedPackKey === undefined || pending.packKey === expectedPackKey)
    patchPractice(threadId, {
      submitFailure: describePaneContentFailure(error, {
        fallback: '提交作答失败，请重试。',
        retry: null,
      }),
      pendingSubmission: clearPending ? null : current.pendingSubmission,
    })
    return true
  },

  clearPracticeSubmissionFailure(threadId: string): void {
    const current = read(threadId).practice
    if (current.phase === 'generating') return
    if (!current.submitFailure) return
    patchPractice(threadId, { submitFailure: null })
  },

  /**
   * A fresh capability read replaces an older MODEL_NOT_CONFIGURED result.
   * Keep any content already on screen; only clear model-kind failures so the
   * pane no longer hides actions (or shadows a different current blocker).
   */
  clearModelFailures(threadId: string): void {
    const current = read(threadId)
    const explainModel = current.explain.failure?.kind === 'model'
    const practiceModel = current.practice.failure?.kind === 'model'
    const submitModel = current.practice.submitFailure?.kind === 'model'
    if (!explainModel && !practiceModel && !submitModel) return
    const explain = explainModel
      ? {
          ...current.explain,
          phase: current.explain.phase === 'failed'
            ? (current.explain.explainer ? ('ready' as const) : ('idle' as const))
            : current.explain.phase,
          failure: null,
        }
      : current.explain
    const practice = practiceModel || submitModel
      ? {
          ...current.practice,
          phase: practiceModel && current.practice.phase === 'failed'
            ? (current.practice.pack ? ('ready' as const) : ('idle' as const))
            : current.practice.phase,
          failure: practiceModel ? null : current.practice.failure,
          submitFailure: submitModel ? null : current.practice.submitFailure,
        }
      : current.practice
    set(threadId, { explain, practice })
  },

  resetForTests(): void {
    entries.clear()
    listeners.clear()
    explainReadSeq.clear()
    practiceReadSeq.clear()
    practiceGenerationSeq.clear()
    clearAllPracticeDrafts()
  },
}

/**
 * 订阅某个线程的 pane 内容状态。
 *
 * 线程页顶部标签、讲解 pane、练习 pane 与工作区标签读的是**同一个**快照，
 * 所以它们不会各自漂移。
 */
export function usePaneContent(threadId: string): ThreadPaneContent {
  const subscribe = useCallback(
    (listener: () => void) => paneContentStore.subscribe(threadId, listener),
    [threadId],
  )
  const getSnapshot = useCallback(() => paneContentStore.read(threadId), [threadId])
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}
