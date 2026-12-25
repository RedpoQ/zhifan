/**
 * Native window title, derived from the same route→title table the shell uses.
 *
 * The title is cosmetic: it must never affect navigation, and it must be a
 * silent no-op in a browser build (vite dev, jsdom tests). The actual host
 * call lives in `desktop-api.ts`, the single allowed shell exit (gate G9).
 */

import { useEffect } from 'react'

import { isDesktopMode, setWindowTitle } from './desktop-api'
import { pageTitleForPath } from './routes'

const APP_NAME = '知返'

/** Optional seam used by tests; production always uses the real desktop API. */
export type WindowTitleDeps = {
  isDesktop?: boolean
  setTitle?: (title: string) => Promise<void>
}

/** `<page> · 知返`; a path with no specific page title keeps just the app name. */
export function windowTitleForPath(pathname: string): string {
  const page = pageTitleForPath(pathname)
  return page === APP_NAME ? APP_NAME : `${page} · ${APP_NAME}`
}

/**
 * Apply the title for one path. Outside the desktop shell this resolves without
 * touching anything; a desktop permission/window failure is swallowed because
 * the title is not worth surfacing an error or breaking the page.
 */
export async function applyWindowTitle(
  pathname: string,
  deps: WindowTitleDeps = {},
): Promise<void> {
  if (!(deps.isDesktop ?? isDesktopMode())) return
  try {
    await (deps.setTitle ?? setWindowTitle)(windowTitleForPath(pathname))
  } catch {
    // Keep the existing title; no page or navigation state depends on it.
  }
}

/** Keep the native title in sync with the current route while the shell is mounted. */
export function useWindowTitle(pathname: string, deps: WindowTitleDeps = {}): void {
  const { isDesktop, setTitle } = deps
  useEffect(() => {
    void applyWindowTitle(pathname, { isDesktop, setTitle })
  }, [pathname, isDesktop, setTitle])
}
