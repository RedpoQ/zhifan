// Summarise controlled explainer replay reports (#1243).
import { readFileSync } from 'node:fs'
import { writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { parseArgs } from 'node:util'

import { summariseExplainerReports } from './explainer.mjs'

const { values } = parseArgs({
  options: {
    out: { type: 'string' },
    scenarios: { type: 'string' },
  },
})
if (!values.out || !values.scenarios) {
  console.error('USAGE: explainer-summarise.mjs --out <dir> --scenarios <comma-list>')
  process.exit(2)
}
const outDir = values.out
const scenarios = values.scenarios.split(',').map((item) => item.trim()).filter(Boolean)
const reports = []
const missingScenarios = []
const runMeta = []
for (const scenario of scenarios) {
  try {
    reports.push(JSON.parse(readFileSync(join(outDir, scenario, 'report.json'), 'utf8')))
    const meta = JSON.parse(readFileSync(join(outDir, scenario, 'meta.json'), 'utf8'))
    runMeta.push({
      scenario,
      head: meta.head ?? null,
      head_tree: meta.head_tree ?? null,
      controlledReplay: meta.controlledReplay === true,
      realProviderCalls: meta.realProviderCalls ?? null,
      modelCalls: meta.verification?.model?.calls ?? null,
      source: meta.verification?.source ?? null,
    })
  } catch {
    missingScenarios.push(scenario)
  }
}
const summary = summariseExplainerReports(reports)
summary.scenarios = scenarios
summary.missingScenarios = missingScenarios
summary.runs = runMeta
summary.measurementBoundary = {
  controlledReplay: true,
  realProvider: false,
  realProviderCalls: 0,
  note: 'Controlled fake-model replay on isolated uvicorn + Chromium; not a real provider latency or Windows WebView2 measurement.',
}
if (missingScenarios.length > 0) summary.gatePassed = false
await writeFile(join(outDir, 'summary.json'), JSON.stringify(summary, null, 2) + '\n')
console.log(JSON.stringify(summary, null, 2))
process.exit(summary.gatePassed ? 0 : 1)
