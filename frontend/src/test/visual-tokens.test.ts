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
 *    语义（「这是错误」还是「这是品牌色」）在类名里丢掉了。它们现在**已经全仓
 *    清零**，允许清单为空：新增一处原始调色板就是红，不再有“本批不管”的灰色地带。
 * 2. **对比度**（V7）：`--outline` 用于图标与禁用文字，必须过 WCAG AA 4.5:1。
 *    之前的 #747686 是 4.49 — 差 0.01 也是不过。
 * 3. **卡片标题层级**（V5）：概览 `text-base`、目标 `text-lg` 并存。标题层级只
 *    由 `--text-card-title` 与 `components/ui/typography.ts` 的 `CARD_TITLE` 定义。
 * 4. **控件圆角**（V1）与侧栏版本号断行（V6）：`rounded-2xl`（panel 16px）不得
 *    回到控件层；折叠侧栏的版本号不得 `break-all` 折成两行。
 * 5. **4px 间距栅格与格式塔语义阶梯**：`tokens.css` 必须通过 Tailwind v4
 *    `--spacing-{tight,inline,stack,region,group,section}` 暴露严格 4px 倍数、
 *    内紧外松递进的 6 档语义间距；产品源码不得新增非 4px 半步类（`0.5`/`1.5`/
 *    `2.5`/`3.5`、`px`）或非 4px 任意像素间距（如 `p-[6px]`），存量按逐文件
 *    精确计数棘轮只缩不增。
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
 * `bg-white shadow-card` 组合来解释为什么改成 token）。抹掉注释内容但**保留行数**：
 * 整行注释被替换成空行，而不是从数组里 filter 掉——否则后面的行号会整体上移，
 * 报错指向的行就不是原文件的行（审查 Q4：`NoteView` 报 226 实 235、`WeaknessPage`
 * 报 122 实 125）。块注释本来就只保留换行，同样不会缩短行数。
 */
function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (block) => block.replace(/[^\n]/g, ''))
    .split('\n')
    .map((line) => (/^\s*(\/\/|\*)/.test(line) ? '' : line))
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
 * `text-sm`、`border-2`、任意值写法都不匹配。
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
 * 允许清单：**现在为空**。原始调色板已在全仓清零，任何新增一处都直接变红。
 *
 * 机制保留下来是为了「下次真的需要时只能显式登记」：登记不是名字清单，而是
 * **逐文件精确计数**，四条规则与之前一致：
 *
 * - 在已登记文件里**新增**一处违规 → 实际计数 > 登记值 → 红（审查 Q1 的漏洞）；
 * - **修掉**一处却没把登记值下调 → 实际计数 < 登记值 → 红（棘轮只降不升）；
 * - 没登记的文件出现违规 → “no unlisted file bypasses” 红；
 * - 删掉某个登记条目但文件仍违规 → 该文件的违规变成“未登记” → 红。
 *
 * 登记值总和 `ALLOWED_TOTAL` 由逐文件计数**求和得出**，不是另写一个总数上限：
 * 只靠总数的话「删 A 加 B、净额不变」能蒙过去（审查 Q2），而逐文件精确匹配 +
 * 总和相等两条一起成立时，任何挪用都要同时改两处可见的登记。
 *
 * 想往清单里加文件/上调计数，必须先在评审里说明理由（不是本批的范围扩张）——
 * 再加回来就是一个需要解释的决定，而不是无痛修补。
 */

/** `files` 的值是**该文件当前的原始调色板违规处数**（精确值，不是上限）。 */
const ALLOWED_GROUPS: Array<{ reason: string; files: Record<string, number> }> = []

const ALLOWED = new Map<string, { reason: string; count: number }>()
for (const group of ALLOWED_GROUPS) {
  for (const [file, count] of Object.entries(group.files)) {
    ALLOWED.set(file, { reason: group.reason, count })
  }
}

/** 登记的违规总数 = 逐文件计数之和（不另立上限常量）。 */
const ALLOWED_TOTAL = [...ALLOWED.values()].reduce((total, entry) => total + entry.count, 0)

/**
 * 非 4px 倍数间距工具类：
 * - Tailwind 半步间距（`0.5` = 2px、`1.5` = 6px、`2.5` = 10px、`3.5` = 14px 等）；
 * - `px`（1px）间距（如 `mr-px`、`px-px`）；
 * - 任意像素值间距（如 `p-[5px]`、`gap-[6px]`），在匹配后过滤掉 `px % 4 === 0` 的合法值。
 */
const NON_4PX_SPACING_UTILITY =
  /(?<![\w-])(?:-)?(?:p|px|py|pt|pr|pb|pl|ps|pe|m|mx|my|mt|mr|mb|ml|ms|me|gap|gap-x|gap-y|space-x|space-y)-(?:(?:\d+\.5)|px|\[(\d+)px\])(?![\w-])/g

const spacingViolations: Violation[] = []
for (const file of scannedFiles) {
  const lines = stripCustomPropertyCalls(stripComments(readFileSync(file, 'utf-8'))).split('\n')
  lines.forEach((line, index) => {
    for (const match of line.matchAll(NON_4PX_SPACING_UTILITY)) {
      if (match[1] !== undefined && Number.parseInt(match[1], 10) % 4 === 0) continue
      spacingViolations.push({ file: relative(file), line: index + 1, utility: match[0] })
    }
  })
}

const spacingViolationsByFile = new Map<string, Violation[]>()
for (const violation of spacingViolations) {
  spacingViolationsByFile.set(violation.file, [
    ...(spacingViolationsByFile.get(violation.file) ?? []),
    violation,
  ])
}

/**
 * 非 4px 间距存量棘轮（逐文件精确计数，只缩不增）。
 * 新增组件与页面必须使用 4px 整数倍或格式塔语义间距（`tight` / `inline` /
 * `stack` / `region` / `group` / `section`）；修复存量时同步下调此处计数。
 */
const SPACING_ALLOWED_GROUPS: Array<{ reason: string; files: Record<string, number> }> = [
  {
    reason: '数学公式与行内排版微距（像素级核对，暂不强行对齐 4px 栅格）',
    files: {
      'components/ui/math-formula-view.tsx': 8,
    },
  },
  {
    reason: 'UI 基础原语存量半步间距（后续随组件收敛下调）',
    files: {
      'components/ui/badge.tsx': 2,
      'components/ui/card.tsx': 1,
      'components/ui/kbd.tsx': 2,
      'components/ui/markdown-text.tsx': 1,
    },
  },
  {
    reason: '布局、导航与设置组件存量半步间距（后续随改随清）',
    files: {
      'components/goals/ExternalLearningForm.tsx': 2,
      'components/layout/AgentLearningContext.tsx': 1,
      'components/layout/CoachPanelHeader.tsx': 2,
      'components/layout/CoachRecommendations.tsx': 6,
      'components/layout/CommandPalette.tsx': 1,
      'components/layout/Sidebar.tsx': 1,
      'components/settings/GeneralSettings.tsx': 1,
      'components/settings/agent-provider/AgentProviderSettings.tsx': 8,
      'components/settings/agent-provider/ProviderModelEditor.tsx': 1,
      'components/settings/layout/SettingsNav.tsx': 1,
    },
  },
  {
    reason: '笔记、阅读、工作区与学习线程组件存量半步间距（后续随改随清）',
    files: {
      'components/notes/NoteDraftWorkPanel.tsx': 6,
      'components/notes/NoteLinks.tsx': 2,
      'components/notes/NoteOrganizer.tsx': 4,
      'components/notes/NoteView.tsx': 2,
      'components/reading/ReadingErrorAlert.tsx': 2,
      'components/reading/ReadingNav.tsx': 6,
      'components/reading/ReadingUnlocatableAlert.tsx': 2,
      'components/study-thread/ChallengeFactsView.tsx': 11,
      'components/study-thread/CoachReviewAction.tsx': 1,
      'components/study-thread/ThreadChallengeSection.tsx': 3,
      'components/study-thread/ThreadContinuitySection.tsx': 3,
      'components/study-thread/ThreadExplainPane.tsx': 2,
      'components/study-thread/ThreadObjectiveSection.tsx': 3,
      'components/study-thread/ThreadPitfallNotesPane.tsx': 1,
      'components/study-thread/ThreadPracticePackPane.tsx': 4,
      'components/study-thread/WorkbenchViewBar.tsx': 3,
      'components/study-thread/knowledge-map/KnowledgeMapCanvas.tsx': 8,
      'components/study-thread/knowledge-map/KnowledgeMapDialog.tsx': 4,
      'components/study/TimedSelfTestPanel.tsx': 10,
      'components/workspace-host/ContextComposer.tsx': 1,
      'components/workspace-host/ContextTargetPicker.tsx': 4,
      'components/workspace-host/ExplainerDegradedNotice.tsx': 2,
      'components/workspace-host/ExplainerView.tsx': 1,
      'components/workspace-host/ExternalSourceTabContent.tsx': 3,
      'components/workspace-host/OpenContentButton.tsx': 2,
      'components/workspace-host/SourceBar.tsx': 2,
      'components/workspace-host/TabStrip.tsx': 1,
      'components/workspace-host/adapters/reading/ReadingQaPanel.tsx': 1,
      'components/workspace-host/adapters/reading/ReadingSelectionPreview.tsx': 1,
      'components/workspace-host/openui/OpenUIView.tsx': 5,
      'components/workspace-host/openui/renderers.tsx': 3,
    },
  },
  {
    reason: '页面层存量半步间距（后续随改随清）',
    files: {
      'pages/AnalysisPage.tsx': 13,
      'pages/DueReviewPage.tsx': 5,
      'pages/GoalsPage.tsx': 3,
      'pages/SectionReadingPage.tsx': 3,
      'pages/StudyCollections.tsx': 1,
      'pages/StudyWorkbenchPage.tsx': 4,
      'pages/TodayDeskPage.tsx': 1,
      'pages/WeaknessPage.tsx': 1,
    },
  },
]

const SPACING_ALLOWED = new Map<string, { reason: string; count: number }>()
for (const group of SPACING_ALLOWED_GROUPS) {
  for (const [file, count] of Object.entries(group.files)) {
    SPACING_ALLOWED.set(file, { reason: group.reason, count })
  }
}

const SPACING_ALLOWED_TOTAL = [...SPACING_ALLOWED.values()].reduce(
  (total, entry) => total + entry.count,
  0,
)

/**
 * 本批真正接管视觉的界面文件：这批文件里原始调色板必须为 0，不看允许清单。
 */
const OWNED_UI_FILES = [
  'components/settings/LocalServiceDiagnostics.tsx',
  // S1 新增的设置布局：新文件进来就是 0 违规，属于收紧而不是放宽。
  'components/settings/layout/SettingsLayout.tsx',
  'components/settings/layout/SettingsNav.tsx',
  'components/desktop/AppStartupGate.tsx',
  // #428 新增的就绪前工作区框架：进来就是 0 违规，属于收紧而不是放宽。
  'components/desktop/DesktopWorkspaceFrame.tsx',
  'pages/GoalsPage.tsx',
  'pages/NotesPage.tsx',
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

  it('enforces UI_DESIGN_SPEC.md §2–§3 neutral canvas, #14181F/#5B6472 ink, 4px grid, radii, shadows, local fonts, and Icon spec', () => {
    const appBg = cssColor('app-bg')
    const panelBg = cssColor('panel-bg')
    const ink = cssColor('ink')
    const muted = cssColor('muted')
    expect(appBg?.toUpperCase()).toBe('#F8F8F7')
    expect(appBg?.toUpperCase()).not.toBe('#FFFFFF')
    expect(ink?.toUpperCase()).toBe('#14181F')
    expect(muted?.toUpperCase()).toBe('#5B6472')
    for (const surface of ['desk-canvas', 'desk-sidebar']) {
      const bg = cssColor(surface)
      expect(bg).not.toBeNull()
      for (const token of ['ink', 'secondary', 'muted']) {
        expect(contrast(cssColor(token)!, bg!)).toBeGreaterThanOrEqual(4.5)
      }
    }
    expect(contrast(ink!, appBg!)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(muted!, appBg!)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(muted!, panelBg!)).toBeGreaterThanOrEqual(4.5)

    const tokens = stripComments(read('styles/tokens.css'))
    expect(tokens).toMatch(/--spacing\s*:\s*0\.25rem/)
    const gestaltSpacingOrder = [
      ['tight', 4],
      ['inline', 8],
      ['stack', 12],
      ['region', 16],
      ['group', 24],
      ['section', 32],
    ] as const
    let previousPx = 0
    for (const [tier, expectedPx] of gestaltSpacingOrder) {
      const match = tokens.match(new RegExp(`--spacing-${tier}\\s*:\\s*(\\d+)px`))
      expect(match?.[1], `缺少 Tailwind v4 格式塔间距 token --spacing-${tier}`).toBeDefined()
      const px = Number.parseInt(match![1], 10)
      expect(px, `--spacing-${tier} 必须为 ${expectedPx}px`).toBe(expectedPx)
      expect(px % 4, `--spacing-${tier} (${px}px) 必须为 4px 整数倍`).toBe(0)
      expect(px, `--spacing-${tier} 必须严格大于上一档（格式塔内紧外松）`).toBeGreaterThan(
        previousPx,
      )
      expect(tokens, `兼容别名 --space-${tier} 必须指向 --spacing-${tier}`).toMatch(
        new RegExp(`--space-${tier}\\s*:\\s*var\\(--spacing-${tier}\\)`),
      )
      previousPx = px
    }
    for (const match of tokens.matchAll(/--text-[a-z0-9-]+--line-height\s*:\s*(\d+)px/g)) {
      const px = Number.parseInt(match[1], 10)
      expect(px % 4, `line-height ${px}px 不是 4px 的整数倍`).toBe(0)
    }

    expect(tokens).toMatch(/--radius-control\s*:\s*8px/)
    expect(tokens).toMatch(/--radius-card\s*:\s*12px/)
    expect(tokens).toMatch(/--radius-panel\s*:\s*16px/)
    expect(tokens).toMatch(/--radius-modal\s*:\s*20px/)

    // 单层极简阴影：剥离 rgba(...) 后不应存在多层逗号分隔阴影。
    for (const shadowName of ['shadow-card', 'shadow-panel'] as const) {
      const match = tokens.match(new RegExp(`--${shadowName}\\s*:\\s*([^;]+);`))
      expect(match?.[1], `缺少 --${shadowName}`).toBeDefined()
      const withoutRgba = match![1].replace(/rgba?\([^)]*\)/g, 'rgba()')
      expect(withoutRgba, `--${shadowName} 不能是多层阴影堆叠`).not.toContain(',')
    }

    expect(tokens).toMatch(/--font-sans\s*:[\s\S]*?"Geist"[\s\S]*?"Noto Sans SC"/)
    expect(tokens).toMatch(/--font-mono\s*:[\s\S]*?"Geist Mono"/)

    const fontsCss = stripComments(read('styles/fonts.css'))
    expect(fontsCss).toContain('@fontsource/geist/')
    expect(fontsCss).toContain('@fontsource/geist-mono/')
    expect(fontsCss).toContain("font-family: 'Noto Sans SC'")
    const medium = 'noto-sans-sc-chinese-simplified-500-normal.woff2'
    const mediumRule = fontsCss.split('@font-face').find((rule) => rule.includes(medium))
    expect(mediumRule).toMatch(/font-weight:\s*500;/)
    expect(read('assets/fonts/' + medium).slice(0, 4)).toBe('wOF2')
    expect(fontsCss).not.toMatch(/https?:\/\//i)

    const iconSource = stripComments(read('components/ui/icon-spec.ts'))
    expect(iconSource).toMatch(/glyphSize:\s*18/)
    expect(iconSource).toMatch(/strokeWidth:\s*1\.5/)
    expect(iconSource).toMatch(/frameSize:\s*24/)
    expect(stripComments(read('components/ui/icon.tsx'))).toContain('ICON_SPEC')
  })

  it('card titles come from one token and one class', () => {
    const tokens = read('styles/tokens.css')
    // V5：卡片标题只有一档（16px / 24px），页面标题 24px、控件正文 14px 各在其位。
    expect(tokens).toMatch(/--text-card-title\s*:\s*16px/)
    expect(tokens).toMatch(/--text-card-title--line-height\s*:\s*24px/)

    const typography = read('components/ui/typography.ts')
    expect(typography).toContain('text-card-title')
    expect(typography).toMatch(/export const CARD_TITLE/)

    // 有卡片标题的四个一级页面 + 设置页必须用同一个类（笔记页没有卡内 h2）。
    for (const page of [
          'pages/GoalsPage.tsx',
          'pages/SettingsPage.tsx',
    ]) {
      expect(read(page)).toContain('CARD_TITLE')
    }
  })

  it('the control layer does not use the panel radius', () => {
    // V1：这些文件里的按钮、输入框、chip 已经全部落到 --radius-control，
    // 只有面板/图形块用 --radius-card。`rounded-2xl` 回来就是回退。
    for (const file of OWNED_UI_FILES) {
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
    // 没有这几条，下面的断言可能因为「一个文件都没扫到」而空跑通过。
    // 违规数现在是 0（清单已清空），所以「扫到了东西」改看被扫的文件数，
    // 再用两个正样本 + 一个负样本把调色板正则本身钉住。
    expect(scannedFiles.length).toBeGreaterThan(100)
    expect('bg-red-50'.match(PALETTE_UTILITY)).not.toBeNull()
    expect('text-white'.match(PALETTE_UTILITY)).not.toBeNull()
    expect('text-sm rounded-2xl'.match(PALETTE_UTILITY)).toBeNull()
  })

  it('files this batch owns use semantic tokens, not the raw palette', () => {
    const owned = violations.filter((item) => OWNED_UI_FILES.includes(item.file))
    expect(format(owned)).toEqual([])
  })

  it('registers an exact palette-violation count per allowed file (ratchet, not a name list)', () => {
    for (const [file, entry] of ALLOWED) {
      const actual = violationsByFile.get(file)?.length ?? 0
      // 实际 > 登记：文件里新增了原始调色板；
      // 实际 < 登记：修掉了违规但没把登记值下调（棘轮只降不升）。
      expect(
        actual,
        `${file} 登记 ${entry.count} 处，实际 ${actual} 处。` +
          `新增或修复后都要把登记计数改成实际值（只许下调，上调需评审）：` +
          `${format(violationsByFile.get(file) ?? []).join(' | ') || '（已无违规，请删掉这条并调低总数）'}`,
      ).toBe(entry.count)
      // 登记 0 处没有意义：那意味着这条豁免该删掉。
      expect(entry.count, `${file} 登记了 0 处，应直接从允许清单删掉`).toBeGreaterThan(0)
      // 文件还在、理由不空。
      expect(() => read(file)).not.toThrow()
      expect(entry.reason.length, `${file} 的豁免理由太短`).toBeGreaterThan(10)
    }
  })

  it('only allows the violations it registered, in total as well', () => {
    // 总数由逐文件登记求和得出：删 A 加 B、净额不变也会在这里现形（逐文件那条先红）。
    expect(violations.length).toBe(ALLOWED_TOTAL)
    const unlisted = violations.filter((item) => !ALLOWED.has(item.file))
    expect(format(unlisted)).toEqual([])
  })

  it('the allow list is empty: every scanned file is on semantic tokens', () => {
    // 棘轮已经归零。再加一条豁免必须同时改这一条 + 档案门禁说明，
    // 让「把原始调色板加回来」永远是一个需要解释的决定，而不是随手写上去。
    expect([...ALLOWED.keys()]).toEqual([])
    expect(ALLOWED_TOTAL).toBe(0)
    expect(format(violations)).toEqual([])
  })

  it('reports line numbers that exist in the original file', () => {
    // 审查 Q4：`stripComments` 原来把注释行 filter 掉，行号整体上移（报 226 实 235）。
    // 现在整行注释被换成空行，行数不变；这条断言把「行号可用」变成可回归的。
    expect(stripComments('a\n// b\n * c\nd').split('\n')).toHaveLength(4)
    for (const violation of violations) {
      const rawLines = readFileSync(path.join(SRC_ROOT, violation.file), 'utf-8').split('\n')
      const raw = rawLines[violation.line - 1]
      expect(raw, `${violation.file}:${violation.line} 超出文件行数`).toBeDefined()
      expect(
        stripCustomPropertyCalls(raw),
        `${violation.file}:${violation.line} 指向的行没有 ${violation.utility}`,
      ).toContain(violation.utility)
    }
  })

  it('guards the 4px spacing regex with positive and negative samples', () => {
    const detect = (sample: string): string[] =>
      [...sample.matchAll(NON_4PX_SPACING_UTILITY)]
        .filter((m) => m[1] === undefined || Number.parseInt(m[1], 10) % 4 !== 0)
        .map((m) => m[0])

    expect(detect('py-0.5 gap-1.5 px-2.5 -my-1.5 mr-px p-[6px] gap-[10px]')).toEqual([
      'py-0.5',
      'gap-1.5',
      'px-2.5',
      '-my-1.5',
      'mr-px',
      'p-[6px]',
      'gap-[10px]',
    ])
    expect(
      detect('p-1 px-2 py-3 gap-4 space-y-6 m-8 p-[8px] gap-[12px] gap-tight p-region space-y-group'),
    ).toEqual([])
  })

  it('registers an exact non-4px spacing violation count per allowed file (ratchet)', () => {
    for (const [file, entry] of SPACING_ALLOWED) {
      const actual = spacingViolationsByFile.get(file)?.length ?? 0
      expect(
        actual,
        `${file} 登记 ${entry.count} 处非 4px 间距，实际 ${actual} 处。` +
          `新增请改用 4px 倍数或格式塔语义间距（tight/inline/stack/region/group/section）；` +
          `修复后请同步下调登记计数：${format(spacingViolationsByFile.get(file) ?? []).join(' | ') || '（已清零，请删除该条目）'}`,
      ).toBe(entry.count)
      expect(entry.count, `${file} 登记了 0 处，应直接删除`).toBeGreaterThan(0)
      expect(() => read(file)).not.toThrow()
      expect(entry.reason.length, `${file} 的豁免理由太短`).toBeGreaterThan(10)
    }
  })

  it('forbids any new unlisted non-4px spacing utilities across src/', () => {
    expect(spacingViolations.length).toBe(SPACING_ALLOWED_TOTAL)
    const unlisted = spacingViolations.filter((item) => !SPACING_ALLOWED.has(item.file))
    expect(format(unlisted)).toEqual([])
    for (const violation of spacingViolations) {
      const rawLines = readFileSync(path.join(SRC_ROOT, violation.file), 'utf-8').split('\n')
      const raw = rawLines[violation.line - 1]
      expect(raw, `${violation.file}:${violation.line} 超出文件行数`).toBeDefined()
      expect(
        stripCustomPropertyCalls(raw),
        `${violation.file}:${violation.line} 指向的行没有 ${violation.utility}`,
      ).toContain(violation.utility)
    }
  })
})
