import { createHash } from 'node:crypto'

const INLINE_CONFIG_DIRECTIVE = /\/\*[\s\S]*?\beslint-(?:disable|enable)\b[\s\S]*?\*\/|\/\/[^\r\n]*\beslint-(?:disable|enable)\b[^\r\n]*/gi

export function extractInlineConfigDirectives(source) {
  return source.match(INLINE_CONFIG_DIRECTIVE)?.map((directive) => directive.trim()) ?? []
}

export function computeConfigFingerprint(configText, suppressions) {
  const payload = JSON.stringify({
    configText,
    suppressions: [...suppressions].sort(),
  })
  return createHash('sha256').update(payload).digest('hex')
}
