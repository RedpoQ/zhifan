/**
 * 坑点候选（待确认）的**唯一所有者**（#216 P3 产生、P4 消费）。
 *
 * 「候选」不是学习事实、也不是笔记正文：它只在本次会话里排队，被采纳时才写进
 * 笔记（写入仍走既有 `studyThreadDraftStore` / notes client）。因此这里不落
 * localStorage、不落库，刷新就没了——这是诚实的状态：没确认的东西不该留下来
 * 冒充笔记。
 *
 * `DEF-04`（AI 产出必须标明并等待确认）落在 {@link candidateOriginLabel}：来源不同
 * 的候选标不同的话，**不把用户自己划的句子说成 AI 提炼**。
 */
import { useSyncExternalStore } from 'react'

import type { PitfallAnchor } from './selection'

export type PitfallCandidateOrigin = 'selection' | 'wrong_answer' | 'conversation'

export type PitfallCandidate = {
  id: string
  threadId: string
  quote: string
  anchor: PitfallAnchor
  sourceTitle: string | null
  origin: PitfallCandidateOrigin
  createdAt: string
}

export type PitfallCandidateInput = {
  quote: string
  anchor?: PitfallAnchor | null
  sourceTitle?: string | null
  origin: PitfallCandidateOrigin
}

/** 候选条的来源标签（唯一副本）：只有真由模型产出时才写「AI 候选」。 */
export function candidateOriginLabel(origin: PitfallCandidateOrigin): string {
  switch (origin) {
    case 'selection':
      return '划词候选 · 待确认'
    case 'wrong_answer':
      return '错题提炼 · 待确认'
    case 'conversation':
      return 'AI 候选 · 待确认'
  }
}

type CandidateState = Record<string, PitfallCandidate[]>
/** 空队列的稳定引用：`useSyncExternalStore` 的快照必须可缓存，否则每次渲染都算新值。 */
const EMPTY_CANDIDATES: PitfallCandidate[] = []

let state: CandidateState = {}
let sequence = 0
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

function listOf(threadId: string): PitfallCandidate[] {
  return state[threadId] ?? EMPTY_CANDIDATES
}

export const pitfallCandidateStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  },

  list(threadId: string): PitfallCandidate[] {
    return listOf(threadId)
  },

  /** 追加一条待确认候选。同一段引文重复划词只留一条（同 thread + 同引文）。 */
  propose(threadId: string, input: PitfallCandidateInput): PitfallCandidate | null {
    const quote = input.quote.trim()
    if (!threadId || !quote) return null
    const existing = listOf(threadId).find((candidate) => candidate.quote === quote)
    if (existing) return existing
    sequence += 1
    const candidate: PitfallCandidate = {
      id: `pitfall-candidate-${sequence}`,
      threadId,
      quote,
      anchor: input.anchor ?? { page: null, chunkId: null },
      sourceTitle: input.sourceTitle?.trim() || null,
      origin: input.origin,
      createdAt: new Date().toISOString(),
    }
    state = { ...state, [threadId]: [...listOf(threadId), candidate] }
    emit()
    return candidate
  },

  dismiss(threadId: string, candidateId: string) {
    const next = listOf(threadId).filter((candidate) => candidate.id !== candidateId)
    if (next.length === listOf(threadId).length) return
    state = { ...state, [threadId]: next }
    emit()
  },

  /** 采纳后从候选队列移除（笔记写入由调用方负责）。 */
  accept(threadId: string, candidateId: string) {
    pitfallCandidateStore.dismiss(threadId, candidateId)
  },

  resetForTests() {
    state = {}
    sequence = 0
    listeners.clear()
  },
}

export function usePitfallCandidates(threadId: string): PitfallCandidate[] {
  const subscribe = (listener: () => void) => pitfallCandidateStore.subscribe(listener)
  const getSnapshot = () => listOf(threadId)
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}
