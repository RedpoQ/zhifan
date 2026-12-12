import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { ESLint } from 'eslint'
import { computeConfigFingerprint, extractInlineConfigDirectives } from './eslint-config-fingerprint.mjs'

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const baselinePath = resolve(frontendRoot, 'eslint_baseline.json')
const configPath = resolve(frontendRoot, 'eslint.config.js')
const args = new Set(process.argv.slice(2))
const seed = args.has('--seed-baseline')
const refresh = args.has('--refresh-baseline')
const acceptConfigChange = args.has('--accept-config-change')
if (seed && refresh) throw new Error('Choose one baseline operation')
if (acceptConfigChange && !refresh) {
  throw new Error('--accept-config-change requires --refresh-baseline')
}

const eslint = new ESLint({ cwd: frontendRoot })
const results = await eslint.lintFiles(['.'])
const counts = new Map()
const suppressions = []
for (const result of results) {
  const filename = relative(frontendRoot, result.filePath).replaceAll(String.fromCharCode(92), '/')
  for (const message of result.messages) {
    if (message.severity !== 2) continue
    const rule = message.ruleId ?? '<parse>'
    const key = filename + '::' + rule
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }
  const source = readFileSync(result.filePath, 'utf8')
  const config = await eslint.calculateConfigForFile(result.filePath)
  const parser = config?.languageOptions?.parser
  if (!parser) throw new Error('ESLint did not resolve a parser for ' + filename)
  for (const directive of extractInlineConfigDirectives(source, parser, { filePath: result.filePath })) {
    suppressions.push(filename + '::' + directive)
  }
}
const actual = Object.fromEntries([...counts.entries()].sort(([a], [b]) => a.localeCompare(b)))
const total = Object.values(actual).reduce((sum, count) => sum + count, 0)
const configSha256 = computeConfigFingerprint(readFileSync(configPath, 'utf8'), suppressions)
const serialized = JSON.stringify({ version: 2, configSha256, counts: actual }, null, 2) + String.fromCharCode(10)

if (seed) {
  if (existsSync(baselinePath)) throw new Error('Baseline already exists; use --refresh-baseline')
  writeFileSync(baselinePath, serialized)
  console.log('Seeded ESLint baseline with ' + total + ' errors across ' + Object.keys(actual).length + ' file/rule pairs.')
} else {
  if (!existsSync(baselinePath)) throw new Error('Baseline is missing; seed it explicitly first')
  const baseline = JSON.parse(readFileSync(baselinePath, 'utf8'))
  const legacySchemaAccepted = baseline.version === 1 && refresh && acceptConfigChange
  if ((baseline.version !== 2 && !legacySchemaAccepted) || typeof baseline.counts !== 'object' || baseline.counts === null) {
    throw new Error('Unsupported ESLint baseline format; review the configuration and refresh it explicitly')
  }
  if (baseline.configSha256 !== configSha256 && !acceptConfigChange) {
    throw new Error('ESLint config or inline suppression fingerprint changed; review it, then use --refresh-baseline --accept-config-change explicitly')
  }
  const keys = new Set([...Object.keys(baseline.counts), ...Object.keys(actual)])
  const increases = [...keys]
    .map((key) => ({ key, before: baseline.counts[key] ?? 0, after: actual[key] ?? 0 }))
    .filter(({ before, after }) => after > before)
  if (increases.length) {
    console.error('ESLint baseline: FAIL \u2014 per-file rule counts increased')
    for (const item of increases) console.error('  ' + item.key + ': ' + item.before + ' -> ' + item.after)
    process.exitCode = 1
  } else if (refresh) {
    writeFileSync(baselinePath, serialized)
    console.log('ESLint baseline refreshed: ' + total + ' remaining errors')
  } else {
    console.log('ESLint baseline: PASS \u2014 ' + total + ' errors; no per-file rule count increased')
  }
}
