import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { AlertCircle, Cpu } from 'lucide-react'
import { Link, useLocation, useMatch } from 'react-router-dom'

import { AgentComposer } from '@/components/layout/AgentComposer'
import { AgentArtifactAnchors } from '@/components/layout/AgentThreadNotices'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { CoachPanelHeader } from '@/components/layout/CoachPanelHeader'
import { ModelGuidance } from '@/components/model/ModelGuidance'
import { ProviderSwitchHint } from '@/components/model/ProviderSwitchHint'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { Spinner } from '@/components/ui/spinner'
import { getAgentCapability } from '@/lib/clients/agent'
import type { AgentCapability } from '@/lib/clients/agent'
import { agentReadiness, type AgentReadiness } from '@/lib/agent-status'
import { agentSession, type AgentDetachReason } from '@/lib/agent/session-store'
import { getConfigStatus } from '@/lib/desktop-config-api'
import { getChromeLayout, setAgentOpen, useAgentFocusSeq, useChromeLayout } from '@/lib/chrome/layout-preferences'
import { currentShellRouteFamily } from '@/lib/chrome/shell-route'
import { SHELL_AGENT_RAIL_WIDTH } from '@/lib/chrome/shell-layout'
import { modelGuidance, type ModelUnavailableReason } from '@/lib/model-guidance'
import { explainerReadFailureReason, usePaneContent } from '@/lib/study-thread/pane-content-state'
import { cn } from '@/lib/utils'

/**
 * 右侧全局 Agent 面板。
 *
 * 边界（`DESKTOP_V1_CONTRACTS.md` §4：`components/agent/**` 归 W2）：
 * - 这里是**壳层的抽屉与就绪判定**，不是第二套 Agent 领域 UI；
 * - 就绪判定读两份只读事实：`/api/desktop/config/status`（有没有 Key）与
 *   `/api/agent/capability`（runtime / profile / 凭证三元状态）。就绪不等于
 *   “有 Key”：运行时未装配时只显示空状态与原因，不渲染可发送的输入框；
 * - 就绪时复用既有 client（`lib/clients/agent`）与 `AgentRunTracker` 轮询，
 *   不在这里自建计时器或事件去重规则；
 * - 一次只跟踪一个 run：运行中不给第二次发送留出"静默丢 run"的路径；
 *   用户关闭面板时停轮询、丢弃在途 `createRun` 结果；导航或渲染崩溃卸载时保留跟踪。
 *
 * 布局（C1 外壳切片）：
 * - 开合与宽度是**外壳布局偏好**（`lib/chrome/layout-preferences.ts`），跨模块、
 *   刷新后一致；关闭后中央内容顶栏右端保留同一入口（`AgentToggle`）；
 * - 面板宽度由壳层的 px 模型决定（`lib/chrome/shell-layout.ts`）：本组件只拿
 *   `--shell-agent-width` CSS 变量（`flex: 0 0 auto`），分隔线在 `AppShell` 里；
 * - **输入草稿与 run 跟踪不在本组件里**：它们属于 `lib/agent/session-store`，
 *   面板只是订阅者 + 渲染者。所以面板因导航被卸载（如进入设置页）时，草稿与
 *   在途 run 都不会丢——但也因此本组件不持任何计时器，轮询归 store。
 */

/**
 * 就绪判定的**所有者不在本文件**：`lib/agent-status.ts`。面板、设置页与线程页
 * 都是它的订阅者，三处各自重算就会在同一条服务端事实上给出不同结论（D-30）。
 * 这里只保留本组件自己的两个本地态（还在读 / 读不到）。
 */
type AgentPanelReadiness = { status: 'loading' } | { status: 'error'; message: string } | AgentReadiness
type Readiness = AgentPanelReadiness | { status: 'explainer-model-unavailable'; reason: ModelUnavailableReason }

/** 装配进行中的重读间隔：足够快让用户看不到“暂不可用”，也不至于打满接口。 */
const RUNTIME_LOADING_RETRY_MS = 400

/**
 * 未就绪/错误状态共用的容器：面板高度由外壳决定，内容超出时只在这里滚，
 * 不会把标题行挤出可视区或顶到 `h-dvh` 之外（F8）。
 * `stateLabel` 省略时，标题本身就是状态句（`no-runtime` 用一个状态 + 一句原因）。
 */
function AgentStateArea({
  testId,
  title,
  stateLabel,
  state,
  role,
  areaRef,
  children,
}: {
  testId: string
  title: string
  stateLabel?: string
  /** 就绪/错误状态（`Readiness.status`），供语义断言读取，不参与任何文案。 */
  state: Readiness['status']
  role?: 'alert'
  areaRef?: RefObject<HTMLDivElement | null>
  children?: ReactNode
}) {
  const isError = state === 'error'
  return (
    <div
      ref={areaRef}
      tabIndex={-1}
      role={role}
      data-testid={testId}
      data-state={state}
      className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto overflow-x-hidden overscroll-contain p-4 text-sm text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
    >
      <div className="space-y-3 rounded-panel border border-[var(--border-soft)] bg-[var(--surface)] p-4 break-words">
        <div className="flex items-start gap-3">
          <span
            className={cn(
              'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-control border',
              isError
                ? 'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]'
                : 'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)]',
            )}
          >
            <Icon icon={isError ? AlertCircle : Cpu} className="size-4" iconClassName="size-4" />
          </span>
          <div className="min-w-0 flex-1 space-y-1">
            <p
              className="text-sm font-semibold leading-5 text-[var(--ink)]"
              data-testid={stateLabel ? undefined : 'agent-readiness-state'}
            >
              {title}
            </p>
            {stateLabel ? (
              <p
                data-testid="agent-readiness-state"
                className="inline-flex rounded-full border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs font-medium text-[var(--secondary)]"
              >
                {stateLabel}
              </p>
            ) : null}
          </div>
        </div>
        <div className="space-y-3 text-detail leading-relaxed text-[var(--secondary)]">
          {children}
        </div>
      </div>
    </div>
  )
}

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '请求失败，请稍后重试'
}

function AgentPanel({
  focusToken,
  threadId,
  onReadinessChange,
}: {
  focusToken: number
  threadId?: string
  /** 输入区在不在：标题行据此决定要不要摆「填一句话」的入口（预设问题）。 */
  onReadinessChange?: (ready: boolean) => void
}) {
  const [agentStatus, setReadiness] = useState<AgentPanelReadiness>({ status: 'loading' })
  const modelBlocker = explainerReadFailureReason(usePaneContent(threadId ?? '').explain)
  const readiness: Readiness = modelBlocker
    ? { status: 'explainer-model-unavailable', reason: modelBlocker }
    : agentStatus
  const [capability, setCapability] = useState<AgentCapability | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const stateAreaRef = useRef<HTMLDivElement | null>(null)
  const lastHandledFocusTokenRef = useRef(0)

  const load = useCallback(() => {
    let cancelled = false
    // 两份事实一起读：`config` 说“有没有 Key”，能力端点说“能不能跑”。
    // 任何一份读不到都不假装就绪。
    Promise.all([getConfigStatus(), getAgentCapability()])
      .then(([config, next]) => {
        if (cancelled) return
        setCapability(next)
        // 旧后端不带凭证字段时，`config/status` 的 `configured` 是同一判据的另一份读法。
        setReadiness(agentReadiness(next, { credentialFallback: config.configured }))
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setReadiness({ status: 'error', message: describeError(reason) })
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => load(), [load, reloadToken])

  // 装配进行中：后端在启动后自己装完，不需要用户刷新或重开面板。只在这一个
  // 可区分状态下重读；变成 ready 或一个确定的失败原因后就停。
  useEffect(() => {
    if (capability?.runtime_state !== 'assembling') return
    const timer = window.setTimeout(() => setReloadToken((value) => value + 1), RUNTIME_LOADING_RETRY_MS)
    return () => window.clearTimeout(timer)
  }, [capability])

  useEffect(() => {
    onReadinessChange?.(readiness.status === 'ready')
  }, [onReadinessChange, readiness.status])

  useEffect(() => {
    if (
      focusToken === 0 ||
      focusToken === lastHandledFocusTokenRef.current ||
      readiness.status === 'loading'
    ) {
      return
    }
    if (readiness.status === 'ready') {
      lastHandledFocusTokenRef.current = focusToken
      return
    }
    lastHandledFocusTokenRef.current = focusToken
    const target = stateAreaRef.current?.querySelector<HTMLElement>('a, button') ?? stateAreaRef.current
    target?.focus()
  }, [focusToken, readiness.status])

  if (readiness.status === 'explainer-model-unavailable') {
    const guidance = modelGuidance(readiness.reason)
    return (
      <AgentStateArea
        areaRef={stateAreaRef}
        testId="agent-explainer-model-unavailable"
        title={guidance.title}
        state="explainer-model-unavailable"
      >
        <ModelGuidance reason={guidance.reason} forExplanation heading={false} actionVariant="primary" />
      </AgentStateArea>
    )
  }

  if (readiness.status === 'loading') {
    return (
      <div
        role="status"
        data-state="loading"
        className="flex min-h-0 flex-1 items-center gap-2 overflow-y-auto px-4 py-6 text-sm text-[var(--secondary)]"
      >
        <Spinner size="sm" />
        <span>正在读取模型配置…</span>
      </div>
    )
  }

  if (readiness.status === 'error') {
    return (
      <AgentStateArea areaRef={stateAreaRef} testId="agent-config-error" title="无法读取模型配置" state="error" role="alert">
        <p>{readiness.message}</p>
        <p>本地笔记、资料与复习不依赖模型，仍可正常使用。</p>
        <Button asChild variant="secondary"><Link to="/settings?tab=settings-learning">打开设置</Link></Button>
      </AgentStateArea>
    )
  }

  if (readiness.status === 'runtime-loading') {
    const guidance = modelGuidance('runtime_loading')
    return (
      <AgentStateArea
        areaRef={stateAreaRef}
        testId="agent-runtime-loading"
        title={guidance.title}
        stateLabel={guidance.stateLabel}
        state="runtime-loading"
      >
        <ModelGuidance reason="runtime_loading" heading={false} />
      </AgentStateArea>
    )
  }

  if (readiness.status === 'no-runtime') {
    const guidance = modelGuidance('no_runtime')
    return (
      <AgentStateArea
        areaRef={stateAreaRef}
        testId="agent-runtime-unavailable"
        title={guidance.title}
        state="no-runtime"
      >
        <ModelGuidance reason="no_runtime" heading={false} />
      </AgentStateArea>
    )
  }

  if (readiness.status === 'no-profile') {
    const guidance = modelGuidance('no_profile')
    return (
      <AgentStateArea areaRef={stateAreaRef} testId="agent-profile-missing" title={guidance.title} stateLabel={guidance.stateLabel} state="no-profile">
        <ModelGuidance reason="no_profile" heading={false} actionVariant="primary" />
      </AgentStateArea>
    )
  }

  if (readiness.status === 'no-active-provider') {
    const guidance = modelGuidance('no_active_provider')
    return (
      <AgentStateArea areaRef={stateAreaRef} testId="agent-no-active-provider" title={guidance.title} stateLabel={guidance.stateLabel} state="no-active-provider">
        <ModelGuidance reason="no_active_provider" heading={false} actionVariant="primary" />
      </AgentStateArea>
    )
  }

  if (readiness.status === 'no-credential') {
    const guidance = modelGuidance('no_credential')
    return (
      <AgentStateArea areaRef={stateAreaRef} testId="agent-unconfigured" title={guidance.title} stateLabel={guidance.stateLabel} state="no-credential">
        <ModelGuidance reason="no_credential" heading={false} actionVariant="primary" />
        {/* 点名「是谁缺凭据」：用户刚给另一个服务商填完密钥时，泛指的文案会被
            读成「刚填的那条没生效」。有可切换目标时就地给出那一步。 */}
        <ProviderSwitchHint capability={capability} onSwitched={() => load()} />
      </AgentStateArea>
    )
  }

  return <AgentComposer focusToken={focusToken} />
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
 * 壳层右栏：一块可拖动改宽度的面板 + 一个唯一开关。
 *
 * 打开时关闭按钮在面板标题**右端**；关闭后中央内容顶栏右端保留恢复入口
 * （见 `AgentToggle`）。开合与宽度是外壳布局偏好，跨模块、刷新后一致。
 */
export function AgentDock({ rail = false, toggleRef }: AgentDockProps) {
  const { pathname } = useLocation()
  const { agentOpen } = useChromeLayout()
  const focusSeq = useAgentFocusSeq()
  const wasOpenRef = useRef(agentOpen)
  const prevFocusSeqRef = useRef(focusSeq)
  const [focusToken, setFocusToken] = useState(0)
  const [composerReady, setComposerReady] = useState(false)
  const handleReadinessChange = useCallback((ready: boolean) => setComposerReady(ready), [])
  const threadId = useMatch('/threads/:threadId')?.params.threadId

  useEffect(() => {
    const openedNow = agentOpen && !wasOpenRef.current
    const focusRequested = agentOpen && focusSeq !== prevFocusSeqRef.current
    if (openedNow || focusRequested) {
      setFocusToken((token) => token + 1)
    }
    wasOpenRef.current = agentOpen
    prevFocusSeqRef.current = focusSeq
  }, [agentOpen, focusSeq])

  // 线程绑定跟随路由（D-32）：离开或切到别的线程时立刻解绑，否则面板会把上一页
  // 的线程当成发送上下文，`remember()` 也会把旧线程写回会话记忆。解绑是幂等的，
  // 所以重复渲染与 StrictMode 都不会把正在用的绑定清掉。
  //
  // 卸载也要解绑：设置页会把整个 `AgentDock` 卸载（`AppShell`），不清理就留下一份
  // 没有 owner 的线程绑定。清理只撤「本实例负责的那条」——切线程时新线程的绑定
  // 已经挂上，旧实例的清理不得把它一并清掉。
  useEffect(() => {
    const boundThreadId = threadId ?? null
    agentSession.releaseStudyThread(boundThreadId)
    return () => {
      agentSession.releaseStudyThreadBinding(boundThreadId)
    }
  }, [threadId])

  useEffect(() => {
    if (!agentOpen) return
    // 即使不能发送，也要恢复本地已保存的工件。线程页由 bindStudyThread 指定对话。
    if (!pathname.startsWith('/threads/')) {
      void agentSession.recover()
      // 首页与笔记页默认是全局学习导航：不沿用刚离开的线程绑定或旧历史。
      if (pathname === '/' || pathname === '/notes') void agentSession.enterGlobalScope()
    }
    return () => {
      const reason: AgentDetachReason =
        currentShellRouteFamily() === 'settings'
          ? 'navigation'
          : getChromeLayout().agentOpen
            ? 'crash'
            : 'panel-closed'
      agentSession.detach(reason)
    }
  }, [agentOpen, pathname])

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== 'Escape') return
    event.stopPropagation()
    setAgentOpen(false)
  }

  return (
    <>
      {agentOpen ? (
        <div
          aria-hidden="true"
          className="fixed inset-0 z-30 bg-[var(--on-surface)]/20 md:hidden"
          onClick={() => setAgentOpen(false)}
        />
      ) : null}
      {rail && !agentOpen ? (
        <div
          className="flex shrink-0 flex-col items-center gap-2 border-l border-[var(--border)] bg-[var(--panel-bg)] py-2"
          // 宽度来自壳层常量：`fitShellColumns` 要把它从三栏可用跨度里扣掉，
          // 两边用同一个数（这里写死 44 就会让夹取和实际渲染差 44px）。
          style={{ width: SHELL_AGENT_RAIL_WIDTH }}
          data-testid="agent-rail"
        >
          <AgentToggle buttonRef={toggleRef} compact className="h-9 w-9 p-0" />
        </div>
      ) : null}
      <aside
        id="agent-dock"
        data-shell-leaf="agent"
        aria-label="Agent"
        // 关闭时面板内容（标题行 + 面板体）整体不挂载，display 由 `.hidden` 负责；
        // 容器本身保留，`aria-controls` 的指向始终有效。

        onKeyDown={onKeyDown}
        // px 宽度来自壳层的唯一夹取入口（`fitShellColumns`）。拖动期间 AppShell
        // 直接改这个 CSS 变量，不触发 React 重渲染；没有 px 最小值，预览才能
        // 在松手前显示「拖到折叠阈值以下」的意图。
        style={{
          flex: '0 0 auto',
          width: 'var(--shell-agent-width)',
          minWidth: 0,
          contain: 'layout style',
        }}
        className={cn(
          'flex-col overflow-hidden border-l border-[var(--border)] bg-[var(--panel-bg)] shadow-panel',
          'max-md:fixed max-md:inset-y-0 max-md:right-0 max-md:z-40 md:sticky md:top-0 md:h-dvh',
          agentOpen ? 'flex' : 'hidden',
        )}
      >
        {agentOpen ? (
          <div className="motion-panel-enter-right flex min-h-0 min-w-0 flex-1 flex-col">
            <CoachPanelHeader threadId={threadId} promptsAvailable={composerReady} />
            {/*
              图解入口不放在消息流里：已保存的工件不依赖模型可用，运行时缺失时
              也要能从右栏定位到中央（DEF-07：不需要模型的能力不应随模型不可用而消失）。
            */}
            <AgentArtifactAnchors />
            <AgentPanel focusToken={focusToken} threadId={threadId} onReadinessChange={handleReadinessChange} />
          </div>
        ) : null}
      </aside>
    </>
  )
}
