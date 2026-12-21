import { readFileSync } from 'node:fs'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

import { describe, expect, it } from 'vitest'

type Color = { r: number; g: number; b: number; a: number }
type BaselineModule = {
  DEFAULT_HTML: string
  VIEWPORTS: { name: string; width: number; height: number }[]
  FORBIDDEN_CSS_TOKENS: string[]
  EXPECTED_HEADINGS: string[]
  parseColor(value: string): Color | null
  relativeLuminance(color: Color): number
  contrastRatio(foreground: string | Color, background: string | Color): number | null
  isAllowedRequestUrl(url: string): boolean
  pngDimensions(buffer: Buffer): { width: number; height: number } | null
  staticDocumentProblems(html: string): string[]
  parseArgs(argv: string[]): { html: string; outputDir: string; runId: string }
}

function isBaselineModule(value: unknown): value is BaselineModule {
  if (typeof value !== 'object' || value === null) return false
  const candidate = value as Record<string, unknown>
  return (
    typeof candidate.DEFAULT_HTML === 'string' &&
    Array.isArray(candidate.VIEWPORTS) &&
    Array.isArray(candidate.FORBIDDEN_CSS_TOKENS) &&
    Array.isArray(candidate.EXPECTED_HEADINGS) &&
    typeof candidate.parseColor === 'function' &&
    typeof candidate.relativeLuminance === 'function' &&
    typeof candidate.contrastRatio === 'function' &&
    typeof candidate.isAllowedRequestUrl === 'function' &&
    typeof candidate.pngDimensions === 'function' &&
    typeof candidate.staticDocumentProblems === 'function' &&
    typeof candidate.parseArgs === 'function'
  )
}

// Vitest runs with frontend/ as cwd; load the plain Node helper module by URL
// so the type-checked test does not need a generated declaration for the script.
const scriptUrl = pathToFileURL(
  path.resolve(process.cwd(), 'scripts/explainer-export-baseline.mjs'),
).href
const loadedBaseline: unknown = await import(/* @vite-ignore */ scriptUrl)
if (!isBaselineModule(loadedBaseline)) {
  throw new Error('explainer-export-baseline.mjs does not export the expected helpers')
}
const baseline = loadedBaseline

const fixturePath = path.resolve(
  process.cwd(),
  '../desktop/internal/preview/testdata/study-thread-explainer.html',
)

describe('explainer export offline baseline primitives', () => {
  it('computes WCAG contrast from rgb colors', () => {
    expect(baseline.contrastRatio('rgb(0, 0, 0)', 'rgb(255, 255, 255)')).toBeCloseTo(21, 5)
    const primaryOnWhite = baseline.contrastRatio('rgb(31, 75, 143)', 'rgb(255, 255, 255)')
    const secondaryOnPaper = baseline.contrastRatio('rgb(89, 86, 78)', 'rgb(251, 249, 245)')
    expect(primaryOnWhite).not.toBeNull()
    expect(secondaryOnPaper).not.toBeNull()
    if (primaryOnWhite === null || secondaryOnPaper === null) return
    expect(primaryOnWhite).toBeGreaterThan(7)
    expect(secondaryOnPaper).toBeGreaterThan(6)
    expect(baseline.parseColor('rgba(31, 75, 143, 0.5)')).toEqual({
      r: 31,
      g: 75,
      b: 143,
      a: 0.5,
    })
    expect(baseline.parseColor('not-a-color')).toBeNull()
    expect(baseline.relativeLuminance({ r: 255, g: 255, b: 255, a: 1 })).toBeCloseTo(1, 5)
  })

  it('only allows local file URLs and rejects every external origin', () => {
    expect(baseline.isAllowedRequestUrl('file:///tmp/example.html')).toBe(true)
    expect(baseline.isAllowedRequestUrl('https://example.com/app.css')).toBe(false)
    expect(baseline.isAllowedRequestUrl('http://127.0.0.1:5173/')).toBe(false)
    expect(baseline.isAllowedRequestUrl('wss://example.com/socket')).toBe(false)
    expect(baseline.isAllowedRequestUrl('data:text/css,body{}')).toBe(false)
  })

  it('reads PNG dimensions from the IHDR chunk and rejects other bytes', () => {
    const header = Buffer.alloc(24)
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(header, 0)
    header.writeUInt32BE(13, 8)
    header.write('IHDR', 12, 'ascii')
    header.writeUInt32BE(1280, 16)
    header.writeUInt32BE(900, 20)
    expect(baseline.pngDimensions(header)).toEqual({ width: 1280, height: 900 })
    expect(baseline.pngDimensions(Buffer.from('not a png'))).toBeNull()
  })

  it('pins the fixed viewports and fixture path', () => {
    expect(baseline.VIEWPORTS).toEqual([
      { name: 'desktop', width: 1280, height: 900 },
      { name: 'narrow', width: 390, height: 844 },
    ])
    expect(baseline.DEFAULT_HTML).toBe(fixturePath)
    expect(baseline.EXPECTED_HEADINGS).toHaveLength(5)
  })

  it('accepts the real template fixture and names every offline violation', () => {
    const html = readFileSync(fixturePath, 'utf8')
    expect(baseline.staticDocumentProblems(html)).toEqual([])

    expect(baseline.staticDocumentProblems('<script>alert(1)</script>')).toEqual(
      expect.arrayContaining(['forbidden element <script>', 'missing <!doctype html>']),
    )
    const external = baseline.staticDocumentProblems(
      '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8" /><meta name="viewport" content="width=device-width, initial-scale=1" /><link rel="stylesheet" href="https://example.com/a.css" /><style>body{background:url(https://example.com/x.png)}</style></head><body><details open><summary>x</summary></details></body></html>',
    )
    expect(external).toEqual(
      expect.arrayContaining([
        'forbidden element <link>',
        'navigation or resource attribute present',
        'absolute http(s) URL present',
        'forbidden CSS token url(',
        'reference solution <details> must start collapsed',
      ]),
    )
  })

  it('keeps output inside this worktree .logs and rejects path escapes', () => {
    const parsed = baseline.parseArgs([])
    expect(parsed.outputDir).toBe(path.resolve(process.cwd(), '../.logs/explainer-export-baseline'))
    expect(() => baseline.parseArgs(['--output-dir', '/tmp/elsewhere'])).toThrow(/\.logs/)
    expect(() => baseline.parseArgs(['--run-id', '../escape'])).toThrow(/--run-id/)
    expect(() => baseline.parseArgs(['--unknown'])).toThrow(/unknown option/)
  })
})
