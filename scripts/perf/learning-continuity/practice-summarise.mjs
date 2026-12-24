// Summarise one controlled practice-pack scenario (#1244).
//
// Reads the run reports, the controlled plan, the model call log and the
// scenario resources, then checks the scenario's own expectation. A run that
// did not settle when the scenario expects a formal answer, or a blocked run
// that silently became answerable, is UNEXPECTED and exits non-zero while the
// evidence stays on disk.
import { readFile, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { parseArgs } from 'node:util'

import { summarisePracticeReports } from './practice-replay.mjs'

const { values } = parseArgs({
  options: {
    out: { type: 'string' },
    scenario: { type: 'string' },
    runs: { type: 'string', default: '1' },
    plan: { type: 'string' },
    'calls-log': { type: 'string' },
    'seed-calls': { type: 'string', default: '0' },
    'old-pack-id': { type: 'string' },
  },
})

if (!values.out || !values.scenario) {
  console.error(
    'USAGE: practice-summarise.mjs --out <scenario dir> --scenario <name> [--runs <n>] [--plan <plan.json>] [--calls-log <jsonl>] [--seed-calls <n>] [--old-pack-id <id>]',
  )
  process.exit(2)
}

const runs = Number(values.runs)
const scenario = values.scenario
const seedCalls = Number(values['seed-calls'] ?? '0')
const oldPackId = values['old-pack-id'] ?? null

let plan = null
if (values.plan && existsSync(values.plan)) {
  plan = JSON.parse(await readFile(values.plan, 'utf8'))
}

let totalCalls = 0
if (values['calls-log'] && existsSync(values['calls-log'])) {
  const raw = await readFile(values['calls-log'], 'utf8')
  totalCalls = raw
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean).length
}
const journeyCalls = Math.max(0, totalCalls - seedCalls)

let resources = null
if (existsSync(join(values.out, 'resources.json'))) {
  resources = JSON.parse(await readFile(join(values.out, 'resources.json'), 'utf8'))
}

const reports = []
const metas = []
const missingRuns = []
for (let index = 1; index <= runs; index += 1) {
  const reportPath = join(values.out, `run-${index}`, 'report.json')
  const metaPath = join(values.out, `run-${index}`, 'meta.json')
  try {
    reports.push(JSON.parse(await readFile(reportPath, 'utf8')))
    metas.push(JSON.parse(await readFile(metaPath, 'utf8')))
  } catch {
    missingRuns.push(reportPath)
  }
}

const summary = summarisePracticeReports(reports)
const failures = []

function require(condition, message) {
  if (!condition) failures.push(message)
}

function selectedSet(report) {
  return [...(report.practice?.selectedKeysBeforeSubmit ?? [])].sort()
}

function expectedKeys() {
  return [...(plan?.selectKeys ?? ['A', 'B'])].sort()
}

function sameKeys(left, right) {
  return left.length === right.length && left.every((key, index) => key === right[index])
}

function hasStage(report, name) {
  return report.stages?.[name]?.observed === true
}

function hasMissing(report, name) {
  return (report.missingStages ?? []).some((item) => item.stage === name)
}

function countWrites(report, pattern) {
  return (report.diagnostics?.apiWrites ?? []).filter((item) => pattern.test(item.path)).length
}

function submitWrites(report) {
  return countWrites(report, /\/practice-pack\/items\/[^/]+\/submit$/)
}

function previewIncludes(report, prompt) {
  return !prompt || (report.practice?.previewPrompts ?? []).includes(prompt)
}

const EXPECTED_STAGES = [
  'click',
  'thinkable',
  'inputtable',
  'formallyAnswerable',
  'submitReceipt',
  'readback',
]

for (let index = 0; index < reports.length; index += 1) {
  const report = reports[index]
  const prefix = `run-${index + 1}: `
  const meta = metas[index]
  require(!report.diagnostics?.journeyError, `${prefix}driver error ${JSON.stringify(report.diagnostics?.journeyError)}`)
  require((report.diagnostics?.pageErrors ?? []).length === 0, `${prefix}page errors`)
  require((report.diagnostics?.networkErrors ?? []).length === 0, `${prefix}network errors`)
  require((report.diagnostics?.httpErrors ?? []).length === 0, `${prefix}http errors`)
  require((report.diagnostics?.unexpectedApiWrites ?? []).length === 0, `${prefix}unexpected API writes`)
  require((report.diagnostics?.externalRequests ?? []).length === 0, `${prefix}external requests`)
  require((report.practice?.answerLeaksBeforeReceipt ?? []).length === 0, `${prefix}answer leaked before receipt`)
  require((report.diagnostics?.previewViolations ?? []).length === 0, `${prefix}preview violation`)

  if (scenario === 'success' || scenario === 'rule_retry') {
    require(report.outcome?.kind === 'SATISFIED', `${prefix}outcome is ${report.outcome?.kind}, expected SATISFIED`)
    require(
      report.terminal?.kind === 'submitted' || meta?.session?.state === 'completed',
      `${prefix}terminal is ${report.terminal?.kind} / session ${meta?.session?.state}`,
    )
    for (const stage of EXPECTED_STAGES) {
      require(hasStage(report, stage), `${prefix}stage ${stage} missing`)
    }
    require(report.diagnostics?.readbackVerified === true, `${prefix}readback is not verified`)
    require(
      meta?.preSubmit?.submissionsCount === 0,
      `${prefix}pre-submit pack already had a formal submission`,
    )
    require(
      meta?.preSubmit?.packId === meta?.packAfter?.packId,
      `${prefix}pre-submit pack ${meta?.preSubmit?.packId} != readback pack ${meta?.packAfter?.packId}`,
    )
    require(report.practice?.formalIdentity?.identityMatches === true, `${prefix}formal identity mismatch`)
    require(report.practice?.formalIdentity?.uniqueFormalRecord === true, `${prefix}formal record is not unique`)
    require(report.practice?.formalIdentity?.assistanceMatches === true, `${prefix}assistance condition mismatch`)
    require(report.practice?.hintShownBeforeSubmit === false, `${prefix}hint was shown before submit`)
    require(sameKeys(selectedSet(report), expectedKeys()), `${prefix}selected keys ${JSON.stringify(selectedSet(report))} != ${JSON.stringify(expectedKeys())}`)
    require(submitWrites(report) === 1, `${prefix}expected exactly one submit write, saw ${submitWrites(report)}`)
    require(previewIncludes(report, plan?.valid?.firstPrompt), `${prefix}valid preview prompt not observed`)
    require(report.practice?.previewWithdrawn === true, `${prefix}preview was not withdrawn`)
    if (scenario === 'success') {
      require(journeyCalls === 1, `${prefix}expected 1 model call, saw ${journeyCalls}`)
    } else {
      require(journeyCalls === 2, `${prefix}expected 2 model calls (one rule retry), saw ${journeyCalls}`)
      require(previewIncludes(report, plan?.refused?.firstPrompt), `${prefix}refused preview prompt not observed`)
      require(report.practice?.previewResetObserved === true, `${prefix}preview reset between replies not observed`)
      require(
        report.practice?.previewPrompts?.length >= 2,
        `${prefix}expected two distinct preview prompts`,
      )
    }
  } else if (scenario === 'preview_withdraw' || scenario === 'failure') {
    require(report.outcome?.kind !== 'SATISFIED', `${prefix}blocked run reported SATISFIED`)
    require(report.terminal?.kind === 'generation-failed', `${prefix}terminal is ${report.terminal?.kind}`)
    require(report.terminal?.generationFailedObserved === true, `${prefix}generation failure not observed`)
    require(!hasStage(report, 'formallyAnswerable'), `${prefix}formallyAnswerable was observed`)
    require(!hasStage(report, 'submitReceipt'), `${prefix}submitReceipt was observed`)
    require(!hasStage(report, 'readback'), `${prefix}readback was observed`)
    require(hasMissing(report, 'formallyAnswerable'), `${prefix}missing stage formallyAnswerable not labelled`)
    require(hasMissing(report, 'submitReceipt'), `${prefix}missing stage submitReceipt not labelled`)
    require(hasMissing(report, 'readback'), `${prefix}missing stage readback not labelled`)
    require(submitWrites(report) === 0, `${prefix}unexpected submit write`)
    require(journeyCalls === 1, `${prefix}expected 1 model call, saw ${journeyCalls}`)
    if (scenario === 'preview_withdraw') {
      require(previewIncludes(report, plan?.valid?.firstPrompt), `${prefix}preview prompt not observed`)
      require(report.practice?.previewWithdrawn === true, `${prefix}preview was not withdrawn`)
      require(hasStage(report, 'thinkable'), `${prefix}preview thinkable stage missing`)
    } else {
      require((report.practice?.previewPrompts ?? []).length === 0, `${prefix}unexpected preview before failure`)
      require(!hasStage(report, 'thinkable'), `${prefix}thinkable was observed on immediate failure`)
      require(hasMissing(report, 'thinkable'), `${prefix}missing stage thinkable not labelled`)
    }
  } else if (scenario === 'cancel_old_pack') {
    require(report.outcome?.kind === 'CANCELLED', `${prefix}outcome is ${report.outcome?.kind}, expected CANCELLED`)
    require(report.terminal?.kind === 'cancelled', `${prefix}terminal is ${report.terminal?.kind}`)
    require(meta?.session?.state === 'cancelled', `${prefix}session state is ${meta?.session?.state}`)
    require(previewIncludes(report, plan?.valid?.firstPrompt), `${prefix}preview prompt not observed`)
    require(report.practice?.previewWithdrawn === true, `${prefix}preview was not withdrawn`)
    require(hasStage(report, 'inputtable'), `${prefix}restored old pack was not inputtable`)
    require(!hasStage(report, 'formallyAnswerable'), `${prefix}formallyAnswerable was observed after cancel`)
    require(!hasStage(report, 'submitReceipt'), `${prefix}submitReceipt was observed after cancel`)
    require(!hasStage(report, 'readback'), `${prefix}readback was observed after cancel`)
    require(hasMissing(report, 'formallyAnswerable'), `${prefix}missing stage formallyAnswerable not labelled`)
    require(
      countWrites(report, /\/practice-pack\/sessions\/[^/]+\/cancel$/) === 1,
      `${prefix}expected one cancel write`,
    )
    require(submitWrites(report) === 0, `${prefix}unexpected submit write`)
    require(journeyCalls === 1, `${prefix}expected 1 model call for regeneration, saw ${journeyCalls}`)
    const expectedOld = oldPackId ?? meta?.packBefore?.packId
    require(
      Boolean(expectedOld) && meta?.packAfter?.packId === expectedOld,
      `${prefix}old pack ${expectedOld} became ${meta?.packAfter?.packId}`,
    )
  } else if (scenario === 'old_pack_failure') {
    require(report.terminal?.generationFailedObserved === true, `${prefix}generation failure not observed`)
    require(report.outcome?.kind === 'SATISFIED', `${prefix}old pack answer was not satisfied: ${report.outcome?.kind}`)
    for (const stage of EXPECTED_STAGES) {
      require(hasStage(report, stage), `${prefix}stage ${stage} missing`)
    }
    require(previewIncludes(report, plan?.valid?.firstPrompt), `${prefix}preview prompt not observed`)
    require(report.practice?.previewWithdrawn === true, `${prefix}preview was not withdrawn`)
    require(report.diagnostics?.readbackVerified === true, `${prefix}old pack readback not verified`)
    require(report.practice?.formalIdentity?.packMatchesExpected !== false, `${prefix}pack identity mismatch`)
    require(
      meta?.preSubmit?.submissionsCount === 0,
      `${prefix}pre-submit old pack already had a formal submission`,
    )
    require(
      meta?.preSubmit?.packId === meta?.packAfter?.packId,
      `${prefix}pre-submit old pack ${meta?.preSubmit?.packId} != readback pack ${meta?.packAfter?.packId}`,
    )
    require(
      oldPackId === null || meta?.packAfter?.packId === oldPackId,
      `${prefix}old pack ${oldPackId} changed to ${meta?.packAfter?.packId}`,
    )
    require(submitWrites(report) === 1, `${prefix}expected one submit write against old pack`)
    require(journeyCalls === 1, `${prefix}expected 1 failed model call, saw ${journeyCalls}`)
  } else if (scenario === 'no_model') {
    require(report.outcome?.kind !== 'SATISFIED', `${prefix}no-model run reported SATISFIED`)
    require(report.terminal?.kind === 'model-blocked', `${prefix}terminal is ${report.terminal?.kind}`)
    require(Boolean(report.terminal?.modelReason), `${prefix}model reason absent`)
    require(!hasStage(report, 'inputtable'), `${prefix}inputtable was observed without a model`)
    require(!hasStage(report, 'formallyAnswerable'), `${prefix}formallyAnswerable was observed without a model`)
    require(!hasStage(report, 'submitReceipt'), `${prefix}submitReceipt was observed without a model`)
    for (const stage of ['formallyAnswerable', 'submitReceipt', 'readback']) {
      require(hasMissing(report, stage), `${prefix}missing stage ${stage} not labelled`)
    }
    require((report.diagnostics?.apiWrites ?? []).filter((item) => /\/submit$/.test(item.path)).length === 0, `${prefix}submit write occurred without a model`)
    require(journeyCalls === 0, `${prefix}expected 0 model calls, saw ${journeyCalls}`)
  } else {
    failures.push(`${prefix}unknown scenario ${scenario}`)
  }
}

if (missingRuns.length > 0) failures.push(`missing run reports: ${missingRuns.join(', ')}`)
if (reports.length === 0) failures.push('no run reports')

const output = {
  schemaVersion: 1,
  issue: 1244,
  scenario,
  head: metas[0]?.head ?? null,
  head_tree: metas[0]?.head_tree ?? null,
  runs: summary.runs,
  missingRuns,
  byOutcome: summary.byOutcome,
  marks: summary.marks,
  missingStages: summary.missingStages,
  taskBlockedMs: summary.taskBlockedMs,
  workbenchBlockedMs: summary.workbenchBlockedMs,
  performanceClaim: summary.performanceClaim,
  calls: {
    seed: seedCalls,
    journey: journeyCalls,
    total: totalCalls,
  },
  resources,
  environment: metas[0]
    ? {
        chromium: metas[0].chromium,
        executablePath: metas[0].executablePath,
        node: metas[0].node,
        viewport: metas[0].viewport,
        reducedMotion: metas[0].reducedMotion,
        origin: metas[0].origin,
      }
    : null,
  errors: metas.map((meta) => ({
    pageErrors: meta.pageErrors ?? 0,
    networkErrors: meta.networkErrors ?? 0,
    httpErrors: meta.httpErrors ?? 0,
    modelUnavailableHttp: meta.modelUnavailableHttp ?? 0,
    explainerCacheMissHttp: meta.explainerCacheMissHttp ?? 0,
  })),
  verdict: failures.length === 0 ? 'AS_EXPECTED' : 'UNEXPECTED',
  failures,
  measurementBoundary: {
    model:
      scenario === 'no_model'
        ? 'no provider configured; zero model calls'
        : 'deterministic isolated fake at the model owner seam; no provider network, credential or paid call',
    data: 'synthetic fixture in a fresh isolated data root under the run directory',
    browser: 'Linux Chromium with reduced motion via Playwright; no desktop IPC or WebView2',
    clock: 'all durations come from the page performance.now() clock; driver wall clock is correlation only',
  },
}

await writeFile(join(values.out, 'summary.json'), JSON.stringify(output, null, 2) + '\n')
console.log(JSON.stringify(output, null, 2))
if (failures.length > 0) process.exit(1)
