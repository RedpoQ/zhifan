/**
 * 外观主题偏好（纯 UI 层）。
 *
 * 管理桌面端配色主题与 `localStorage` 持久化：
 * - `paper`：暖纸张 · 浅色（默认，低刺眼纸感）
 * - `clean`：素雅纯白 · 浅色（通透明亮）
 * - `sage`：护眼浅绿 · 浅色（低蓝光豆沙绿）
 * - `ink`：夜读深墨 · 深色（低反差暖灰暗色）
 * - `system`：跟随系统（浅色用 `paper`，深色用 `ink`）
 */

import { useSyncExternalStore } from 'react'

export type ResolvedTheme = 'paper' | 'clean' | 'sage' | 'ink'
export type ThemePreference = ResolvedTheme | 'system'

export interface ThemeOption {
  id: ThemePreference
  label: string
  description: string
  /** 仅用于设置页预览色块，不参与全局样式计算。 */
  swatches: {
    bg: string
    panel: string
    accent: string
  }
}

export const THEME_OPTIONS: readonly ThemeOption[] = [
  {
    id: 'paper',
    label: '暖纸张',
    description: '默认护眼纸感 · 浅色',
    swatches: { bg: '#F7F5F0', panel: '#FFFFFF', accent: '#1F4B8F' },
  },
  {
    id: 'clean',
    label: '素雅纯白',
    description: '清爽通透 · 浅色',
    swatches: { bg: '#F4F6F9', panel: '#FFFFFF', accent: '#1D4ED8' },
  },
  {
    id: 'sage',
    label: '护眼浅绿',
    description: '柔和豆沙绿 · 浅色',
    swatches: { bg: '#EEF3EE', panel: '#FAFCFA', accent: '#1B5E43' },
  },
  {
    id: 'ink',
    label: '夜读深墨',
    description: '低反差暖灰 · 深色',
    swatches: { bg: '#16181D', panel: '#1F2229', accent: '#7AA2F7' },
  },
  {
    id: 'system',
    label: '跟随系统',
    description: '自动匹配浅色 / 深色',
    swatches: { bg: '#E6E4DE', panel: '#262932', accent: '#3B6FD4' },
  },
]

export const THEME_STORAGE_KEY = 'zhifan.chrome.theme:v1'
export const DEFAULT_THEME_PREFERENCE: ThemePreference = 'paper'

const VALID_THEMES = new Set<ThemePreference>(['paper', 'clean', 'sage', 'ink', 'system'])

function isDarkColorScheme(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-color-scheme: dark)').matches
}

export function resolveTheme(preference: ThemePreference): ResolvedTheme {
  if (preference === 'system') {
    return isDarkColorScheme() ? 'ink' : 'paper'
  }
  return preference
}

function readStoredTheme(): ThemePreference {
  if (typeof window === 'undefined') return DEFAULT_THEME_PREFERENCE
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY)
    if (raw && VALID_THEMES.has(raw as ThemePreference)) {
      return raw as ThemePreference
    }
  } catch {
    // 隐私模式或存储受限时静默回退默认值。
  }
  return DEFAULT_THEME_PREFERENCE
}

function writeStoredTheme(preference: ThemePreference): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, preference)
  } catch {
    // 存储不可用时保留本次会话状态，不抛错。
  }
}

function applyThemeToDocument(preference: ThemePreference): void {
  if (typeof document === 'undefined') return
  const resolved = resolveTheme(preference)
  const root = document.documentElement
  root.setAttribute('data-theme', resolved)
  root.style.colorScheme = resolved === 'ink' ? 'dark' : 'light'
}

let currentTheme: ThemePreference = readStoredTheme()
const listeners = new Set<() => void>()
let mediaListenerAttached = false

function notify(): void {
  for (const listener of listeners) listener()
}

function ensureSystemMediaListener(): void {
  if (mediaListenerAttached || typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return
  }
  mediaListenerAttached = true
  const media = window.matchMedia('(prefers-color-scheme: dark)')
  const handleChange = () => {
    if (currentTheme === 'system') {
      applyThemeToDocument(currentTheme)
      notify()
    }
  }
  if (typeof media.addEventListener === 'function') {
    media.addEventListener('change', handleChange)
  }
}

export function initThemePreference(): ThemePreference {
  currentTheme = readStoredTheme()
  ensureSystemMediaListener()
  applyThemeToDocument(currentTheme)
  return currentTheme
}

export function getThemePreference(): ThemePreference {
  return currentTheme
}

export function setThemePreference(next: ThemePreference): void {
  if (!VALID_THEMES.has(next)) return
  currentTheme = next
  writeStoredTheme(next)
  ensureSystemMediaListener()
  applyThemeToDocument(next)
  notify()
}

export function useThemePreference(): ThemePreference {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    getThemePreference,
    () => DEFAULT_THEME_PREFERENCE,
  )
}
