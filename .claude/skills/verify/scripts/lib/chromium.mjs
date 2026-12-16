import { existsSync, readdirSync } from 'node:fs'
import path from 'node:path'

const CHROMIUM_NAMES = ['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable']

/**
 * Resolve a locally installed Chromium without downloading anything.
 *
 * Order: explicit `CHROMIUM_BIN`, PATH names, then the Playwright cache
 * (including the headless-shell entry). Returns `null` when none exists so
 * Playwright can report its own missing-browser error.
 */
export function resolveChromiumExecutable({
  env = process.env,
  exists = existsSync,
  readdir = readdirSync,
} = {}) {
  if (env.CHROMIUM_BIN) return env.CHROMIUM_BIN
  for (const directory of (env.PATH ?? '').split(path.delimiter).filter(Boolean)) {
    for (const name of CHROMIUM_NAMES) {
      const candidate = path.join(directory, name)
      if (exists(candidate)) return candidate
    }
  }
  const cache = path.join(env.HOME ?? '', '.cache', 'ms-playwright')
  if (!exists(cache)) return null
  for (const entry of readdir(cache)) {
    if (!entry.startsWith('chromium')) continue
    for (const relative of [
      'chrome-linux64/chrome',
      'chrome-linux/chrome',
      'chrome-headless-shell-linux64/chrome-headless-shell',
      'chrome-linux/headless_shell',
    ]) {
      const candidate = path.join(cache, entry, relative)
      if (exists(candidate)) return candidate
    }
  }
  return null
}
