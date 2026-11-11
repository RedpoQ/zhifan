import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

/**
 * 视觉系统门禁（批次 5，`.logs/AUDIT_UX_20261112.md` V1/V2/V5/V6/V7）。
 *
 * 与 `design-tokens.test.ts` 的分工：那个文件保证「引用的 token 有人定义」，
 * 这个文件保证「组件只用 token，不绕过它」——两类缺陷都不会被类型检查、lint 或
 * 浏览器发现，只会让层级慢慢漂移：
 *
 * 1. **原始调色板**（V2）：`bg-red-50` / `text-white` 这类 Tailwind 内建色板绕过
 *    `--error-bg` / `--on-primary` 等语义 token。改一处主题色时它们不跟着变，且
 *    语义（「这是错误」还是「这是品牌色」）在类名里丢掉了。本批修完所有权内的
 *    文件；剩下的登记在允许清单里，**只许收缩**。
 * 2. **对比度**（V7）：`--outline` 用于图标与禁用文字，必须过 WCAG AA 4.5:1。
 *    之前的 #747686 是 4.49 — 差 0.01 也是不过。
 * 3. **卡片标题层级**（V5）：概览 `text-base`、目标 `text-lg` 并存。标题层级只
 *    由 `--text-card-title` 与 `components/ui/typography.ts` 的 `CARD_TITLE` 定义。
 * 4. **控件圆角**（V1）与侧栏版本号断行（V6）：`rounded-2xl`（panel 16px）不得
 *    回到控件层；折叠侧栏的版本号不得 `break-all` 折成两行。
 */

const SRC_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

function listFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = path.join(dir, entry)
    return statSync(full).isDirectory() ? listFiles(full) : [full]
  })
}

function relative(file: string): string {
  return path.relative(SRC_ROOT, file).split(path.sep).join('/')
}

/**
 * 注释里的类名不是样式，是说明文字（`surface.ts` 的文档就引用了旧的
 * `bg-white shadow-card` 组合来解释为什么改成 token）。抹掉注释内容但保留换行，
 * 这样报告里的行号仍然对得上原文件。
 */
function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (block) => block.replace(/[^\n]/g, ''))
    .split('\n')
    .filter((line) => !/^\s*(\/\/|\*)/.test(line))
    .join('\n')
}

/**
 * `border-[var(--border-green)]` 这类任意值里的 token 名不是调色板类。先把
 * `var(--…)` 调用抹掉再匹配，否则 `--border-green` 里的 `border-green` 会被误报。
 */
function stripCustomPropertyCalls(text: string): string {
  return text.replace(/var\(--[a-zA-Z0-9-]+\)/g, 'var()')
}

/**
 * Tailwind 内建色板的类名。只认「调色板名 + 可选浓淡档」这一种形状：
 * `text-sm`、`border-2`、任意值写法（`bg-[var(...)]`）都不匹配。
 * `white` / `black` 没有浓淡档，其余色板必须带 `-50`…`-950` 才断言。
 */
const PALETTE_UTILITY =
  /\b(?:bg|text|border|ring|ring-offset|fill|stroke|divide|outline|decoration|placeholder|from|via|to|accent|caret|shadow)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|white|black)(?:-\d{2,3})?\b/g

const scannedFiles = listFiles(SRC_ROOT)
  .filter((file) => /\.(ts|tsx)$/.test(file))
  // 测试自己会写死期望的类名（例如断言色映射输出），不是产品界面。
  .filter((file) => !/\.test\.(ts|tsx)$/.test(file))
  .filter((file) => relative(file) !== 'test/visual-tokens.test.ts')

type Violation = { file: string; line: number; utility: string }

const violations: Violation[] = []
for (const file of scannedFiles) {
  const lines = stripCustomPropertyCalls(stripComments(readFileSync(file, 'utf-8'))).split('\n')
  lines.forEach((line, index) => {
    for (const match of line.matchAll(PALETTE_UTILITY)) {
      violations.push({ file: relative(file), line: index + 1, utility: match[0] })
    }
  })
}

const violationsByFile = new Map<string, Violation[]>()
for (const violation of violations) {
  violationsByFile.set(violation.file, [...(violationsByFile.get(violation.file) ?? []), violation])
}

/**
 * 允许清单：本批所有权之外的文件仍然用原始调色板。**只许收缩**——
 * 修完一个文件就删掉它那一行，否则「清单里登记了但已经没有违规」会在下面变红；
 * 想往清单里加文件，必须先在评审里说明理由（不是本批的范围扩张）。
 */
const OUT_OF_SCOPE_WORKSPACE =
  '本批所有权之外（工作区 / 阅读 / 笔记 / 复习 / 来源业务组件），批次 5 不接管它们的样式'
const OUT_OF_SCOPE_LEGACY = '兼容页与旧复习队列页面，视觉统一留给后续批次'

const ALLOWED_GROUPS: Array<{ reason: string; files: string[] }> = [
  {
    reason: '复习状态色映射的唯一所有者；改它等于改业务语义，本批只做视觉 token',
    files: ['lib/review-task-status.ts'],
  },
  {
    reason: OUT_OF_SCOPE_LEGACY,
    files: [
      'pages/AnalysisPage.tsx',
      'pages/StudyWorkbenchPage.tsx',
      'pages/WeaknessPage.tsx',
    ],
  },
  {
    reason: OUT_OF_SCOPE_WORKSPACE,
    files: [
      'components/notes/NoteLinks.tsx',
      'components/notes/NoteOrganizer.tsx',
      'components/notes/NoteSearch.tsx',
      'components/notes/NoteView.tsx',
      'components/quiz/OptionCard.tsx',
      'components/quiz/QuizCard.tsx',
      'components/reading/ReadingBlocks.tsx',
      'components/reading/ReadingNav.tsx',
      'components/reading/ReadingSourcePanel.tsx',
      'components/reading/ReadingUnlocatableAlert.tsx',
      'components/review/ReviewAnswerArea.tsx',
      'components/review/ReviewWorkspace.tsx',
      'components/source/SourceCard.tsx',
      'components/workspace-host/ContextComposer.tsx',
      'components/workspace-host/ContextTargetPicker.tsx',
      'components/workspace-host/PaneView.tsx',
      'components/workspace-host/openui/renderers.tsx',
      'components/workspace/DocumentStatusCard.tsx',
      'components/workspace/QuestionAnswerCard.tsx',
      'components/workspace/QuestionInput.tsx',
    ],
  },
]

const ALLOWED = new Map<string, string>()
for (const group of ALLOWED_GROUPS) {
  for (const file of group.files) ALLOWED.set(file, group.reason)
}

/** 只许收缩：新增条目属于范围扩张，需要评审。当前 24 条。 */
const MAX_ALLOWED = 24

/**
 * 本批真正接管视觉的界面文件：这批文件里原始调色板必须为 0，不看允许清单。
 */
const OWNED_UI_FILES = [
  'components/settings/DesktopSettingsCard.tsx',
  'components/settings/LocalServiceDiagnostics.tsx',
  'components/desktop/AppStartupGate.tsx',
  'pages/OverviewPage.tsx',
  'pages/GoalsPage.tsx',
  'pages/NotesPage.tsx',
  'pages/ReviewPage.tsx',
  'pages/SettingsPage.tsx',
  'components/layout/TopNav.tsx',
  'components/layout/Sidebar.tsx',
]

function read(relativePath: string): string {
  return readFileSync(path.join(SRC_ROOT, relativePath), 'utf-8')
}

function format(list: Violation[]): string[] {
  return list.map((item) => `${item.file}:${item.line} → ${item.utility}`)
}

/* ------------------------------------------------------------------ *
 * WCAG 2.x 相对亮度与对比度（sRGB，无 gamma 近似）
 * ------------------------------------------------------------------ */

function channel(value: number): number {
  const c = value / 255
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
}

function relativeLuminance(hex: string): number {
  const clean = hex.replace('#', '')
  const [r, g, b] = [0, 2, 4].map((offset) => parseInt(clean.slice(offset, offset + 2), 16))
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

function contrast(a: string, b: string): number {
  const [high, low] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x)
  return (high + 0.05) / (low + 0.05)
}

const GLOBALS_CSS = read('styles/globals.css')

/** 取 `:root` / `@theme` 里某个自定义属性的色值（两处都可能是声明点）。 */
function cssColor(name: string): string | null {
  const match = GLOBALS_CSS.match(new RegExp(`--(?:color-)?${name}\\s*:\\s*(#[0-9a-fA-F]{6})`))
  return match?.[1] ?? null
}

describe('visual tokens', () => {
  it('keeps the WCAG contrast helper honest', () => {
    // 没有这一条，下面的对比度断言可能因为公式写错而「永远通过」。
    expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 5)
    expect(contrast('#ffffff', '#ffffff')).toBeCloseTo(1, 5)
  })

  it('--outline reaches AA 4.5:1 on white and on the page background', () => {
    const outline = cssColor('outline')
    const panel = cssColor('panel-bg')
    const appBg = cssColor('app-bg')
    expect(outline).not.toBeNull()
    expect(panel).not.toBeNull()
    expect(appBg).not.toBeNull()

    // V7：图标与禁用文字用的就是它，白底与页面底色各算一次。
    expect(contrast(outline!, panel!)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(outline!, appBg!)).toBeGreaterThanOrEqual(4.5)
  })

  it('--outline has one value even though it is declared twice', () => {
    const themeAlias = GLOBALS_CSS.match(/--color-outline\s*:\s*(#[0-9a-fA-F]{6})/)?.[1]
    const root = GLOBALS_CSS.match(/\n\s*--outline\s*:\s*(#[0-9a-fA-F]{6})/)?.[1]
    expect(themeAlias).toBeDefined()
    expect(root).toBeDefined()
    expect(themeAlias?.toLowerCase()).toBe(root?.toLowerCase())
  })

  it('--secondary (body copy) stays above AA', () => {
    const secondary = cssColor('secondary')
    expect(secondary).not.toBeNull()
    expect(contrast(secondary!, '#FFFFFF')).toBeGreaterThanOrEqual(4.5)
  })

  it('card titles come from one token and one class', () => {
    const tokens = read('styles/tokens.css')
    // V5：卡片标题只有一档（16px / 24px），页面标题 30px、控件正文 14px 各在其位。
    expect(tokens).toMatch(/--text-card-title\s*:\s*16px/)
    expect(tokens).toMatch(/--text-card-title--line-height\s*:\s*24px/)

    const typography = read('components/ui/typography.ts')
    expect(typography).toContain('text-card-title')
    expect(typography).toMatch(/export const CARD_TITLE/)

    // 有卡片标题的四个一级页面 + 设置页必须用同一个类（笔记页没有卡内 h2）。
    for (const page of [
      'pages/OverviewPage.tsx',
      'pages/GoalsPage.tsx',
      'pages/ReviewPage.tsx',
      'pages/SettingsPage.tsx',
    ]) {
      expect(read(page)).toContain('CARD_TITLE')
    }
  })

  it('the control layer does not use the panel radius', () => {
    // V1：这些文件里的按钮、输入框、chip 已经全部落到 --radius-control，
    // 只有面板/图形块用 --radius-card。`rounded-2xl` 回来就是回退。
    for (const file of [...OWNED_UI_FILES, 'components/settings/AdvancedRetrievalSettings.tsx']) {
      const source = stripComments(read(file))
      expect(source, `${file} 用 rounded-2xl 回到了面板圆角`).not.toMatch(/rounded-2xl/)
    }
  })

  it('the collapsed sidebar version badge does not break mid-token', () => {
    // V6：`break-all` 会把版本号折成两行，折叠时看起来像两段无意义的字。
    expect(stripComments(read('components/layout/Sidebar.tsx'))).not.toMatch(/break-all/)
  })

  it('scans the files it claims to own (sanity check)', () => {
    const scanned = new Set(scannedFiles.map(relative))
    for (const file of OWNED_UI_FILES) expect(scanned.has(file)).toBe(true)
    // 没有这条，下面的断言可能因为「一个文件都没扫到」而空跑通过。
    expect(violations.length).toBeGreaterThan(0)
  })

  it('files this batch owns use semantic tokens, not the raw palette', () => {
    const owned = violations.filter((item) => OWNED_UI_FILES.includes(item.file))
    expect(format(owned)).toEqual([])
  })

  it('the allowlist only shrinks and never hides a clean file', () => {
    const allowedFiles = [...ALLOWED.keys()]
    expect(allowedFiles.length).toBeLessThanOrEqual(MAX_ALLOWED)
    for (const file of allowedFiles) {
      // 文件还在、理由不空、而且真的还有违规；否则这一行该删掉。
      expect(() => read(file)).not.toThrow()
      expect(ALLOWED.get(file)?.length ?? 0).toBeGreaterThan(10)
      expect(violationsByFile.has(file), `${file} 已经没有原始调色板，请从允许清单删掉`).toBe(true)
    }
  })

  it('no unlisted file bypasses the palette tokens', () => {
    const unlisted = violations.filter((item) => !ALLOWED.has(item.file))
    expect(format(unlisted)).toEqual([])
  })
})
