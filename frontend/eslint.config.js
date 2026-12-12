import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

const legacyPositionalSelectors = [
  { file: 'src/components/layout/AppShell.test.tsx', method: 'querySelector', selector: 'button', count: 1 },
  { file: 'src/components/layout/ChromeLayout.test.tsx', method: 'querySelector', selector: 'button', count: 1 },
  { file: 'src/components/layout/MobileNavigation.focus.test.tsx', method: 'querySelector', selector: 'button', count: 1 },
  { file: 'src/components/layout/NavDecision.test.tsx', method: 'querySelector', selector: 'button', count: 1 },
  { file: 'src/components/layout/Navigation.sprint3a.test.tsx', method: 'querySelector', selector: 'button', count: 1 },
  { file: 'src/components/goals/CompletionConfirmationNotice.test.tsx', method: 'querySelectorAll', selector: 'button', count: 3 },
  { file: 'src/components/goals/GoalCard.test.tsx', method: 'querySelectorAll', selector: 'button', count: 1 },
  { file: 'src/components/notes/NoteLinks.test.tsx', method: 'querySelector', selector: 'button', count: 1 },
  { file: 'src/components/notes/NoteOrganizer.test.tsx', method: 'querySelector', selector: 'button', count: 1 },
  { file: 'src/components/notes/NoteView.next-step.test.tsx', method: 'querySelectorAll', selector: 'button', count: 1 },
  { file: 'src/components/workspace-host/adapters/reading/ReadingContextRow.test.tsx', method: 'querySelectorAll', selector: 'button', count: 1 },
  { file: 'src/pages/DesktopPage.focus-return.test.tsx', method: 'querySelector', selector: 'button', count: 1 },
  { file: 'src/pages/GoalsPage.completion-confirmation.test.tsx', method: 'querySelectorAll', selector: 'button', count: 1 },
]

const positionalSelectorRule = {
  meta: {
    type: 'problem',
    docs: {
      description: 'Require test selectors to name a stable contract instead of an element position',
    },
    messages: {
      positionalSelector:
        'Do not locate test elements with the bare tag selector "{{selector}}". Element positions change with layout. Use an accessible name, role query, or a data-testid/attribute selector instead.',
    },
  },
  create(context) {
    const usage = new Map()

    return {
      CallExpression(node) {
        const { callee } = node
        if (callee.type !== 'MemberExpression' || callee.computed) return
        if (!['querySelector', 'querySelectorAll'].includes(callee.property.name)) return

        const argument = node.arguments[0]
        if (argument?.type !== 'Literal' || typeof argument.value !== 'string') return
        const selector = argument.value.trim()
        if (!/^(?:button|a|input|select|textarea|div)$/i.test(selector)) return

        const filename = context.filename.replaceAll('\\', '/')
        const method = callee.property.name
        const allowance = legacyPositionalSelectors.find(
          (entry) => filename.endsWith(entry.file)
            && entry.method === method
            && entry.selector === selector,
        )
        if (allowance) {
          const key = `${allowance.file}:${method}:${selector}`
          const count = (usage.get(key) ?? 0) + 1
          usage.set(key, count)
          if (count <= allowance.count) return
        }

        context.report({ node: argument, messageId: 'positionalSelector', data: { selector } })
      },
    }
  },
}

export default defineConfig([
  globalIgnores(['dist', 'src-tauri/target']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      globals: globals.browser,
      parserOptions: {
        projectService: {
          allowDefaultProject: ['src/selector-fixture*.tsx'],
        },
        tsconfigRootDir: import.meta.dirname,
      },
    },
    rules: {
      '@typescript-eslint/no-floating-promises': 'error',
      '@typescript-eslint/no-misused-promises': 'error',
    },
  },
  {
    files: ['src/**/*.{test,spec}.{ts,tsx}'],
    plugins: {
      local: {
        rules: {
          'no-positional-test-selectors': positionalSelectorRule,
        },
      },
    },
    rules: {
      // Existing sites are a shrink-only baseline. Extra calls fail; remove an allowance with its site.
      'local/no-positional-test-selectors': 'error',
    },
  },
])
