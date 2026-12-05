import { readFileSync } from 'node:fs'
import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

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

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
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
    port: 5173,
    strictPort: true,
    // 桌面热开发时窗口跟 Vite 同源说话（localhost:5173），由这里转发到开发后端。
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
