/// <reference types="vite/client" />

declare const __ZHIFAN_VERSION__: string
declare const __ZHIFAN_CHANNEL__: string
declare const __ZHIFAN_DISPLAY_VERSION__: string

interface Window {
  __TAURI__?: {
    invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>
    // Add other Tauri APIs as needed
  }
}
