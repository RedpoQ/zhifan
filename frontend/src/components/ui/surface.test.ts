import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import { SURFACE_BLOCK, SURFACE_FLAT, SURFACE_SECTION } from './surface'

const classesOf = (value: string) => value.split(/\s+/).filter(Boolean)

describe('content surface levels', () => {
  it('separates the two levels through radius, background and shadow tokens', () => {
    expect(classesOf(SURFACE_SECTION)).toEqual(
      expect.arrayContaining([
        'rounded-panel',
        'border-[var(--border)]',
        'bg-card',
        'shadow-card',
      ]),
    )
    expect(classesOf(SURFACE_BLOCK)).toEqual(
      expect.arrayContaining([
        'rounded-card',
        'border-[var(--border)]',
        'bg-[var(--surface-soft)]',
      ]),
    )

    const radius = (value: string) => classesOf(value).find((name) => name.startsWith('rounded-'))
    const background = (value: string) => classesOf(value).find((name) => name.startsWith('bg-'))

    expect(radius(SURFACE_SECTION)).not.toBe(radius(SURFACE_BLOCK))
    expect(background(SURFACE_SECTION)).not.toBe(background(SURFACE_BLOCK))
  })

  it('carries a shadow on the primary level only', () => {
    expect(classesOf(SURFACE_SECTION).filter((name) => name.startsWith('shadow'))).toEqual([
      'shadow-card',
    ])
    expect(classesOf(SURFACE_BLOCK).filter((name) => name.startsWith('shadow'))).toEqual([])
  })

  it('keeps both levels on the same 1px token border so blocks stay visible on the page background', () => {
    expect(classesOf(SURFACE_SECTION)).toContain('border')
    expect(classesOf(SURFACE_BLOCK)).toContain('border')
    expect(classesOf(SURFACE_SECTION)).toContain('border-[var(--border)]')
    expect(classesOf(SURFACE_BLOCK)).toContain('border-[var(--border)]')
  })

  it('keeps the flat variant borderless and shadowless on the block background', () => {
    expect(classesOf(SURFACE_FLAT)).toEqual(
      expect.arrayContaining(['rounded-card', 'bg-[var(--surface-soft)]']),
    )
    expect(classesOf(SURFACE_FLAT).some((name) => name.startsWith('border'))).toBe(false)
    expect(classesOf(SURFACE_FLAT).some((name) => name.startsWith('shadow'))).toBe(false)
    expect(SURFACE_FLAT).not.toBe(SURFACE_BLOCK)
  })

  it('routes source surfaces through the owner constant instead of inline literals', () => {
    const root = path.dirname(fileURLToPath(import.meta.url))
    const files = ['../source/SourceCard.tsx', '../source/SourcePanel.tsx']
    for (const file of files) {
      const text = readFileSync(path.resolve(root, file), 'utf-8')
      expect(text).toContain('SURFACE_FLAT')
      expect(text).not.toMatch(/className="[^"]*rounded-card bg-\[var\(--surface-soft\)\]/)
    }
  })

  it('names design tokens instead of freezing colours or pixel sizes', () => {
    for (const value of [SURFACE_SECTION, SURFACE_BLOCK, SURFACE_FLAT]) {
      expect(value).not.toMatch(/#[0-9a-f]{3,8}\b/i)
      expect(value).not.toMatch(/\brgba?\(/)
      expect(value).not.toMatch(/\b\d+px\b/)
    }
  })
})
