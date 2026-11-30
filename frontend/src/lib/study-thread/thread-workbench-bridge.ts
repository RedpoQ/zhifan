import { useSyncExternalStore } from 'react'

import type { ChallengeSnapshot } from './challenge-snapshot'

export type CentralStageTab = 'source' | 'draft' | 'challenge' | 'explainer'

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
}

type BridgeStoreState = ActiveThreadBridgeState & {
  activeTabByThread: Record<string, CentralStageTab>
  previousTabByThread: Record<string, CentralStageTab | null>
  practiceRequest: CentralPracticeRequest | null
  consumedPracticeSuggestion: PracticeSuggestionRef | null
}

const EMPTY_ACTIVE: ActiveThreadBridgeState = {
  threadId: null,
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
}

let nextPracticeRequestId = 0

let state: BridgeStoreState = {
  ...EMPTY_ACTIVE,
  activeTabByThread: {},
  previousTabByThread: {},
  practiceRequest: null,
  consumedPracticeSuggestion: null,
}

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
    }
    emit()
  },

  resetForTests() {
    state = {
      ...EMPTY_ACTIVE,
      activeTabByThread: {},
      previousTabByThread: {},
      practiceRequest: null,
      consumedPracticeSuggestion: null,
    }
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
