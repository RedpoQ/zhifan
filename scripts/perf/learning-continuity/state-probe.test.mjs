// Deterministic checks for the state-switching probe text (#1245). The probe is
// injected as a string, so a typo inside it would otherwise only fail in a real
// browser run.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

import { STATE_PROBE_FILENAME, stateProbeSource } from './state-probe.mjs'

test('the injected state probe compiles as a browser script', () => {
  assert.equal(STATE_PROBE_FILENAME, 'state-probe.mjs')
  assert.doesNotThrow(() => new Function(stateProbeSource()), 'probe source must parse')
})

test('the state probe only reads the page and never writes to it', () => {
  const source = stateProbeSource()
  for (const forbidden of [
    'fetch(',
    'XMLHttpRequest',
    'localStorage.setItem',
    'localStorage.removeItem',
    'localStorage.clear',
    'sessionStorage.setItem',
    'sessionStorage.removeItem',
    'indexedDB',
    'sendBeacon',
  ]) {
    assert.equal(source.includes(forbidden), false, `probe must not use ${forbidden}`)
  }
})

test('the state probe keys off the product hooks the observation relies on', () => {
  const source = stateProbeSource()
  for (const anchor of [
    'workbench-view-body',
    'explainer-source-compare',
    'reading-source-text',
    'data-reading-block',
    'explainer-reading-body',
    'explainer-step-readout',
    'explainer-model-blocked',
    'artifact-note-body',
    'draft-save-status',
    'zhifan.study-thread.draft:v1:',
    'zhifan.thread.workbench-view:',
    'practice-pack-pane',
    'practice-pack-body',
    'practice-active-item',
    'practice-model-blocked',
    '题号导航',
    'mc-checkbox-',
    'sc-radio-',
    'zhifan.study-thread.practice-draft:v1:',
    'performance.now',
  ]) {
    assert.ok(source.includes(anchor), `state probe should reference ${anchor}`)
  }
})

test('the switch journey stays on the isolated no-provider path', async () => {
  const journey = await readFile(new URL('./switch-journey.mjs', import.meta.url), 'utf8')
  assert.ok(journey.includes('--force-prefers-reduced-motion'))
  assert.ok(journey.includes('stateProbeSource'))
  assert.ok(journey.includes('judgeBackgroundArrival'))
  assert.ok(journey.includes('auditRequests'))
  for (const forbidden of ['ZHIFAN_LLM_API_KEY', 'DEEPSEEK_API_KEY', 'OPENAI_API_KEY']) {
    assert.equal(journey.includes(forbidden), false, `journey must not read ${forbidden}`)
  }
})

test('the switch bench clears providers and pins the isolated data root', async () => {
  const bench = await readFile(new URL('./switch-bench.sh', import.meta.url), 'utf8')
  for (const anchor of [
    'ZF_ACCEPT_PORTS="$UI_PORT $BACKEND_PORT"',
    'ZHIFAN_IPC_DATA_DIR="$SCRATCH/data"',
    '-u DEEPSEEK_API_KEY',
    '-u ZHIFAN_LLM_API_KEY',
    '-u OPENAI_API_KEY',
    'head_tree',
  ]) {
    assert.ok(bench.includes(anchor), `bench should keep ${anchor}`)
  }
})
