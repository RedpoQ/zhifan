// Summarise the state-switching runs one switch-bench.sh run produced (#1245).
//
// Reads `run-*/report.json`, flattens every cycle into one restore attempt and
// writes `summary.json`: outcome counts, per-dimension success with explicit
// denominators, restore timings, late-arrival and request audits. A run that
// failed at the driver level is reported and makes the summary exit non-zero;
// a dimension that did not restore is the baseline being recorded, not a crash.
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { parseArgs } from 'node:util'

import { summariseSwitchReports } from './restore.mjs'

const { values } = parseArgs({
  options: {
    out: { type: 'string' },
    runs: { type: 'string', default: '1' },
  },
})

if (!values.out) {
  console.error('USAGE: restore-summarise.mjs --out <run dir> --runs <n>')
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

const attempts = []
for (const report of reports) {
  const cycles = Array.isArray(report.cycles) ? report.cycles : []
  cycles.forEach((cycle, index) => {
    attempts.push({
      ...cycle,
      requests: index === 0 ? (report.requests ?? []) : [],
      expectedWrites: index === 0 ? (report.expectedWrites ?? []) : [],
      diagnostics: index === 0 ? (report.diagnostics ?? {}) : {},
    })
  })
}

const summary = summariseSwitchReports(attempts)
const firstMeta = JSON.parse(
  await readFile(join(values.out, 'run-1', 'meta.json'), 'utf8').catch(() => '{}'),
)

const failedRuns = reports.filter((report) => report.status !== 'COMPLETED')
const output = {
  schemaVersion: 1,
  issue: 1245,
  head: process.env.HEAD_SHA ?? null,
  head_tree: process.env.HEAD_TREE ?? null,
  journey:
    'thread A workbench state (view, source paragraph, note draft/selection/focus, practice surface) → thread B round trip → return restore, external note revision, controlled late background read',
  baselineOnly: true,
  browser: firstMeta.chromium ?? null,
  reducedMotion: firstMeta.reducedMotion ?? null,
  viewport: firstMeta.viewport ?? null,
  ...summary,
  runs: reports.length,
  attempts: summary.runs,
  missingRuns: missing,
  failedRunDetails: failedRuns.map((report) => ({
    label: report.label ?? null,
    status: report.status ?? 'unknown',
    failureReasons: report.failureReasons ?? [],
  })),
  runsDetail: reports.map((report) => ({
    label: report.label ?? null,
    status: report.status ?? 'unknown',
    failureReasons: report.failureReasons ?? [],
    cycles: (report.cycles ?? []).map((cycle) => ({
      cycle: cycle.cycle,
      outcome: cycle.outcome,
      returnWindowCause: cycle.returnWindowCause,
      contentRevised: cycle.contentRevised,
      restored: cycle.restored,
      notRestored: cycle.notRestored,
      unobservable: cycle.unobservable,
      restoreMs: cycle.restoreMs,
      lateArrival: cycle.lateArrival
        ? {
            observed: cycle.lateArrival.observed,
            heldPath: cycle.lateArrival.heldPath ?? null,
            inert: cycle.lateArrival.inert,
            violations: cycle.lateArrival.violations,
            layoutShiftPx: cycle.lateArrival.layoutShiftPx,
          }
        : null,
    })),
    requestsAudit: report.requestsAudit
      ? {
          total: report.requestsAudit.total,
          writes: report.requestsAudit.writes,
          expectedWriteCount: report.requestsAudit.expectedWriteCount,
          unexpectedWrites: report.requestsAudit.unexpectedWrites,
          modelCalls: report.requestsAudit.modelCalls,
          externalRequests: report.requestsAudit.externalRequests,
        }
      : null,
  })),
  measurementBoundary: {
    measured:
      'existing product state owners across a real thread round trip in isolated Chromium against an isolated no-provider backend',
    controlled: [
      'controlled-late-read: one GET entry-extras request held by a Playwright route gate and released after returning to typing',
      'controlled-content-revision: thread A note body changed through the public API while the learner is on thread B',
    ],
    noModelPath:
      '讲解 and 练习 content is blocked in the no-provider path; every unobservable dimension is listed in notObservable with its reason and excluded from its success denominator',
    excluded:
      'Windows WebView2 and desktop IPC, a configured provider, real model generation, cold start, and any machine other than this one',
  },
}

await writeFile(join(values.out, 'summary.json'), JSON.stringify(output, null, 2) + '\n')
console.log(JSON.stringify(output, null, 2))

if (
  missing.length > 0 ||
  failedRuns.length > 0 ||
  reports.length === 0 ||
  summary.runs === 0
) {
  process.exit(1)
}
