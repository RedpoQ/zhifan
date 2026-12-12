import { createHash } from 'node:crypto'

const INLINE_CONFIG_DIRECTIVE = /^\s*eslint-(?:disable|enable)(?:\b|-)/i

export function extractInlineConfigDirectives(source, parser, parserOptions = {}) {
  const parse = parser.parseForESLint ?? parser.parse
  if (typeof parse !== 'function') throw new TypeError('ESLint parser does not expose parse()')
  const parsed = parse.call(parser, source, {
    ecmaVersion: 'latest',
    sourceType: 'module',
    comment: true,
    range: true,
    ...parserOptions,
  })
  const ast = parsed.ast ?? parsed
  return (ast.comments ?? [])
    .filter((comment) => INLINE_CONFIG_DIRECTIVE.test(comment.value))
    .map((comment) => source.slice(comment.range[0], comment.range[1]).trim())
}

export function computeConfigFingerprint(configText, suppressions) {
  const payload = JSON.stringify({
    configText,
    suppressions: [...suppressions].sort(),
  })
  return createHash('sha256').update(payload).digest('hex')
}
