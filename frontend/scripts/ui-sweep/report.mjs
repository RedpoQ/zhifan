// Report and run-to-run diff for the UI control sweep.
//
// Two jobs, both pure: compare this run with the previous one, and render the
// markdown a reader actually reads. The JSON is the machine record; the markdown
// is one line per control so the four buckets can be scanned, not grepped.

import { CATEGORIES } from './classify.mjs'

/** Statuses whose control was not clicked, with the reason. */
const NOT_CLICKED = new Set(['skipped-guarded', 'disabled', 'unreachable', 'error'])

/**
 * @param {{ controls?: object[] }} [report]
 * @returns {{ routes: number, controls: number, clicked: number, categories: Record<string, number>, skippedGuarded: number, notClicked: number }}
 */
export function summarize(report = {}) {
  const controls = report.controls ?? []
  const categories = Object.fromEntries(CATEGORIES.map((category) => [category, 0]))
  let clicked = 0
  let skippedGuarded = 0
  let notClicked = 0
  for (const control of controls) {
    if (control.status === 'clicked') clicked += 1
    else {
      notClicked += 1
      if (control.status === 'skipped-guarded') skippedGuarded += 1
    }
    if (control.category && categories[control.category] !== undefined) {
      categories[control.category] += 1
    }
  }
  return {
    routes: (report.routes ?? []).length,
    controls: controls.length,
    clicked,
    categories,
    skippedGuarded,
    notClicked,
  }
}

/**
 * Compare this run with the previous one.
 *
 * - `newFailures`: a control in one of the four buckets that was not failing last run.
 * - `fixed`: failing last run, not failing now (still clicked, not skipped).
 * - `neverClicked`: discovered but not clicked this run, including controls this run
 *   did not even find. A silent skip is exactly what this sweep exists to catch, so
 *   the id we saw before has to show up somewhere.
 *
 * @param {{ runId?: string, controls?: object[] } | null} previous
 * @param {{ runId?: string, controls?: object[] }} current
 * @returns {{ previousRunId: string|null, newFailures: string[], fixed: string[], neverClicked: { id: string, reason: string }[] }}
 */
export function diffRuns(previous, current = {}) {
  const currentControls = current.controls ?? []
  const currentById = new Map(currentControls.map((control) => [control.id, control]))
  const previousControls = previous?.controls ?? []
  const previousById = new Map(previousControls.map((control) => [control.id, control]))

  const newFailures = []
  const fixed = []
  const neverClicked = []

  for (const control of currentControls) {
    const previousControl = previousById.get(control.id)
    const failingNow = Boolean(control.category)
    const failedBefore = Boolean(previousControl?.category)
    if (failingNow && !failedBefore) newFailures.push(control.id)
    if (!failingNow && failedBefore && control.status === 'clicked') fixed.push(control.id)
    if (NOT_CLICKED.has(control.status)) {
      neverClicked.push({
        id: control.id,
        reason: control.guard?.reason ?? control.note ?? control.status,
      })
    }
  }

  if (previous) {
    for (const control of previousControls) {
      if (!currentById.has(control.id)) {
        neverClicked.push({ id: control.id, reason: 'not discovered in this run' })
      }
    }
  }

  return {
    previousRunId: previous?.runId ?? null,
    newFailures: newFailures.sort(),
    fixed: fixed.sort(),
    neverClicked,
  }
}

/**
 * @param {object} report
 * @returns {string}
 */
export function renderMarkdown(report) {
  const totals = summarize(report)
  const lines = []
  const diff = report.diff ?? { newFailures: [], fixed: [], neverClicked: [] }

  lines.push(`# UI control sweep ${report.runId ?? ''}`.trim())
  lines.push('')
  lines.push(`- candidate: \`${report.candidate?.sha ?? 'unknown'}\`${report.candidate?.dirty ? ' (worktree dirty)' : ''}`)
  lines.push(`- started: ${report.startedAt ?? 'unknown'}`)
  lines.push(`- finished: ${report.finishedAt ?? 'unknown'}`)
  lines.push(`- isolated backend: ${report.environment?.apiUrl ?? 'unknown'}`)
  lines.push(`- vite: ${report.environment?.webUrl ?? 'unknown'}`)
  lines.push(`- data root: \`${report.environment?.dataRoot ?? 'unknown'}\``)
  lines.push('')
  lines.push('## Totals')
  lines.push('')
  lines.push('| metric | value |')
  lines.push('| --- | --- |')
  lines.push(`| routes | ${totals.routes} |`)
  lines.push(`| controls discovered | ${totals.controls} |`)
  lines.push(`| controls clicked | ${totals.clicked} |`)
  lines.push(`| skipped-guarded | ${totals.skippedGuarded} |`)
  for (const category of CATEGORIES) {
    lines.push(`| ${category} | ${totals.categories[category]} |`)
  }
  lines.push('')
  lines.push('## Diff against previous run')
  lines.push('')
  lines.push(`previous run: ${diff.previousRunId ?? 'none'}`)
  lines.push('')
  lines.push(`- new-failures: ${diff.newFailures.length}`)
  for (const id of diff.newFailures) lines.push(`  - \`${id}\``)
  lines.push(`- fixed: ${diff.fixed.length}`)
  for (const id of diff.fixed) lines.push(`  - \`${id}\``)
  lines.push(`- never-clicked: ${diff.neverClicked.length}`)
  for (const entry of diff.neverClicked) lines.push(`  - \`${entry.id}\` — ${entry.reason}`)
  lines.push('')

  for (const route of report.routes ?? []) {
    lines.push(`## ${route.key}`)
    lines.push('')
    lines.push(`- url: \`${route.url}\``)
    lines.push(`- seed: ${route.seed ?? 'none'}`)
    lines.push(`- status: ${route.status}`)
    if (route.note) lines.push(`- note: ${route.note}`)
    if (route.screenshot) lines.push(`- screenshot: [${route.screenshot}](${route.screenshot})`)
    const controls = (report.controls ?? []).filter((control) => control.route === route.key)
    lines.push('')
    if (controls.length === 0) {
      lines.push('no interactive controls found')
      lines.push('')
      continue
    }
    lines.push('| control | id | status | signals | url after click | screenshot |')
    lines.push('| --- | --- | --- | --- | --- | --- |')
    for (const control of controls) {
      const label = `${control.role} ${control.name || '(unnamed)'}`.replaceAll('|', '\\|').slice(0, 70)
      const signals = (control.category ? [control.category, ...(control.signals ?? [])] : control.signals ?? [])
        .join(', ')
        .replaceAll('|', '\\|') || '—'
      const after = (control.after?.location ?? '').replaceAll('|', '\\|') || '—'
      const shot = control.screenshot ? `[png](${control.screenshot})` : '—'
      lines.push(`| ${label} | \`${control.id}\` | ${control.status} | ${signals} | ${after} | ${shot} |`)
    }
    lines.push('')
  }

  return `${lines.join('\n')}\n`
}
