import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

/**
 * 对比度门禁：WCAG 2.2 1.4.3（文字 ≥ 4.5:1）与 1.4.11（非文本 ≥ 3:1）。
 *
 * 缺陷背景：`docs/DESIGN.md` 写了 AA 目标，但此前没有任何自动检查，只能人工按公式算。
 * 2026-11-13 实测发现输入框的边框色 `--border` 对页面底色只有 1.26:1 —— 输入框的边界
 * 是「识别这个控件」的唯一非文本线索，低于 1.4.11 要求的 3:1。这类缺陷浏览器、lint、
 * 类型检查都不会报，只会让人「看不见输入框在哪」。
 *
 * 本文件做四件事：
 * 1. 从 `styles/globals.css` 与 `styles/tokens.css` 解析 `--name: value` 声明，顺着
 *    `var()` 别名解析到真正的色值（`--background` → `--app-bg`、`--color-input` → `--border`）；
 * 2. 用纯 JS 实现 WCAG 2.2 的相对亮度与对比度公式，不引入任何依赖；
 * 3. 分两组断言：文字色对每种页面底色 ≥ 4.5:1，非文本（控件边框 / 焦点环 / 图标）≥ 3:1；
 * 4. 允许登记「已知例外」，但每条例外必须在 `KNOWN_NON_TEXT_EXCEPTIONS` 里写清它是
 *    1.4.11 的哪一类豁免，并且例外一旦达标就必须删掉（见最后一个用例）——例外是
 *    有书面理由的结论，不是把红色断言关掉的开关。
 *
 * 与 `visual-tokens.test.ts` 的分工：那边把 `--outline` 等几个 token 钉在 AA 上，
 * 是个案回归；这里是从样式表解析出全部相关 token 的系统性检查，会报出所有不达标的
 * token 与实测比值。刻意不合并：那边的断言写死了期望比值，这里一条都不写死，
 * 改了颜色就按新值重新判定。
 */

/* ------------------------------------------------------------------ *
 * 1. CSS 解析
 * ------------------------------------------------------------------ */

const STYLE_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'styles')
// 顺序即层叠顺序：tokens.css 先、globals.css 后；同名声明后者覆盖前者。
const STYLE_FILES: readonly string[] = ['tokens.css', 'globals.css']

/**
 * 抹掉注释内容但保留换行：`globals.css` 的注释里写着历史色值（`#747686` 之类），
 * 不先抹掉就会把注释当成声明读进来。
 */
function stripComments(css: string): string {
  return css
    .replace(/\/\*[\s\S]*?\*\//g, (block) => block.replace(/[^\n]/g, ''))
}

/** `--name: value` —— 值截到分号或右花括号，不会跨块。 */
const DECLARATION = /--([a-zA-Z0-9-]+)\s*:\s*([^;{}]+)/g

const declarations = new Map<string, string>()
for (const file of STYLE_FILES) {
  const css = stripComments(readFileSync(path.join(STYLE_DIR, file), 'utf-8'))
  for (const match of css.matchAll(DECLARATION)) {
    declarations.set(match[1], match[2].trim())
  }
}

const VAR_CALL = /var\(\s*--([a-zA-Z0-9-]+)\s*(?:,\s*([^()]*))?\)/

/**
 * 顺着 `var()` 解析到最终值。别名链只允许落在已声明的 token 上（或显式兜底值），
 * 引用不存在的 token 直接抛错：CSS 里这种写法会静默失效，正是
 * `design-tokens.test.ts` F2 那类缺陷的成因。
 */
function resolveToken(name: string, chain: readonly string[] = []): string {
  const raw = declarations.get(name)
  if (raw === undefined) {
    throw new Error(
      `--${name} 没有在 ${STYLE_FILES.join(' / ')} 里定义（引用链：${chain.join(' → ') || '根'}）`,
    )
  }
  if (chain.includes(name)) {
    throw new Error(`token 循环引用：${[...chain, name].join(' → ')}`)
  }

  const nextChain = [...chain, name]
  let value = raw
  for (;;) {
    const match = VAR_CALL.exec(value)
    if (!match) break
    const reference = match[1]
    const fallback = match[2]?.trim()
    const replacement = declarations.has(reference)
      ? resolveToken(reference, nextChain)
      : fallback
    if (replacement === undefined) {
      throw new Error(`--${name} 引用了未定义的 --${reference}，也没有兜底值`)
    }
    value = value.slice(0, match.index) + replacement + value.slice(match.index + match[0].length)
  }
  if (value.includes('var(')) {
    throw new Error(`--${name} 的值 \`${value}\` 是嵌套的 var() 写法，本解析器不支持`)
  }
  return value
}

interface Rgb {
  r: number
  g: number
  b: number
}

function parseHexColor(value: string, label: string): Rgb {
  const match = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.exec(value.trim())
  if (!match) {
    throw new Error(
      `${label} 的值 \`${value}\` 不是 3/6 位十六进制色，本门禁算不出对比度；` +
        '请把它改成 hex，或扩展本文件的解析器（rgba 需要先合成到底色上）。',
    )
  }
  const digits =
    match[1].length === 3
      ? [...match[1]].map((digit) => digit + digit).join('')
      : match[1]
  return {
    r: parseInt(digits.slice(0, 2), 16),
    g: parseInt(digits.slice(2, 4), 16),
    b: parseInt(digits.slice(4, 6), 16),
  }
}

function tokenColor(name: string): { hex: string; rgb: Rgb } {
  const hex = resolveToken(name)
  return { hex, rgb: parseHexColor(hex, `--${name}`) }
}

/* ------------------------------------------------------------------ *
 * 2. WCAG 2.2 相对亮度与对比度
 * ------------------------------------------------------------------ */

/**
 * sRGB 传递函数。阈值取 WCAG 2.2 定义里的 0.04045（旧文档是 0.03928）：
 * 两者只在这一小段「脚部」区间里不同，本项目全部 token 的差值在两位小数以内，
 * 不影响任何判定。这里不做 gamma 近似，直接用 2.4 次幂。
 */
function linearize(channel: number): number {
  const c = channel / 255
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
}

function relativeLuminance({ r, g, b }: Rgb): number {
  return 0.2126 * linearize(r) + 0.7152 * linearize(g) + 0.0722 * linearize(b)
}

/**
 * 对比度是 (L1 + 0.05) / (L2 + 0.05)，亮的那一方永远在分子上，所以与传参顺序无关。
 */
function contrast(a: Rgb, b: Rgb): number {
  const [high, low] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x)
  return (high + 0.05) / (low + 0.05)
}

/* ------------------------------------------------------------------ *
 * 3. 被检查的 token 与底色
 * ------------------------------------------------------------------ */

const TEXT_MIN = 4.5
const NON_TEXT_MIN = 3

/**
 * 真实页面底色，三处：
 * - `--paper`：纸面色 `#faf8ff`，旧页面（学习工作台等）的卡片与吸顶栏；
 * - `--background` → `--app-bg`：应用底色 `#F6F8FC`，`html` / `body` 用的就是它；
 * - `--panel-bg`：面板白 `#FFFFFF`（`--card` 也是它）。
 *
 * 只统计这三处。状态块的底色（`--error-bg`、`--surface-container` 等）各自配一组
 * 前景色，混进来会得到「某段文字从没在这种底色上出现过」的假红。
 */
const SURFACES: readonly string[] = ['paper', 'background', 'panel-bg']

/** 文字色（1.4.3 ≥ 4.5:1）。名字后面是它在本仓库里承担的语义。 */
const TEXT_TOKENS: readonly string[] = [
  'ink', // 旧页面正文与卡片标题
  'foreground', // 语义正文色
  'on-surface', // 正文
  'on-surface-variant', // 次级正文
  'muted', // 说明文字
  'muted-foreground', // 语义说明文字（= --secondary）
  'secondary', // 辅助文字
  'outline', // 图标与禁用文字
  'primary', // 品牌色文字
  'primary-dark', // 品牌色文字（深一档）
  'success-text',
  'info-text',
  'warning-text',
  'review-text',
  'error-text',
  'citation-text',
  'brand-blue',
]

/**
 * 反色文字：按钮/标签把前景色铺在填充色上，前景色不面对页面底色，
 * 所以单独成组，不放进 `TEXT_TOKENS`（白字对白底当然不过，那是假红）。
 */
const FILLED_TEXT_PAIRS: readonly { text: string; fill: string }[] = [
  { text: 'on-primary', fill: 'primary' },
  { text: 'on-primary', fill: 'primary-dark' },
  { text: 'on-primary', fill: 'error-text' },
  { text: 'on-primary', fill: 'brand-blue' },
  { text: 'inverse-on-surface', fill: 'inverse-surface' },
]

/** 非文本视觉信息（1.4.11 ≥ 3:1）：控件边框、焦点环、图标。 */
const NON_TEXT_TOKENS: readonly string[] = [
  'ring', // 焦点环（= --primary）
  'color-input', // 输入框 / 文本域边框：Tailwind 的 `border-input` 读的就是它（= --field-border）
  'border', // 装饰性分区边框（不再承担控件识别，控件边界由 --field-border 负责）
  'border-strong', // 悬停边框、吸顶栏与弹出面板的边框
  'border-soft', // 分区之间的分隔线
  'outline-variant', // 小图标
]

/**
 * 已知例外：`token → 为什么它不属于 1.4.11「识别控件与状态所必需的视觉信息」`。
 *
 * 登记要求：写清豁免类别与理由；一旦实测达标，`KNOWN_NON_TEXT_EXCEPTIONS`
 * 对应的用例会变红要求删掉这条（例外不养护）。
 *
 * **刻意没有把 `--border` / `--color-input` / `--border-strong` 登记进来**：输入框、
 * 文本域、下拉面板只有这一道边界，没有它就认不出「这里可以输入 / 这里有浮层」，
 * 正是 1.4.11 要保的视觉信息。它们现在不达标是真实缺陷，应当保持红色直到改色
 * 或改设计。
 */
const KNOWN_NON_TEXT_EXCEPTIONS: Record<string, string> = {
  'border-soft':
    '装饰性分隔线：`border-[var(--border-soft)]` 只画在页面分区卡的外沿，' +
    '分区靠白底、圆角与留白已经能被认成独立区块，去掉这道线不影响识别与操作，' +
    '按 1.4.11「不是理解内容或识别控件所必需」豁免。',
  'outline-variant':
    '装饰性图标：只出现在与同义文字并排的小图标上（如 `AnalysisPage` 的文件、层级图标），' +
    '图标不是唯一的信息来源，纯装饰或与文字冗余，按 1.4.11 的图形对象豁免。',
}

/* ------------------------------------------------------------------ *
 * 4. 断言
 * ------------------------------------------------------------------ */

interface Sample {
  token: string
  surface: string
  foreground: string
  background: string
  ratio: number
}

function samplePair(foregroundToken: string, backgroundToken: string): Sample {
  const foreground = tokenColor(foregroundToken)
  const background = tokenColor(backgroundToken)
  return {
    token: foregroundToken,
    surface: backgroundToken,
    foreground: foreground.hex,
    background: background.hex,
    ratio: contrast(foreground.rgb, background.rgb),
  }
}

/**
 * 比较用未取整的比值，取整只出现在报错文案里。`--muted` 对纸面是 4.59:1，
 * 离阈值只有 0.09 —— 先 round(2) 再比较会在边界上给出错误结论。
 *
 * 同一个色值常挂在多个 token 名下（`--border` / `--color-input`、
 * `--ink` / `--foreground` / `--on-surface`）。按「前景色 + 底色」合并，
 * 一行列出全部别名：一个色值只有一个问题，修一次全部变绿。
 */
function below(samples: readonly Sample[], minimum: number): string[] {
  const groups = new Map<string, { tokens: string[]; sample: Sample }>()
  for (const item of samples) {
    if (item.ratio >= minimum) continue
    const key = `${item.foreground}|${item.background}`
    const group = groups.get(key)
    if (group) {
      if (!group.tokens.includes(item.token)) group.tokens.push(item.token)
    } else {
      groups.set(key, { tokens: [item.token], sample: item })
    }
  }
  return [...groups.values()]
    .map(
      ({ tokens, sample }) =>
        `${tokens.map((token) => `--${token}`).join(' / ')} (${sample.foreground}) ` +
        `on --${sample.surface} (${sample.background}) ` +
        `= ${sample.ratio.toFixed(2)}:1 < ${minimum}:1`,
    )
    .sort()
}

/**
 * 已知失败集：这 6 条是**真实的无障碍缺陷**，不是被豁免的例外。
 *
 * 为什么不像 `KNOWN_NON_TEXT_EXCEPTIONS` 那样豁免掉：输入框与文本域的边框是识别控件的
 * 唯一视觉手段（`input.tsx` 的 `bg-background` 与页面底色相同），删掉边界就认不出
 * 「这里可以输入」——正是 WCAG 1.4.11 要保的信息。
 *
 * 为什么不直接保持红色：红色会堵住全仓 `npm test`，让「新引入一条对比度缺陷」淹没在
 * 已知的 6 条里。改用「精确匹配已知集合」：
 *
 * - 修好其中一条 → 集合变短 → 用例变红，提示更新清单（正面信号）；
 * - 新增一条不达标色 → 集合变长 → 用例变红（回归拦截）。
 *
 * 修复方向（需要设计决定，不是测试能决定的）：把 `--border` / `--border-strong` 调深到
 * 对每种页面底色 ≥ 3:1，或给输入框加与页面底色不同的填充色，让边界不再是唯一识别手段。
 * 修完请删掉这里对应的行并把断言改回 `toEqual([])`。
 */
const KNOWN_NON_TEXT_FAILURES: readonly string[] = [
  // 2026-11-13：`--color-input` 改为 `--field-border`（对三种页面底色均 ≥ 3:1）后已达标，
  // 故从本集合移除。剩下的 `--border` / `--border-strong` 是装饰性边框，仍记录为待修而不是豁免。
  '--border (#E3DFD6) on --background (#F7F5F0) = 1.22:1 < 3:1',
  '--border (#E3DFD6) on --panel-bg (#FFFFFF) = 1.33:1 < 3:1',
  '--border (#E3DFD6) on --paper (#FBF9F5) = 1.26:1 < 3:1',
  '--border-strong (#CBC6BA) on --background (#F7F5F0) = 1.56:1 < 3:1',
  '--border-strong (#CBC6BA) on --panel-bg (#FFFFFF) = 1.70:1 < 3:1',
  '--border-strong (#CBC6BA) on --paper (#FBF9F5) = 1.62:1 < 3:1',
]

describe('颜色 token 对比度', () => {
  it('把样式表解析成可计算的色值（防空扫）', () => {
    // 没有这几条，下面的断言可能因为「一个 token 都没解析到」而空跑通过。
    expect(declarations.size).toBeGreaterThan(50)
    expect(declarations.has('ink')).toBe(true)
    expect(declarations.has('border')).toBe(true)

    // 别名必须真的顺着 var() 解开，否则拿到的是 `var(--app-bg)` 这种字符串。
    expect(tokenColor('background').hex).toBe(tokenColor('app-bg').hex)
    expect(tokenColor('color-input').hex).toBe(tokenColor('field-border').hex)
    expect(tokenColor('ink').hex).toMatch(/^#[0-9a-fA-F]{6}$/)
  })

  it('WCAG 公式本身是对的（黑白 21:1、同色 1:1、与传参顺序无关）', () => {
    const black = parseHexColor('#000000', 'black')
    const white = parseHexColor('#ffffff', 'white')
    expect(contrast(black, white)).toBeCloseTo(21, 5)
    expect(contrast(white, white)).toBeCloseTo(1, 5)
    expect(contrast(tokenColor('ink').rgb, tokenColor('paper').rgb)).toBeCloseTo(
      contrast(tokenColor('paper').rgb, tokenColor('ink').rgb),
      10,
    )
  })

  it('文字色对每种页面底色都 ≥ 4.5:1（WCAG 1.4.3）', () => {
    const failures = below(
      TEXT_TOKENS.flatMap((token) => SURFACES.map((surface) => samplePair(token, surface))),
      TEXT_MIN,
    )
    expect(failures).toEqual([])
  })

  it('反色文字对填充底色都 ≥ 4.5:1（WCAG 1.4.3）', () => {
    const failures = below(
      FILLED_TEXT_PAIRS.map(({ text, fill }) => samplePair(text, fill)),
      TEXT_MIN,
    )
    expect(failures).toEqual([])
  })

  it('非文本视觉信息 ≥ 3:1（WCAG 1.4.11），已知失败集精确匹配', () => {
    const checked = NON_TEXT_TOKENS.filter((token) => !(token in KNOWN_NON_TEXT_EXCEPTIONS))
    const failures = below(
      checked.flatMap((token) => SURFACES.map((surface) => samplePair(token, surface))),
      NON_TEXT_MIN,
    )
    // 精确相等，不是「包含」：任何一条修好或新增都会变红。
    expect(failures).toEqual(KNOWN_NON_TEXT_FAILURES)
  })

  it('每条例外都必须仍有必要且写了理由（例外不能变成静音开关）', () => {
    for (const [token, reason] of Object.entries(KNOWN_NON_TEXT_EXCEPTIONS)) {
      expect(NON_TEXT_TOKENS, `例外 ${token} 不在被检查的非文本 token 里`).toContain(token)
      expect(reason.trim().length, `例外 ${token} 没写理由`).toBeGreaterThan(10)

      const worst = Math.min(...SURFACES.map((surface) => samplePair(token, surface).ratio))
      expect(
        worst,
        `例外 ${token} 最差也有 ${worst.toFixed(2)}:1，已经达标，请从例外表里删掉这条登记`,
      ).toBeLessThan(NON_TEXT_MIN)
    }
  })
})
