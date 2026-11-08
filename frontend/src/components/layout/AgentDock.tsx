import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'
import { Send, Square, X } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import { AgentToggle } from '@/components/layout/AgentToggle'
import { PaneResizer } from '@/components/layout/PaneResizer'
import { Button } from '@/components/ui/button'
import { cancelRun, createRun, getRun, getRunEvents, TERMINAL_RUN_STATES } from '@/lib/clients/agent'
import { AgentRunTracker, type RunTrackerSnapshot } from '@/lib/clients/agent-runs'
import { pageTitleForPath } from '@/lib/routes'
import { getConfigStatus } from '@/lib/desktop-config-api'
import {
  AGENT_MAX_WIDTH,
  AGENT_MIN_WIDTH,
  resetAgentWidth,
  setAgentOpen,
  setAgentWidth,
  useChromeLayout,
} from '@/lib/chrome/layout-preferences'
import { cn } from '@/lib/utils'

/**
 * 右侧全局 Agent 面板。
 *
 * 边界（`DESKTOP_V1_CONTRACTS.md` §4：`components/agent/**` 归 W2）：
 * - 这里是**壳层的抽屉与就绪判定**，不是第二套 Agent 领域 UI；
 * - 未配置模型时不发任何 `/api/agent/*` 请求，只显示明确空状态与设置入口；
 * - 已配置时复用既有 client（`lib/clients/agent`）与 `AgentRunTracker` 轮询，
 *   不在这里自建计时器或事件去重规则；
 * - 一次只跟踪一个 run：运行中不给第二次发送留出"静默丢 run"的路径；
 *   面板关闭/卸载时停轮询、丢弃在途 `createRun` 的结果，不留无人跟踪的轮询。
 *
 * 布局（C1 外壳切片）：
 * - 开合与宽度是**外壳布局偏好**（`lib/chrome/layout-preferences.ts`），跨模块、
 *   刷新后一致；关闭后中央内容顶栏右端保留同一入口（`AgentToggle`）；
 * - 输入草稿提到本组件，关闭/重开、切换模块都不丢；运行跟踪与配置读取仍随面板
 *   卸载而停止，所以“草稿保留”没有换来后台轮询。
 */

const AGENT_RUN_SOURCE = { getRun, getRunEvents, cancelRun }

type Readiness =
  | { status: 'loading' }
  | { status: 'unconfigured' }
  | { status: 'configured' }
  | { status: 'error'; message: string }

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '请求失败，请稍后重试'
}

function isTerminal(snapshot: RunTrackerSnapshot | null): boolean {
  if (!snapshot) return false
  return snapshot.state === 'completed' || snapshot.state === 'failed' || snapshot.state === 'cancelled' || snapshot.state === 'interrupted'
}

type DraftProps = {
  /** 草稿由 `AgentDock` 持有，面板重挂载不丢。 */
  draft: string
  onDraftChange: (value: string) => void
}

function AgentPanel({ draft, onDraftChange }: DraftProps) {
  const [readiness, setReadiness] = useState<Readiness>({ status: 'loading' })

  useEffect(() => {
    let cancelled = false
    getConfigStatus()
      .then((config) => {
        if (cancelled) return
        setReadiness(config.configured ? { status: 'configured' } : { status: 'unconfigured' })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setReadiness({ status: 'error', message: describeError(reason) })
      })
    return () => {
      cancelled = true
    }
  }, [])

  if (readiness.status === 'loading') {
    return (
      <p role="status" className="px-4 py-6 text-sm text-[var(--secondary)]">
        正在读取模型配置…
      </p>
    )
  }

  if (readiness.status === 'error') {
    return (
      <div role="alert" className="space-y-2 px-4 py-6 text-sm text-[var(--secondary)]">
        <p className="font-semibold text-[var(--ink)]">无法读取模型配置</p>
        <p>{readiness.message}</p>
        <p>本地笔记、资料与复习不依赖模型，仍可正常使用。</p>
        <Button asChild variant="secondary"><Link to="/settings">打开设置</Link></Button>
      </div>
    )
  }

  if (readiness.status === 'unconfigured') {
    return (
      <div className="space-y-2 px-4 py-6 text-sm text-[var(--secondary)]" data-testid="agent-unconfigured">
        <p className="font-semibold text-[var(--ink)]">尚未配置模型</p>
        <p>Agent 需要先配置可用的模型提供商与 API Key；在此之前不会发起任何模型请求。</p>
        <p>本地笔记、资料、复习与旧复习队列不依赖模型，可以照常使用。</p>
        <Button asChild variant="secondary"><Link to="/settings">去设置配置模型</Link></Button>
      </div>
    )
  }

  return <AgentComposer draft={draft} onDraftChange={onDraftChange} />
}

function AgentComposer({ draft, onDraftChange }: DraftProps) {
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [snapshot, setSnapshot] = useState<RunTrackerSnapshot | null>(null)
  const trackerRef = useRef<AgentRunTracker | null>(null)
  /** 卸载后丢弃在途 `createRun` 的结果，否则会留下没有 owner 的 tracker。 */
  const mountedRef = useRef(true)
  const createRunAbortRef = useRef<AbortController | null>(null)

  /**
   * 关闭面板/卸载 = 停止本地跟踪：
   * - 在途 `createRun` 被 abort，且它的结果一律丢弃（否则会留下没有 owner 的轮询）；
   * - 已在跟踪的 run 停止轮询，不再请求 `/api/agent/*`。
   *
   * 已知边界：关闭面板**不会**取消服务端 run（取消必须由用户明确点“停止”）。
   * 因此运行中关闭面板会结束本地跟踪，重新打开是新的会话——这也是运行中禁止
   * 二次发送、必须先点“停止”的原因：发送路径不会静默丢弃一个仍在运行的 run。
   * 输入草稿不在这个生命周期里（由 `AgentDock` 持有），所以关闭不丢草稿。
   */
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      createRunAbortRef.current?.abort()
      createRunAbortRef.current = null
      trackerRef.current?.stop()
      trackerRef.current = null
    }
  }, [])

  // 轮询只在当前 run 未到终态时进行；一条 run 结束前不允许再发一条，
  // 否则前一条就再也看不见、也无法从 UI 取消。
  const runActive = snapshot !== null && !TERMINAL_RUN_STATES.has(snapshot.state)

  async function send() {
    const text = draft.trim()
    // 运行中不创建第二条 run：按钮已禁用，这里再挡一次程序化提交。
    if (!text || sending || runActive) return
    setSending(true)
    setError(null)
    const controller = new AbortController()
    createRunAbortRef.current = controller
    try {
      const run = await createRun({ input: text }, controller.signal)
      // 面板已关闭：run 结果一律丢弃，不创建 tracker（W-1）。
      if (!mountedRef.current) return
      onDraftChange('')
      trackerRef.current?.stop()
      const tracker = new AgentRunTracker(AGENT_RUN_SOURCE, run.runId, run)
      trackerRef.current = tracker
      tracker.subscribe((next) => {
        if (mountedRef.current) setSnapshot(next)
      })
      tracker.start()
    } catch (reason) {
      if (!mountedRef.current) return
      // 关闭面板引起的中止不是用户可见的错误。
      if (reason instanceof DOMException && reason.name === 'AbortError') return
      setError(describeError(reason))
    } finally {
      createRunAbortRef.current = null
      if (mountedRef.current) setSending(false)
    }
  }

  function stop() {
    const tracker = trackerRef.current
    if (!tracker) return
    // 先停本地轮询，再用 tracker.cancel() 显式取消服务端 run：两步都不省略，
    // 否则服务端会留下没人跟踪的 running；取消结果回到快照后“发送”才会重新可用。
    tracker.stop()
    void tracker.cancel().catch((reason: unknown) => {
      if (mountedRef.current) setError(describeError(reason))
    })
  }

  const events = snapshot?.events ?? []
  const reply = events
    .filter((event) => event.type === 'text_delta')
    .map((event) => {
      const text = event.payload.text
      return typeof text === 'string' ? text : ''
    })
    .join('')

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 space-y-3 overflow-auto px-4 py-4 text-sm">
        {snapshot ? (
          <>
            <p className="text-xs text-[var(--secondary)]" data-testid="agent-run-state">
              运行状态：{snapshot.state}
              {snapshot.error ? ` · ${snapshot.error}` : ''}
            </p>
            <p className="whitespace-pre-wrap leading-6 text-[var(--ink)]" data-testid="agent-reply">
              {reply || '（等待模型输出）'}
            </p>
          </>
        ) : (
          <p className="text-[var(--secondary)]">
            在这里提问或让它操作应用。回答与工具反馈只显示在本面板，长内容会作为内容视图在中央工作区打开。
          </p>
        )}
        {error ? <p role="alert" className="rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-[var(--secondary)]">{error}</p> : null}

      </div>
      <form
        className="shrink-0 space-y-2 border-t border-[var(--border)] p-3"
        onSubmit={(event) => {
          event.preventDefault()
          void send()
        }}
      >
        <label className="sr-only" htmlFor="agent-input">给 Agent 的消息</label>
        <textarea
          id="agent-input"
          value={draft}
          onChange={(event) => onDraftChange(event.target.value)}
          rows={3}
          placeholder="向知返 Agent 提问…"
          className="w-full resize-none rounded-xl border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)]"
        />
        <div className="flex items-center gap-2">
          <Button type="submit" disabled={sending || runActive || !draft.trim()}>
            <Send aria-hidden="true" className="h-4 w-4" />{sending ? '发送中…' : '发送'}
          </Button>
          <Button type="button" variant="ghost" onClick={stop} disabled={!snapshot || isTerminal(snapshot)}>
            <Square aria-hidden="true" className="h-4 w-4" />停止
          </Button>
          {/* 与设计 A 的底栏一致：草稿只在本次工作台会话内保留，不落盘、不跨会话。 */}
          <span className="ml-auto text-xs text-[var(--secondary)]" data-testid="agent-session-note">仅本次工作台会话</span>
        </div>
        {runActive ? (
          <p role="status" data-testid="agent-run-active-notice" className="text-xs leading-5 text-[var(--secondary)]">
            上一个运行仍在进行中：等它结束，或先点“停止”再发送。
          </p>
        ) : null}
      </form>
    </div>
  )
}

type AgentDockProps = {
  /**
   * 保留右侧窄栏开关。只给自有全宽顶栏的兼容工作台 `/study` 用：那里没有内容
   * 顶栏可以放恢复图标，又不能让图标盖住它自己的进度条。
   */
  rail?: boolean
  /** 壳层持有的恢复入口引用：关闭时把焦点还给它。 */
  toggleRef?: RefObject<HTMLButtonElement | null>
}

/**
 * 壳层右栏：一块可拖动改宽的面板 + 一个唯一开关。
 *
 * 打开时关闭按钮在面板标题**右端**；关闭后中央内容顶栏右端保留恢复入口
 * （见 `AgentToggle`）。开合与宽度是外壳布局偏好，跨模块、刷新后一致。
 */
export function AgentDock({ rail = false, toggleRef }: AgentDockProps) {
  const { agentOpen, agentWidth } = useChromeLayout()
  /**
   * 当前页面上下文行（设计 A 的右栏形态）。页面名来自 `pageTitleForPath`，
   * 不在这里另维护一份“路由→标题”映射；未配置模型时也显示，
   * 因为它是位置提示，不是运行状态。
   */
  const pageLabel = pageTitleForPath(useLocation().pathname)
  /** 草稿在这里，而不是面板内部：关闭面板/切换模块都不丢输入。 */
  const [draft, setDraft] = useState('')

  function close() {
    setAgentOpen(false)
  }

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== 'Escape') return
    event.stopPropagation()
    close()
  }

  return (
    <>
      {agentOpen ? (
        <PaneResizer
          label="调整 Agent 宽度"
          invert
          value={agentWidth}
          min={AGENT_MIN_WIDTH}
          max={AGENT_MAX_WIDTH}
          onChange={setAgentWidth}
          onReset={resetAgentWidth}
          className="sticky top-0 hidden h-dvh md:block"
        />
      ) : null}
      {rail && !agentOpen ? (
        <div className="flex w-11 shrink-0 flex-col items-center gap-2 border-l border-[var(--border)] bg-[var(--panel-bg)] py-2">
          <AgentToggle buttonRef={toggleRef} className="h-9 w-9 p-0" />
        </div>
      ) : null}
      <aside
        id="agent-dock"
        aria-label="Agent"
        // 关闭时面板内容（标题行 + 面板体）整体不挂载，display 由 `.hidden` 负责；
        // 容器本身保留，`aria-controls` 的指向始终有效。

        onKeyDown={onKeyDown}
        style={{ width: 'min(var(--shell-agent-width), calc(100vw - 3rem))', minWidth: '12rem' }}
        className={cn(
          'flex-col border-l border-[var(--border)] bg-[var(--panel-bg)] shadow-[0_18px_38px_rgba(17,24,39,0.12)]',
          'max-md:fixed max-md:inset-y-0 max-md:right-0 max-md:z-40 md:sticky md:top-0 md:h-dvh',
          agentOpen ? 'flex' : 'hidden',
        )}
      >
        {agentOpen ? (
          <>
            <div data-testid="agent-panel-header" className="flex h-9 shrink-0 items-center gap-2 border-b border-[var(--border)] px-2 md:px-3">
              <p className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--ink)]">知返 Agent</p>
              <Button variant="ghost" aria-label="关闭 Agent" title="关闭 Agent（Esc）" className="h-8 min-h-0 w-8 shrink-0 p-0" onClick={close}>
                <X aria-hidden="true" className="h-4 w-4" />
              </Button>
            </div>
            <p className="shrink-0 border-b border-[var(--border)] px-3 py-2 text-xs text-[var(--secondary)]" data-testid="agent-context-page">
              当前页面：{pageLabel}
            </p>
            <AgentPanel draft={draft} onDraftChange={setDraft} />
          </>
        ) : null}
      </aside>
    </>
  )
}
