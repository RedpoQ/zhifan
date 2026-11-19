import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import { MAX_GENERATED_HTML_BYTES } from '@/lib/desktop-api'

/**
 * 跨语言契约门禁：桌面端「生成式 HTML → 默认浏览器」。
 *
 * 这条能力的安全性不靠调用方自觉，而靠三个能被静态证伪的事实：
 *
 * 1. 渲染进程交给壳的参数只有 HTML 文本——没有 path / url / file name；
 * 2. 壳里没有任何通用 shell 执行（`Command::new`）与 URL 拼接；
 * 3. 壳对文档做的是**白名单**结构校验（标签/属性/样式），不是关键词黑名单，
 *    且大小上限与前端常量一致。
 *
 * 任何一条断言失败都意味着「渲染进程到系统浏览器」的边界被放宽，必须回到
 * `docs/EXPLAINER_HTML_EXPORT.md` 重新论证，而不是顺手改测试。
 */

const TEST_DIR = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = path.resolve(TEST_DIR, '../..')
const TAURI_SRC = path.resolve(FRONTEND_ROOT, 'src-tauri/src')
const LIB_RS = readFileSync(path.resolve(TAURI_SRC, 'lib.rs'), 'utf8')
const ARTIFACT_RS = readFileSync(path.resolve(TAURI_SRC, 'explainer_artifact.rs'), 'utf8')
const GUARD_RS = readFileSync(path.resolve(TAURI_SRC, 'explainer_html.rs'), 'utf8')
const DESKTOP_API_TS = readFileSync(path.resolve(FRONTEND_ROOT, 'src/lib/desktop-api.ts'), 'utf8')

/** Rust source without full-line comments (prose may name schemes/commands). */
function rustCode(source: string): string {
  return source
    .split('\n')
    .filter((line) => !/^\s*\/\//.test(line))
    .join('\n')
}

/** Body of one Rust function, from its `fn` line to the matching closing brace. */
function rustFunction(source: string, signature: string): string {
  const start = source.indexOf(signature)
  expect(start, `找不到 Rust 函数 ${signature}`).toBeGreaterThanOrEqual(0)
  let depth = 0
  for (let index = start; index < source.length; index += 1) {
    const char = source[index]
    if (char === '{') depth += 1
    if (char === '}') {
      depth -= 1
      if (depth === 0) return source.slice(start, index + 1)
    }
  }
  throw new Error(`Rust 函数 ${signature} 的大括号不闭合`)
}

describe('生成式 HTML 预览：渲染进程只提供文本', () => {
  it('命令参数只有应用句柄与 HTML，没有 path / url / file_name', () => {
    const match = LIB_RS.match(
      /fn open_generated_html_preview\(\s*([\s\S]*?)\s*\)\s*->\s*Result</,
    )
    expect(match, '找不到 open_generated_html_preview 命令签名').not.toBeNull()
    const parameters = (match?.[1] ?? '')
      .split(',')
      .map((parameter) => parameter.split(':')[0]?.trim())
      .filter(Boolean)
    expect(parameters).toEqual(['app', 'html'])
  })

  it('命令已注册到 invoke handler', () => {
    const handler = LIB_RS.match(/generate_handler!\[([\s\S]*?)\]/)
    expect(handler, '找不到 generate_handler! 列表').not.toBeNull()
    expect(handler?.[1]).toContain('open_generated_html_preview')
    expect(handler?.[1]).toContain('ipc_send')
  })

  it('统一桌面入口用 { html } 调用，且没有页面自建的 invoke', () => {
    expect(DESKTOP_API_TS).toContain(
      "invoke<GeneratedHtmlPreview>('open_generated_html_preview', { html })",
    )
    // 唯一 invoke 出口仍是 desktop-api.ts（G9）。
    expect(DESKTOP_API_TS).toContain('async function invoke<T>')
  })
})

describe('生成式 HTML 预览：壳里没有通用执行面', () => {
  it('预览链路不含命令执行、shell 字符串或 URL 拼接', () => {
    const open = rustFunction(LIB_RS, 'fn open_in_default_browser(')
    const command = rustFunction(LIB_RS, 'async fn open_generated_html_preview(')
    for (const [name, body] of [
      ['open_in_default_browser', open],
      ['open_generated_html_preview', command],
      ['explainer_artifact.rs', rustCode(ARTIFACT_RS)],
    ] as const) {
      expect(body, `${name} 出现 Command::new（通用进程执行）`).not.toMatch(/Command::new/)
      expect(body, `${name} 出现 file:// 拼接`).not.toContain('file://')
      expect(body, `${name} 出现 http(s):// 拼接`).not.toMatch(/https?:\/\//)
    }
    // 只走壳里既有的 open，且目标来自本模块刚写入的文件路径。
    expect(open).toContain('.open(')
  })

  it('大小上限与前端常量一致', () => {
    const match = ARTIFACT_RS.match(/MAX_ARTIFACT_BYTES:\s*usize\s*=\s*([0-9\s*+]+);/)
    expect(match, '找不到 MAX_ARTIFACT_BYTES').not.toBeNull()
    const rustBytes = (match?.[1] ?? '0')
      .split('*')
      .map((part) => Number.parseInt(part.trim(), 10))
      .reduce((product, factor) => product * factor, 1)
    expect(rustBytes).toBe(MAX_GENERATED_HTML_BYTES)
  })
})

describe('生成式 HTML 预览：壳自己注入的内容策略', () => {
  it('落盘文档带固定 CSP meta，且只放开内联样式', () => {
    const csp = ARTIFACT_RS.match(/PREVIEW_CSP: &str =\s*"([^"]+)";/)
    expect(csp, '找不到 PREVIEW_CSP 常量').not.toBeNull()
    const policy = csp?.[1] ?? ''
    expect(policy).toContain("default-src 'none'")
    expect(policy).toContain("style-src 'unsafe-inline'")
    expect(policy).toContain("form-action 'none'")
    expect(policy).toContain("base-uri 'none'")
    // 不允许任何脚本/远程/通配源：脚本只能回退到 default-src 'none'。
    expect(policy).not.toContain('script-src')
    expect(policy).not.toContain('*')
    expect(policy).not.toMatch(/https?:/)
    expect(policy).not.toContain('unsafe-eval')

    // 注入点：head 开标签之后，且只由壳注入（渲染进程的 http-equiv 会被白名单拒绝）。
    const injection = rustFunction(ARTIFACT_RS, 'fn with_preview_csp(')
    expect(injection).toContain('head_open_end')
    expect(injection).toContain('PREVIEW_CSP_META_TAG')
    expect(ARTIFACT_RS).toContain(
      'meta http-equiv=\\"Content-Security-Policy\\"',
    )
    // 白名单仍然禁止渲染进程自带 http-equiv（否则会出现第二个策略）。
    expect(GUARD_RS).not.toContain('"http-equiv"')
  })

  it('主 WebView CSP 不受影响（仅预览文档有 meta）', () => {
    const config = JSON.parse(
      readFileSync(path.resolve(FRONTEND_ROOT, 'src-tauri/tauri.conf.json'), 'utf8'),
    ) as { app: { security: { csp: string } } }
    // 预览用的 meta 不能污染应用壳的安全策略。
    expect(config.app.security.csp).not.toContain("default-src 'none'")
    expect(config.app.security.csp).toContain("script-src 'self'")
  })
})

describe('生成式 HTML 预览：白名单结构校验', () => {
  const tagTable = GUARD_RS.slice(
    GUARD_RS.indexOf('fn allowed_attributes'),
    GUARD_RS.indexOf('/// Elements that must not have a closing tag'),
  )
  const attributeTables = GUARD_RS.slice(
    GUARD_RS.indexOf('const NO_ATTRIBUTES'),
    GUARD_RS.indexOf('fn allowed_attributes'),
  )

  it('允许的标签表里没有可执行 / 可联网 / 可导航的元素', () => {
    expect(tagTable.length, '找不到白名单标签表').toBeGreaterThan(100)
    for (const forbidden of [
      '"script"',
      '"iframe"',
      '"object"',
      '"embed"',
      '"link"',
      '"img"',
      '"form"',
      '"input"',
      '"base"',
      '"svg"',
      '"a"',
      '"video"',
      '"audio"',
      '"template"',
      '"math"',
    ]) {
      expect(tagTable, `白名单里出现了危险标签 ${forbidden}`).not.toContain(forbidden)
    }
  })

  it('属性白名单里没有 on* 处理器、style、href/src 与 http-equiv', () => {
    expect(attributeTables.length, '找不到属性白名单').toBeGreaterThan(50)
    for (const forbidden of [
      '"onclick"',
      '"onerror"',
      '"style"',
      '"href"',
      '"src"',
      '"http-equiv"',
      '"formaction"',
      '"srcdoc"',
    ]) {
      expect(attributeTables, `属性白名单里出现了 ${forbidden}`).not.toContain(forbidden)
    }
  })

  it('样式块与实体检查是封闭集合', () => {
    expect(GUARD_RS).toContain('"url("')
    expect(GUARD_RS).toContain('"image-set("')
    expect(GUARD_RS).toContain('"src:"')
    expect(GUARD_RS).toContain('"@import"')
    expect(GUARD_RS).toContain('"expression("')
    expect(GUARD_RS).toContain('"javascript:"')
    expect(GUARD_RS).toContain('const ENTITIES: [&str; 5]')
  })
})
