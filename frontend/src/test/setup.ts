import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

/**
 * Node ≥ 25 自带 Web Storage 全局（`localStorage`），但它只在传了
 * `--localstorage-file` 时才可用，并且会**顶掉 jsdom 本该提供的那个**。
 * 结果是 `window.localStorage` 变成 undefined，本文件与各用例里的
 * `localStorage.clear()` 全部抛错（典型症状：891 个测试全红）。
 *
 * 这里只在缺失时补一个内存实现，jsdom 正常提供时不干预。
 * 详见 `docs/TEST_GATE.md`「Node 版本」一节。
 */
function installMemoryStorageWhenMissing(): void {
  if (typeof window === 'undefined') return
  let existing: Storage | undefined
  try {
    existing = window.localStorage
  } catch {
    existing = undefined
  }
  if (existing) return

  const entries = new Map<string, string>()
  const storage: Storage = {
    get length() {
      return entries.size
    },
    clear() {
      entries.clear()
    },
    getItem(key: string) {
      return entries.has(key) ? (entries.get(key) as string) : null
    },
    key(index: number) {
      return Array.from(entries.keys())[index] ?? null
    },
    removeItem(key: string) {
      entries.delete(key)
    },
    setItem(key: string, value: string) {
      entries.set(key, String(value))
    },
  }

  Object.defineProperty(window, 'localStorage', { configurable: true, value: storage })
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: storage })
}

installMemoryStorageWhenMissing()

afterEach(() => {
  cleanup()
  window.localStorage.clear()
})
