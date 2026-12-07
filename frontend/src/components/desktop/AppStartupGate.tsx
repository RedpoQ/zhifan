import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
  type Ref,
} from 'react'
import { Check, Copy } from 'lucide-react'

import { BrandLogo } from '@/components/ui/BrandLogo'
import { Icon } from '@/components/ui/icon'
import { DesktopWorkspaceFrame } from '@/components/desktop/DesktopWorkspaceFrame'
import { setBackendReadiness } from '@/lib/backend-readiness'
import {
  getBackendStatus,
  recordFrontendSettled,
  startBackend,
  type BackendStatus,
} from '@/lib/desktop-api'
import {
  beginStartupSettling,
  failStartupSettling,
  subscribeStartupSettled,
  type StartupSettledOutcome,
} from '@/lib/startup-settled'
import {
  SLOW_THRESHOLD_MS,
  STARTUP_EXIT_DURATION_MS,
  STARTUP_REVEAL_DELAY_MS,
  START_TIMEOUT_MS,
  deriveStartupView,
  formatStartupDiagnostics,
  nextPollDelayMs,
  type StartupView,
} from '@/lib/desktop-startup'

/**
 * 桌面端启动门：窗口出现后立即渲染 **桌面工作区框架**（左侧导航、顶栏、内容区外框，
 * 见 `DesktopWorkspaceFrame`），让用户看到「知返已经打开」；内容区在后端就绪前是加载态，
 * 不是空态。150ms 内就绪则框架里的加载面不淡入（无闪屏），就绪后 150ms 轻淡出切入真实工作台。
 *
 * 单一事实来源是 Rust 的 `get_backend_status`；本组件只做四件事：
 * 1. 首次读到 stopped 时发起一次 `start_backend`（Rust setup 已尝试启动，这里只兜底）；
 * 2. 前段快退避轮询（200ms → 400ms → 800ms → 1600ms → 2000ms），由 `deriveStartupView` 派生状态；
 * 3. 把「未就绪 / 就绪 / 启动失败」写成数据请求闸门的唯一状态（`lib/backend-readiness`），
 *    让统一 client 在未就绪时排队而不是发出必败请求；
 * 4. 失败时提供居中单栏极简恢复画布（Enter 重试、Esc 收起诊断、复制诊断信息）。
 *
 * 不读取 AI 配置：没有 API Key 不影响进入基础学习。
 */

export interface AppStartupGateProps {
  children: ReactNode
}

/**
 * 一次启动尝试已经落定的结论。**互斥**是这里的重点：过去的四个布尔
 * （`readFailed` / `startFailed` / `timedOut` / `slow`）可以同时为真，读失败会把
 * 拉起失败盖掉，超时之后的一次读失败又会把超时页换成另一张失败页；判别联合让
 * 「同一时刻只有一个结论」成为类型事实，不需要靠赋值顺序维持。
 */
type AttemptOutcome =
  | { kind: 'waiting' }
  | { kind: 'read-failed' }
  | { kind: 'start-failed' }
  | { kind: 'timed-out' }

/**
 * 一次启动尝试：结论 + 与结论正交的慢启动事实 + 它自己的 id。
 *
 * 为什么 `id` 在这里：所有「本次尝试」的在途事实（在途读、已经自动拉过后端）都以
 * 它为准。重试换一个新 id，上一次尝试留下的东西就自动作废——这正是 R-11 里
 * 「重试后卡住」的根因：那些事实原先记在不随重试变化的组件级 ref 上。
 *
 * `slow` 不进判别联合：慢启动是**已经等多久**，与结论正交（慢启动之后仍可能读失败）。
 */
interface Attempt {
  readonly id: number
  readonly outcome: AttemptOutcome
  readonly slow: boolean
}

const WAITING: AttemptOutcome = { kind: 'waiting' }
const FAILED_READ: AttemptOutcome = { kind: 'read-failed' }
const TIMED_OUT: AttemptOutcome = { kind: 'timed-out' }

const NEW_ATTEMPT: Attempt = { id: 0, outcome: WAITING, slow: false }

/** 一次成功的读取清掉读失败；`starting` 说明上一次拉起已经生效，也清掉拉起失败。 */
function afterSuccessfulRead(next: BackendStatus): (outcome: AttemptOutcome) => AttemptOutcome {
  return (outcome) => {
    if (outcome.kind === 'timed-out') return outcome
    if (outcome.kind === 'read-failed') return WAITING
    if (outcome.kind === 'start-failed' && next.status === 'starting') return WAITING
    return outcome
  }
}

/** 拉起失败。超时是本次尝试的终态，之后不再被改写——重试是唯一出口。 */
function afterFailedStart(outcome: AttemptOutcome): AttemptOutcome {
  return outcome.kind === 'timed-out' ? outcome : { kind: 'start-failed' }
}

/** 把一个结论写进尝试；结论没换一种就返回同一个对象，避免白渲染。 */
function withOutcome(attempt: Attempt, map: (outcome: AttemptOutcome) => AttemptOutcome): Attempt {
  const outcome = map(attempt.outcome)
  return outcome.kind === attempt.outcome.kind ? attempt : { ...attempt, outcome }
}

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

interface DiagnosticsPanelProps {
  status: BackendStatus | null
  view: StartupView
  logs: string[]
  detailsRef: Ref<HTMLDetailsElement>
  open: boolean
  onToggle?: (open: boolean) => void
}

function DiagnosticsPanel({
  status,
  view,
  logs,
  detailsRef,
  open,
  onToggle,
}: DiagnosticsPanelProps) {
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')

  const handleCopy = useCallback(async () => {
    const text = formatStartupDiagnostics(status, view)
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text)
        setCopyState('copied')
      } else {
        setCopyState('failed')
      }
    } catch {
      setCopyState('failed')
    }
  }, [status, view])

  useEffect(() => {
    if (copyState === 'idle') return
    const timer = window.setTimeout(() => setCopyState('idle'), 2000)
    return () => window.clearTimeout(timer)
  }, [copyState])

  return (
    <details
      ref={detailsRef}
      open={open}
      onToggle={(event) => onToggle?.(event.currentTarget.open)}
      className="w-full text-left"
    >
      <summary className="sr-only">高级诊断</summary>
      {open ? (
        <div className="mt-4 space-y-3 rounded-card bg-[var(--surface-soft)] p-4 text-sm text-[var(--secondary)]">
          <div className="flex items-center justify-between gap-3">
            <p className="text-xs font-medium text-[var(--ink)]">诊断信息</p>
            <button
              type="button"
              onClick={() => void handleCopy()}
              data-testid="copy-diagnostics-button"
              className="inline-flex h-8 min-h-8 items-center gap-1 rounded-control px-2 text-xs font-medium text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
            >
              <Icon icon={copyState === 'copied' ? Check : Copy} className="h-5 w-5" />
              <span>
                {copyState === 'copied' ? '已复制' : copyState === 'failed' ? '复制失败' : '复制诊断信息'}
              </span>
            </button>
          </div>

          <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
            <p>服务状态：{status?.status ?? '未知'}</p>
            <p>健康检查：{status ? (status.healthy ? '通过' : '未通过') : '未知'}</p>
            <p className="col-span-2 break-words">
              最近错误：{status?.last_error ?? status?.last_health_error ?? status?.message ?? '暂无'}
            </p>
          </div>

          <div className="select-text max-h-48 overflow-y-auto rounded-control bg-[var(--app-bg)] p-3">
            {logs.length > 0 ? (
              <div className="space-y-1 font-mono text-xs text-[var(--secondary)]">
                {logs.slice(0, 50).map((log, index) => (
                  <p key={index}>{log}</p>
                ))}
              </div>
            ) : (
              <p className="font-mono text-xs text-[var(--muted)]">暂无日志</p>
            )}
          </div>

          <p className="text-xs leading-5 text-[var(--muted)]">
            以上为内存中的最近运行日志（不写盘、不上传）。固定事件日志位于应用日志目录，可在 设置 → 运行与诊断 查看或清除。
          </p>
        </div>
      ) : null}
    </details>
  )
}

export function AppStartupGate({ children }: AppStartupGateProps) {
  const [status, setStatus] = useState<BackendStatus | null>(null)
  // 本次尝试的结论 + 它自己的在途事实，全都挂在 `attempt.id` 上（见 `Attempt`）。
  const [attempt, setAttempt] = useState<Attempt>(NEW_ATTEMPT)
  const [splashVisible, setSplashVisible] = useState(false)
  const [exitFading, setExitFading] = useState(false)
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false)
  // slow 态点「查看诊断」后才挂载诊断面板；初始阶段不出现诊断。
  const [diagnosticsRequested, setDiagnosticsRequested] = useState(false)
  // 首屏数据批次结束后由 tracker 写入；记录事件发生在随之而来的渲染提交之后。
  const [settled, setSettled] = useState<StartupSettledOutcome | null>(null)

  const attemptId = attempt.id

  const mountedRef = useRef(true)
  // 「本次尝试的在途读」与「本次尝试已经自动拉过后端」都记 attempt id，而不是布尔：
  // 重试换新 id，上一次尝试留下的在途事实（含一笔永远不回话的读）自然不再匹配，
  // 不需要谁记得在重试时把它们逐个清掉。
  const readInFlightRef = useRef<number | null>(null)
  const autoStartedRef = useRef<number | null>(null)
  // 单飞：同一时刻只允许一笔 `start_backend` 在途。按 attempt id 记账，所以它挡的
  // 是同一次尝试里的重复点击，而不是以后每一次重试。
  const startInFlightRef = useRef<number | null>(null)
  const splashVisibleRef = useRef(false)
  // 「首屏数据已就绪」诊断事件只记一次，重复渲染不重复记。
  // `frontend.workspace_visible` 不在这里：它由工作区框架自己的首帧提交记录（#493）。
  const settledRecordedRef = useRef(false)
  const exitTimerRef = useRef<number | undefined>(undefined)
  const diagnosticsRef = useRef<HTMLDetailsElement>(null)

  useEffect(() => {
    return subscribeStartupSettled(setSettled)
  }, [])

  // #272 的只读诊断事件：首屏数据批次已经有结论，且这一次渲染提交已经发生。
  // 结论只可能是 ok=true/false 之一（失败也算 settled），不在这里重试或补发。
  useEffect(() => {
    if (!settled) return
    if (settledRecordedRef.current) return
    settledRecordedRef.current = true
    void recordFrontendSettled(settled)
  }, [settled])

  useEffect(() => {
    splashVisibleRef.current = splashVisible
  }, [splashVisible])

  useEffect(() => {
    return () => {
      if (exitTimerRef.current !== undefined) {
        window.clearTimeout(exitTimerRef.current)
        exitTimerRef.current = undefined
      }
    }
  }, [])

  useEffect(() => {
    mountedRef.current = true
    let cancelled = false
    let pollIndex = 0

    let revealTimer: number | undefined
    let slowTimer: number | undefined
    let timeoutTimer: number | undefined
    let pollTimer: number | undefined

    function stopTimers() {
      if (revealTimer !== undefined) window.clearTimeout(revealTimer)
      if (slowTimer !== undefined) window.clearTimeout(slowTimer)
      if (timeoutTimer !== undefined) window.clearTimeout(timeoutTimer)
      if (pollTimer !== undefined) window.clearTimeout(pollTimer)
      revealTimer = undefined
      slowTimer = undefined
      timeoutTimer = undefined
      pollTimer = undefined
    }

    function scheduleNextPoll() {
      if (cancelled) return
      const delay = nextPollDelayMs(pollIndex)
      pollIndex += 1
      pollTimer = window.setTimeout(() => {
        void poll()
      }, delay)
    }

    /** 只改本次尝试的结论；attempt id 已经变了的迟来回调一律丢掉。 */
    function conclude(map: (outcome: AttemptOutcome) => AttemptOutcome) {
      setAttempt(current =>
        current.id === attemptId ? withOutcome(current, map) : current,
      )
    }

    async function startIfStopped(next: BackendStatus) {
      if (startInFlightRef.current === attemptId) return
      if (autoStartedRef.current === attemptId) return
      // Rust setup 已经拉起后端；starting 阶段只轮询，不重复 start。
      if (next.status !== 'stopped') return

      autoStartedRef.current = attemptId
      startInFlightRef.current = attemptId
      try {
        await startBackend()
      } catch {
        if (!cancelled) conclude(afterFailedStart)
      } finally {
        if (startInFlightRef.current === attemptId) startInFlightRef.current = null
      }
    }

    async function poll() {
      if (readInFlightRef.current === attemptId) {
        scheduleNextPoll()
        return
      }
      readInFlightRef.current = attemptId
      let ready = false
      try {
        const next = await getBackendStatus()
        if (cancelled) return
        if (next.running && next.healthy) {
          ready = true
          stopTimers()
          // 仅当启动页已淡入（>150ms）时再执行 150ms 轻淡出；150ms 内就绪直接切入工作台。
          if (splashVisibleRef.current && !prefersReducedMotion()) {
            setExitFading(true)
            if (exitTimerRef.current !== undefined) window.clearTimeout(exitTimerRef.current)
            exitTimerRef.current = window.setTimeout(() => {
              exitTimerRef.current = undefined
              if (mountedRef.current) setExitFading(false)
            }, STARTUP_EXIT_DURATION_MS)
          }
          setStatus(next)
          conclude(afterSuccessfulRead(next))
          return
        }
        setStatus(next)
        conclude(afterSuccessfulRead(next))
        void startIfStopped(next)
      } catch {
        if (cancelled) return
        // 读失败只是本次尝试的一个结论：下一轮读成功就退出它（除非已经超时）。
        conclude(() => FAILED_READ)
      } finally {
        if (readInFlightRef.current === attemptId) readInFlightRef.current = null
        if (!cancelled && !ready) {
          scheduleNextPoll()
        }
      }
    }

    revealTimer = window.setTimeout(() => {
      if (!cancelled) setSplashVisible(true)
    }, STARTUP_REVEAL_DELAY_MS)
    slowTimer = window.setTimeout(() => {
      if (!cancelled) {
        setAttempt(current =>
          current.id === attemptId && !current.slow ? { ...current, slow: true } : current,
        )
      }
    }, SLOW_THRESHOLD_MS)
    timeoutTimer = window.setTimeout(() => {
      if (!cancelled) conclude(() => TIMED_OUT)
    }, START_TIMEOUT_MS)

    void poll()

    return () => {
      cancelled = true
      mountedRef.current = false
      stopTimers()
    }
  }, [attemptId])

  const view = deriveStartupView({
    status,
    slow: attempt.slow,
    timedOut: attempt.outcome.kind === 'timed-out',
    failure:
      attempt.outcome.kind === 'read-failed'
        ? 'read'
        : attempt.outcome.kind === 'start-failed'
          ? 'start'
          : null,
  })

  // 数据请求闸门的唯一写入点：未就绪时业务请求排队，就绪后按序发出，启动失败时
  // 以一条可执行错误结束（不把注定失败的网络错误留在界面上）。
  useEffect(() => {
    if (view.phase === 'initializing') {
      setBackendReadiness('pending')
    } else if (view.phase === 'ready') {
      // 先开计数窗口再过闸门：放行的那一刻发出的读请求必须算进首批。
      beginStartupSettling()
      setBackendReadiness('ready')
    } else {
      setBackendReadiness('failed')
      // 只有**终态**失败才算「没有首屏数据」：轮询里的一次读失败（`read-failed`）
      // 下一轮就可能就绪，提前记一个失败的 settled 会把指标截短。超时或拉起失败
      // 则不会再有数据，此时要记一次失败而不是沉默。
      const terminal =
        attempt.outcome.kind === 'timed-out' || attempt.outcome.kind === 'start-failed'
      if (terminal) failStartupSettling()
    }
  }, [view.phase, attempt.outcome])

  const handleRetry = useCallback(() => {
    // 同一次尝试里的重复点击被这一条挡住；上一次尝试里那笔还在途的 start 不挡
    // 这一次（Rust 的 `start_backend_internal` 对「已启动 / 正在启动」是幂等的）。
    if (startInFlightRef.current === attemptId) return

    if (exitTimerRef.current !== undefined) {
      window.clearTimeout(exitTimerRef.current)
      exitTimerRef.current = undefined
    }
    setSplashVisible(false)
    setExitFading(false)
    setDiagnosticsOpen(false)
    setDiagnosticsRequested(false)

    const nextId = attemptId + 1
    // starting 阶段（Rust 正在启动）不重复 start，只重新开始计时与轮询。
    const shouldStart = !(status?.running || status?.status === 'starting')
    if (shouldStart) {
      autoStartedRef.current = nextId
      startInFlightRef.current = nextId
      void (async () => {
        try {
          await startBackend()
        } catch {
          if (mountedRef.current) {
            setAttempt(current =>
              current.id === nextId ? withOutcome(current, afterFailedStart) : current,
            )
          }
        } finally {
          if (startInFlightRef.current === nextId) startInFlightRef.current = null
        }
      })()
    }
    // 重试 = 一次全新的尝试：慢启动、超时、读失败、拉起失败的记账一次清空。
    setAttempt({ id: nextId, outcome: WAITING, slow: false })
  }, [attemptId, status])

  const toggleDiagnostics = useCallback(() => {
    setDiagnosticsOpen((prev) => !prev)
  }, [])

  const requestDiagnostics = useCallback(() => {
    setDiagnosticsRequested((prev) => !prev)
  }, [])

  // 错误恢复页键盘捷径：Enter 重试，Esc 收起诊断面板。
  useEffect(() => {
    if (view.phase === 'ready') return

    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.isComposing || event.metaKey || event.ctrlKey || event.altKey) return

      if (event.key === 'Escape') {
        if (diagnosticsOpen || diagnosticsRequested) {
          event.preventDefault()
          setDiagnosticsOpen(false)
          setDiagnosticsRequested(false)
        }
        return
      }

      if (event.key === 'Enter' && view.phase === 'error') {
        const active = document.activeElement
        if (
          active instanceof HTMLElement &&
          active.closest('button, a, summary, input, textarea, select')
        ) {
          return
        }
        event.preventDefault()
        handleRetry()
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [diagnosticsOpen, diagnosticsRequested, handleRetry, view.phase])

  if (view.phase === 'ready') {
    if (!exitFading) {
      return <>{children}</>
    }
    return (
      <>
        {children}
        <div
          aria-hidden="true"
          data-testid="startup-exit-overlay"
          className="zhifan-startup-exit pointer-events-none fixed inset-0 z-50 flex flex-col items-center justify-center gap-6 bg-[var(--app-bg)] px-6"
        >
          <BrandLogo size="lg" />
          <div className="h-[2px] w-[120px] overflow-hidden rounded-full bg-[var(--track)]">
            <div className="h-full w-full rounded-full bg-[var(--primary)]" />
          </div>
        </div>
      </>
    )
  }

  const logs = status?.recent_logs ?? []

  // 初始 / 慢启动：工作区框架已在，内容区是本组件负责的加载面；超过 150ms 后淡入，
  // 150ms 内就绪则不闪现。数据区不能在这里显示任何「还没有…」的空态。
  if (view.phase === 'initializing') {
    return (
      <DesktopWorkspaceFrame>
        <div
          data-testid="desktop-startup-gate"
          data-state={view.phase}
          data-splash-visible={splashVisible ? 'true' : 'false'}
          className={`flex min-h-0 flex-1 flex-col items-center justify-center px-6 py-8 text-center transition-opacity duration-[var(--duration-micro)] ease-[var(--ease-desktop)] ${
            splashVisible ? 'opacity-100' : 'pointer-events-none opacity-0'
          }`}
        >
          <div className="flex w-full max-w-sm flex-col items-center gap-6">
            <BrandLogo size="lg" />

            <div
              aria-hidden="true"
              data-testid="startup-indicator"
              className="h-[2px] w-[120px] overflow-hidden rounded-full bg-[var(--track)]"
            >
              <div className="startup-progress-bar" />
            </div>

            <div
              role="status"
              aria-live="polite"
              aria-busy="true"
              data-testid="startup-status"
              className="w-full"
            >
              <p className="text-sm text-[var(--secondary)]">{view.message}</p>
            </div>

            {view.slow && (
              <div className="flex w-full flex-col items-center gap-4">
                <button
                  type="button"
                  onClick={requestDiagnostics}
                  className="rounded-control border border-[var(--border)] bg-transparent px-4 py-2 text-sm font-medium text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)]"
                >
                  {diagnosticsRequested ? '收起诊断' : '查看诊断'}
                </button>
                {diagnosticsRequested && (
                  <DiagnosticsPanel
                    status={status}
                    view={view}
                    logs={logs}
                    detailsRef={diagnosticsRef}
                    open
                    onToggle={setDiagnosticsRequested}
                  />
                )}
              </div>
            )}
          </div>
        </div>
      </DesktopWorkspaceFrame>
    )
  }

  // 启动失败：与启动屏保持同一居中单栏极简画布（无 sticky 顶栏、标语、次级标签与嵌套卡片）。
  return (
    <div
      data-testid="desktop-startup-gate"
      data-state={view.phase}
      data-reason={view.reason}
      className="flex min-h-dvh flex-col items-center justify-center bg-[var(--app-bg)] px-6 py-8 text-center"
    >
      <main className="flex w-full max-w-lg flex-col items-center gap-4">
        <BrandLogo size="md" />

        <h1 className="text-lg font-semibold text-[var(--ink)]">{view.title}</h1>

        <p
          role="status"
          aria-live="polite"
          className="text-sm leading-6 text-[var(--secondary)]"
        >
          {view.message}
        </p>

        <div className="mt-2 flex flex-wrap items-center justify-center gap-3">
          <button
            type="button"
            onClick={handleRetry}
            className="rounded-control bg-[var(--primary)] px-5 py-2 text-sm font-medium text-[var(--on-primary)] transition-colors hover:bg-[var(--primary-hover)]"
          >
            重试
          </button>
          <button
            type="button"
            onClick={toggleDiagnostics}
            aria-expanded={diagnosticsOpen}
            className="rounded-control border border-[var(--border)] bg-transparent px-5 py-2 text-sm font-medium text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)]"
          >
            {diagnosticsOpen ? '收起诊断' : '查看诊断'}
          </button>
        </div>

        <DiagnosticsPanel
          status={status}
          view={view}
          logs={logs}
          detailsRef={diagnosticsRef}
          open={diagnosticsOpen}
          onToggle={setDiagnosticsOpen}
        />
      </main>
    </div>
  )
}
