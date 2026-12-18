import { useSyncExternalStore } from 'react'

import type { StudyThreadSummary } from '@/lib/clients/study-threads'

export interface PaletteRecentThread {
  id: string
  title: string
  subtitle?: string
  due?: boolean
}

export function isDueThread(thread: StudyThreadSummary | undefined): boolean {
  const dueAt = thread?.schedule?.dueAt
  return Boolean(dueAt && Date.parse(dueAt) <= Date.now())
}

export function publishRecentThreads(threads: StudyThreadSummary[]) {
  setRecentThreadsForPalette(threads.map((thread) => ({
    id: thread.id,
    title: thread.title?.trim() || thread.problemStatement,
    subtitle: thread.checkpointSummary ?? undefined,
    due: isDueThread(thread),
  })))
}

// 首页发布完整汇总；连续作答只刷新到期卡。深链未读过其他来源时不能把未知当作零。
let dueCardCount: number | null = null
let otherReviewCount: number | null = null

export function publishReviewCount(cards: number | null, other: number | null = otherReviewCount) {
  dueCardCount = cards
  otherReviewCount = other
  emitChange()
}

export function hasPublishedOtherReviewCount(): boolean {
  return otherReviewCount !== null
}

function readReviewCount() {
  return dueCardCount === null || otherReviewCount === null ? null : dueCardCount + otherReviewCount
}

export function useReviewCount() {
  return useSyncExternalStore(subscribe, readReviewCount, readReviewCount)
}

let cachedRecentThreads: PaletteRecentThread[] = []
const listeners = new Set<() => void>()

function emitChange() {
  for (const listener of listeners) {
    listener()
  }
}

export function setRecentThreadsForPalette(threads: PaletteRecentThread[]): void {
  const normalized = threads
    .filter((item) => item.id.trim().length > 0 && item.title.trim().length > 0)
    .slice(0, 20)
  cachedRecentThreads = normalized
  emitChange()
}

export function getRecentThreadsForPalette(): PaletteRecentThread[] {
  return cachedRecentThreads
}

export function resetPaletteRecentCache(): void {
  cachedRecentThreads = []
  publishReviewCount(null, null)
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useRecentThreadsForPalette(): PaletteRecentThread[] {
  return useSyncExternalStore(
    subscribe,
    getRecentThreadsForPalette,
    getRecentThreadsForPalette,
  )
}
