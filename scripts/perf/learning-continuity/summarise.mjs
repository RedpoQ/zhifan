// Summarise the journeys one bench.sh run produced (#1241).
//
// Reads `run-*/report.json` and writes `summary.json`: what happened per run, the
// waits, and an explicit statement of what was not observed. It refuses a
// performance claim when any run did not settle, so a partial series can never
// be quoted as a median.
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { parseArgs } from 'node:util'

import { summariseReports } from './replay.mjs'

const { values } = parseArgs({
  options: {
    out: { type: 'string' },
    runs: { type: 'string', default: '1' },
    expected: { type: 'string' },
  },
})

if (!values.out) {
  console.error('USAGE: summarise.mjs --out <run dir> --runs <n> [--expected <file>]')
  process.exit(2)
}

const runs = Number(values.runs)
const reports = []
const missing = []
for (let index = 1; index <= runs; index += 1) {
  const path = join(values.out, `run-${index}`, 'report.json')
  try {
    reports.push(JSON.parse(await readFile(path, 'utf8')))
  } catch {
    missing.push(path)
  }
}

const expected = values.expected
  ? (await readFile(values.expected, 'utf8'))
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
  : []

const summary = summariseReports(reports)
const meta = JSON.parse(await readFile(join(values.out, `run-1`, 'meta.json'), 'utf8').catch(() => '{}'))

const output = {
  schemaVersion: 1,
  issue: 1241,
  head: process.env.HEAD_SHA ?? null,
  head_tree: process.env.HEAD_TREE ?? null,
  journey: 'materials → press 开始学习 → workbench → press 原文对照 → fixture body readable',
  expectedParagraphs: expected,
  browser: meta.chromium ?? null,
  reducedMotion: meta.reducedMotion ?? null,
  viewport: meta.viewport ?? null,
  runs: summary.runs,
  missingRuns: missing,
  decidedCapabilities: [
    ...new Set(reports.flatMap((report) => report.capabilities?.decided ?? [])),
  ].sort(),
  // The per-action boundary from run 1: current state, reason, and every state
  // that run saw. Undecided capabilities below are the ones it never decided.
  capabilityStates: reports[0]?.capabilities?.states ?? {},
  ...summary,
  // Stated per series, not left to the reader: this entry measures the no-model
  // path in a browser it drives itself. It says nothing about Windows WebView2,
  // desktop IPC, a configured provider, or the real user's machine.
  measurementBoundary: {
    measured:
      'page performance.now() from a trusted press to the fixture body being readable in the 原文对照 panel',
    clocks: 'all durations come from the page clock; the driver wall clock is correlation only',
    excluded:
      'desktop IPC and WebView2 rendering, real provider generation, cold start, and any machine other than this one',
    modelPath: 'no provider configured; a model reason is reported as its own capability state',
    observedCapabilities: [
      ...new Set(reports.flatMap((report) => report.capabilities?.decided ?? [])),
    ].sort(),
    undecided: summary.undecidedCapabilities,
  },
}

const failed = Object.entries(summary.byOutcome)
  .filter(([kind]) => kind === 'FAILED')
  .reduce((sum, [, count]) => sum + count, 0)

await writeFile(join(values.out, 'summary.json'), JSON.stringify(output, null, 2) + '\n')
console.log(JSON.stringify(output, null, 2))
// A missing run, a driver/page failure or any run that did not settle is a
// broken measurement, not a passing gate: exit non-zero while the evidence
// above stays on disk for inspection.
if (missing.length > 0 || failed > 0 || reports.length === 0 || !summary.performanceClaim) {
  process.exit(1)
}
