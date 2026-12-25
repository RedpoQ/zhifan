/**
 * 开发模式的外部后端。
 *
 * 日常开发时后端跑在 WSL（`uvicorn --reload`，改 Python 立即生效），Tauri 窗口
 * 跑在 Windows。窗口内默认走 IPC 连接 Rust 自己拉起的子进程，那样等于把开发
 * 后端和窗口生命周期绑在一起：改一行 Python 要重启应用，改构建产物要重新打包。
 *
 * 设置 `VITE_DEV_BACKEND_URL`（例如 `http://127.0.0.1:8010`）后，窗口改用 HTTP
 * 直连那个后端：React 走 Vite HMR，Python 走 uvicorn 自动重载，两条都不用重新
 * 构建 sidecar，也不用重新打包。未设置时一律保持原行为（正式包 = IPC）。
 */

const RAW = import.meta.env.VITE_DEV_BACKEND_URL

/** 去掉结尾斜杠的空串表示"未启用开发后端"。 */
export const DEV_BACKEND_ORIGIN = (RAW ?? '').trim().replace(/\/+$/, '')

/** 是否使用外部开发后端。正式构建里不会设置该变量。 */
export const usesDevBackend = DEV_BACKEND_ORIGIN !== ''

/** 开发后端的端口，供 `checkBackendHealth` 之类的按端口探测复用。 */
export function devBackendPort(fallback = 8010): number {
  if (!usesDevBackend) return fallback
  try {
    const url = new URL(DEV_BACKEND_ORIGIN)
    return url.port ? Number(url.port) : url.protocol === 'https:' ? 443 : 80
  } catch {
    return fallback
  }
}
