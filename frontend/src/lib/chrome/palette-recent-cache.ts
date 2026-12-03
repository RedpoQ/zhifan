import { useSyncExternalStore } from 'react'

export interface PaletteRecentThread {
  id: string
  title: string
  subtitle?: string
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
  emitChange()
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
