import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import {
  checkBackendHealth,
  getBackendStatus,
  getConfigStatus,
  startBackend,
  stopBackend,
  type BackendStatus,
  type ConfigState,
  type ConfigStatus,
} from '@/lib/desktop-api'

type ServiceStatus = 'stopped' | 'starting' | 'running' | 'error' | 'stopping'

interface ServiceInfo {
  status: ServiceStatus
  title: string
  message: string
}

interface LauncherPanelProps {
  onOpenApp: () => void
  onOpenSettings: () => void
  /** When true, auto-navigate to main app once backend is ready.
   *  When false (user returned to launcher), stay on launcher. */
  autoOpen: boolean
}

function wait(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function getAiStateLabel(state: ConfigState | null) {
  if (state === null) return '正在检查…'
  if (state === 'connected') return 'AI 已测试通过'
  if (state === 'failed') return 'AI 测试失败'
  if (state === 'configured') return 'AI 已配置'
  return 'AI 未配置'
}

function hasBlockingBackendError(status: BackendStatus | null) {
  return status?.status === 'error'
}

export function LauncherPanel({ onOpenApp, onOpenSettings, autoOpen }: LauncherPanelProps) {
  const [service, setService] = useState<ServiceInfo>({
    status: 'starting',
    title: '知返正在准备',
    message: '正在检查本地服务状态',
  })
  const [configStatus, setConfigStatus] = useState<ConfigStatus | null>(null)
  const [backendStatus, setBackendStatus] = useState<BackendStatus | null>(null)
  const [backendLogs, setBackendLogs] = useState<string[]>([])
  const [uiLogs, setUiLogs] = useState<string[]>([])
  const autoStartTriggeredRef = useRef(false)
  const autoOpenTriggeredRef = useRef(false)

  const isMountedRef = useRef(true)
  const isRefreshingRef = useRef(false)
  const isLoadingConfigRef = useRef(false)
  const isStartingRef = useRef(false)

  useEffect(() => {
    isMountedRef.current = true
    return () => {
      isMountedRef.current = false
    }
  }, [])

  const appendUiLog = useCallback((message: string) => {
    if (!isMountedRef.current) return
    const timestamp = new Date().toLocaleTimeString()
    setUiLogs((prev) => [`[${timestamp}] ${message}`, ...prev].slice(0, 20))
  }, [])

  const loadConfigStatus = useCallback(async (): Promise<ConfigStatus | null> => {
    if (isLoadingConfigRef.current) return null
    isLoadingConfigRef.current = true
    try {
      const status = await getConfigStatus()
      if (isMountedRef.current) {
        setConfigStatus(status)
      }
      return status
    } catch {
      // Backend may be temporarily unreachable during startup.
      // Preserve last known good configStatus; never overwrite with null.
      if (!isMountedRef.current) return null
      setConfigStatus((prev) => prev)
      appendUiLog('加载 AI 配置状态失败')
      return null
    } finally {
      isLoadingConfigRef.current = false
    }
  }, [appendUiLog])

  const refreshStatus = useCallback(async (): Promise<BackendStatus | null> => {
    if (isRefreshingRef.current) return null
    isRefreshingRef.current = true
    try {
      const status = await getBackendStatus()
      if (!isMountedRef.current) return null
      setBackendStatus(status)
      setBackendLogs(status.recent_logs)

      if (!status.running && status.status === 'error') {
        setService({
          status: 'error',
          title: '启动失败',
          message: status.message ?? '本地服务启动失败，请查看详情后重试。',
        })
      } else if (status.running) {
        setService({
          status: 'running',
          title: '知返已就绪',
          message: '本地服务已准备完成，可以进入知返。',
        })
      } else if (status.status === 'starting') {
        setService({
          status: 'starting',
          title: '知返正在准备',
          message: '正在启动本地服务，请稍候。',
        })
      } else {
        setService({
          status: 'stopped',
          title: '知返尚未启动',
          message: '需要先启动本地服务后才能进入知返。',
        })
      }

      return status
    } catch (error) {
      if (!isMountedRef.current) return null
      setService({
        status: 'error',
        title: '启动失败',
        message: error instanceof Error ? error.message : '无法读取本地服务状态',
      })
      appendUiLog('读取后端状态失败')
      return null
    } finally {
      isRefreshingRef.current = false
    }
  }, [appendUiLog])

  const tryAutoOpen = useCallback(
    async (status: BackendStatus | null, config: ConfigStatus | null) => {
      // Only auto-navigate when autoOpen is enabled (first launch).
      // When user returned to launcher manually, autoOpen is false.
      if (!autoOpen) return
      if (!status?.running || !config?.configured || autoOpenTriggeredRef.current) {
        return
      }

      const healthy = await checkBackendHealth(status.port)
      if (!healthy) {
        return
      }

      if (!isMountedRef.current) return
      autoOpenTriggeredRef.current = true
      appendUiLog('服务已就绪，正在进入知返')
      onOpenApp()
    },
    [appendUiLog, autoOpen, onOpenApp],
  )

  const handleStart = useCallback(async () => {
    if (isStartingRef.current) return null
    isStartingRef.current = true

    if (isMountedRef.current) {
      setService({
        status: 'starting',
        title: '知返正在准备',
        message: '正在启动本地服务，请稍候。',
      })
    }
    appendUiLog('正在启动本地服务')

    try {
      const result = await startBackend()
      appendUiLog(result)

      for (let attempt = 0; attempt < 15; attempt += 1) {
        await wait(1000)
        if (!isMountedRef.current) return null
        const status = await refreshStatus()
        if (status?.running) {
          appendUiLog('本地服务已就绪')
          return status
        }
        if (status?.status === 'error') {
          return status
        }
      }

      if (isMountedRef.current) {
        setService({
          status: 'error',
          title: '启动失败',
          message: '本地服务启动超时，请查看高级诊断后重试。',
        })
      }
      appendUiLog('本地服务启动超时')
      return null
    } catch (error) {
      if (isMountedRef.current) {
        setService({
          status: 'error',
          title: '启动失败',
          message: error instanceof Error ? error.message : '本地服务启动失败',
        })
      }
      appendUiLog('启动本地服务失败')
      return null
    } finally {
      isStartingRef.current = false
    }
  }, [appendUiLog, refreshStatus])

  async function handleStop() {
    if (isMountedRef.current) {
      setService({
        status: 'stopping',
        title: '知返正在停止',
        message: '正在停止本地服务，请稍候。',
      })
    }

    try {
      const result = await stopBackend()
      appendUiLog(result)
      await wait(300)
      autoOpenTriggeredRef.current = false
      autoStartTriggeredRef.current = false
      await refreshStatus()
    } catch {
      if (isMountedRef.current) {
        setService({
          status: 'error',
          title: '停止失败',
          message: '停止本地服务失败，请查看高级诊断。',
        })
      }
      appendUiLog('停止本地服务失败')
    }
  }

  async function handleEnterApp() {
    const status = await refreshStatus()
    if (!isMountedRef.current) return
    if (!status?.running) {
      setService({
        status: 'error',
        title: '启动失败',
        message: status?.message ?? '本地服务尚未就绪，请先重试启动。',
      })
      return
    }

    const healthy = await checkBackendHealth(status.port)
    if (!isMountedRef.current) return
    if (!healthy) {
      setService({
        status: 'error',
        title: '启动失败',
        message: '健康检查未通过，请查看高级诊断。',
      })
      return
    }

    autoOpenTriggeredRef.current = true
    onOpenApp()
  }

  useEffect(() => {
    let cancelled = false

    async function init() {
      const [config, status] = await Promise.all([loadConfigStatus(), refreshStatus()])
      if (cancelled || !isMountedRef.current) {
        return
      }

      // config === null means status unknown (backend not ready yet).
      // Don't treat unknown as unconfigured — just wait for polling.
      if (config === null) {
        // Leave service in its current state; polling will resolve.
        return
      }

      if (config.configured === false) {
        setService({
          status: status?.status === 'error' ? 'error' : 'stopped',
          title: '请先完成 AI 配置',
          message: '配置完成后，知返会自动准备本地服务并进入主界面。',
        })
        return
      }

      if (status?.running) {
        void tryAutoOpen(status, config)
        return
      }

      if (!autoStartTriggeredRef.current) {
        autoStartTriggeredRef.current = true
        const started = await handleStart()
        if (!cancelled && isMountedRef.current) {
          void tryAutoOpen(started, config)
        }
      }
    }

    void init()

    const timer = window.setInterval(() => {
      void refreshStatus()
      void loadConfigStatus()
    }, 2000)

    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [handleStart, loadConfigStatus, refreshStatus, tryAutoOpen])

  // Auto-open effect: only fires when autoOpen=true (via tryAutoOpen guard).
  // When user returned to launcher, this effect is a no-op.
  useEffect(() => {
    if (autoOpen && configStatus?.configured && backendStatus?.running) {
      const timer = window.setTimeout(() => {
        void tryAutoOpen(backendStatus, configStatus)
      }, 0)

      return () => window.clearTimeout(timer)
    }
  }, [autoOpen, backendStatus, configStatus, tryAutoOpen])

  const mergedLogs = useMemo(
    () => [...uiLogs, ...backendLogs.filter((log) => !uiLogs.includes(log))].slice(0, 50),
    [backendLogs, uiLogs],
  )
  const showBackendError = hasBlockingBackendError(backendStatus)

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-[var(--primary-dark)]">知返桌面版</p>
            <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">{service.title}</h1>
            <p className="mt-3 max-w-2xl text-sm leading-7 text-[var(--secondary)]">
              {service.message}
            </p>
          </div>
          <div className="rounded-3xl bg-[var(--surface-soft)] px-4 py-3 text-right">
            <p className="text-xs text-[var(--secondary)]">AI 状态</p>
            <p className="mt-1 text-sm font-semibold text-[var(--ink)]">
              {getAiStateLabel(configStatus?.state ?? null)}
            </p>
          </div>
        </div>

        <div className="mt-6 flex flex-wrap gap-3">
          {showBackendError ? (
            <>
              <button
                type="button"
                onClick={() => {
                  autoOpenTriggeredRef.current = false
                  autoStartTriggeredRef.current = true
                  void handleStart()
                }}
                className="rounded-2xl bg-[var(--primary)] px-6 py-3 text-sm font-medium text-white transition-all hover:bg-[var(--primary-dark)]"
              >
                重试启动
              </button>
              <button
                type="button"
                onClick={onOpenSettings}
                className="rounded-2xl border border-[var(--border)] px-6 py-3 text-sm font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)]"
              >
                调整 AI 配置
              </button>
            </>
          ) : configStatus === null ? (
            <button
              type="button"
              disabled
              className="rounded-2xl bg-gray-200 px-6 py-3 text-sm font-medium text-gray-500"
            >
              正在检查配置…
            </button>
          ) : configStatus.configured === false ? (
            <button
              type="button"
              onClick={onOpenSettings}
              className="rounded-2xl bg-[var(--primary)] px-6 py-3 text-sm font-medium text-white transition-all hover:bg-[var(--primary-dark)]"
            >
              配置 AI
            </button>
          ) : service.status === 'running' ? (
            <>
              <button
                type="button"
                onClick={handleEnterApp}
                className="rounded-2xl bg-[var(--primary)] px-6 py-3 text-sm font-medium text-white transition-all hover:bg-[var(--primary-dark)]"
              >
                进入知返
              </button>
              <button
                type="button"
                onClick={onOpenSettings}
                className="rounded-2xl border border-[var(--border)] px-6 py-3 text-sm font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)]"
              >
                调整 AI 配置
              </button>
              <button
                type="button"
                onClick={handleStop}
                className="rounded-2xl border border-[var(--border)] px-6 py-3 text-sm font-medium text-[var(--ink)] transition-all hover:border-red-400 hover:text-red-600"
              >
                停止本地服务
              </button>
            </>
          ) : service.status === 'starting' || service.status === 'stopping' ? (
            <button
              type="button"
              disabled
              className="rounded-2xl bg-gray-200 px-6 py-3 text-sm font-medium text-gray-500"
            >
              {service.status === 'starting' ? '正在准备中...' : '正在停止中...'}
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={() => {
                  autoOpenTriggeredRef.current = false
                  autoStartTriggeredRef.current = true
                  void handleStart()
                }}
                className="rounded-2xl bg-[var(--primary)] px-6 py-3 text-sm font-medium text-white transition-all hover:bg-[var(--primary-dark)]"
              >
                重试启动
              </button>
              <button
                type="button"
                onClick={onOpenSettings}
                className="rounded-2xl border border-[var(--border)] px-6 py-3 text-sm font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)]"
              >
                调整 AI 配置
              </button>
            </>
          )}
        </div>
      </section>

      <section className="grid gap-4 sm:grid-cols-2">
        <article className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
          <p className="text-sm font-medium text-[var(--primary-dark)]">AI 配置</p>
          <p className="mt-3 text-lg font-semibold text-[var(--ink)]">
            {getAiStateLabel(configStatus?.state ?? null)}
          </p>
          <p className="mt-2 text-sm text-[var(--secondary)]">
            {configStatus === null
              ? '正在检查配置状态…'
              : configStatus.configured
                ? `${configStatus.provider === 'deepseek' ? 'DeepSeek' : 'MiMo'} / ${configStatus.model}`
                : '请先选择服务商并填写 API Key。'}
          </p>
          {configStatus?.last_test_message && (
            <p className="mt-2 text-sm text-[var(--secondary)]">{configStatus.last_test_message}</p>
          )}
        </article>

        <article className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
          <p className="text-sm font-medium text-[var(--primary-dark)]">知返状态</p>
          <p className="mt-3 text-lg font-semibold text-[var(--ink)]">{service.title}</p>
          <p className="mt-2 text-sm text-[var(--secondary)]">{service.message}</p>
        </article>
      </section>

      <details className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
        <summary className="cursor-pointer list-none text-sm font-medium text-[var(--primary-dark)]">
          高级诊断
        </summary>
        <div className="mt-4 space-y-4 text-sm text-[var(--secondary)]">
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <p className="font-medium text-[var(--ink)]">后端服务状态</p>
              <p className="mt-1">状态：{backendStatus?.status ?? 'unknown'}</p>
              <p className="mt-1">端口：{backendStatus?.port ?? 8010}</p>
              <p className="mt-1">health：{backendStatus?.healthy ? '通过' : '未通过'}</p>
            </div>
            <div>
              <p className="font-medium text-[var(--ink)]">运行上下文</p>
              <p className="mt-1">命令：{backendStatus?.command ?? '暂无'}</p>
              <p className="mt-1">cwd：{backendStatus?.cwd ?? '暂无'}</p>
              <p className="mt-1">
                最近错误：{backendStatus?.last_error ?? backendStatus?.last_health_error ?? backendStatus?.message ?? '暂无'}
              </p>
            </div>
          </div>

          <div>
            <p className="font-medium text-[var(--ink)]">最近日志</p>
            <div className="mt-3 max-h-56 overflow-y-auto rounded-2xl bg-gray-50 p-4">
              {mergedLogs.length > 0 ? (
                <div className="space-y-1 font-mono text-xs text-[var(--secondary)]">
                  {mergedLogs.map((log, index) => (
                    <p key={index}>{log}</p>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-[var(--secondary)]">暂无日志</p>
              )}
            </div>
          </div>
        </div>
      </details>
    </div>
  )
}
