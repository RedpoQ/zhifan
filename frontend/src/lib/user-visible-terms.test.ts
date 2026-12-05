import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

/**
 * 用户可见术语门（GitHub #155）。
 *
 * 裁决见 `docs/DECISIONS.md` §「#155：用户可见术语统一为『学习（线程）/ 资料 / 笔记 / 教练』，
 * 侧栏使用『我的学习』『待复查』」；术语表落在 `docs/UX_BASELINE.md` §用户可见术语。
 *
 * 这条门存在的原因：术语统一是靠逐处改文案完成的，没有任何编译期约束。
 * 一次回归只是某个空态里又冒出「资料中心」，界面看起来照常工作，审查也很难在
 * 大 diff 里发现。所以这里把两件事变成机器可查的：
 *
 * 1. `frontend/src/` 的**用户可见**源码（排除测试与测试基建）不得再出现旧叫法；
 * 2. 术语表本身必须留在基线文档里，并且覆盖裁决的每个术语。
 *
 * 断言的边界：只扫文案层（`.ts`/`.tsx`/`.css`/`.html`），排除 `*.test.*` 与
 * `src/test/`——测试里可以引用旧叫法做反例。命中即失败，修文案而不是加白名单；
 * 若某个旧叫法确实要保留，必须先改 `docs/DECISIONS.md` 的裁决。
 */

const TEST_DIR = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = path.resolve(TEST_DIR, '../..')
const SRC_ROOT = path.resolve(FRONTEND_ROOT, 'src')
const UX_BASELINE_PATH = path.resolve(FRONTEND_ROOT, '../docs/UX_BASELINE.md')

/** 旧叫法 → 裁决后的术语。左侧写法一律不得再出现在用户可见源码里。 */
const RETIRED_TERMS: Record<string, string> = {
  资料中心: '资料库',
  'AI 学习助手': '教练',
  'AI 助手': '教练',
}

/** 术语表必须覆盖的裁决术语与位置名（`docs/DECISIONS.md` #155）。 */
const GLOSSARY_TERMS = ['学习', '资料', '笔记', '教练', '我的学习', '待复查']

const SKIP_DIRECTORIES = new Set(['test', '__snapshots__', 'node_modules'])
const SOURCE_FILE_PATTERN = /\.(?:tsx?|css|html)$/
const TEST_FILE_PATTERN = /\.(?:test|spec)\.tsx?$/
const TYPE_DECLARATION_PATTERN = /\.d\.ts$/

function collectSourceFiles(directory: string, collected: string[] = []): string[] {
  for (const entry of readdirSync(directory)) {
    const fullPath = path.join(directory, entry)
    if (statSync(fullPath).isDirectory()) {
      if (SKIP_DIRECTORIES.has(entry)) continue
      collectSourceFiles(fullPath, collected)
      continue
    }
    if (!SOURCE_FILE_PATTERN.test(entry)) continue
    if (TEST_FILE_PATTERN.test(entry) || TYPE_DECLARATION_PATTERN.test(entry)) continue
    collected.push(fullPath)
  }
  return collected
}

const SOURCE_FILES = collectSourceFiles(SRC_ROOT).map((filePath) => ({
  relativePath: path.relative(SRC_ROOT, filePath).split(path.sep).join('/'),
  content: readFileSync(filePath, 'utf-8'),
}))

/** 取 markdown 某个二级标题下的正文，止于下一个二级标题。 */
function sectionBody(markdown: string, heading: string): string {
  const start = markdown.indexOf(heading)
  if (start === -1) return ''
  const body = markdown.slice(start + heading.length)
  const nextHeading = body.search(/\n## /)
  return nextHeading === -1 ? body : body.slice(0, nextHeading)
}

describe('用户可见术语（#155）', () => {
  it('扫描范围包含真正承载文案的源文件，而不是空集', () => {
    const paths = SOURCE_FILES.map((file) => file.relativePath)
    expect(paths).toContain('components/layout/CommandPalette.tsx')
    expect(paths).toContain('components/workspace/import-material.ts')
    // 测试与测试基建不在扫描范围内：它们可以引用旧叫法做反例。
    expect(paths.some((file) => file.startsWith('test/'))).toBe(false)
    expect(paths.some((file) => TEST_FILE_PATTERN.test(file))).toBe(false)
  })

  it.each(Object.entries(RETIRED_TERMS))(
    '用户可见源码不再出现旧叫法「%s」（应为「%s」）',
    (retired, current) => {
      const hits = SOURCE_FILES.filter((file) => file.content.includes(retired)).map(
        (file) => file.relativePath,
      )
      expect(
        hits,
        `「${retired}」已由「${current}」取代，术语表见 docs/UX_BASELINE.md §用户可见术语`,
      ).toEqual([])
    },
  )

  it('基线文档保留术语表，并覆盖裁决的每个术语', () => {
    const table = sectionBody(readFileSync(UX_BASELINE_PATH, 'utf-8'), '## 用户可见术语')
    expect(table, 'docs/UX_BASELINE.md 缺少「## 用户可见术语」小节').not.toBe('')

    for (const term of GLOSSARY_TERMS) {
      expect(table, `术语表缺少「${term}」`).toContain(`| ${term}`)
    }
    // 旧叫法只能出现在「不用的旧叫法」一列，且必须写明替代后的术语。
    expect(table).toContain('资料中心')
    expect(table).toContain('资料库')
  })
})
