import { readdirSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC_ROOT = path.resolve(__dirname, '..')

function collectSourceFiles(dir: string): string[] {
  const results: string[] = []
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      if (entry.name === 'test' || entry.name === '__tests__') continue
      results.push(...collectSourceFiles(full))
    } else if (
      /\.(tsx|ts|css)$/.test(entry.name) &&
      !/\.test\.(tsx|ts)$/.test(entry.name)
    ) {
      results.push(full)
    }
  }
  return results.sort()
}

function findMatches(pattern: RegExp): string[] {
  const hits: string[] = []
  for (const file of collectSourceFiles(SRC_ROOT)) {
    const rel = path.relative(SRC_ROOT, file)
    const lines = readFileSync(file, 'utf8').split('\n')
    lines.forEach((line, index) => {
      if (pattern.test(line)) {
        hits.push(`${rel}:${index + 1}: ${line.trim().slice(0, 120)}`)
      }
    })
  }
  return hits
}

describe('UI usage gate (UI_DESIGN_SPEC + desktop-ui-motion)', () => {
  it('UI-GATE-001: bans transition-all in production UI', () => {
    expect(findMatches(/\btransition-all\b/)).toEqual([])
  })

  it('UI-GATE-002: bans Sparkles AI cliché icon in production UI', () => {
    expect(findMatches(/\bSparkles\b/)).toEqual([])
  })

  it('UI-GATE-003: enforces 12px minimum typography floor for Tailwind text-[Npx]', () => {
    expect(findMatches(/\btext-\[(?:[1-9]|1[01])px\]/)).toEqual([])
  })

  it('UI-GATE-004: bans arbitrary Tailwind z-[N] literals', () => {
    expect(findMatches(/\bz-\[\d+\]/)).toEqual([])
  })

  it('UI-GATE-005: bans bare outline-none without focus-visible recovery', () => {
    const hits: string[] = []
    for (const file of collectSourceFiles(SRC_ROOT)) {
      if (!file.endsWith('.tsx')) continue
      const rel = path.relative(SRC_ROOT, file)
      const lines = readFileSync(file, 'utf8').split('\n')
      lines.forEach((line, index) => {
        if (/(?:^|[\s"'`])outline-none(?:$|[\s"'`])/.test(line) && !line.includes('focus-visible:outline-none')) {
          hits.push(`${rel}:${index + 1}: ${line.trim().slice(0, 120)}`)
        }
      })
    }
    expect(hits).toEqual([])
  })

  it('UI-GATE-006: bans pastel Tailwind status fill boxes', () => {
    expect(
      findMatches(/\bbg-(?:red|green|blue|amber|yellow|emerald|purple|violet)-(?:50|100)\b/),
    ).toEqual([])
  })
})
