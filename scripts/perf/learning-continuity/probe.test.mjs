// Deterministic checks for the page probe text itself (#1241). The probe is
// injected as a string, so a typo inside it would otherwise only fail inside a
// browser run.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { probeSource } from './probe.mjs'

test('the injected probe compiles as a browser script', () => {
  const source = probeSource()
  assert.doesNotThrow(() => new Function(source), 'probe source must parse')
})

test('the probe only reads the page and never writes to it', () => {
  const source = probeSource()
  for (const forbidden of ['fetch(', 'XMLHttpRequest', 'localStorage.setItem', 'sessionStorage.', 'indexedDB', 'sendBeacon']) {
    assert.equal(source.includes(forbidden), false, `probe must not use ${forbidden}`)
  }
})

test('the probe keys off the product hooks the measurement relies on', () => {
  const source = probeSource()
  for (const anchor of [
    'explainer-source-compare',
    'reading-source-text',
    'data-reading-body-status',
    'start-unit-study-',
    'workbench-view-body',
    'data-model-reason',
    'performance.now',
    // LC-02 (#1242) presses: view tabs, the thread link, the note body editor.
    '[role="tab"]',
    'a[href]',
    'artifact-note-body',
  ]) {
    assert.ok(source.includes(anchor), `probe should reference ${anchor}`)
  }
})
