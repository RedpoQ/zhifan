import { useSyncExternalStore } from 'react'

import { isEvidenceRecoveryV1Enabled } from '@/lib/evidence-recovery-flag'
import type { ChallengeSnapshot } from './challenge-snapshot'

export type CentralStageTab = 'source' | 'draft' | 'challenge' | 'explainer'

export type CentralExplainerStep = {
  step: number
  total: number
  label: string
  text: string
  page: number | null
}

export type CentralArtifactState = {
  artifactId: string
  revision: number | null
  title: string
  kind: string
  summary: string | null
  currentStep: CentralExplainerStep | null
  interaction: Record<string, unknown> | null
}

export type CentralPracticeOption = {
  key: string
  label: string
}

export type CentralPracticeItemState = {
  itemId: string
  kind: 'true_false' | 'single_choice' | 'multiple_choice' | 'short_answer'
  prompt: string | null
  visibleOptions: CentralPracticeOption[]
  attemptCount: number
  hintViewed: boolean
  revealRequested?: boolean
}

export type CentralWorkbenchState = {
  threadId: string
  tab: CentralStageTab
  artifact: CentralArtifactState | null
  practiceItem?: CentralPracticeItemState | null
}

export type PracticeSuggestionRef = {
  runId: string
  seq: number
}

export type CentralPracticeRequest = {
  id: number
  threadId: string
  /** null means the explicit coach entry asks the central pane to choose one. */
  questionId: string | null
  suggestion?: PracticeSuggestionRef
}

export type ActiveThreadBridgeState = {
  threadId: string | null
  threadRevision: number | null
  title: string | null
  sourceLabel: string | null
  hasReadySource: boolean
  challengePromptId: string | null
  challengePromptBody: string | null
  challengeHintUsed: boolean
  challengeSnapshot: ChallengeSnapshot | null
  newChallengeReady: boolean
  onCaptureCheckpoint: ((quote: string) => void) | null
  onJumpToSourceChunk: (() => void) | null
  onRefreshBundle: (() => Promise<void>) | null
}

type BridgeStoreState = ActiveThreadBridgeState & {
  activeTabByThread: Record<string, CentralStageTab>
  previousTabByThread: Record<string, CentralStageTab | null>
  /**
   * 每个线程在「建模理解」里**具体显示哪一份工件**（工件 ID，不是渲染结果）。
   *
   * 右栏图解入口点一下就写这里，中央 `ThreadExplainPane` 读同一份，所以
   * 「点哪张就看哪张」只有一个所有者；按线程分键，切线程不会串到别人的工件。
   * 空 = 回到本节讲解。它是 UI 指针，不缓存工件内容，也不推断工件类型。
   */
  artifactAnchorByThread: Record<string, string>
  centralWorkbenchByThread: Record<string, CentralWorkbenchState>
  practiceRequest: CentralPracticeRequest | null
  consumedPracticeSuggestion: PracticeSuggestionRef | null
  acceptedChallengeFocus: { id: number; threadId: string; challengeId: string } | null
}

const EMPTY_ACTIVE: ActiveThreadBridgeState = {
  threadId: null,
  threadRevision: null,
  title: null,
  sourceLabel: null,
  hasReadySource: false,
  challengePromptId: null,
  challengePromptBody: null,
  challengeHintUsed: false,
  challengeSnapshot: null,
  newChallengeReady: false,
  onCaptureCheckpoint: null,
  onJumpToSourceChunk: null,
  onRefreshBundle: null,
}

let nextPracticeRequestId = 0

const ARTIFACT_ANCHOR_STORAGE_KEY = 'zhifan.thread-artifact-anchors'

function readStoredAnchors(): Record<string, string> {
  if (typeof window === 'undefined') return {}
  try {
    const raw = window.sessionStorage.getItem(ARTIFACT_ANCHOR_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as unknown
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
    const result: Record<string, string> = {}
    for (const [key, value] of Object.entries(parsed)) {
      if (typeof value === 'string' && value.trim()) result[key] = value.trim()
    }
    return result
  } catch {
    return {}
  }
}

function writeStoredAnchors(anchors: Record<string, string>): void {
  if (typeof window === 'undefined') return
  try {
    if (Object.keys(anchors).length === 0) {
      window.sessionStorage.removeItem(ARTIFACT_ANCHOR_STORAGE_KEY)
      return
    }
    window.sessionStorage.setItem(ARTIFACT_ANCHOR_STORAGE_KEY, JSON.stringify(anchors))
  } catch {
    // 忽略受限存储环境。
  }
}

function emptyState(): BridgeStoreState {
  return {
    ...EMPTY_ACTIVE,
    activeTabByThread: {},
    previousTabByThread: {},
    artifactAnchorByThread: readStoredAnchors(),
    centralWorkbenchByThread: {},
    practiceRequest: null,
    consumedPracticeSuggestion: null,
    acceptedChallengeFocus: null,
  }
}

let state: BridgeStoreState = emptyState()

const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

export const threadWorkbenchBridge = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  },

  getSnapshot(): BridgeStoreState {
    return state
  },

  getTabForThread(threadId: string): CentralStageTab | null {
    return state.activeTabByThread[threadId] ?? null
  },

  getPreviousTabForThread(threadId: string): CentralStageTab | null {
    return state.previousTabByThread[threadId] ?? null
  },

  switchTab(
    threadId: string,
    nextTab: CentralStageTab,
    options: { recordPrevious?: boolean } = {},
  ) {
    const current = state.activeTabByThread[threadId] ?? null
    const nextPrevious =
      options.recordPrevious && current && current !== nextTab
        ? current
        : nextTab === 'explainer'
          ? state.previousTabByThread[threadId] ?? null
          : null
    state = {
      ...state,
      ...(nextTab === 'challenge' && state.threadId === threadId
        ? { newChallengeReady: false }
        : {}),
      activeTabByThread: {
        ...state.activeTabByThread,
        [threadId]: nextTab,
      },
      previousTabByThread: {
        ...state.previousTabByThread,
        [threadId]: nextPrevious,
      },
    }
    emit()
  },

  /**
   * 右栏图解入口：把中央切到「建模理解」并定位到这一份工件。
   * 不抢焦（只有用户点击才会走到这里），也不清未读提醒——那由调用方决定。
   */
  openArtifact(threadId: string, artifactId: string) {
    const id = artifactId.trim()
    if (!threadId || !id) return
    // 先写锚点再切视图：`switchTab` 的那一次 emit 就带上两者，订阅者看不到
    // 「已经切到讲解、却还没定位」的中间态。上一次标签的规则仍只有 `switchTab` 一份。
    const next = { ...state.artifactAnchorByThread, [threadId]: id }
    state = {
      ...state,
      artifactAnchorByThread: next,
    }
    writeStoredAnchors(next)
    threadWorkbenchBridge.switchTab(threadId, 'explainer', { recordPrevious: true })
  },

  /**
   * 只改「建模理解显示哪一份工件」，不碰中央视图。`null` = 回到本节讲解。
   * 中央胶囊切换与「回到本节讲解」走这里，右栏入口走 {@link openArtifact}。
   */
  setArtifactAnchor(threadId: string, artifactId: string | null) {
    if (!threadId) return
    const id = artifactId?.trim() ?? ''
    if ((state.artifactAnchorByThread[threadId] ?? '') === id) return
    const next = { ...state.artifactAnchorByThread }
    if (id) next[threadId] = id
    else delete next[threadId]
    state = { ...state, artifactAnchorByThread: next }
    writeStoredAnchors(next)
    emit()
  },

  getArtifactAnchor(threadId: string): string | null {
    return state.artifactAnchorByThread[threadId] ?? null
  },

  setCentralWorkbench(threadId: string, patch: Omit<CentralWorkbenchState, 'threadId'>) {
    if (!threadId) return
    const current = state.centralWorkbenchByThread[threadId]
    const next: CentralWorkbenchState = { threadId, ...patch }
    if (current && JSON.stringify(current) === JSON.stringify(next)) return
    state = {
      ...state,
      centralWorkbenchByThread: {
        ...state.centralWorkbenchByThread,
        [threadId]: next,
      },
    }
    emit()
  },

  setCentralTab(threadId: string, tab: CentralStageTab) {
    const current = state.centralWorkbenchByThread[threadId]
    const keepPractice =
      isEvidenceRecoveryV1Enabled() && tab === 'challenge'
        ? current?.practiceItem ?? null
        : undefined
    threadWorkbenchBridge.setCentralWorkbench(threadId, {
      tab,
      artifact: tab === 'explainer' ? current?.artifact ?? null : null,
      ...(keepPractice !== undefined ? { practiceItem: keepPractice } : {}),
    })
  },

  getCentralWorkbench(threadId: string): CentralWorkbenchState | null {
    return state.centralWorkbenchByThread[threadId] ?? null
  },

  /** A user click asks the central owner to start one existing bound question. */
  requestPractice(
    threadId: string,
    questionId: string | null = null,
    suggestion?: PracticeSuggestionRef,
  ) {
    const current = state.activeTabByThread[threadId] ?? null
    state = {
      ...state,
      practiceRequest: {
        id: ++nextPracticeRequestId,
        threadId,
        questionId,
        ...(suggestion ? { suggestion } : {}),
      },
      consumedPracticeSuggestion: suggestion ?? state.consumedPracticeSuggestion,
      newChallengeReady: state.threadId === threadId ? false : state.newChallengeReady,
      activeTabByThread: {
        ...state.activeTabByThread,
        [threadId]: 'challenge',
      },
      previousTabByThread: {
        ...state.previousTabByThread,
        [threadId]: current && current !== 'challenge' ? current : null,
      },
    }
    emit()
  },

  clearPracticeRequest(id: number) {
    if (state.practiceRequest?.id !== id) return
    state = { ...state, practiceRequest: null }
    emit()
  },

  /** 接受教练建议后把来源线程中央切到正式作答槽并请求定位。 */
  openAcceptedChallenge(threadId: string, challengeId: string) {
    const current = state.activeTabByThread[threadId] ?? null
    state = {
      ...state,
      acceptedChallengeFocus: {
        id: ++nextPracticeRequestId,
        threadId,
        challengeId,
      },
      newChallengeReady: state.threadId === threadId ? false : state.newChallengeReady,
      activeTabByThread: {
        ...state.activeTabByThread,
        [threadId]: 'challenge',
      },
      previousTabByThread: {
        ...state.previousTabByThread,
        [threadId]: current && current !== 'challenge' ? current : null,
      },
    }
    emit()
  },

  clearAcceptedChallengeFocus(id: number) {
    if (state.acceptedChallengeFocus?.id !== id) return
    state = { ...state, acceptedChallengeFocus: null }
    emit()
  },

  returnToPreviousTab(threadId: string) {
    const prev = state.previousTabByThread[threadId]
    if (!prev) return
    state = {
      ...state,
      activeTabByThread: {
        ...state.activeTabByThread,
        [threadId]: prev,
      },
      previousTabByThread: {
        ...state.previousTabByThread,
        [threadId]: null,
      },
    }
    emit()
  },

  setActiveThread(patch: Partial<ActiveThreadBridgeState> & { threadId: string }) {
    state = {
      ...state,
      ...patch,
    }
    emit()
  },

  clearActiveThread(threadId?: string) {
    if (threadId && state.threadId !== threadId) return
    state = {
      ...state,
      ...EMPTY_ACTIVE,
      ...(threadId
        ? (() => {
            const centralWorkbenchByThread = { ...state.centralWorkbenchByThread }
            delete centralWorkbenchByThread[threadId]
            return { centralWorkbenchByThread }
          })()
        : { centralWorkbenchByThread: {} }),
    }
    emit()
  },

  resetForTests() {
    writeStoredAnchors({})
    state = emptyState()
    emit()
  },
}

export function useThreadWorkbenchBridge(): BridgeStoreState {
  return useSyncExternalStore(
    threadWorkbenchBridge.subscribe,
    threadWorkbenchBridge.getSnapshot,
    threadWorkbenchBridge.getSnapshot,
  )
}

/** 当前线程在「建模理解」里定位的工件 ID；没有定位时为 `null`（= 本节讲解）。 */
export function useArtifactAnchor(threadId: string): string | null {
  const subscribe = (listener: () => void) => threadWorkbenchBridge.subscribe(listener)
  const getSnapshot = () => threadWorkbenchBridge.getArtifactAnchor(threadId)
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}
