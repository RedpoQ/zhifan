// Summarise the LC-02 journeys one bench-start.sh run produced (#1242).
//
// Reads the planned `report.json` files and writes `summary.json`: per scenario
// and per temperature (never averaged across the two), the waits, the receipts,
// the verification counts, and every missing run or failed sample. It refuses a
// performance claim whenever any planned run is missing, did not settle or
// failed a verification, so a partial series can never be quoted as a pass.
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { parseArgs } from 'node:util'

import { summariseStartLearning } from './continuity.mjs'

const { values } = parseArgs({
  options: {
    out: { type: 'string' },
    plan: { type: 'string' },
  },
})

if (!values.out) {
  console.error('USAGE: summarise-start.mjs --out <run dir> [--plan <plan.json>]')
  process.exit(2)
}

const planPath = values.plan ?? join(values.out, 'plan.json')
const plan = JSON.parse(await readFile(planPath, 'utf8'))
const runs = []
for (const entry of plan.entries ?? []) {
  const path = join(values.out, entry.path)
  let report = null
  try {
    report = JSON.parse(await readFile(path, 'utf8'))
  } catch {
    report = null
  }
  runs.push({
    scenario: entry.scenario,
    temperature: entry.temperature,
    run: entry.run,
    path: entry.path,
    report,
  })
}

const meta = plan.meta ?? {}
const summary = summariseStartLearning({ runs, meta })
summary.measurementBoundary = {
  measured:
    'page performance.now() from the scenario\'s trusted press (开始学习 / thread link / 原文对照 / 坑点笔记) to the scenario target being met',
  split:
    'beforeChoiceMs is the page load to the trusted press (including --press-delay-ms); afterChoiceMs is the press to the target being met',
  temperatures:
    'cold = first entry in a fresh browser context; warm = second entry in the same context after a warmup visit',
  clocks: 'all durations come from the page clock; the driver wall clock is correlation only',
  excluded:
    'desktop IPC and WebView2 rendering, real provider generation, OS cold start, and any machine other than this one',
  modelPath: 'no provider configured; a model reason is reported as its own capability state',
  scenarios: 'first-create / reopen / resume / source-reading / note-edit (see scripts/perf/learning-continuity/README.md)',
}

await writeFile(join(values.out, 'summary.json'), JSON.stringify(summary, null, 2) + '\n')
console.log(JSON.stringify(summary, null, 2))

if (
  runs.length === 0 ||
  summary.missingRuns.length > 0 ||
  summary.failures.length > 0 ||
  !summary.performanceClaim
) {
  process.exit(1)
}
