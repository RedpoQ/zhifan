import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
  type Ref,
} from 'react'

import { SURFACE_SECTION } from '@/components/ui/surface'
import { getBackendStatus, startBackend, type BackendStatus } from '@/lib/desktop-api'
import {
  POLL_INTERVAL_MS,
  SLOW_THRESHOLD_MS,
  START_TIMEOUT_MS,
  deriveStartupView,
  type StartupGateFailure,
} from '@/lib/desktop-startup'

/**
 * 桌面端启动门：普通启动不再经过启动台，窗口出现后直接在这里等待本地服务，
 * 就绪后渲染应用工作台。
 *
 * 单一事实来源是 Rust 的 `get_backend_status`；本组件只做三件事：
 * 1. 首次读到 stopped 时发起一次 `start_backend`（Rust setup 已尝试启动，这里只兜底）；
 * 2. 每 2s 轮询同一份状态，由 `deriveStartupView` 派生 initializing / ready / error；
 * 3. 失败时提供重试与诊断，不自动无限重试。
 *
 * 不读取 AI 配置：没有 API Key 不影响进入基础学习。
 */

export interface AppStartupGateProps {
  children: ReactNode
}

interface DiagnosticsPanelProps {
  status: BackendStatus | null
  logs: string[]
  detailsRef: Ref<HTMLDetailsElement>
  /** slow 态展开显示；错误恢复界面仍由「查看诊断」按钮就地展开。 */
  open?: boolean
}

function DiagnosticsPanel({ status, logs, detailsRef, open }: DiagnosticsPanelProps) {
  return (
    <details
      ref={detailsRef}
      open={open}
      className={`${SURFACE_SECTION} px-5 py-5 text-left`}
    >
      <summary className="-my-1.5 inline-flex min-h-6 cursor-pointer items-center py-1.5 list-none text-sm font-medium text-[var(--primary-dark)]">
        高级诊断
      </summary>
      <div className="mt-4 space-y-4 text-sm text-[var(--secondary)]">
        <div>
          <p className="font-medium text-[var(--ink)]">本地服务</p>
          <p className="mt-1">状态：{status?.status ?? '未知'}</p>
          <p className="mt-1">服务检查：{status ? (status.healthy ? '通过' : '未通过') : '未知'}</p>
          <p className="mt-1">
            最近错误：{status?.last_error ?? status?.last_health_error ?? status?.message ?? '暂无'}
          </p>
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
            以上是内存里的最近运行日志（不写盘、不上传），可能包含本机路径。启动流程还会把固定事件代码写入应用日志目录，有界轮转；路径与清除入口在 设置 → 本地服务状态与日志 里。
          </p>
        </div>
      </div>
    </details>
  )
}

export function AppStartupGate({ children }: AppStartupGateProps) {
  const [status, setStatus] = useState<BackendStatus | null>(null)
  const [slow, setSlow] = useState(false)
  const [timedOut, setTimedOut] = useState(false)
  const [readFailed, setReadFailed] = useState(false)
  const [startFailed, setStartFailed] = useState(false)
  // slow 态点「查看诊断」后才挂载诊断面板；初始阶段不出现诊断。
  const [diagnosticsRequested, setDiagnosticsRequested] = useState(false)
  // 每次重试自增：重置慢启动/超时计时，并重启轮询。
  const [attempt, setAttempt] = useState(0)

  const mountedRef = useRef(true)
  const readingRef = useRef(false)
  const startInFlightRef = useRef(false)
  // 一次启动循环内最多自动发起一次 start_backend，失败后不自动无限重试。
  const startAttemptedRef = useRef(false)
  const diagnosticsRef = useRef<HTMLDetailsElement>(null)

  useEffect(() => {
    mountedRef.current = true
    let cancelled = false

    // 定时器由 effect 持有，ready 后连同轮询一起清掉：应用运行期间不再发 IPC。
    let slowTimer: number | undefined
    let timeoutTimer: number | undefined
    let pollTimer: number | undefined
    function stopTimers() {
      if (slowTimer !== undefined) window.clearTimeout(slowTimer)
      if (timeoutTimer !== undefined) window.clearTimeout(timeoutTimer)
      if (pollTimer !== undefined) window.clearInterval(pollTimer)
      slowTimer = undefined
      timeoutTimer = undefined
      pollTimer = undefined
    }

    async function startIfStopped(next: BackendStatus) {
      if (startInFlightRef.current || startAttemptedRef.current) return
      // Rust setup 已经拉起后端；starting 阶段只轮询，不重复 start。
      if (next.status !== 'stopped') return

      startAttemptedRef.current = true
      startInFlightRef.current = true
      try {
        // Rust's start call is serialized on a lifecycle lock and can take a while;
        // it must not block the status polling loop.
        await startBackend()
      } catch {
        if (!cancelled) setStartFailed(true)
      } finally {
        startInFlightRef.current = false
      }
    }

    async function poll() {
      if (readingRef.current) return
      readingRef.current = true
      try {
        const next = await getBackendStatus()
        if (cancelled) return
        setStatus(next)
        setReadFailed(false)
        // 只有真正有进展才清掉启动失败：stopped 说明 start_backend 没拉起服务。
        if (next.running || next.status === 'starting') setStartFailed(false)
        if (next.running && next.healthy) {
          // 就绪就是终点：停掉轮询与 slow/timeout 计时器，不再制造并行状态。
          stopTimers()
          return
        }
        // 启动请求不阻塞轮询：Rust 的启动调用内部有生命周期锁，可能持续数秒。
        void startIfStopped(next)
      } catch {
        if (cancelled) return
        setReadFailed(true)
      } finally {
        readingRef.current = false
      }
    }

    void poll()

    slowTimer = window.setTimeout(() => {
      if (!cancelled) setSlow(true)
    }, SLOW_THRESHOLD_MS)
    timeoutTimer = window.setTimeout(() => {
      if (!cancelled) setTimedOut(true)
    }, START_TIMEOUT_MS)
    pollTimer = window.setInterval(() => {
      void poll()
    }, POLL_INTERVAL_MS)

    return () => {
      cancelled = true
      mountedRef.current = false
      stopTimers()
    }
  }, [attempt])

  const failure: StartupGateFailure | null = readFailed ? 'read' : startFailed ? 'start' : null
  const view = deriveStartupView({ status, slow, timedOut, failure })

  const handleRetry = useCallback(() => {
    if (startInFlightRef.current) return

    // 重新开始计时与轮询；重置失败标记由事件处理完成，避免在 effect 里同步改状态。
    setSlow(false)
    setTimedOut(false)
    setReadFailed(false)
    setStartFailed(false)
    setDiagnosticsRequested(false)

    // starting 阶段（Rust 正在启动）不重复 start，只重新开始计时与轮询。
    const shouldStart = !(status?.running || status?.status === 'starting')
    if (shouldStart) {
      startAttemptedRef.current = true
      startInFlightRef.current = true
      void (async () => {
        try {
          await startBackend()
        } catch {
          if (mountedRef.current) setStartFailed(true)
        } finally {
          startInFlightRef.current = false
        }
      })()
    }
    setAttempt((value) => value + 1)
  }, [status])

  const revealDiagnostics = useCallback(() => {
    const details = diagnosticsRef.current
    if (!details) return
    details.open = true
    details.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [])

  const requestDiagnostics = useCallback(() => {
    setDiagnosticsRequested(true)
  }, [])

  if (view.phase === 'ready') {
    return <>{children}</>
  }

  const logs = status?.recent_logs ?? []

  // 初始/慢启动：轻量全屏启动动画，没有卡片、标题和诊断。
  if (view.phase === 'initializing') {
    return (
      <div
        data-testid="desktop-startup-gate"
        data-state={view.phase}
        className="flex min-h-screen flex-col items-center justify-center gap-6 bg-[var(--surface)] px-6 text-center"
      >
        <div className="flex h-16 w-16 items-center justify-center rounded-full bg-[var(--primary)] text-2xl font-bold text-[var(--on-primary)]">
          知
        </div>

        <div
          role="status"
          aria-live="polite"
          aria-busy="true"
          data-testid="startup-status"
          className="space-y-3"
        >
          <p className="text-xl font-semibold text-[var(--ink)]">{view.title}</p>
          <p className="text-sm leading-7 text-[var(--secondary)]">{view.message}</p>
          <div
            aria-hidden="true"
            data-testid="startup-indicator"
            className="flex items-center justify-center gap-1.5 pt-1"
          >
            <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--primary)]" />
            <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--primary)] [animation-delay:150ms]" />
            <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--primary)] [animation-delay:300ms]" />
          </div>
        </div>

        {view.slow && (
          <div className="space-y-4">
            <p className="text-sm text-[var(--secondary)]">仍在准备本地服务</p>
            <button
              type="button"
              onClick={requestDiagnostics}
              className="rounded-control border border-[var(--border)] px-5 py-2 text-sm font-medium text-[var(--ink)] transition-colors hover:border-[var(--primary)]"
            >
              查看诊断
            </button>
            {diagnosticsRequested && (
              <DiagnosticsPanel status={status} logs={logs} detailsRef={diagnosticsRef} open />
            )}
          </div>
        )}
      </div>
    )
  }

  // 启动失败：保持现有的卡片式恢复界面（原因、重试、诊断）。
  return (
    <div
      data-testid="desktop-startup-gate"
      data-state={view.phase}
      data-reason={view.reason}
      className="min-h-screen bg-[var(--surface)]"
    >
      <header className="sticky top-0 z-10 border-b border-[var(--border)] bg-[var(--panel-bg)]/90 backdrop-blur-sm">
        <div className="mx-auto flex max-w-4xl items-center gap-3 px-6 py-4">
          <div className="flex h-10 w-10 items-center justify-center rounded-card bg-[var(--primary)] text-lg font-bold text-[var(--on-primary)]">
            知
          </div>
          <div>
            <h1 className="text-lg font-semibold text-[var(--ink)]">知返</h1>
            <p className="text-xs text-[var(--secondary)]">本地优先的个人主动学习工作台</p>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-4xl space-y-6 px-6 py-8">
        <section
          className={`${SURFACE_SECTION} px-6 py-6`}
        >
          <p className="text-sm font-medium text-[var(--primary-dark)]">知返桌面版</p>
          <h2 className="mt-2 text-2xl font-semibold text-[var(--ink)]">{view.title}</h2>
          <p
            role="status"
            aria-live="polite"
            className="mt-3 max-w-2xl text-sm leading-7 text-[var(--secondary)]"
          >
            {view.message}
          </p>

          <div className="mt-6 flex flex-wrap gap-3">
            <button
              type="button"
              onClick={handleRetry}
              className="rounded-control bg-[var(--primary)] px-6 py-3 text-sm font-medium text-[var(--on-primary)] transition-colors hover:bg-[var(--primary-hover)]"
            >
              重试
            </button>
            <button
              type="button"
              onClick={revealDiagnostics}
              className="rounded-control border border-[var(--border)] px-6 py-3 text-sm font-medium text-[var(--ink)] transition-colors hover:border-[var(--primary)]"
            >
              查看诊断
            </button>
          </div>
        </section>

        <DiagnosticsPanel status={status} logs={logs} detailsRef={diagnosticsRef} />
      </main>
    </div>
  )
}
