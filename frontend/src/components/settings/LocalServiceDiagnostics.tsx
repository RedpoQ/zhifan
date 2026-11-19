import { useCallback, useEffect, useRef, useState } from 'react'

import {
  clearDiagnosticLogs,
  getBackendStatus,
  getDiagnosticLogInfo,
  type BackendStatus,
  type DiagnosticLogInfo,
} from '@/lib/desktop-api'

/**
 * 设置页里的「本地服务状态与日志」：只读展示 Rust `get_backend_status` 的事实。
 * 进程生命周期由 Rust 拥有，这里没有停止/重启按钮，也不轮询——只在打开设置和
 * 手动刷新时读取一次，避免设置页自己维护一份启动状态。
 *
 * 诊断日志分两层，这里如实展示两层的差别：
 * 1. `recent_logs`：Rust 内存环形缓冲（最近 200 行），含后端 stdout/stderr 原文，
 *    可能带本机路径，只在本机 UI 展示，不写盘；
 * 2. 磁盘诊断日志：由 Rust 写入 Tauri 应用日志目录，只记录固定事件代码（+ 计数/
 *    布尔字段），有界轮转，可在这里查看路径并清除。
 *
 * 它不再自带卡片（UX 审计 F12）：整张卡只装一行 `<details>` 摘要时，卡片只是
 * 多出来的一层边框。分区标题与说明由 `SettingsPage` 拥有，这里只负责摘要与内容。
 */

const STATUS_LABELS: Record<BackendStatus['status'], string> = {
  running: '运行中',
  starting: '正在启动',
  stopped: '未运行',
  error: '启动失败',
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
  const [logInfoLoaded, setLogInfoLoaded] = useState(false)
  const [logInfoFailed, setLogInfoFailed] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [clearMessage, setClearMessage] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const readingRef = useRef(false)

  const refresh = useCallback(async () => {
    if (readingRef.current) return
    readingRef.current = true
    try {
      const next = await getBackendStatus()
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
    getBackendStatus()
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

    return () => {
      cancelled = true
      mountedRef.current = false
    }
  }, [])

  const handleClearLogs = useCallback(() => {
    if (clearing) return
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

  return (
    <details open className="border-t border-[var(--border)] pt-3">
      <summary className="-my-1.5 inline-flex min-h-6 cursor-pointer items-center py-1.5 list-none text-sm font-medium text-[var(--primary-dark)]">
        本地服务状态与日志
      </summary>
      <div className="mt-4 space-y-4 text-sm text-[var(--secondary)]">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="font-medium text-[var(--ink)]">本地服务</p>
            <p className="mt-1">
              状态：
              {readFailed
                ? '无法读取'
                : loading && !status
                  ? '正在读取…'
                  : status
                    ? STATUS_LABELS[status.status]
                    : '未知'}
            </p>
            <p className="mt-1">
              运行模式：
              {status
                ? status.controlled_by_desktop
                  ? '桌面端托管（Tauri IPC）'
                  : `浏览器调试（http://127.0.0.1:${status.port}）`
                : '检测中'}
            </p>
            <p className="mt-1">
              服务检查：{status ? (status.healthy ? '通过' : '未通过') : '未知'}
            </p>
            <p className="mt-1">
              最近错误：{status?.last_error ?? status?.last_health_error ?? status?.message ?? '暂无'}
            </p>
            {status && !status.healthy && !status.controlled_by_desktop ? (
              <p className="mt-2 rounded-control border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-2 text-xs text-[var(--secondary)]">
                当前未检测到本地后端（127.0.0.1:{status.port}）。若在浏览器单独预览前端，请先启动本地后端服务；在桌面端运行时应用会自动拉起本地服务。
              </p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={() => {
              setLoading(true)
              void refresh()
            }}
            disabled={loading}
            className="rounded-control border border-[var(--border)] px-4 py-2 text-xs font-medium text-[var(--ink)] transition-colors hover:border-[var(--primary)] disabled:opacity-60"
          >
            {loading ? '正在刷新…' : '刷新状态'}
          </button>
        </div>

        <div>
          <p className="font-medium text-[var(--ink)]">最近日志</p>
          <div className="mt-3 max-h-56 overflow-y-auto rounded-card bg-[var(--surface-soft)] p-4">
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
          <p className="mt-3 text-xs leading-6 text-[var(--secondary)]">
            以上是桌面程序内存里的最近 200 行运行日志，不写入磁盘，也不会自动上传。它包含本地服务原始输出，可能带本机路径；分享截图或文本前请自行检查。
          </p>
        </div>

        <div className="flex flex-wrap items-start justify-between gap-3 border-t border-[var(--border)] pt-3">
          <div className="min-w-0">
            <p className="font-medium text-[var(--ink)]">诊断日志文件</p>
            <p className="mt-1 break-all font-mono text-xs text-[var(--secondary)]">
              {logInfo
                ? logInfo.directory
                : logInfoFailed
                  ? '无法读取日志目录'
                  : logInfoLoaded
                    ? '当前为浏览器调试模式，无桌面端本地日志目录'
                    : '正在读取…'}
            </p>
            {logInfo ? (
              <p className="mt-1 text-xs leading-6">
                当前保留 {logInfo.files.length} 个文件，共 {formatBytes(logInfo.total_bytes)}；
                上限 {formatBytes(logInfo.max_total_bytes)}（单文件 {formatBytes(logInfo.max_file_bytes)}，
                最多 {logInfo.max_rotated_files} 个归档）。只记录固定事件代码与计数/布尔字段，
                不写入错误原文、路径、请求头或凭据。
              </p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={handleClearLogs}
            disabled={clearing || !logInfo}
            className="rounded-control border border-[var(--border)] px-4 py-2 text-xs font-medium text-[var(--ink)] transition-colors hover:border-[var(--primary)] disabled:opacity-60"
          >
            {clearing ? '正在清除…' : '清除诊断日志'}
          </button>
        </div>
        {clearMessage ? <p className="text-xs leading-6">{clearMessage}</p> : null}
      </div>
    </details>
  )
}
