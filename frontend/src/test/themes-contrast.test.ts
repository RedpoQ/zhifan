import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const STYLE_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'styles')

function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, (block) => block.replace(/[^\n]/g, ''))
}

function parseBlockDeclarations(css: string): Map<string, string> {
  const map = new Map<string, string>()
  for (const match of css.matchAll(/--([a-zA-Z0-9-]+)\s*:\s*([^;{}]+)/g)) {
    map.set(match[1], match[2].trim())
  }
  return map
}

function extractThemeBlock(themesCss: string, themeName: string): Map<string, string> {
  const marker = `:root[data-theme="${themeName}"]`
  const start = themesCss.indexOf(marker)
  if (start === -1) throw new Error(`Missing theme block: ${themeName}`)
  const open = themesCss.indexOf('{', start)
  const close = themesCss.indexOf('}', open)
  return parseBlockDeclarations(themesCss.slice(open + 1, close))
}

function resolveColor(name: string, declarations: Map<string, string>, chain: string[] = []): string {
  const raw = declarations.get(name)
  if (!raw) throw new Error(`Undefined token --${name}`)
  if (chain.includes(name)) throw new Error(`Cycle: ${[...chain, name].join(' -> ')}`)
  let value = raw
  const varCall = /var\(\s*--([a-zA-Z0-9-]+)\s*\)/
  for (;;) {
    const match = varCall.exec(value)
    if (!match) break
    const resolved = resolveColor(match[1], declarations, [...chain, name])
    value = value.slice(0, match.index) + resolved + value.slice(match.index + match[0].length)
  }
  return value
}

function hexToRgb(hex: string) {
  const clean = hex.trim().replace(/^#/, '')
  return {
    r: Number.parseInt(clean.slice(0, 2), 16),
    g: Number.parseInt(clean.slice(2, 4), 16),
    b: Number.parseInt(clean.slice(4, 6), 16),
  }
}

function luminance({ r, g, b }: { r: number; g: number; b: number }): number {
  const lin = (c: number) => {
    const s = c / 255
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
}

function contrast(a: string, b: string): number {
  const l1 = luminance(hexToRgb(a))
  const l2 = luminance(hexToRgb(b))
  const [hi, lo] = l1 >= l2 ? [l1, l2] : [l2, l1]
  return (hi + 0.05) / (lo + 0.05)
}

const globalsCss = stripComments(readFileSync(path.join(STYLE_DIR, 'globals.css'), 'utf-8'))
const themesCss = stripComments(readFileSync(path.join(STYLE_DIR, 'themes.css'), 'utf-8'))
const baseDeclarations = parseBlockDeclarations(globalsCss)

describe('multi-theme WCAG 2.2 AA contrast', () => {
  it.each(['paper', 'clean', 'sage', 'ink'] as const)('theme "%s" meets text >= 4.5:1 and control >= 3:1', (themeName) => {
    const merged = new Map(baseDeclarations)
    if (themeName !== 'paper') {
      for (const [k, v] of extractThemeBlock(themesCss, themeName)) {
        merged.set(k, v)
      }
    }

    const appBg = resolveColor('app-bg', merged)
    const panelBg = resolveColor('panel-bg', merged)
    const surface = resolveColor('surface', merged)

    for (const textToken of ['ink', 'on-surface', 'secondary', 'muted', 'outline', 'primary']) {
      const fg = resolveColor(textToken, merged)
      for (const bg of [appBg, panelBg, surface]) {
        expect(contrast(fg, bg), `${themeName}: --${textToken} on ${bg}`).toBeGreaterThanOrEqual(4.5)
      }
    }

    // Primary button text
    expect(contrast(resolveColor('on-primary', merged), resolveColor('primary', merged))).toBeGreaterThanOrEqual(4.5)
    // Secondary vs muted luminance separation (#162)
    expect(
      contrast(resolveColor('secondary', merged), resolveColor('muted', merged)),
      `${themeName}: --secondary vs --muted separation`,
    ).toBeGreaterThanOrEqual(1.5)
    // Input border & focus ring
    expect(contrast(resolveColor('field-border', merged), panelBg)).toBeGreaterThanOrEqual(3.0)
    expect(contrast(resolveColor('ring', merged), panelBg)).toBeGreaterThanOrEqual(3.0)
    // Semantic status pairs
    for (const [fg, bg] of [
      ['success-text', 'success-bg'],
      ['info-text', 'info-bg'],
      ['review-text', 'review-bg'],
      ['warning-text', 'warning-bg'],
      ['error-text', 'error-bg'],
    ] as const) {
      expect(contrast(resolveColor(fg, merged), resolveColor(bg, merged)), `${themeName}: ${fg}/${bg}`).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('provides a prefers-color-scheme: dark fallback without overriding explicit themes', () => {
    expect(themesCss).toContain('@media (prefers-color-scheme: dark)')
    expect(themesCss).toContain(':root:not([data-theme])')
  })
})
