// Offline real-browser verification baseline for the generated explainer HTML export page.
//
// The baseline opens the deterministic template fixture in a local Chromium
// (installed Playwright browser, no download), with the browser context offline
// and every non-file request intercepted. It asserts there are no external
// requests, no script/resource elements, the required document structure is
// present, visible text passes WCAG AA contrast, layout stays within fixed
// viewports, and the screenshots are valid and repeatable within the run.
//
// All run artifacts go under the task worktree's `.logs/` directory. This is a
// local real-browser check, not a cross-platform pixel baseline: screenshot
// hashes are recorded as run evidence, never as a pixel-identical promise.
//
// Usage (from the repository root):
//   bash scripts/frontend-node.sh node scripts/explainer-export-baseline.mjs
//   bash scripts/frontend-node.sh node scripts/explainer-export-baseline.mjs --html <file>
//
// Exit codes: 0 = PASS, 1 = verification failure, 2 = usage or BLOCKED environment.
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { dirname, resolve, sep } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repo = resolve(frontend, '..')

export const DEFAULT_HTML = resolve(
  repo,
  'desktop/internal/preview/testdata/study-thread-explainer.html',
)

export const VIEWPORTS = [
  { name: 'desktop', width: 1280, height: 900 },
  { name: 'narrow', width: 390, height: 844 },
]

export const FORBIDDEN_CSS_TOKENS = [
  'url(',
  '@import',
  'expression(',
  'javascript:',
  'image-set(',
  'src:',
]

export const EXPECTED_HEADINGS = [
  '1. 认知路径总览',
  '2. 关键纠偏对比（原话 vs 依据）',
  '3. 当前作品草稿',
  '4. 独立检验与诚实复盘',
  '5. 迁移题与参考解（已提交后可展开）',
]

const FORBIDDEN_TAGS = [
  'script',
  'link',
  'img',
  'iframe',
  'object',
  'embed',
  'form',
  'input',
  'base',
  'svg',
  'video',
  'audio',
  'template',
  'math',
  'a',
]

export function parseColor(value) {
  if (typeof value !== 'string') return null
  const match = value.match(/rgba?\(([^)]+)\)/i)
  if (!match) return null
  const parts = match[1].split(',').map((part) => Number(part.trim()))
  if (parts.length < 3 || parts.some((part) => !Number.isFinite(part))) return null
  return {
    r: parts[0],
    g: parts[1],
    b: parts[2],
    a: parts.length > 3 ? parts[3] : 1,
  }
}

export function relativeLuminance({ r, g, b }) {
  const channel = (value) => {
    const normalized = value / 255
    return normalized <= 0.04045
      ? normalized / 12.92
      : ((normalized + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

export function contrastRatio(foreground, background) {
  const fg = typeof foreground === 'string' ? parseColor(foreground) : foreground
  const bg = typeof background === 'string' ? parseColor(background) : background
  if (!fg || !bg) return null
  const lighter = Math.max(relativeLuminance(fg), relativeLuminance(bg))
  const darker = Math.min(relativeLuminance(fg), relativeLuminance(bg))
  return (lighter + 0.05) / (darker + 0.05)
}

export function isAllowedRequestUrl(url) {
  return typeof url === 'string' && url.startsWith('file://')
}

export function pngDimensions(buffer) {
  const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
  if (!Buffer.isBuffer(buffer) || buffer.length < 24) return null
  if (!buffer.subarray(0, 8).equals(signature)) return null
  if (buffer.subarray(12, 16).toString('ascii') !== 'IHDR') return null
  return { width: buffer.readUInt32BE(16), height: buffer.readUInt32BE(20) }
}

/** Static checks run before launching Chromium; returns user-readable problems. */
export function staticDocumentProblems(html) {
  const problems = []
  if (!/^<!doctype html>/i.test(html.trimStart())) {
    problems.push('missing <!doctype html>')
  }
  if (!/<html\b[^>]*\blang="zh-CN"/i.test(html)) {
    problems.push('missing <html lang="zh-CN">')
  }
  if (!/<meta\b[^>]*\bcharset="utf-8"/i.test(html)) {
    problems.push('missing <meta charset="utf-8">')
  }
  if (!/<meta\b[^>]*\bname="viewport"/i.test(html)) {
    problems.push('missing viewport meta')
  }
  for (const tag of FORBIDDEN_TAGS) {
    if (new RegExp(`<${tag}\\b`, 'i').test(html)) {
      problems.push(`forbidden element <${tag}>`)
    }
  }
  if (/<[^>]+\son[a-z]+\s*=/i.test(html)) {
    problems.push('inline event handler attribute')
  }
  if (/<[^>]+\b(?:href|src|srcset|action|formaction|poster|http-equiv)\s*=/i.test(html)) {
    problems.push('navigation or resource attribute present')
  }
  if (/https?:\/\//i.test(html)) {
    problems.push('absolute http(s) URL present')
  }
  const styleBlocks = [...html.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)]
  if (styleBlocks.length !== 1) {
    problems.push(`expected exactly one inline style block, found ${styleBlocks.length}`)
  }
  for (const [, style] of styleBlocks) {
    for (const token of FORBIDDEN_CSS_TOKENS) {
      if (style.toLowerCase().includes(token)) {
        problems.push(`forbidden CSS token ${token}`)
      }
    }
  }
  if (/<details\b[^>]*\bopen\b/i.test(html)) {
    problems.push('reference solution <details> must start collapsed')
  }
  return problems
}

export function parseArgs(argv) {
  const options = {
    html: DEFAULT_HTML,
    outputDir: resolve(repo, '.logs/explainer-export-baseline'),
    runId: new Date().toISOString().replace(/[:.]/g, '-'),
    keepScratch: false,
    help: false,
  }
  for (let index = 0; index < argv.length; index += 1) {
    const flag = argv[index]
    const value = () => {
      const next = argv[index + 1]
      if (next === undefined) throw new UsageError(`${flag} needs a value`)
      index += 1
      return next
    }
    switch (flag) {
      case '--html':
        options.html = resolve(repo, value())
        break
      case '--output-dir':
        options.outputDir = resolve(repo, value())
        break
      case '--run-id':
        options.runId = value()
        break
      case '--keep-scratch':
        options.keepScratch = true
        break
      case '--help':
        options.help = true
        break
      default:
        throw new UsageError(`unknown option ${flag}`)
    }
  }
  const allowedRoot = resolve(repo, '.logs')
  if (options.outputDir !== allowedRoot && !options.outputDir.startsWith(`${allowedRoot}${sep}`)) {
    throw new UsageError('--output-dir must stay under this worktree .logs/')
  }
  if (!/^[A-Za-z0-9._-]+$/.test(options.runId)) {
    throw new UsageError('--run-id may only contain letters, digits, dot, underscore and dash')
  }
  return options
}

export class UsageError extends Error {}

const USAGE = `usage: node scripts/explainer-export-baseline.mjs [options]
  --html <path>         template HTML fixture (default: desktop/internal/preview/testdata/study-thread-explainer.html)
  --output-dir <dir>    directory under this worktree .logs/ (default: .logs/explainer-export-baseline)
  --run-id <id>         run directory name (default: current UTC timestamp)
  --keep-scratch        keep the isolated browser profile/temp directory after the run
  --help                print this message`

/** Chromium resolver: explicit CHROMIUM_BIN, then PATH names, then installed Playwright cache. Never downloads. */
async function resolveChromium() {
  if (process.env.CHROMIUM_BIN) {
    if (existsSync(process.env.CHROMIUM_BIN)) return process.env.CHROMIUM_BIN
    throw new BlockedError(`CHROMIUM_BIN does not exist: ${process.env.CHROMIUM_BIN}`)
  }
  const cache = resolve(process.env.HOME ?? '', '.cache', 'ms-playwright')
  if (existsSync(cache)) {
    const entries = await readdir(cache)
    const revisions = entries
      .map((entry) => {
        const match = entry.match(/^chromium-(\d+)$/)
        return match ? { entry, revision: Number(match[1]) } : null
      })
      .filter(Boolean)
      .sort((a, b) => b.revision - a.revision)
    for (const { entry } of revisions) {
      for (const relative of ['chrome-linux64/chrome', 'chrome-linux/chrome']) {
        const candidate = resolve(cache, entry, relative)
        if (existsSync(candidate)) return candidate
      }
    }
    const shells = entries
      .map((entry) => {
        const match = entry.match(/^chromium_headless_shell-(\d+)$/)
        return match ? { entry, revision: Number(match[1]) } : null
      })
      .filter(Boolean)
      .sort((a, b) => b.revision - a.revision)
    for (const { entry } of shells) {
      const candidate = resolve(
        cache,
        entry,
        'chrome-headless-shell-linux64/chrome-headless-shell',
      )
      if (existsSync(candidate)) return candidate
    }
  }
  for (const name of ['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable']) {
    for (const entry of (process.env.PATH ?? '').split(':').filter(Boolean)) {
      const candidate = resolve(entry, name)
      if (existsSync(candidate)) return candidate
    }
  }
  throw new BlockedError('Chromium not found in ~/.cache/ms-playwright or PATH; set CHROMIUM_BIN')
}

export class BlockedError extends Error {}

function sha256(buffer) {
  return createHash('sha256').update(buffer).digest('hex')
}

function readGit(args) {
  try {
    return execFileSync('git', args, {
      cwd: repo,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim()
  } catch {
    return null
  }
}

function candidateIdentity() {
  const dirty = readGit(['status', '--porcelain'])
  return {
    sha: readGit(['rev-parse', 'HEAD']) ?? 'unknown',
    tree: readGit(['rev-parse', 'HEAD^{tree}']) ?? 'unknown',
    dirty: dirty === null || dirty.length > 0,
  }
}

function makeCheckCollector() {
  const checks = []
  return {
    checks,
    check(id, condition, details) {
      checks.push({
        id,
        status: condition ? 'pass' : 'fail',
        ...(details === undefined ? {} : { details }),
      })
      return Boolean(condition)
    },
    fail(id, details) {
      checks.push({ id, status: 'fail', details })
    },
    counts() {
      return {
        passed: checks.filter((entry) => entry.status === 'pass').length,
        failed: checks.filter((entry) => entry.status === 'fail').length,
        skipped: checks.filter((entry) => entry.status === 'skip').length,
      }
    },
  }
}

/**
 * Page-side audit. Returns plain JSON with structure, layout, contrast and
 * leakage facts; Node turns those facts into named checks.
 */
function auditPageInBrowser() {
  const parseColor = (value) => {
    const match = String(value ?? '').match(/rgba?\(([^)]+)\)/i)
    if (!match) return null
    const parts = match[1].split(',').map((part) => Number(part.trim()))
    if (parts.length < 3 || parts.some((part) => !Number.isFinite(part))) return null
    return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 }
  }
  const channel = (value) => {
    const normalized = value / 255
    return normalized <= 0.04045
      ? normalized / 12.92
      : ((normalized + 0.055) / 1.055) ** 2.4
  }
  const luminance = ({ r, g, b }) => 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
  const contrast = (fg, bg) => {
    const lighter = Math.max(luminance(fg), luminance(bg))
    const darker = Math.min(luminance(fg), luminance(bg))
    return (lighter + 0.05) / (darker + 0.05)
  }
  const flattenBackground = (element) => {
    let current = element
    while (current) {
      const parsed = parseColor(getComputedStyle(current).backgroundColor)
      if (parsed && parsed.a > 0) return parsed
      current = current.parentElement
    }
    return { r: 255, g: 255, b: 255, a: 1 }
  }
  const textOf = (element) =>
    (element?.textContent ?? '').replace(/\s+/g, ' ').trim()
  const visible = (element) => {
    if (!element) return false
    if (element.getClientRects().length === 0) return false
    const rect = element.getBoundingClientRect()
    if (rect.width < 1 || rect.height < 1) return false
    const style = getComputedStyle(element)
    return (
      style.display !== 'none' &&
      style.visibility !== 'hidden' &&
      Number(style.opacity || 1) > 0.01
    )
  }

  const styles = Array.from(document.querySelectorAll('style')).map((node) => node.textContent ?? '')
  const metaTags = Array.from(document.querySelectorAll('meta')).map((meta) => ({
    charset: meta.getAttribute('charset'),
    name: meta.getAttribute('name'),
    content: meta.getAttribute('content'),
    httpEquiv: meta.getAttribute('http-equiv'),
  }))
  const sections = Array.from(document.querySelectorAll('main > section.card'))
  const mainChildren = Array.from(document.querySelectorAll('main > header, main > section.card'))
  const h1s = Array.from(document.querySelectorAll('h1'))
  const h2s = Array.from(document.querySelectorAll('h2'))
  const details = Array.from(document.querySelectorAll('details')).map((node) => ({
    open: node.open,
    classList: Array.from(node.classList),
    summaryText: textOf(node.querySelector('summary')),
    bodyParagraphCount: node.querySelectorAll('p').length,
  }))
  const compareSections = sections[1]
    ? Array.from(sections[1].querySelectorAll('.compare-row')).map((row) =>
        Array.from(row.querySelectorAll('.compare-cell')).map((cell) => textOf(cell)),
      )
    : []
  const options = Array.from(document.querySelectorAll('.options li')).map((node) => ({
    text: textOf(node),
    picked: node.classList.contains('picked'),
    mark: textOf(node.querySelector('.mark')),
  }))
  const flowNodes = Array.from(document.querySelectorAll('.flow .node')).map(textOf)
  const pills = Array.from(document.querySelectorAll('.meta .pill')).map(textOf)
  const draftText = sections[2] ? sections[2].innerText.replace(/\s+/g, ' ').trim() : ''
  const challengeText = sections[3] ? sections[3].innerText.replace(/\s+/g, ' ').trim() : ''
  const referenceText = sections[4] ? sections[4].innerText.replace(/\s+/g, ' ').trim() : ''
  const fullText = document.body.innerText

  const forbiddenElements = Array.from(
    document.querySelectorAll('script, link, img, iframe, object, embed, form, input, base, svg, video, audio, template, math, a'),
  ).map((node) => node.tagName.toLowerCase())

  const attributeProblems = []
  for (const element of Array.from(document.querySelectorAll('*'))) {
    for (const attribute of Array.from(element.attributes)) {
      const name = attribute.name.toLowerCase()
      if (name.startsWith('on')) {
        attributeProblems.push({ tag: element.tagName.toLowerCase(), attribute: name })
      }
      if (['href', 'src', 'srcset', 'action', 'formaction', 'poster', 'http-equiv', 'style'].includes(name)) {
        attributeProblems.push({
          tag: element.tagName.toLowerCase(),
          attribute: name,
          value: attribute.value.slice(0, 80),
        })
      }
    }
  }

  const contrastSamples = []
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) {
    const node = walker.currentNode
    const text = (node.textContent ?? '').trim()
    if (!text) continue
    const element = node.parentElement
    if (!element || !visible(element)) continue
    if (element.closest('details:not([open])') && !element.closest('summary')) continue
    const style = getComputedStyle(element)
    const fg = parseColor(style.color)
    const bg = flattenBackground(element)
    if (!fg) continue
    const ratio = contrast(fg, bg)
    const fontSize = Number.parseFloat(style.fontSize) || 16
    const fontWeight = Number.parseInt(style.fontWeight, 10) || 400
    const large = fontSize >= 24 || (fontSize >= 18.66 && fontWeight >= 700)
    const required = large ? 3 : 4.5
    contrastSamples.push({
      tag: element.tagName.toLowerCase(),
      className: typeof element.className === 'string' ? element.className : '',
      text: text.slice(0, 60),
      color: style.color,
      background: `rgb(${Math.round(bg.r)}, ${Math.round(bg.g)}, ${Math.round(bg.b)})`,
      contrast: Number(ratio.toFixed(2)),
      fontSize,
      fontWeight,
      required,
      pass: ratio + 0.01 >= required,
    })
  }

  const docEl = document.documentElement
  const body = document.body
  const rectOf = (element) => {
    const rect = element.getBoundingClientRect()
    return {
      top: Number(rect.top.toFixed(2)),
      left: Number(rect.left.toFixed(2)),
      right: Number(rect.right.toFixed(2)),
      bottom: Number(rect.bottom.toFixed(2)),
      width: Number(rect.width.toFixed(2)),
      height: Number(rect.height.toFixed(2)),
    }
  }
  const mainRects = mainChildren.map((element) => ({
    tag: element.tagName.toLowerCase(),
    text: textOf(element.querySelector('h1, h2')).slice(0, 60),
    rect: rectOf(element),
  }))
  const outOfViewport = mainRects.filter(
    ({ rect }) => rect.left < -0.5 || rect.right > window.innerWidth + 0.5,
  )
  const overlaps = []
  for (let i = 0; i < mainRects.length; i += 1) {
    for (let j = i + 1; j < mainRects.length; j += 1) {
      const a = mainRects[i].rect
      const b = mainRects[j].rect
      const horizontal = Math.min(a.right, b.right) - Math.max(a.left, b.left)
      const vertical = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)
      if (horizontal > 0.5 && vertical > 0.5) {
        overlaps.push({ first: mainRects[i].text, second: mainRects[j].text })
      }
    }
  }

  const styleRules = []
  for (const sheet of Array.from(document.styleSheets)) {
    try {
      styleRules.push(sheet.cssRules.length)
    } catch {
      styleRules.push(-1)
    }
  }

  const h1 = h1s[0]
  const h2 = h2s[0]
  return {
    readyState: document.readyState,
    title: document.title,
    doctype: document.doctype ? document.doctype.name : null,
    lang: docEl.lang,
    viewport: { width: window.innerWidth, height: window.innerHeight },
    document: {
      clientWidth: docEl.clientWidth,
      scrollWidth: docEl.scrollWidth,
      bodyClientWidth: body.clientWidth,
      bodyScrollWidth: body.scrollWidth,
      scrollHeight: docEl.scrollHeight,
    },
    metaTags,
    styleCount: styles.length,
    styleText: styles.join('\n'),
    styleRules,
    h1Count: h1s.length,
    h1Text: textOf(h1),
    h1FontSize: h1 ? Number.parseFloat(getComputedStyle(h1).fontSize) : null,
    h2Count: h2s.length,
    h2Texts: h2s.map(textOf),
    h2FontSize: h2 ? Number.parseFloat(getComputedStyle(h2).fontSize) : null,
    bodyFontSize: Number.parseFloat(getComputedStyle(body).fontSize),
    bodyLineHeight: getComputedStyle(body).lineHeight,
    sectionCount: sections.length,
    sectionHeadings: sections.map((section) => textOf(section.querySelector('h2'))),
    sectionTextLengths: sections.map((section) => section.innerText.trim().length),
    details,
    compareSections,
    options,
    flowNodes,
    pills,
    draftText,
    challengeText,
    referenceText,
    fullText,
    forbiddenElements,
    attributeProblems,
    scriptCount: document.scripts.length,
    contrastSamples,
    mainRects,
    outOfViewport,
    overlaps,
    resourceTiming: performance.getEntriesByType('resource').map((entry) => entry.name),
    initNetworkAttempts: window.__explainerBaselineNetworkAttempts ?? [],
  }
}

const NETWORK_HOOK_SCRIPT = () => {
  const attempts = []
  window.__explainerBaselineNetworkAttempts = attempts
  const record = (kind, url) => {
    try {
      attempts.push({ kind, url: String(url) })
    } catch {
      attempts.push({ kind, url: '<unstringifiable>' })
    }
  }
  if (typeof window.fetch === 'function') {
    window.fetch = (input) => {
      record('fetch', typeof input === 'string' ? input : input?.url ?? '')
      return Promise.reject(new Error('offline baseline blocked fetch'))
    }
  }
  if (window.XMLHttpRequest) {
    const originalOpen = window.XMLHttpRequest.prototype.open
    window.XMLHttpRequest.prototype.open = function open(method, url, ...rest) {
      record('xhr', url)
      return originalOpen.call(this, method, url, ...rest)
    }
  }
  if (typeof window.WebSocket === 'function') {
    const originalWebSocket = window.WebSocket
    window.WebSocket = function WebSocket(url, protocols) {
      record('websocket', url)
      return new originalWebSocket(url, protocols)
    }
    window.WebSocket.prototype = originalWebSocket.prototype
  }
  if (typeof window.EventSource === 'function') {
    const originalEventSource = window.EventSource
    window.EventSource = function EventSource(url, config) {
      record('eventsource', url)
      return new originalEventSource(url, config)
    }
    window.EventSource.prototype = originalEventSource.prototype
  }
  if (typeof navigator.sendBeacon === 'function') {
    navigator.sendBeacon = (url) => {
      record('sendBeacon', url)
      return false
    }
  }
}

function renderReport({ evidence, evidencePath, reportPath }) {
  const lines = [
    '# Explainer HTML offline baseline',
    '',
    `- Result: **${evidence.result}**`,
    `- Run id: \`${evidence.runId}\``,
    `- Started: ${evidence.startedAt}`,
    `- Elapsed: ${evidence.elapsedSeconds}s`,
    `- Candidate: ${evidence.candidate.sha} (tree ${evidence.candidate.tree}, dirty=${evidence.candidate.dirty})`,
    `- Fixture: \`${evidence.fixture.path}\` (${evidence.fixture.bytes} bytes, sha256 ${evidence.fixture.sha256})`,
    `- Browser: ${evidence.browser?.version ?? 'not launched'} (${evidence.browser?.executablePath ?? 'missing'})`,
    `- Checks: ${evidence.counts.passed} passed / ${evidence.counts.failed} failed / ${evidence.counts.skipped} skipped`,
    `- Evidence: \`${evidencePath}\``,
    '',
    '## Network observation',
    '',
    `- Browser requests: ${evidence.network.requests.length}`,
    `- External attempts: ${evidence.network.externalAttempts.length}`,
    `- Failed requests: ${evidence.network.failedRequests.length}`,
    `- Page-init API attempts: ${evidence.network.initAttempts.length}`,
    '',
    '## Screenshots',
    '',
    '| Viewport | File | Dimensions | sha256 |',
    '| --- | --- | --- | --- |',
  ]
  for (const screenshot of evidence.screenshots) {
    lines.push(
      `| ${screenshot.viewport} ${screenshot.kind} | \`${screenshot.path}\` | ${screenshot.width}x${screenshot.height} | ${screenshot.sha256.slice(0, 16)}… |`,
    )
  }
  lines.push('', '## Checks', '', '| Check | Status | Detail |', '| --- | --- | --- |')
  for (const check of evidence.checks) {
    const detail = check.details === undefined ? '' : String(typeof check.details === 'string' ? check.details : JSON.stringify(check.details))
    const clipped = detail.length > 220 ? `${detail.slice(0, 217)}...` : detail
    lines.push(`| ${check.id} | ${check.status} | ${clipped.replaceAll('|', '\\|')} |`)
  }
  if (evidence.error) {
    lines.push('', '## Error', '', '```', evidence.error, '```')
  }
  lines.push('', `Machine evidence: \`${evidencePath}\``, `Report: \`${reportPath}\``, '')
  return lines.join('\n')
}

function screensDirParent(runDir) {
  return dirname(resolve(runDir, 'screenshots'))
}

async function run() {
  const started = Date.now()
  let options
  try {
    options = parseArgs(process.argv.slice(2))
  } catch (error) {
    if (error instanceof UsageError) {
      console.error(`USAGE: ${error.message}`)
      console.error(USAGE)
      return 2
    }
    throw error
  }
  if (options.help) {
    console.log(USAGE)
    return 0
  }

  const runDir = resolve(options.outputDir, options.runId)
  await mkdir(screensDirParent(runDir), { recursive: true })
  // Keep the browser profile and TMPDIR under .logs/ but short: Chromium's
  // Unix-process singleton socket path must stay below the 108-byte sun_path limit.
  await mkdir(resolve(repo, '.logs'), { recursive: true })
  const scratch = await mkdtemp(resolve(repo, '.logs', 'cb-'))
  const profileDir = resolve(scratch, 'p')
  const homeDir = resolve(scratch, 'h')
  const tmpDir = resolve(scratch, 'tmp')
  const screensDir = resolve(runDir, 'screenshots')
  await mkdir(screensDir, { recursive: true })
  await mkdir(profileDir, { recursive: true })
  await mkdir(homeDir, { recursive: true })
  await mkdir(tmpDir, { recursive: true })

  const collector = makeCheckCollector()
  const evidence = {
    runId: options.runId,
    startedAt: new Date(started).toISOString(),
    elapsedSeconds: 0,
    result: 'FAIL',
    candidate: candidateIdentity(),
    fixture: { path: options.html, bytes: 0, sha256: null, staticProblems: [] },
    viewports: VIEWPORTS,
    browser: null,
    network: {
      requests: [],
      externalAttempts: [],
      failedRequests: [],
      initAttempts: [],
    },
    screenshots: [],
    checks: collector.checks,
    counts: { passed: 0, failed: 0, skipped: 0 },
    error: null,
  }

  let browser = null
  let page = null
  const consoleErrors = []
  const pageErrors = []
  try {
    if (!existsSync(options.html)) {
      throw new BlockedError(`HTML fixture not found: ${options.html}`)
    }
    const htmlBuffer = await readFile(options.html)
    const htmlText = htmlBuffer.toString('utf8')
    evidence.fixture.bytes = htmlBuffer.length
    evidence.fixture.sha256 = sha256(htmlBuffer)
    const staticProblems = staticDocumentProblems(htmlText)
    evidence.fixture.staticProblems = staticProblems

    let chromium
    try {
      ;({ chromium } = await import('@playwright/test'))
    } catch (error) {
      throw new BlockedError(
        `@playwright/test is not available in frontend/node_modules (${error.message})`,
      )
    }
    const executablePath = await resolveChromium()

    const context = await chromium.launchPersistentContext(profileDir, {
      headless: true,
      executablePath,
      offline: true,
      locale: 'zh-CN',
      timezoneId: 'UTC',
      colorScheme: 'light',
      reducedMotion: 'reduce',
      acceptDownloads: false,
      deviceScaleFactor: 1,
      viewport: { width: VIEWPORTS[0].width, height: VIEWPORTS[0].height },
      env: {
        ...process.env,
        HOME: homeDir,
        XDG_CONFIG_HOME: resolve(homeDir, '.config'),
        XDG_CACHE_HOME: resolve(homeDir, '.cache'),
        XDG_DATA_HOME: resolve(homeDir, '.local/share'),
        TMPDIR: tmpDir,
        TMP: tmpDir,
        TEMP: tmpDir,
      },
      args: [
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-extensions',
        '--disable-component-update',
        '--disable-sync',
        '--disable-background-networking',
        '--disable-default-apps',
        '--metrics-recording-only',
      ],
    })
    browser = context
    const firstPage = context.pages()[0] ?? (await context.newPage())
    page = firstPage
    page.setDefaultTimeout(15000)
    await context.addInitScript(NETWORK_HOOK_SCRIPT)

    context.on('request', (request) => {
      const entry = {
        url: request.url(),
        method: request.method(),
        resourceType: request.resourceType(),
        isNavigation: request.isNavigationRequest(),
      }
      evidence.network.requests.push(entry)
      if (!isAllowedRequestUrl(entry.url)) {
        evidence.network.externalAttempts.push({ ...entry, source: 'request-event' })
      }
    })
    context.on('requestfailed', (request) => {
      evidence.network.failedRequests.push({
        url: request.url(),
        resourceType: request.resourceType(),
        failure: request.failure()?.errorText ?? null,
      })
    })
    context.on('websocket', (socket) => {
      evidence.network.externalAttempts.push({
        url: socket.url(),
        source: 'websocket-event',
      })
    })
    await context.route(/^(?:https?|wss?|ftp):/i, async (route) => {
      const request = route.request()
      evidence.network.externalAttempts.push({
        url: request.url(),
        method: request.method(),
        resourceType: request.resourceType(),
        source: 'route-intercept',
      })
      await route.abort('blockedbyclient')
    })
    page.on('console', (message) => {
      if (message.type() === 'error') consoleErrors.push(message.text())
    })
    page.on('pageerror', (error) => pageErrors.push(String(error)))

    const fileUrl = pathToFileURL(options.html).href
    evidence.browser = {
      version: context.browser()?.version() ?? 'unknown',
      executablePath,
      offline: true,
    }

    collector.check(
      'static.document-is-offline-safe',
      staticProblems.length === 0,
      staticProblems,
    )

    for (const viewport of VIEWPORTS) {
      const beforeChecks = collector.checks.length
      const beforeRequests = evidence.network.requests.length
      const beforeErrors = consoleErrors.length
      const beforePageErrors = pageErrors.length
      await page.setViewportSize({ width: viewport.width, height: viewport.height })
      await page.goto(fileUrl, { waitUntil: 'load' })
      await page.evaluate(async () => {
        await document.fonts.ready
      })
      await page.evaluate(
        () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true)))),
      )
      const audit = await page.evaluate(auditPageInBrowser)
      const loadRequests = evidence.network.requests.slice(beforeRequests)
      const viewportConsoleErrors = consoleErrors.slice(beforeErrors)
      const viewportPageErrors = pageErrors.slice(beforePageErrors)
      const prefix = viewport.name
      const expectedTitle =
        '子网划分：/24 与 /22 对照，再迁移到 /26 · 单页可视化学习图解'

      collector.check(
        `${prefix}.offline.load`,
        audit.readyState === 'complete' && page.url() === fileUrl && audit.title === expectedTitle,
        { url: page.url(), readyState: audit.readyState, title: audit.title },
      )
      collector.check(
        `${prefix}.network.no-external-requests`,
        evidence.network.externalAttempts.length === 0 &&
          loadRequests.every((entry) => isAllowedRequestUrl(entry.url)) &&
          loadRequests.every((entry) => entry.resourceType === 'document'),
        { externalAttempts: evidence.network.externalAttempts, loadRequests },
      )
      collector.check(
        `${prefix}.network.no-script-api-attempts`,
        audit.initNetworkAttempts.length === 0 &&
          evidence.network.initAttempts.length === 0,
        { page: audit.initNetworkAttempts },
      )
      collector.check(
        `${prefix}.network.no-failed-file-requests`,
        evidence.network.failedRequests.length === 0,
        evidence.network.failedRequests,
      )
      collector.check(
        `${prefix}.console.no-errors`,
        viewportConsoleErrors.length === 0 &&
          viewportPageErrors.length === 0 &&
          audit.resourceTiming.length === 0,
        {
          consoleErrors: viewportConsoleErrors,
          pageErrors: viewportPageErrors,
          resourceTiming: audit.resourceTiming,
        },
      )

      collector.check(
        `${prefix}.structure.doctype-and-lang`,
        audit.doctype === 'html' && audit.lang === 'zh-CN',
        { doctype: audit.doctype, lang: audit.lang },
      )
      const metaOk =
        audit.metaTags.length === 2 &&
        audit.metaTags.some((meta) => meta.charset === 'utf-8') &&
        audit.metaTags.some(
          (meta) =>
            meta.name === 'viewport' && meta.content === 'width=device-width, initial-scale=1',
        ) &&
        audit.metaTags.every((meta) => !meta.httpEquiv)
      collector.check(`${prefix}.structure.metadata`, metaOk, audit.metaTags)
      collector.check(
        `${prefix}.structure.headings`,
        audit.h1Count === 1 &&
          audit.h1Text === '子网划分：/24 与 /22 对照，再迁移到 /26' &&
          audit.h2Count === EXPECTED_HEADINGS.length &&
          JSON.stringify(audit.h2Texts) === JSON.stringify(EXPECTED_HEADINGS),
        {
          h1Count: audit.h1Count,
          h1Text: audit.h1Text,
          h2Texts: audit.h2Texts,
        },
      )
      collector.check(
        `${prefix}.structure.sections`,
        audit.sectionCount === 5 &&
          JSON.stringify(audit.sectionHeadings) === JSON.stringify(EXPECTED_HEADINGS) &&
          audit.sectionTextLengths.every((length) => length > 10),
        {
          sectionCount: audit.sectionCount,
          sectionHeadings: audit.sectionHeadings,
          sectionTextLengths: audit.sectionTextLengths,
        },
      )
      collector.check(
        `${prefix}.structure.flow-and-pills`,
        JSON.stringify(audit.flowNodes) ===
          JSON.stringify([
            '卡点问题',
            '正反对照纠偏（2 条）',
            '作品草稿（rev.3）',
            '独立验证',
          ]) &&
          JSON.stringify(audit.pills) ===
            JSON.stringify([
              '断点：已能说出网络地址 = IP 与掩码按位与',
              '下一步：用 /26 独立判断 192.168.1.62 与 192.168.1.65',
              '复查排期：2026-11-21',
            ]),
        { flowNodes: audit.flowNodes, pills: audit.pills },
      )
      collector.check(
        `${prefix}.structure.compare-rows`,
        audit.compareSections.length === 2 &&
          audit.compareSections.every((cells) => cells.length === 2) &&
          audit.compareSections[0][0].includes('/24 下这两个 IP 在同一网段。') &&
          audit.compareSections[0][1].includes('按位与要逐字节算') &&
          audit.compareSections[1][0].includes('那 /22 就是把前 22 位当网络位。') &&
          audit.compareSections[1][1].includes('192.168.0.0/22 覆盖'),
        audit.compareSections,
      )
      collector.check(
        `${prefix}.structure.draft-and-escaping`,
        audit.draftText.includes('/24：192.168.1.20 的网络地址是 192.168.1.0') &&
          audit.draftText.includes(`注意边界：a < b & c > d，"引号" 与 '单引号' 都要原样显示。`) &&
          audit.challengeText.includes('<script>alert(1)</script>') &&
          audit.scriptCount === 0,
        {
          draftText: audit.draftText,
          scriptCount: audit.scriptCount,
          promptHasLiteralScript:
            audit.challengeText.includes('<script>alert(1)</script>'),
        },
      )
      collector.check(
        `${prefix}.structure.challenge-options-and-judgement`,
        audit.options.length === 4 &&
          audit.options.filter((option) => option.picked).length === 1 &&
          audit.options[1].picked &&
          audit.options[1].text.includes('B.') &&
          audit.options[1].mark === '✓' &&
          audit.challengeText.includes('本题选项 · 单选题（✓ 为本次选择）') &&
          audit.challengeText.includes('作答前查看过提示') &&
          audit.challengeText.includes('未判定（无冻结评分标准 · unverified）') &&
          audit.challengeText.includes('两个网络地址算对了'),
        {
          options: audit.options,
          hintAndJudgementPresent:
            audit.challengeText.includes('作答前查看过提示') &&
            audit.challengeText.includes('未判定（无冻结评分标准 · unverified）'),
        },
      )
      collector.check(
        `${prefix}.structure.reference-collapsed`,
        audit.details.length === 1 &&
          audit.details[0].open === false &&
          audit.details[0].classList.includes('solution') &&
          audit.details[0].summaryText === '展开迁移题参考解（建议先自己算完再对照）' &&
          audit.details[0].bodyParagraphCount >= 1 &&
          audit.referenceText.includes('迁移题面：') &&
          !audit.fullText.includes('因此两者不在同一子网。'),
        audit.details,
      )
      collector.check(
        `${prefix}.structure.no-forbidden-elements-or-attributes`,
        audit.forbiddenElements.length === 0 &&
          audit.attributeProblems.length === 0 &&
          audit.styleCount === 1 &&
          FORBIDDEN_CSS_TOKENS.every(
            (token) => !audit.styleText.toLowerCase().includes(token),
          ),
        {
          forbiddenElements: audit.forbiddenElements,
          attributeProblems: audit.attributeProblems,
          styleCount: audit.styleCount,
          styleRules: audit.styleRules,
        },
      )
      collector.check(
        `${prefix}.structure.text-alternatives`,
        audit.details.every((detail) => detail.summaryText.length > 0) &&
          audit.sectionHeadings.every((heading) => heading.length > 0) &&
          audit.lang === 'zh-CN' &&
          audit.title.length > 0 &&
          audit.forbiddenElements.length === 0 &&
          audit.h1Count === 1,
        {
          lang: audit.lang,
          title: audit.title,
          summaryLabels: audit.details.map((detail) => detail.summaryText),
          mediaElements: audit.forbiddenElements,
        },
      )

      collector.check(
        `${prefix}.visual.no-horizontal-overflow`,
        audit.document.scrollWidth <= audit.document.clientWidth + 1 &&
          audit.document.bodyScrollWidth <= audit.document.bodyClientWidth + 1,
        audit.document,
      )
      collector.check(
        `${prefix}.visual.fixed-viewport-layout`,
        audit.viewport.width <= viewport.width &&
          audit.viewport.height <= viewport.height &&
          audit.outOfViewport.length === 0 &&
          audit.overlaps.length === 0 &&
          audit.mainRects.length === 6 &&
          audit.mainRects.every(({ rect }) => rect.width > 0 && rect.height > 0),
        {
          expected: viewport,
          actual: audit.viewport,
          outOfViewport: audit.outOfViewport,
          overlaps: audit.overlaps,
          mainRects: audit.mainRects,
        },
      )
      collector.check(
        `${prefix}.visual.heading-hierarchy`,
        audit.h1FontSize !== null &&
          audit.h2FontSize !== null &&
          audit.h1FontSize > audit.h2FontSize &&
          audit.h2FontSize >= 14 &&
          audit.bodyFontSize >= 14 &&
          Number.parseFloat(audit.bodyLineHeight) >= audit.bodyFontSize * 1.4,
        {
          h1FontSize: audit.h1FontSize,
          h2FontSize: audit.h2FontSize,
          bodyFontSize: audit.bodyFontSize,
          bodyLineHeight: audit.bodyLineHeight,
        },
      )
      const failingContrast = audit.contrastSamples.filter((sample) => !sample.pass)
      const minContrast = audit.contrastSamples.reduce(
        (min, sample) => Math.min(min, sample.contrast),
        Number.POSITIVE_INFINITY,
      )
      collector.check(
        `${prefix}.visual.text-contrast`,
        audit.contrastSamples.length > 0 && failingContrast.length === 0,
        {
          sampleCount: audit.contrastSamples.length,
          minContrast: Number.isFinite(minContrast) ? minContrast : null,
          failing: failingContrast.slice(0, 10),
        },
      )

      const viewportShotPath = resolve(screensDir, `${viewport.name}-viewport.png`)
      const fullShotPath = resolve(screensDir, `${viewport.name}-full.png`)
      const shotBuffer = await page.screenshot({
        path: viewportShotPath,
        fullPage: false,
        animations: 'disabled',
        caret: 'hide',
      })
      const fullBuffer = await page.screenshot({
        path: fullShotPath,
        fullPage: true,
        animations: 'disabled',
        caret: 'hide',
      })
      const shotDimensions = pngDimensions(shotBuffer)
      const fullDimensions = pngDimensions(fullBuffer)
      evidence.screenshots.push({
        viewport: viewport.name,
        kind: 'viewport',
        path: viewportShotPath,
        width: shotDimensions?.width ?? null,
        height: shotDimensions?.height ?? null,
        sha256: sha256(shotBuffer),
      })
      evidence.screenshots.push({
        viewport: viewport.name,
        kind: 'full',
        path: fullShotPath,
        width: fullDimensions?.width ?? null,
        height: fullDimensions?.height ?? null,
        sha256: sha256(fullBuffer),
      })
      collector.check(
        `${prefix}.visual.viewport-screenshot`,
        shotDimensions?.width === viewport.width &&
          shotDimensions?.height === viewport.height &&
          fullDimensions?.width === viewport.width &&
          fullDimensions?.height >= viewport.height &&
          fullDimensions?.height >= Math.floor(audit.document.scrollHeight),
        {
          viewport: { width: viewport.width, height: viewport.height },
          screenshot: shotDimensions,
          fullPage: fullDimensions,
          documentScrollHeight: audit.document.scrollHeight,
        },
      )

      if (viewport.name === 'desktop') {
        await page.reload({ waitUntil: 'load' })
        await page.evaluate(async () => {
        await document.fonts.ready
      })
        await page.evaluate(
          () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true)))),
        )
        const repeatBuffer = await page.screenshot({ fullPage: false, animations: 'disabled', caret: 'hide' })
        const repeatDimensions = pngDimensions(repeatBuffer)
        const repeatHash = sha256(repeatBuffer)
        const firstHash = evidence.screenshots.find(
          (entry) => entry.viewport === 'desktop' && entry.kind === 'viewport',
        ).sha256
        collector.check(
          `${prefix}.visual.screenshot-repeatable-within-run`,
          repeatHash === firstHash &&
            repeatDimensions?.width === viewport.width &&
            repeatDimensions?.height === viewport.height,
          { firstHash, repeatHash, repeatDimensions },
        )
        evidence.network.initAttempts.push(...audit.initNetworkAttempts)
      }
      if (collector.checks.slice(beforeChecks).some((check) => check.status !== 'pass')) {
        const domFile = resolve(runDir, `failure-${viewport.name}.html`)
        const textFile = resolve(runDir, `failure-${viewport.name}.txt`)
        await writeFile(domFile, await page.content(), 'utf8')
        await writeFile(
          textFile,
          await page.evaluate(() => document.body.innerText),
          'utf8',
        )
        evidence.failureArtifacts = [
          ...(evidence.failureArtifacts ?? []),
          domFile,
          textFile,
        ]
      }
    }

    collector.check(
      'final.console.no-errors',
      consoleErrors.length === 0 && pageErrors.length === 0,
      { consoleErrors, pageErrors },
    )
    if (evidence.network.externalAttempts.length > 0) {
      collector.fail('final.network.external-attempts', evidence.network.externalAttempts)
    }
  } catch (error) {
    if (error instanceof BlockedError) {
      console.error(`BLOCKED: ${error.message}`)
      evidence.error = `BLOCKED: ${error.message}`
    } else {
      evidence.error = error?.stack ?? String(error)
      console.error(error?.stack ?? String(error))
    }
    const counts = collector.counts()
    evidence.counts = counts
    evidence.elapsedSeconds = Number(((Date.now() - started) / 1000).toFixed(2))
    evidence.result = error instanceof BlockedError ? 'BLOCKED' : 'FAIL'
    const evidencePath = resolve(runDir, 'evidence.json')
    const reportPath = resolve(runDir, 'report.md')
    await writeFile(evidencePath, JSON.stringify(evidence, null, 2), 'utf8')
    await writeFile(reportPath, renderReport({ evidence, evidencePath, reportPath }), 'utf8')
    if (browser) await browser.close().catch(() => {})
    if (!options.keepScratch) await rm(scratch, { recursive: true, force: true })
    console.error(`Evidence: ${evidencePath}`)
    console.error(`Report: ${reportPath}`)
    return 2
  } finally {
    if (page) page.setDefaultTimeout(15000)
  }

  if (browser) await browser.close().catch(() => {})
  if (!options.keepScratch) await rm(scratch, { recursive: true, force: true })

  evidence.network.initAttempts = [
    ...new Set(evidence.network.initAttempts.map((entry) => JSON.stringify(entry))),
  ].map((entry) => JSON.parse(entry))
  const counts = collector.counts()
  evidence.counts = counts
  evidence.elapsedSeconds = Number(((Date.now() - started) / 1000).toFixed(2))
  evidence.result = counts.failed === 0 ? 'PASS' : 'FAIL'
  const evidencePath = resolve(runDir, 'evidence.json')
  const reportPath = resolve(runDir, 'report.md')
  await writeFile(evidencePath, JSON.stringify(evidence, null, 2), 'utf8')
  await writeFile(reportPath, renderReport({ evidence, evidencePath, reportPath }), 'utf8')

  console.log(
    `${evidence.result}: ${counts.passed} passed / ${counts.failed} failed / ${counts.skipped} skipped, ${evidence.elapsedSeconds}s`,
  )
  console.log(`Fixture: ${evidence.fixture.path} sha256=${evidence.fixture.sha256}`)
  console.log(
    `Network: browserRequests=${evidence.network.requests.length} externalAttempts=${evidence.network.externalAttempts.length} failedRequests=${evidence.network.failedRequests.length} initAttempts=${evidence.network.initAttempts.length}`,
  )
  for (const screenshot of evidence.screenshots) {
    console.log(
      `Screenshot ${screenshot.viewport}/${screenshot.kind}: ${screenshot.path} (${screenshot.width}x${screenshot.height}) sha256=${screenshot.sha256}`,
    )
  }
  console.log(`Evidence: ${evidencePath}`)
  console.log(`Report: ${reportPath}`)
  if (counts.failed > 0) {
    for (const check of collector.checks.filter((entry) => entry.status === 'fail')) {
      console.error(`FAIL ${check.id}: ${JSON.stringify(check.details)}`)
    }
    return 1
  }
  return 0
}

const isMain =
  process.argv[1] &&
  pathToFileURL(resolve(process.argv[1])).href === import.meta.url
if (isMain) {
  run()
    .then((code) => {
      process.exitCode = code
    })
    .catch((error) => {
      console.error(error?.stack ?? String(error))
      process.exitCode = 2
    })
}
