import { readFileSync } from 'node:fs'
import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig, type Plugin } from 'vite'

interface VersionManifest {
  version: string
  channel: string
  displayVersion: string
}

function loadVersionManifest(): VersionManifest {
  const manifestPath = path.resolve(__dirname, '../VERSION.json')
  let manifest: unknown

  try {
    manifest = JSON.parse(readFileSync(manifestPath, 'utf-8'))
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    throw new Error(`Failed to load VERSION.json: ${message}`, { cause: error })
  }

  if (typeof manifest !== 'object' || manifest === null) {
    throw new Error('VERSION.json root must be an object')
  }

  for (const field of ['version', 'channel', 'displayVersion'] as const) {
    if (typeof Reflect.get(manifest, field) !== 'string' || Reflect.get(manifest, field) === '') {
      throw new Error(`VERSION.json missing field: ${field}`)
    }
  }

  return manifest as VersionManifest
}

const versionManifest = loadVersionManifest()

/**
 * 发布产物的窗口级 CSP。
 *
 * 用户裁决（#658，2026-12-09）：MyGo 宿主没有窗口级 CSP 载体（既没有响应头可写，
 * 也没有 webview 配置项），页面自己能给的唯一一种就是 `<meta http-equiv>`。所以这
 * 条策略是**页面自己的最小防护**，不是宿主保证；`frame-ancestors` / `report-uri`
 * 这类 meta 表达不了的指令不在这里，也不需要的原因见 `docs/KNOWN_LIMITATIONS.md`。
 *
 * 每条指令都对应本应用真实要做的事：
 * - `script-src 'self'`：所有脚本都是同源打包产物，没有 inline/远程脚本，也不 eval；
 * - `style-src` 要 `'unsafe-inline'`：Tailwind 与组件把宽度、颜色写成行内 `style`；
 * - `img-src data:`：图标与占位图以内联 data URL 出现；
 * - `object-src 'none'` / `base-uri 'self'` / `form-action 'self'`：关掉插件、外链 base
 *   与跨源表单提交这三个入口；
 * - 未列出的 `connect-src`/`font-src` 落到 `default-src 'self'`：正式壳的业务请求
 *   走宿主绑定（`window.mygo`），不经 `fetch`，字体是同源文件。
 */
const PRODUCTION_CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join('; ')

/**
 * 只在 `vite build` 的产物里插入 CSP meta，dev server 一个字节都不注入。
 *
 * `apply: 'build'` 是这条边界的执行者：开发服务器要用 inline 引导脚本与 WebSocket
 * 做 HMR，同一条策略会先打断开发环境本身（真窗口里验证过注入被拦的路径见
 * `desktop/scripts/smoke-windows.ps1` 的 `-Mode dev` / `-Mode release` 对照）。
 *
 * `injectTo: 'head-prepend'`：策略必须先于它要管的资源出现，后面的脚本/样式才在
 * 约束内；插在 head 末尾的话，已解析的资源不再受它管。
 */
function productionCspPlugin(): Plugin {
  return {
    name: 'zhifan-production-csp',
    apply: 'build',
    transformIndexHtml: () => [
      {
        tag: 'meta',
        attrs: { 'http-equiv': 'Content-Security-Policy', content: PRODUCTION_CSP },
        injectTo: 'head-prepend',
      },
    ],
  }
}

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss(), productionCspPlugin()],
  define: {
    __ZHIFAN_VERSION__: JSON.stringify(versionManifest.version),
    __ZHIFAN_CHANNEL__: JSON.stringify(versionManifest.channel),
    __ZHIFAN_DISPLAY_VERSION__: JSON.stringify(versionManifest.displayVersion),
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'vendor-react',
              test: /node_modules\/(react|react-dom|react-router|react-router-dom|scheduler)\//,
              priority: 20,
            },
            {
              name: 'vendor-icons',
              test: /node_modules\/lucide-react\//,
              priority: 15,
            },
          ],
        },
      },
    },
  },
  server: {
    // 桌面宿主按 `desktop/mygo.json` 的 devUrl 探测 `http://127.0.0.1:5173`，固定绑定 IPv4 回环，
    // 避免 `localhost` 在部分 Linux 上先解析到 `::1` 而让 MyGo 的 30s 探测超时。
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    // 桌面热开发时窗口跟 Vite 同源说话（127.0.0.1:5173），由这里转发到开发后端。
    // 走代理而不用直连，是为了让 devCsp 保持 ``connect-src 'self'``：开发期不放开网络出口。
    proxy: {
      '/api': 'http://127.0.0.1:8010',
      '/health': 'http://127.0.0.1:8010',
    },
  },
  // Tauri expects a fixed port, fail if port is not available
  clearScreen: false,
  // Env variables starting with TAURI_ are exposed to the client
  envPrefix: ['VITE_', 'TAURI_'],
})
