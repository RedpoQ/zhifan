import { useSyncExternalStore } from 'react'

export const READING_FONT_SIZES = [14, 16, 18, 20] as const
type ReadingFontSize = (typeof READING_FONT_SIZES)[number]
const DEFAULT_READING_FONT_SIZE: ReadingFontSize = 16
const READING_FONT_SIZE_KEY = 'zhifan.chrome.reading-font-size:v1'

function readStoredFontSize(): ReadingFontSize {
  try {
    const value = window.localStorage.getItem(READING_FONT_SIZE_KEY)
    return READING_FONT_SIZES.find((size) => String(size) === value) ?? DEFAULT_READING_FONT_SIZE
  } catch {
    return DEFAULT_READING_FONT_SIZE
  }
}

let currentFontSize = readStoredFontSize()
const listeners = new Set<() => void>()

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useReadingFontSize(): ReadingFontSize {
  return useSyncExternalStore(subscribe, () => currentFontSize, () => DEFAULT_READING_FONT_SIZE)
}

/** 本机阅读显示偏好。不改资料、笔记及学习记录，也不改变任何窗口缩放。 */
export function setReadingFontSize(size: ReadingFontSize): void {
  if (size === currentFontSize) return
  currentFontSize = size
  try {
    window.localStorage.setItem(READING_FONT_SIZE_KEY, String(size))
  } catch {
    // 存储不可用时仅本会话生效。
  }
  for (const listener of listeners) listener()
}
