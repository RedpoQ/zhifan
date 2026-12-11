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
// The checker asks ESLint's resolved parser for comment tokens. Suppression-like
// text inside strings and test fixtures must not affect the fingerprint.

import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { ESLint } from 'eslint'
import { describe, expect, it } from 'vitest'

import { computeConfigFingerprint, extractInlineConfigDirectives } from './eslint-config-fingerprint.mjs'

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const eslint = new ESLint({ cwd: frontendRoot })

async function parserFor(filename) {
  const config = await eslint.calculateConfigForFile(filename)
  const parser = config?.languageOptions?.parser
  if (!parser) throw new Error('ESLint did not resolve a parser for ' + filename)
  return {
    parser,
    options: {
      filePath: resolve(frontendRoot, filename),
      ecmaVersion: config.languageOptions.ecmaVersion ?? 'latest',
      sourceType: config.languageOptions.sourceType ?? 'module',
    },
  }
}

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

  it('captures actual inline disable and enable comments', async () => {
    const { parser, options } = await parserFor('scripts/check-eslint-baseline.test.mjs')
    const source = [
      '// eslint-disable-next-line no-control-regex',
      '/* eslint-disable rule-a */',
      '// eslint-enable rule-a',
    ].join('\n')
    const directives = extractInlineConfigDirectives(source, parser, options)

    expect(directives).toEqual([
      '// eslint-disable-next-line no-control-regex',
      '/* eslint-disable rule-a */',
      '// eslint-enable rule-a',
    ])
  })

  it('ignores suppression-looking strings in JavaScript and TSX', async () => {
    const js = await parserFor('scripts/check-eslint-baseline.test.mjs')
    const jsSource = [
      'const line = "// eslint-disable-line fake-line";',
      'const block = "/* eslint-enable fake-block */";',
      '// eslint-disable-next-line actual-line',
    ].join('\n')
    expect(extractInlineConfigDirectives(jsSource, js.parser, js.options)).toEqual([
      '// eslint-disable-next-line actual-line',
    ])

    const tsx = await parserFor('src/main.tsx')
    const tsxSource = 'const value: string = "// eslint-disable fake-ts";\nconst answer = "ok"; // eslint-disable-line actual-ts'
    expect(extractInlineConfigDirectives(tsxSource, tsx.parser, tsx.options)).toEqual([
      '// eslint-disable-line actual-ts',
    ])
  })
})
