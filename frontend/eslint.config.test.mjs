import { ESLint } from 'eslint'
import { describe, expect, it } from 'vitest'
import config from './eslint.config.js'

const eslint = new ESLint({
  cwd: import.meta.dirname,
  overrideConfigFile: true,
  overrideConfig: config,
})

async function lint(code, filePath = 'src/selector-fixture.test.tsx') {
  return eslint.lintText(code, { filePath })
}

describe('no-positional-test-selectors', () => {
  it('rejects bare tags and explains the layout and accessible-name failure', async () => {
    const [result] = await lint("document.querySelector('button')\ndocument.querySelectorAll('div')")

    expect(result.messages).toHaveLength(2)
    expect(result.messages.map((message) => message.ruleId)).toEqual([
      'local/no-positional-test-selectors',
      'local/no-positional-test-selectors',
    ])
    expect(result.messages[0]?.message).toContain('Element positions change with layout')
    expect(result.messages[0]?.message).toContain('accessible name')
  })

  it('allows attribute, testid, and accessible-role selectors', async () => {
    const [result] = await lint(`
      document.querySelector('button[aria-controls="agent-dock"]')
      document.querySelectorAll('[data-testid="agent-message-user"]')
      document.querySelector('div[role="region"]')
    `)

    expect(result.messages).toEqual([])
  })

  it('does not apply the test rule to production files', async () => {
    const [result] = await lint("document.querySelector('button')", 'src/selector-fixture.tsx')

    expect(result.messages).toEqual([])
  })

  // Type-aware linting builds a TypeScript program per worker, so the exact
  // file/rule assertions below fit easily alone but can pass 5 s while three CI
  // jobs share the host. The assertions stay the same; only the wall-clock budget
  // is explicit.
  it('allows only the recorded number of legacy sites in their exact files', { timeout: 30_000 }, async () => {
    const filePath = 'src/components/goals/CompletionConfirmationNotice.test.tsx'
    const [allowed] = await lint(
      "notice.querySelectorAll('button')\nnotice.querySelectorAll('button')\nnotice.querySelectorAll('button')",
      filePath,
    )
    const [excess] = await lint(
      "notice.querySelectorAll('button')\nnotice.querySelectorAll('button')\nnotice.querySelectorAll('button')\nnotice.querySelectorAll('button')",
      filePath,
    )

    expect(allowed.messages).toEqual([])
    expect(excess.messages).toHaveLength(1)
    expect(excess.messages[0]?.ruleId).toBe('local/no-positional-test-selectors')
  })
})
