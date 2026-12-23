import { useCallback, useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { SUBSECTION_TITLE } from '@/components/ui/typography'
import {
  clearDiagnosticLogs,
  getBackendStatus,
  getDiagnosticLogInfo,
  isDesktopMode,
  type BackendStatus,
  type DiagnosticLogInfo,
} from '@/lib/desktop-api'
import { API_BASE_URL, getTransport } from '@/lib/transport'

/**
 * 设置页里的「本地服务状态与日志」：
 * - 桌面端（Tauri）只读展示 Rust `get_backend_status` 的事实与有界磁盘日志；
 * - 网页端 / 非默认端口开发预览下，经统一 Transport 探测当前 `API_BASE_URL` 的 `/health`，
 *   不向写死的 8010 端口发无效请求，避免误报「未运行」。
 *
 * 进程生命周期由桌面端/外部启动命令拥有，这里没有停止/重启按钮，也不轮询——只在打开设置和
 * 手动刷新时读取一次。
 */

const STATUS_LABELS: Record<BackendStatus['status'], string> = {
  running: '运行中',
  starting: '正在启动',
  stopped: '未连接',
  error: '启动失败',
}

function resolveCurrentOrigin(): { origin: string; port: number } {
  try {
    const base = typeof window !== 'undefined' ? window.location.href : 'http://127.0.0.1'
    const parsed = new URL(API_BASE_URL, base)
    const port = parsed.port
      ? Number(parsed.port)
      : parsed.protocol === 'https:'
        ? 443
        : 80
    return { origin: parsed.origin, port: Number.isFinite(port) ? port : 0 }
  } catch {
    return { origin: API_BASE_URL, port: 0 }
  }
}

async function readWebBackendStatus(): Promise<BackendStatus> {
  const { origin, port } = resolveCurrentOrigin()
  try {
    const response = await getTransport().send({
      method: 'GET',
      path: '/health',
      timeoutMs: 2000,
    })
    const healthy = response.status >= 200 && response.status < 300
    return {
      running: healthy,
      healthy,
      has_child: false,
      controlled_by_desktop: false,
      port,
      port_in_use: healthy,
      status: healthy ? 'running' : 'stopped',
      message: healthy ? '本地服务连接正常' : `服务检查返回异常状态（${response.status}）`,
      recent_logs: [],
      last_error: null,
      last_health_error: healthy ? null : `服务返回状态码 ${response.status}`,
      last_exit_code: null,
      command: null,
      cwd: null,
    }
  } catch {
    return {
      running: false,
      healthy: false,
      has_child: false,
      controlled_by_desktop: false,
      port,
      port_in_use: false,
      status: 'stopped',
      message: '未连接到本地服务',
      recent_logs: [],
      last_error: null,
      last_health_error: `无法连接当前服务地址（${origin}）`,
      last_exit_code: null,
      command: null,
      cwd: null,
    }
  }
}

function readCurrentBackendStatus(): Promise<BackendStatus> {
  return isDesktopMode() ? getBackendStatus() : readWebBackendStatus()
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '未知'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function LocalServiceDiagnostics() {
  const [status, setStatus] = useState<BackendStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [readFailed, setReadFailed] = useState(false)
  const [logInfo, setLogInfo] = useState<DiagnosticLogInfo | null>(null)
  const [logInfoLoaded, setLogInfoLoaded] = useState(!isDesktopMode())
  const [logInfoFailed, setLogInfoFailed] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [clearMessage, setClearMessage] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const readingRef = useRef(false)

  const refresh = useCallback(async () => {
    if (readingRef.current) return
    readingRef.current = true
    try {
      const next = await readCurrentBackendStatus()
      if (!mountedRef.current) return
      setStatus(next)
      setReadFailed(false)
    } catch {
      if (!mountedRef.current) return
      setReadFailed(true)
    } finally {
      readingRef.current = false
      if (mountedRef.current) setLoading(false)
    }
  }, [])

  const refreshLogInfo = useCallback(async () => {
    if (!isDesktopMode()) return
    try {
      const next = await getDiagnosticLogInfo()
      if (!mountedRef.current) return
      setLogInfo(next)
      setLogInfoFailed(false)
    } catch {
      if (!mountedRef.current) return
      setLogInfoFailed(true)
    } finally {
      if (mountedRef.current) setLogInfoLoaded(true)
    }
  }, [])

  useEffect(() => {
    mountedRef.current = true
    let cancelled = false
    // 初始只读一次；用 promise 回调更新状态，避免在 effect 体内同步 setState。
    readCurrentBackendStatus()
      .then((next) => {
        if (cancelled) return
        setStatus(next)
        setReadFailed(false)
      })
      .catch(() => {
        if (cancelled) return
        setReadFailed(true)
      })
      .finally(() => {
        if (cancelled) return
        setLoading(false)
      })

    if (isDesktopMode()) {
      getDiagnosticLogInfo()
        .then((next) => {
          if (cancelled) return
          setLogInfo(next)
          setLogInfoFailed(false)
        })
        .catch(() => {
          if (cancelled) return
          setLogInfoFailed(true)
        })
        .finally(() => {
          if (cancelled) return
          setLogInfoLoaded(true)
        })
    }

    return () => {
      cancelled = true
      mountedRef.current = false
    }
  }, [])

  const handleClearLogs = useCallback(() => {
    if (clearing || !isDesktopMode()) return
    setClearing(true)
    setClearMessage(null)
    clearDiagnosticLogs()
      .then(async (removed) => {
        await refreshLogInfo()
        if (!mountedRef.current) return
        setClearMessage(removed > 0 ? `已清除 ${removed} 个日志文件` : '没有可清除的日志文件')
      })
      .catch(() => {
        if (!mountedRef.current) return
        setClearMessage('清除失败，可手动删除上述目录中的日志文件')
      })
      .finally(() => {
        if (mountedRef.current) setClearing(false)
      })
  }, [clearing, refreshLogInfo])

  const logs = status?.recent_logs ?? []
  const currentOrigin = resolveCurrentOrigin().origin
  const statusLabel = readFailed
    ? '无法读取'
    : loading && !status
      ? '正在读取…'
      : status
        ? STATUS_LABELS[status.status]
        : '未知'

  const statusTone =
    !readFailed && status?.status === 'running' && status.healthy
      ? { background: 'var(--success-bg)', color: 'var(--success-text)' }
      : readFailed || status?.status === 'error' || (status && !status.healthy)
        ? { background: 'var(--warning-bg)', color: 'var(--warning-text)' }
        : { background: 'var(--surface-soft)', color: 'var(--secondary)' }

  const issueText = status?.last_error ?? status?.last_health_error ?? (status && !status.healthy ? status.message : null)

  return (
    <section
      aria-label="本地服务状态"
      data-testid="local-service-diagnostics"
      className={`${SURFACE_SECTION} space-y-4 p-6`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className={SUBSECTION_TITLE}>本地服务状态</h2>
            <span
              data-testid="local-service-status-badge"
              className="rounded-control px-2 py-1 text-xs font-medium"
              style={statusTone}
            >
              {statusLabel}
            </span>
          </div>
          <p className="text-sm leading-relaxed text-[var(--secondary)]">
            {status?.healthy
              ? '本地服务连接正常，资料解析、笔记保存与复习功能均可使用。'
              : status && !status.healthy
                ? status.controlled_by_desktop
                  ? '本地服务暂未就绪，可尝试点击右侧「刷新状态」重新检查。'
                  : '当前未连接到本地服务，请确认后端服务已启动后再刷新状态。'
                : '正在检查本地服务状态…'}
          </p>
        </div>

        <Button
          type="button"
          variant="secondary"
          onClick={() => {
            setLoading(true)
            void refresh()
          }}
          disabled={loading}
        >
          {loading ? '正在刷新…' : '刷新状态'}
        </Button>
      </div>

      <dl className="grid gap-3 border-t border-[var(--border-soft)] pt-3 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-xs text-[var(--muted)]">运行环境</dt>
          <dd className="mt-1 font-medium text-[var(--ink)]">
            {status
              ? status.controlled_by_desktop
                ? '桌面端托管'
                : '网页模式'
              : '检测中'}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-[var(--muted)]">连接检查</dt>
          <dd className="mt-1 font-medium text-[var(--ink)]">
            {status ? (status.healthy ? '正常' : '未连接') : '检测中'}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-[var(--muted)]">异常提示</dt>
          <dd className="mt-1 break-words text-[var(--secondary)]">
            {issueText ?? '未发现异常'}
          </dd>
        </div>
      </dl>

      <details className="border-t border-[var(--border-soft)] pt-3">
        <summary className="cursor-pointer text-sm font-medium text-[var(--secondary)] hover:text-[var(--ink)]">
          查看技术详情与诊断日志
        </summary>
        <div className="mt-4 space-y-4 text-sm text-[var(--secondary)]">
          <div>
            <p className="font-medium text-[var(--ink)]">服务连接地址</p>
            <p className="mt-1 break-all font-mono text-xs text-[var(--secondary)]">
              {status?.controlled_by_desktop ? '桌面应用内置通道' : currentOrigin}
            </p>
          </div>

          <div>
            <p className="font-medium text-[var(--ink)]">最近运行日志</p>
            <div className={`${SURFACE_BLOCK} mt-2 max-h-56 overflow-y-auto p-4`}>
              {logs.length > 0 ? (
                <div className="space-y-1 font-mono text-xs text-[var(--secondary)]">
                  {logs.slice(0, 50).map((log, index) => (
                    <p key={index}>{log}</p>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-[var(--secondary)]">暂无日志</p>
              )}
            </div>
            <p className="mt-2 text-xs leading-6 text-[var(--secondary)]">
              以上是程序内存里的最近 200 行运行日志，不写入磁盘，也不会自动上传。日志可能包含本机路径，分享前请自行检查。
            </p>
          </div>

          <div className="flex flex-wrap items-start justify-between gap-3 border-t border-[var(--border-soft)] pt-3">
            <div className="min-w-0 flex-1">
              <p className="font-medium text-[var(--ink)]">诊断日志文件</p>
              <p className="mt-1 break-all font-mono text-xs text-[var(--secondary)]">
                {logInfo
                  ? logInfo.directory
                  : logInfoFailed
                    ? '无法读取日志目录'
                    : logInfoLoaded
                      ? '网页模式下不生成桌面端本地诊断日志文件'
                      : '正在读取…'}
              </p>
              {logInfo ? (
                <p className="mt-1 text-xs leading-6">
                  当前保留 {logInfo.files.length} 个文件，共 {formatBytes(logInfo.total_bytes)}；
                  上限 {formatBytes(logInfo.max_total_bytes)}（单文件 {formatBytes(logInfo.max_file_bytes)}，
                  最多 {logInfo.max_rotated_files} 个归档）。仅记录固定事件代码与计数，不写入路径、请求头或密钥。
                </p>
              ) : null}
            </div>
            {isDesktopMode() ? (
              <Button
                type="button"
                variant="secondary"
                onClick={handleClearLogs}
                disabled={clearing || !logInfo}
              >
                {clearing ? '正在清除…' : '清除诊断日志'}
              </Button>
            ) : null}
          </div>
          {clearMessage ? <p className="text-xs leading-6">{clearMessage}</p> : null}
        </div>
      </details>
    </section>
  )
}
