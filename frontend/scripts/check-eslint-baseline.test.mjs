// Pure-logic tests for the config fingerprint module.
//
// They pin the two facts a reviewer cannot check by reading the checker: that a
// configuration change or a new inline suppression shows up as a different
// fingerprint, and that every disable/enable comment form is captured. No run of
// the linter itself, no app code.
//
// Vitest owns these tests on purpose: `npm test` and `npm run test:all` both
// collect any `X.test.mjs`, so one path serves the targeted and the full run.
//
// Keep each fixture literal on one line. The baseline fingerprint is computed
// from raw source text, so re-wrapping a fixture that names a suppression
// directive changes the recorded fingerprint and blocks `npm run lint`.

import { describe, expect, it } from 'vitest'

import { computeConfigFingerprint, extractInlineConfigDirectives } from './eslint-config-fingerprint.mjs'

describe('config fingerprint', () => {
  it('changes when the configuration changes', () => {
    const before = computeConfigFingerprint("rules: { 'rule-a': 'error' }", [])
    const after = computeConfigFingerprint("rules: { 'rule-a': 'off' }", [])

    expect(after).not.toBe(before)
  })

  it('changes when a new inline suppression appears', () => {
    const config = "rules: { 'rule-a': 'error' }"
    const baseline = computeConfigFingerprint(config, ['src/a.ts::// eslint-disable-next-line rule-a'])
    const current = computeConfigFingerprint(config, [
      'src/a.ts::// eslint-disable-next-line rule-a',
      'src/b.ts::// eslint-disable rule-a',
    ])

    expect(current).not.toBe(baseline)
  })

  it('captures every inline disable and enable comment form', () => {
    const directives = extractInlineConfigDirectives("// eslint-disable-next-line no-control-regex\n/* eslint-disable rule-a */\n// eslint-enable rule-a")

    expect(directives).toEqual([
      '// eslint-disable-next-line no-control-regex',
      '/* eslint-disable rule-a */',
      '// eslint-enable rule-a',
    ])
  })
})
