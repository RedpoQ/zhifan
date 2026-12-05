import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

/**
 * Desktop content policy gate（GitHub #10）：生产 CSP 必须显式、最小、不夹带开发期放行。
 *
 * 缺陷背景：`tauri.conf.json` 曾长期写 `"csp": null`。Tauri 2 只在配置了 CSP 时才注入
 * 策略头，因此 Desktop 的 WebView 完全没有内容/网络边界：一旦前端注入（XSS / 供应链
 * 脚本）成立，攻击面就是「WebView 允许的一切网络与全部 Tauri 命令」。capabilities 约束
 * 的是特权命令，和 CSP 保护的不是同一条边界，二者不能互相顶替。
 *
 * 这条策略能被证伪的关键是真实 renderer 需求，而 renderer 的实际需要是可数的：
 * - 资源全部由 Tauri 自定义协议从 `dist/` 提供（`frontendDist: "../dist"`），即 `'self'`；
 * - 业务 HTTP 在桌面模式下全部走 Rust IPC（`lib/transport.ts` 的 `ipcTransport`），
 *   因此 WebView 不需要任何 `http://127.0.0.1:8010` 之类的 connect 源；
 * - Tauri 2 的 invoke 在 Windows 走 `http://ipc.localhost`、在 Linux/macOS 走 `ipc:`，
 *   这是唯一的 connect 源；
 * - 无 `<img>`/`url()`/字体文件/worker/`dangerouslySetInnerHTML`，所以不需要
 *   `asset:`、`http:`、远程 CDN 或 `'unsafe-eval'`（图解 iframe 走 `srcdoc`，没有
 *   额外 `frame-src` 源）；
 * - React 的 `style={{…}}` 通过 CSSOM 写属性，不受 `style-src` 限制，故构建产物 CSS
 *   用 `'self'` 即可（真实 Chromium 冒烟见交付说明）。
 * - **但有一个例外必须靠哈希放行**：学习图解 iframe 的 HTML 是后端**运行时**给的
 *   （`explainer_demo_templates.py` 的 `STEPS_SHELL` / `MECHANISM_SHELL` /
 *   `PARAM_SHELL`，脚本本体在 `explainer_demo_script.py`，由
 *   `interactive_explainer_service.py` 校验后写入缓存），不在前端打包产物里，
 *   Tauri 打包期无从计算它的 `'sha256-…'`。所以这里只允许**恰好一对已验证的哈希**，
 *   对应 `EXECUTABLE_SCRIPT` 与 `trusted_style()` 的字节：
 *   - script：`'sha256-cixsTeRYuY5gxvXBv3RgAY4/e6Iavpl6qeGu74fKUrg='`
 *   - style：`'sha256-hnKypYfd65Gr9TieXeLjNKyTg6dDqmCHzbou4FNhWB4='`
 *   两个后端常量（`EXECUTABLE_SCRIPT_SHA256` / `TRUSTED_STYLE_SHA256`）是同一份字节的
 *   hex 摘要；那个模板一改，这三处必须一起重算，并重新跑真机验证
 *   （`.logs/ux-v4-wire-20261119/browser-csp-hash.log`、`browser-final.log`）。
 *   新增第三个哈希等同于放宽边界：先补同级证据，再改这里。
 * - 打包产物**自己**的内联 `<script>`/`<style>` 另由 Tauri 按实际 asset 计算并追加
 *   （`tauri::manager::set_csp` → `Assets::csp_hashes`）；上面那对固定哈希是例外，
 *   因为它保护的 HTML 不在打包资产里，工具链看不到。
 *
 * 任何一条断言失败都意味着「桌面 WebView 边界被放宽或悄悄依赖了远程内容」，必须回到
 * issue #10 显式论证，而不是顺手改测试。
 */

const TEST_DIR = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = path.resolve(TEST_DIR, '../..')
const SRC_ROOT = path.resolve(FRONTEND_ROOT, 'src')
const TAURI_DIR = path.resolve(FRONTEND_ROOT, 'src-tauri')
const CONFIG_PATH = path.resolve(TAURI_DIR, 'tauri.conf.json')
const CAPABILITIES_DIR = path.resolve(TAURI_DIR, 'capabilities')

/** Renderer 在桌面模式下唯一允许的 connect 源：Tauri IPC（Windows 与 Unix 两种写法）。 */
const ALLOWED_CONNECT_SOURCES = ['ipc:', 'http://ipc.localhost']

/** 学习图解 iframe（后端运行时内联）的已审计字节哈希；见文件头注释。 */
const AUDITED_SCRIPT_HASH = "'sha256-cixsTeRYuY5gxvXBv3RgAY4/e6Iavpl6qeGu74fKUrg='"
const AUDITED_STYLE_HASH = "'sha256-hnKypYfd65Gr9TieXeLjNKyTg6dDqmCHzbou4FNhWB4='"
const AUDITED_HASHES = [AUDITED_SCRIPT_HASH, AUDITED_STYLE_HASH]

/**
 * 主窗口 capabilities 的最小集：renderer 只调 `getCurrentWindow().setTitle()`
 * （`lib/desktop-api.ts`）。app 自定义命令（`ipc_send` 等）不经 capabilities 授权，
 * 所以这里只有这一条。新增权限必须同时更新本清单并说明理由。
 */
const ALLOWED_CAPABILITIES = ['core:window:allow-set-title']

type DirectiveMap = Map<string, string[]>

interface TauriConfig {
  app: {
    windows?: { label?: string }[]
    security?: { csp?: unknown; devCsp?: unknown }
  }
}

interface Capability {
  identifier?: string
  windows?: string[]
  permissions?: string[]
}

function readJson<T>(file: string): T {
  return JSON.parse(readFileSync(file, 'utf8')) as T
}

function parseCsp(policy: string): DirectiveMap {
  const directives: DirectiveMap = new Map()
  for (const raw of policy.split(';')) {
    const parts = raw.trim().split(/\s+/).filter(Boolean)
    const [name, ...sources] = parts
    if (!name) continue
    // 重复指令在 CSP 中按「先出现者胜」处理，重复即歧义：直接判失败。
    expect(directives.has(name), `CSP 指令重复: ${name}`).toBe(false)
    directives.set(name, sources)
  }
  return directives
}

function readCsp(value: unknown, label: string): { policy: string; directives: DirectiveMap } {
  expect(typeof value, `${label} 必须显式配置为字符串（null 等于无边界）`).toBe('string')
  const policy = value as string
  expect(policy.trim(), `${label} 不能为空字符串`).not.toBe('')
  return { policy, directives: parseCsp(policy) }
}

function allSources(directives: DirectiveMap): string[] {
  return [...directives.values()].flat()
}

function isRemoteOrigin(source: string): boolean {
  return /^(?:https?|wss?):\/\//i.test(source) || /^(?:\*|https?:|wss?:)$/i.test(source)
}

function listFiles(dir: string, suffix: RegExp): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = path.join(dir, entry)
    if (statSync(full).isDirectory()) return listFiles(full, suffix)
    return suffix.test(entry) ? [full] : []
  })
}

const config = readJson<TauriConfig>(CONFIG_PATH)
const security = config.app.security ?? {}
const capabilityFiles = readdirSync(CAPABILITIES_DIR)
  .filter((name) => name.endsWith('.json'))
  .map((name) => readJson<Capability>(path.resolve(CAPABILITIES_DIR, name)))
const windowLabels = (config.app.windows ?? []).flatMap((win) => (win.label ? [win.label] : []))

describe('production CSP（GitHub #10）', () => {
  const { policy, directives } = readCsp(security.csp, 'app.security.csp')

  it('显式声明所有必需指令', () => {
    for (const name of [
      'default-src',
      'script-src',
      'style-src',
      'img-src',
      'font-src',
      'connect-src',
      'object-src',
      'base-uri',
      'form-action',
      'frame-ancestors',
    ]) {
      expect(directives.has(name), `缺少指令 ${name}`).toBe(true)
    }
  })

  it('脚本与样式只允许打包自身与已验证的内联哈希块，禁用 eval/内联通配与远程源', () => {
    expect(directives.get('default-src')).toEqual(["'self'"])
    // 精确到顺序：多一个哈希、少一个哈希、换成别的内联块都失败。
    expect(directives.get('script-src')).toEqual(["'self'", AUDITED_SCRIPT_HASH])
    expect(directives.get('style-src')).toEqual(["'self'", AUDITED_STYLE_HASH])
    expect(directives.get('font-src')).toEqual(["'self'"])

    for (const source of allSources(directives)) {
      expect(source, `通配符源 ${source} 会抹掉边界`).not.toBe('*')
      expect(source, `禁止 'unsafe-eval'`).not.toBe("'unsafe-eval'")
      // React 内联 style 走 CSSOM，不受 style-src 约束；构建产物 CSS 是独立文件。
      expect(source, `禁止内联脚本/样式：${source}`).not.toBe("'unsafe-inline'")
      expect(source, `禁止 strict-dynamic：${source}`).not.toMatch(/^'strict-dynamic'$/)
      if (source.startsWith("'sha256-") || source.startsWith("'nonce-")) {
        expect(AUDITED_HASHES, `未审计的内联哈希 ${source} 等于凭空放宽边界`).toContain(source)
      }
      if (isRemoteOrigin(source)) {
        // 远程脚本/CDN 不能靠改 CSP 引进产品。
        expect(source, `生产 CSP 不允许远程源 ${source}`).toBe('http://ipc.localhost')
      }
    }
  })

  it('connect 源只有 Tauri IPC，渲染进程不直连本地后端', () => {
    expect([...(directives.get('connect-src') ?? [])].sort()).toEqual(
      [...ALLOWED_CONNECT_SOURCES].sort(),
    )
    // 业务请求在桌面模式走 Rust IPC（lib/transport.ts），所以 WebView 不需要
    // 8010 的 http 源，也不需要任何 ws（HMR 属开发期）。
    expect(policy).not.toMatch(/127\.0\.0\.1|localhost:8010|wss?:/)
  })

  it('默认拒绝 object/base/form/frame 旁路', () => {
    expect(directives.get('object-src')).toEqual(["'none'"])
    expect(directives.get('base-uri')).toEqual(["'self'"])
    expect(directives.get('form-action')).toEqual(["'self'"])
    expect(directives.get('frame-ancestors')).toEqual(["'none'"])
  })

  it('img 源只有打包资源与内联数据', () => {
    expect(directives.get('img-src')).toEqual(["'self'", 'data:'])
  })
})

describe('开发期策略与生产策略隔离', () => {
  // 已知边界：桌面端 `tauri dev` 直接加载 `devUrl`（Vite dev server），不走 Tauri 的
  // asset 协议，所以桌面开发期实际不执行 devCsp（Tauri 仅在 `cfg!(all(dev, mobile))`
  // 把 dev server 代理进自定义协议时才注入）。devCsp 的职责是：把开发期需要的放行
  // 显式写在这个字段里而不是写进生产 `csp`，一条都不得泄漏到打包产物。
  const prod = readCsp(security.csp, 'app.security.csp')
  const dev = readCsp(security.devCsp, 'app.security.devCsp')

  it('开发期策略单独声明，且与生产策略不同', () => {
    expect(dev.policy).not.toBe(prod.policy)
  })

  it('开发期只额外放行 Vite dev server 与 HMR，不放开网络出口', () => {
    const devConnect = dev.directives.get('connect-src') ?? []
    expect(devConnect).toContain('ws://localhost:5173')
    // 开发期 connect 源白盒列举：'self'（dev server 自身）、IPC、HMR。
    expect([...devConnect].sort()).toEqual(
      ["'self'", 'http://ipc.localhost', 'ipc:', 'ws://localhost:5173'].sort(),
    )

    // dev 专属放行不得出现在生产策略里。
    for (const source of dev.directives.get('script-src') ?? []) {
      if (source === "'self'" || source === "'unsafe-inline'") continue
      expect(prod.directives.get('script-src')).not.toContain(source)
    }
    expect(prod.policy).not.toContain('localhost:5173')
  })
})

describe('主窗口 capabilities 保持最小权限', () => {
  it('capabilities 只作用于配置中存在的窗口', () => {
    expect(capabilityFiles.length).toBeGreaterThan(0)
    for (const capability of capabilityFiles) {
      expect(capability.windows?.length, `${capability.identifier} 必须显式限定窗口`).toBeTruthy()
      for (const label of capability.windows ?? []) {
        expect(windowLabels, `capabilities 引用了不存在的窗口 ${label}`).toContain(label)
      }
    }
  })

  it('权限清单等于已论证的最小集', () => {
    const granted = capabilityFiles
      .flatMap((capability) => capability.permissions ?? [])
      .sort()
    expect(granted).toEqual([...ALLOWED_CAPABILITIES].sort())
  })
})

describe('生产前端资源不依赖远程内容', () => {
  it('index.html 不引用远程脚本/样式/字体', () => {
    const html = readFileSync(path.resolve(FRONTEND_ROOT, 'index.html'), 'utf8')
    const refs = [...html.matchAll(/(?:src|href)\s*=\s*["']([^"']+)["']/gi)].map(
      (match) => match[1],
    )
    for (const ref of refs) {
      expect(ref, `index.html 引用了远程资源 ${ref}`).not.toMatch(/^(?:https?:)?\/\//i)
    }
  })

  it('样式表不加载远程字体或图片', () => {
    for (const file of listFiles(SRC_ROOT, /\.css$/)) {
      const css = readFileSync(file, 'utf8')
      const relatives = path.relative(SRC_ROOT, file).split(path.sep).join('/')
      expect(css, `${relatives} 通过 @import 拉取远程样式`).not.toMatch(
        /@import\s+(?:url\()?['"]?https?:/i,
      )
      for (const match of css.matchAll(/url\(\s*['"]?([^'")]+)['"]?\s*\)/gi)) {
        expect(match[1], `${relatives} 的 url() 指向远程资源`).not.toMatch(
          /^(?:https?:)?\/\//i,
        )
      }
    }
  })
})
