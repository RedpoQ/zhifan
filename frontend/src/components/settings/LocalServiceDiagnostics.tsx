import { useCallback, useEffect, useRef, useState } from 'react'

import { getBackendStatus, type BackendStatus } from '@/lib/desktop-api'

/**
 * 设置页里的「本地服务与诊断」：只读展示 Rust `get_backend_status` 的事实。
 * 进程生命周期由 Rust 拥有，这里没有停止/重启按钮，也不轮询——只在打开设置和
 * 手动刷新时读取一次，避免设置页自己维护一份启动状态。
 */

const STATUS_LABELS: Record<BackendStatus['status'], string> = {
  running: '运行中',
  starting: '正在启动',
  stopped: '未运行',
  error: '启动失败',
}

export function LocalServiceDiagnostics() {
  const [status, setStatus] = useState<BackendStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [readFailed, setReadFailed] = useState(false)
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

    return () => {
      cancelled = true
      mountedRef.current = false
    }
  }, [])

  const logs = status?.recent_logs ?? []

  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
      <details>
        <summary className="cursor-pointer list-none text-sm font-medium text-[var(--primary-dark)]">
          本地服务与诊断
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
                服务检查：{status ? (status.healthy ? '通过' : '未通过') : '未知'}
              </p>
              <p className="mt-1">
                最近错误：{status?.last_error ?? status?.last_health_error ?? status?.message ?? '暂无'}
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                setLoading(true)
                void refresh()
              }}
              disabled={loading}
              className="rounded-2xl border border-[var(--border)] px-4 py-2 text-xs font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)] disabled:opacity-60"
            >
              {loading ? '正在刷新…' : '刷新状态'}
            </button>
          </div>

          <div>
            <p className="font-medium text-[var(--ink)]">最近日志</p>
            <div className="mt-3 max-h-56 overflow-y-auto rounded-2xl bg-gray-50 p-4">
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
              启动过程日志同时写入桌面程序所在目录的 desktop-startup.log。本地服务由桌面程序在启动时拉起，并在窗口关闭时清理。
            </p>
          </div>
        </div>
      </details>
    </section>
  )
}
