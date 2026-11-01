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

/**
 * 用户可见的启动阶段。进程、端口、探测结果等实现细节只出现在「高级诊断」。
 * stopped / stopping 不属于启动流程，只用于用户主动停止本地服务后的状态。
 */
type LauncherStatus = 'preparing' | 'slow' | 'ready' | 'failed' | 'stopped' | 'stopping'

/** 启动失败的可执行原因；原始错误仍保留在诊断层。 */
type LauncherFailureReason = 'port-conflict' | 'backend-unavailable' | 'incompatible-service'

interface ServiceInfo {
  status: LauncherStatus
  title: string
  message: string
  /** 失败后「重试」应对应的动作；只有 failed 状态使用。 */
  action?: 'start' | 'stop'
}

/**
 * 慢启动提示阈值。
 *
 * 依据：本机 Windows 上用新建的 backend/.venv（Python 3.12.0，FastAPI 0.162.0，
 * uvicorn 0.54.0）冷启动（进程创建 → `GET /health` 返回成功）实测 3 次：
 * 3.30s（venv 首次运行，含磁盘/杀毒扫描）/ 1.09s / 1.09s，未加 `--reload`。
 * Tauri 窗口先于后端进程显示，首屏到就绪还会多出窗口显示与首轮轮询的约 1-2s。
 * 取 8s（约为首次冷启动实测值的 2.4 倍）作为阈值：正常冷/热启动不会闪现 slow
 * 提示，明显更慢时才如实告知用户仍在准备，不伪造进度。
 */
export const SLOW_THRESHOLD_MS = 8000
/** 超过该时长仍未就绪则判为失败；约为首次冷启动实测值的 4.5 倍，避免误报。 */
export const START_TIMEOUT_MS = 15000
const POLL_INTERVAL_MS = 2000

const PREPARING_INFO: ServiceInfo = {
  status: 'preparing',
  title: '正在打开知返…',
  message: '正在准备本地学习空间，请稍候。',
}

const SLOW_INFO: ServiceInfo = {
  status: 'slow',
  title: '仍在准备本地服务',
  message: '本地服务还在准备中，首次启动或系统繁忙时会久一些，请稍候。你可以查看诊断了解进度。',
}

const READY_INFO: ServiceInfo = {
  status: 'ready',
  title: '知返已就绪',
  message: '本地服务已准备完成，可以进入基础模式；AI 是可选增强功能。',
}

const STOPPED_INFO: ServiceInfo = {
  status: 'stopped',
  title: '知返尚未启动',
  message: '本地服务已停止。需要时可以重新启动。',
}

const START_TIMEOUT_MESSAGE = '本地服务启动时间超过预期。请重试；如果仍然失败，可以查看诊断了解原因。'

const FAILURE_MESSAGES: Record<LauncherFailureReason, string> = {
  'port-conflict': '本地服务的端口被其他程序占用，知返无法启动。关闭占用该端口的程序后重试。',
  'backend-unavailable': '知返的本地服务没有成功启动。请重试；如果仍然失败，可以查看诊断了解原因。',
  'incompatible-service': '该端口上已有服务在响应，但不是健康的知返本地服务。关闭它后再重试。',
}

function failureInfo(
  reason: LauncherFailureReason,
  message = FAILURE_MESSAGES[reason],
  title = '启动失败',
  action: 'start' | 'stop' = 'start',
): ServiceInfo {
  return { status: 'failed', title, message, action }
}

/**
 * 只依据后端状态合同里的字段归类失败原因，原始错误文本留给诊断层：
 * - 健康探测收到响应但校验失败：端口上响应的不是健康的知返服务；
 * - 错误信息表明端口被占用：端口冲突；
 * - 其余（进程无法创建、已退出、状态读取失败、超时）：后端无法启动。
 *
 * last_health_error 的实际文本来自合并后的 lib.rs validate_backend_health_response：
 * 非 2xx、坏 JSON、缺字段、status 非 ok、service 不匹配。旧实现的
 * "returned non-success status" 也一并识别。
 */
const INCOMPATIBLE_HEALTH_ERROR =
  /returned non-success status|health endpoint returned HTTP|health endpoint returned invalid JSON|health endpoint reported status|health endpoint identified service|health JSON is missing string field/i

function classifyFailure(status: BackendStatus | null): LauncherFailureReason {
  if (!status) return 'backend-unavailable'
  if (status.last_health_error && INCOMPATIBLE_HEALTH_ERROR.test(status.last_health_error)) {
    return 'incompatible-service'
  }
  const errorText = [status.last_error, status.message].filter(Boolean).join(' ')
  if (/already in use|10048|eaddrinuse/i.test(errorText) || /端口.*占用/.test(errorText)) {
    return 'port-conflict'
  }
  return 'backend-unavailable'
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

export function LauncherPanel({ onOpenApp, onOpenSettings, autoOpen }: LauncherPanelProps) {
  const [service, setService] = useState<ServiceInfo>(PREPARING_INFO)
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
  const backendRunningRef = useRef(false)
  // 本次启动（首屏自动启动或用户重试）的开始时间，用于 slow 阈值判断。
  // 挂载后在 effect 中取当前时间，避免在渲染期间调用 Date.now()。
  const preparingSinceRef = useRef(0)
  // 是否已尝试过启动：区分「等待自动启动」与「用户主动停止」两种 stopped。
  const hasAttemptedStartRef = useRef(false)
  // 本次启动是否已判超时：超时后继续轮询到 starting 时不把失败提示冲掉。
  const startTimedOutRef = useRef(false)
  const diagnosticsRef = useRef<HTMLDetailsElement>(null)

  const revealDiagnostics = useCallback(() => {
    const details = diagnosticsRef.current
    if (!details) return
    details.open = true
    details.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [])

  useEffect(() => {
    isMountedRef.current = true
    // Must run before the slow-hint timer effect below, which reads this value.
    preparingSinceRef.current = Date.now()
    return () => {
      isMountedRef.current = false
    }
  }, [])

  const appendUiLog = useCallback((message: string) => {
    if (!isMountedRef.current) return
    const timestamp = new Date().toLocaleTimeString()
    setUiLogs((prev) => [`[${timestamp}] ${message}`, ...prev].slice(0, 20))
  }, [])

  const showPreparingOrSlow = useCallback(() => {
    if (!isMountedRef.current) return
    const elapsed = Date.now() - preparingSinceRef.current
    setService(elapsed >= SLOW_THRESHOLD_MS ? SLOW_INFO : PREPARING_INFO)
  }, [])

  // 后端仍在准备时，到点把 preparing 切换为 slow；只有准备中才计时。
  useEffect(() => {
    if (service.status !== 'preparing') return

    const toSlow = () => {
      setService((prev) => (prev.status === 'preparing' ? SLOW_INFO : prev))
    }
    const remaining = SLOW_THRESHOLD_MS - (Date.now() - preparingSinceRef.current)
    if (remaining <= 0) {
      toSlow()
      return
    }

    const timer = window.setTimeout(toSlow, remaining)
    return () => window.clearTimeout(timer)
  }, [service.status])

  // 超时兜底：无论后端由前端重试还是 Tauri 启动，长时间未就绪都转为可重试的失败，
  // 避免 slow 提示无限停留、用户没有恢复入口。
  useEffect(() => {
    if (service.status !== 'preparing' && service.status !== 'slow') return

    const failForTimeout = () => {
      startTimedOutRef.current = true
      setService(failureInfo('backend-unavailable', START_TIMEOUT_MESSAGE))
    }
    const remaining = START_TIMEOUT_MS - (Date.now() - preparingSinceRef.current)
    if (remaining <= 0) {
      failForTimeout()
      return
    }

    const timer = window.setTimeout(failForTimeout, remaining)
    return () => window.clearTimeout(timer)
  }, [service.status])

  const loadConfigStatus = useCallback(async (): Promise<ConfigStatus | null> => {
    // The desktop window can appear before the backend starts listening, so
    // skip the request entirely until getBackendStatus() reports running.
    if (!backendRunningRef.current) return null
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
      backendRunningRef.current = status.running
      setBackendStatus(status)
      setBackendLogs(status.recent_logs)

      if (!status.running && status.status === 'error') {
        setService(failureInfo(classifyFailure(status)))
      } else if (status.running) {
        setService(READY_INFO)
      } else if (status.status === 'starting') {
        // 已判超时就保持失败提示，直到用户重试或后端真的就绪。
        if (!startTimedOutRef.current) {
          showPreparingOrSlow()
        }
      } else if (status.status === 'stopped' && !hasAttemptedStartRef.current) {
        // 首次打开时 Tauri 可能还没来得及拉起后端，仍按「正在打开」展示，
        // 由 init() 负责发起启动，避免首屏闪出「尚未启动」。
        showPreparingOrSlow()
      } else {
        setService(STOPPED_INFO)
      }

      return status
    } catch (error) {
      if (!isMountedRef.current) return null
      // Status read failed: no longer assume the backend is usable, so later polling does not
      // send config requests to an unavailable backend.
      backendRunningRef.current = false
      setService(failureInfo('backend-unavailable'))
      appendUiLog(
        `读取后端状态失败：${error instanceof Error ? error.message : '未知错误'}`,
      )
      return null
    } finally {
      isRefreshingRef.current = false
    }
  }, [appendUiLog, showPreparingOrSlow])

  const tryAutoOpen = useCallback(
    async (status: BackendStatus | null) => {
      // Only auto-navigate when autoOpen is enabled (first launch).
      // When user returned to launcher manually, autoOpen is false.
      if (!autoOpen) return
      if (!status?.running || autoOpenTriggeredRef.current) {
        return
      }

      autoOpenTriggeredRef.current = true
      const healthy = await checkBackendHealth(status.port)
      if (!healthy) {
        autoOpenTriggeredRef.current = false
        return
      }

      if (!isMountedRef.current) return
      appendUiLog('服务已就绪，正在进入知返')
      onOpenApp()
    },
    [appendUiLog, autoOpen, onOpenApp],
  )

  const handleStart = useCallback(async () => {
    if (isStartingRef.current) return null
    isStartingRef.current = true
    hasAttemptedStartRef.current = true
    startTimedOutRef.current = false
    preparingSinceRef.current = Date.now()

    if (isMountedRef.current) {
      setService(PREPARING_INFO)
    }
    appendUiLog('正在启动本地服务')

    try {
      const result = await startBackend()
      appendUiLog(result)
      // 启动结果由统一的 2s 轮询跟进，slow / 超时 / 失败分别由上面的 effect 处理。
      // 这里不再串行等待多轮探测：启动请求返回并完成一次状态读取后就释放 isStartingRef，
      // 保证失败页出现时「重试」不会被旧的启动任务挡住。
      return await refreshStatus()
    } catch (error) {
      if (isMountedRef.current) {
        setService(failureInfo('backend-unavailable'))
      }
      appendUiLog(
        `启动本地服务失败：${error instanceof Error ? error.message : '未知错误'}`,
      )
      return null
    } finally {
      isStartingRef.current = false
    }
  }, [appendUiLog, refreshStatus])

  async function handleStop() {
    // 用户主动停止后保持「已停止」，不要退回「正在打开」的等待态。
    hasAttemptedStartRef.current = true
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
    } catch (error) {
      if (isMountedRef.current) {
        setService(
          failureInfo('backend-unavailable', '停止本地服务失败，请查看诊断后重试。', '停止失败', 'stop'),
        )
      }
      appendUiLog(
        `停止本地服务失败：${error instanceof Error ? error.message : '未知错误'}`,
      )
    }
  }

  async function handleEnterApp() {
    const status = await refreshStatus()
    if (!isMountedRef.current) return
    if (!status?.running) {
      setService(failureInfo(classifyFailure(status)))
      return
    }

    const healthy = await checkBackendHealth(status.port)
    if (!isMountedRef.current) return
    if (!healthy) {
      setService(failureInfo('backend-unavailable', '本地服务未通过健康检查，请重试或查看诊断。'))
      return
    }

    autoOpenTriggeredRef.current = true
    onOpenApp()
  }

  useEffect(() => {
    let cancelled = false

    async function init() {
      const status = await refreshStatus()
      if (cancelled || !isMountedRef.current) {
        return
      }

      if (status?.running) {
        void tryAutoOpen(status)
        return
      }

      // Tauri starts the backend during setup.  While that process is still
      // warming up, keep polling instead of issuing a second start request.
      // Only a confirmed stopped backend should be started by the frontend.
      if (status?.status !== 'stopped') {
        return
      }

      if (!autoStartTriggeredRef.current) {
        autoStartTriggeredRef.current = true
        const started = await handleStart()
        if (!cancelled && isMountedRef.current) {
          void tryAutoOpen(started)
        }
      }
    }

    void init()

    const timer = window.setInterval(() => {
      void refreshStatus()
      void loadConfigStatus()
    }, POLL_INTERVAL_MS)

    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [handleStart, loadConfigStatus, refreshStatus, tryAutoOpen])

  // Load AI config as soon as the backend reports running, rather than waiting
  // for the next 2 second polling tick.
  useEffect(() => {
    if (!backendStatus?.running) return
    const timer = window.setTimeout(() => {
      void loadConfigStatus()
    }, 0)

    return () => window.clearTimeout(timer)
  }, [backendStatus?.running, loadConfigStatus])

  // Auto-open effect: only fires when autoOpen=true (via tryAutoOpen guard).
  // When user returned to launcher, this effect is a no-op.
  useEffect(() => {
    if (autoOpen && backendStatus?.running) {
      const timer = window.setTimeout(() => {
        void tryAutoOpen(backendStatus)
      }, 0)

      return () => window.clearTimeout(timer)
    }
  }, [autoOpen, backendStatus, tryAutoOpen])

  const mergedLogs = useMemo(
    () => [...uiLogs, ...backendLogs.filter((log) => !uiLogs.includes(log))].slice(0, 50),
    [backendLogs, uiLogs],
  )

  const retryStart = () => {
    autoOpenTriggeredRef.current = false
    autoStartTriggeredRef.current = true
    void handleStart()
  }

  return (
    <div className="space-y-6">
      <section
        aria-busy={service.status === 'preparing' || service.status === 'slow'}
        className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-[var(--primary-dark)]">知返桌面版</p>
            <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">{service.title}</h1>
            <p
              role="status"
              aria-live="polite"
              className="mt-3 max-w-2xl text-sm leading-7 text-[var(--secondary)]"
            >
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
          {service.status === 'failed' ? (
            <>
              <button
                type="button"
                onClick={service.action === 'stop' ? () => void handleStop() : retryStart}
                className="rounded-2xl bg-[var(--primary)] px-6 py-3 text-sm font-medium text-white transition-all hover:bg-[var(--primary-dark)]"
              >
                {service.action === 'stop' ? '重试停止' : '重试'}
              </button>
              <button
                type="button"
                onClick={revealDiagnostics}
                className="rounded-2xl border border-[var(--border)] px-6 py-3 text-sm font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)]"
              >
                查看诊断
              </button>
            </>
          ) : service.status === 'slow' ? (
            <button
              type="button"
              onClick={revealDiagnostics}
              className="rounded-2xl border border-[var(--border)] px-6 py-3 text-sm font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)]"
            >
              查看诊断
            </button>
          ) : service.status === 'ready' ? (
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
                {configStatus?.configured ? '调整 AI 配置' : '配置 AI（可选）'}
              </button>
              <button
                type="button"
                onClick={handleStop}
                className="rounded-2xl border border-[var(--border)] px-6 py-3 text-sm font-medium text-[var(--ink)] transition-all hover:border-red-400 hover:text-red-600"
              >
                停止本地服务
              </button>
            </>
          ) : service.status === 'preparing' || service.status === 'stopping' ? (
            <button
              type="button"
              disabled
              className="rounded-2xl bg-gray-200 px-6 py-3 text-sm font-medium text-gray-500"
            >
              {service.status === 'preparing' ? '正在准备中...' : '正在停止中...'}
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={retryStart}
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
                : '基础学习功能仍可用；如需 AI 增强，可按需配置服务商和 API Key。'}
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

      <details
        ref={diagnosticsRef}
        className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
      >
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
