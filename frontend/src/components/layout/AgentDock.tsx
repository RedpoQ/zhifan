import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { ArrowDown, Send, Square, X } from 'lucide-react'
import { Link, useLocation, useNavigate } from 'react-router-dom'

import { AgentToggle } from '@/components/layout/AgentToggle'
import { ModelGuidance } from '@/components/model/ModelGuidance'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { getAgentCapability, TERMINAL_RUN_STATES } from '@/lib/clients/agent'
import type { AgentCapability, RunState, TeachingMode } from '@/lib/clients/agent'
import type { RunTrackerSnapshot } from '@/lib/clients/agent-runs'
import {
  agentSession,
  isFinishedMessage,
  messageStateLabel,
  type AgentContextSelection,
  type AgentDetachReason,
  type AgentMessage,
  type AgentNoteDraft,
  type ToolActionFeedback,
} from '@/lib/agent/session-store'
import { getLearningUnits } from '@/lib/api'
import { ProviderSwitchHint } from '@/components/model/ProviderSwitchHint'
import { listGoals } from '@/lib/clients/goals'
import { currentShellRouteFamily } from '@/lib/chrome/shell-route'
import { WORKSPACE_PATH, pageTitleForPath } from '@/lib/routes'
import { openContent } from '@/lib/workspace/open-content'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { getConfigStatus, type ConfigStatus } from '@/lib/desktop-config-api'
import { getChromeLayout, setAgentOpen, useAgentFocusSeq, useChromeLayout } from '@/lib/chrome/layout-preferences'
import { SHELL_AGENT_RAIL_WIDTH } from '@/lib/chrome/shell-layout'
import { modelGuidance } from '@/lib/model-guidance'
import { challengeFacts } from '@/lib/study-thread/challenge-snapshot'
import {
  describeActionState,
  describeTool,
  type ToolActionPreview,
  type ToolActionView,
} from '@/lib/agent/tool-actions'
import {
  threadWorkbenchBridge,
  useThreadWorkbenchBridge,
} from '@/lib/study-thread/thread-workbench-bridge'
import { useStreamingAutoscroll } from '@/lib/use-streaming-autoscroll'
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
 * 就绪是三件事，不是一件：
 * - `no-runtime`：本次构建没有装配 Agent 运行时。与 Key、与模型都无关，
 *   即使 Key 已配也发不出去，所以这里**不渲染输入框**；
 * - `no-profile`：有运行时但没有模型路由（provider profile）；
 * - `no-active-provider`：有运行时、有多个 Provider，但用户没有选定 Agent 要
 *   使用哪一个。这个状态不是凭证问题（`credential_configured` 在未选择时恒为
 *   false），所以不能说“去配置 Key”；
 * - `no-credential`：有运行时、有路由、已选定 Provider，但没有本地凭证；
 * - `ready`：以上齐备，才出现可发送的输入。
 *
 * 旧判据只有“有没有 Key”（`ConfigStatus.configured`），它回答的是凭证问题，
 * 却曾被当成“能不能跑”的答案（P0-F）。
 */
type Readiness =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'no-runtime' }
  | { status: 'no-profile' }
  | { status: 'no-active-provider' }
  | { status: 'no-credential' }
  | { status: 'ready' }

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
  return (
    <div
      ref={areaRef}
      tabIndex={-1}
      role={role}
      data-testid={testId}
      data-state={state}
      className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-4 py-6 text-sm text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
    >
      <p
        className="font-semibold text-[var(--ink)]"
        data-testid={stateLabel ? undefined : 'agent-readiness-state'}
      >
        {title}
      </p>
      {stateLabel ? <p data-testid="agent-readiness-state">{stateLabel}</p> : null}
      {children}
    </div>
  )
}

function readinessFrom(config: ConfigStatus, capability: AgentCapability): Readiness {
  // 顺序有意：运行时未装配优先。此时“配了 Key 就能用”是不成立的，
  // 先报凭证问题会让用户去改一个改不好这件事的地方。
  if (!capability.runtime_ready) return { status: 'no-runtime' }
  if (!capability.profile_ready) return { status: 'no-profile' }
  // 未选择先于凭证：后端在「有多个 Provider 但没有 active」时拒跑，
  // `credential_configured` 此时恒为 false；从它反推会把用户送去加 Key，
  // 而加 Key 解决不了未选择。`reason` 是后端判定的权威事实，
  // `selectionReady === false` 是同一事实的布尔形态（旧后端不带时不影响）。
  if (capability.reason === 'no_active_provider' || capability.selectionReady === false) {
    return { status: 'no-active-provider' }
  }
  // 能力端点是凭证判据的来源；旧后端不带该字段时回落到 config/status 的同一判据。
  const credentialConfigured = capability.credential_configured ?? config.configured
  if (!credentialConfigured) return { status: 'no-credential' }
  return { status: 'ready' }
}

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '请求失败，请稍后重试'
}

function isTerminal(snapshot: RunTrackerSnapshot | null): boolean {
  if (!snapshot) return false
  return snapshot.state === 'completed' || snapshot.state === 'failed' || snapshot.state === 'cancelled' || snapshot.state === 'interrupted'
}

function AgentPanel({ focusToken }: { focusToken: number }) {
  const [readiness, setReadiness] = useState<Readiness>({ status: 'loading' })
  const [capability, setCapability] = useState<AgentCapability | null>(null)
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
        setReadiness(readinessFrom(config, next))
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setReadiness({ status: 'error', message: describeError(reason) })
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => load(), [load])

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

  if (readiness.status === 'loading') {
    return (
      <p role="status" data-state="loading" className="min-h-0 flex-1 overflow-y-auto px-4 py-6 text-sm text-[var(--secondary)]">
        正在读取模型配置…
      </p>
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

  return (
    <>
      <p
        data-testid="agent-readiness-state"
        data-state="ready"
        className="shrink-0 border-b border-[var(--border)] px-3 py-2 text-xs text-[var(--secondary)]"
      >
        教练已就绪
      </p>
      <AgentComposer focusToken={focusToken} />
    </>
  )
}

/**
 * 输入区 + 当前 run 的展示。**不持任何生命周期**：状态全在
 * `lib/agent/session-store`，本组件只订阅并调用它。
 *
 * 卸载不是“关闭面板”：外层换成设置布局时也会卸载，那时 run 必须继续被跟踪。
 * 所以卸载清理只上报“我因为什么不在了”，由 store 决定是否保留：
 * - 外壳已切到设置族 → `'navigation'`：保留草稿、继续轮询；
 * - 其它（用户点关闭 / Esc / 卸载整棵应用）→ `'panel-closed'`：既有契约 W-1，
 *   停止轮询、中止在途 `createRun` 并丢弃它的结果。
 */
/**
 * 订阅运行状态（`sending` / `run` / `error`）。
 *
 * 用「订阅 → setState 镜像」而不是 `useSyncExternalStore`：后者在 jsdom + `act`
 * 下的首次通知偶尔赶不上同一次事件之后的那一帧。草稿不走这条通道（它有本地状态），
 * 所以这里只影响“正在跑 / 报错”的展示；用 waitFor 的用例对此不敏感，但少一层坑更好。
 */
/**
 * 订阅会话快照。
 *
 * 用「订阅 → setState 镜像」而不是 `useSyncExternalStore`：后者在 jsdom + `act`
 * 下的首次通知偶尔赶不上同一次事件之后的那一帧（`AgentDock.learning-loop.test.tsx`
 * 的 stale 解除入口就是这种时序）。
 *
 * 这条通道有一个已知边界：写在 render 与订阅之间的 store 变更会丢（撕裂），面板
 * 会停在上一个快照。因此 store 侧保证「用户动作即使不改变值也 emit」
 * （`session-store::setTeachingMode`），下一次交互就能把订阅者拉回当前快照。
 */
function useAgentSession() {
  const [snapshot, setSnapshot] = useState(() => agentSession.getSnapshot())
  useEffect(
    () => agentSession.subscribe(() => setSnapshot(agentSession.getSnapshot())),
    [],
  )
  return snapshot
}

/** 当前对话的一条消息；助手消息按 run 的真实终态标注，不冒充完成。 */
function MessageBubble({
  message,
  onSaveNote,
  onCaptureCheckpoint,
}: {
  message: AgentMessage
  onSaveNote: (message: AgentMessage) => void
  onCaptureCheckpoint?: ((quote: string) => void) | null
}) {
  const label = messageStateLabel(message)
  const isAssistant = message.role === 'assistant'
  const finished = isFinishedMessage(message)
  return (
    <li
      data-testid={`agent-message-${message.role}`}
      data-state={isAssistant ? label ?? 'completed' : 'user'}
      className="space-y-1"
    >
      <p className="text-xs text-[var(--secondary)]">{isAssistant ? '知返' : '我'}</p>
      <p className="whitespace-pre-wrap leading-6 text-[var(--ink)]">{message.content}</p>
      {label ? (
        <p data-testid="agent-message-incomplete" className="text-xs text-[var(--secondary)]">
          {label}：这条回复没有完整生成，内容仅供参考。
        </p>
      ) : null}
      {isAssistant && finished && message.content.trim() ? (
        <div className="flex flex-wrap gap-1">
          <Button variant="ghost" className="h-8 min-h-0 px-2 text-xs" onClick={() => onSaveNote(message)}>
            保存为笔记…
          </Button>
          {/* 线程里把教练原话一键追加到当前草稿，保留在既有草稿存储中。 */}
          {onCaptureCheckpoint ? (
            <Button
              variant="ghost"
              className="h-8 min-h-0 px-2 text-xs"
              data-testid="agent-append-to-draft"
              onClick={() => onCaptureCheckpoint(message.content.trim())}
            >
              追加到草稿
            </Button>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}

/** 保存笔记：预览 → 编辑 → 确认。写入走既有笔记 owner（幂等 noteId）。 */
function NoteDraftEditor({ note }: { note: AgentNoteDraft }) {
  const navigate = useNavigate()
  // Initialised from the draft; the parent keys this component by run id, so a
  // different reply gets a fresh editor without an effect resetting state.
  const [title, setTitle] = useState(note.title)
  const [body, setBody] = useState(note.body)
  const titleRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    // The draft opens at the bottom of a scrollable panel; without this the user
    // (and any script) sees the editor cut off below the fold. Scroll it into the
    // visible area and put the cursor where editing starts.
    // `scrollIntoView` is not implemented by every DOM host (jsdom in tests);
    // the focus call is the part that must not be skipped.
    if (typeof titleRef.current?.scrollIntoView === 'function') {
      titleRef.current.scrollIntoView({ block: 'nearest' })
    }
    titleRef.current?.focus()
  }, [])

  function openSavedNote() {
    if (!note.savedNoteId || note.savedRevision === null) return
    openContent({ kind: 'note', id: note.savedNoteId, revision: note.savedRevision })
    navigate(WORKSPACE_PATH)
  }

  return (
    <section
      data-testid="agent-note-draft"
      className="mt-2 space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-3"
    >
      <p className="text-xs font-semibold text-[var(--ink)]">保存为笔记（先确认内容）</p>
      <label className="block text-xs text-[var(--secondary)]" htmlFor="agent-note-title">标题</label>
      <input
        id="agent-note-title"
        ref={titleRef}
        value={title}
        onChange={(event) => {
          setTitle(event.target.value)
          agentSession.updateNoteDraft({ title: event.target.value })
        }}
        className="w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
      />
      <label className="block text-xs text-[var(--secondary)]" htmlFor="agent-note-body">正文</label>
      <textarea
        id="agent-note-body"
        value={body}
        rows={8}
        onChange={(event) => {
          setBody(event.target.value)
          agentSession.updateNoteDraft({ body: event.target.value })
        }}
        className="w-full resize-y rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
      />
      {note.error ? (
        <p role="alert" data-testid="agent-note-error" className="text-xs text-[var(--secondary)]">{note.error}</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="primary"
          onClick={() => void agentSession.saveNote()}
          disabled={note.saving || Boolean(note.savedNoteId)}
        >
          {note.saving ? '保存中…' : note.linkPending ? '重试关联目标' : '确认保存'}
        </Button>
        {note.savedNoteId ? (
          <Button variant="secondary" onClick={openSavedNote} data-testid="agent-note-open">
            在中央工作区打开
          </Button>
        ) : null}
        <Button variant="ghost" onClick={() => agentSession.closeNoteDraft()} disabled={note.saving}>
          取消
        </Button>
        <span data-testid="agent-note-state" className="ml-auto text-xs text-[var(--secondary)]">
          {note.savedNoteId
            ? note.linkPending
              ? '已保存；关联目标待重试'
              : '已保存到笔记'
            : '尚未保存'}
        </span>
      </div>
    </section>
  )
}

/**
 * 学习状态快照（`learningState`）的预览：逐字段渲染发送给模型的**全部**内容。
 *
 * 三种状态互不混用（ADR agent-learning-loop-continuity §1.3.8）：
 * - `prepared` 准备发送：预览接口返回、尚未创建 run；
 * - `sent` 实际发送：该 run 自己存下的 `learningContext`（注明 run 编号），不是重新解析；
 * - 未提供：`null`、`{state: 'not_provided'}`、`omitted > 0` 的截断——显示「未提供」「已截断 N 条」，
 *   绝不显示成 0 或空。
 *
 * 字段路径与后端 `render_context_sections()` 的 JSON 逐一对应（数组记为 `path[]`）；
 * 面板不挑字段，所以「面板字段集合 == prompt 字段集合」靠遍历而不是靠手写清单成立。
 */
type StateField = { path: string; value: unknown; parent: Record<string, unknown> | null }

function collectStateFields(
  value: unknown,
  path: string,
  parent: Record<string, unknown> | null,
  into: StateField[],
): StateField[] {
  if (Array.isArray(value)) {
    if (value.length === 0) {
      into.push({ path: `${path}[]`, value, parent })
    } else {
      for (const child of value) collectStateFields(child, `${path}[]`, parent, into)
    }
    return into
  }
  if (value !== null && typeof value === 'object') {
    const record = value as Record<string, unknown>
    const keys = Object.keys(record)
    if (keys.length === 0) {
      into.push({ path, value, parent })
    } else {
      for (const key of keys) {
        collectStateFields(record[key], path ? `${path}.${key}` : key, record, into)
      }
    }
    return into
  }
  into.push({ path, value, parent })
  return into
}

function describeStateField(field: StateField): { text: string; provided: boolean } {
  const { path, value, parent } = field
  const key = path.slice(path.lastIndexOf('.') + 1).replace(/\[\]$/, '')
  if (value === null || value === undefined) return { text: '未提供', provided: false }
  if (key === 'state' && value === 'not_provided') return { text: '未提供', provided: false }
  if (key === 'omitted' && typeof value === 'number') {
    return value > 0
      ? { text: `已截断 ${value} 条未显示`, provided: false }
      : { text: '未截断', provided: true }
  }
  if (Array.isArray(value)) {
    const omitted = typeof parent?.omitted === 'number' ? parent.omitted : 0
    return omitted > 0
      ? { text: `未提供（已截断 ${omitted} 条）`, provided: false }
      : { text: '（空）', provided: true }
  }
  if (key === 'count' && typeof value === 'number' && parent?.countComplete === false) {
    return { text: `${value}（下界：读取窗口已满，可能更多）`, provided: true }
  }
  if (typeof value === 'object') return { text: '（空）', provided: true }
  if (typeof value === 'boolean') return { text: value ? '是' : '否', provided: true }
  return { text: String(value), provided: true }
}

const STATE_GROUP_LABELS: Record<string, string> = {
  user_reported: '用户自己报告的',
  system_judged: '系统判定的',
  observed: '系统观察到的',
}

const RUN_STATE_LABELS: Record<RunState, string> = {
  queued: '正在准备回复…',
  running: '教练正在思考并回复…',
  awaiting_confirmation: '等待你确认内容改动',
  completed: '本轮回复已完成',
  failed: '本轮回复未能完成',
  cancelled: '已停止本轮回复',
  interrupted: '本轮回复已中断',
}

function LearningStateView({
  state,
  status,
  runId,
}: {
  state: Record<string, unknown>
  status: 'prepared' | 'sent'
  runId?: string
}) {
  const fields = collectStateFields(state, '', null, [])
  return (
    <details
      data-testid={`agent-learning-state-${status}`}
      data-state-status={status}
      className="mt-2 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
    >
      <summary className="cursor-pointer select-none text-[var(--secondary)] hover:text-[var(--ink)]">
        {status === 'prepared' ? '查看即将附带的学习记录详情' : '查看本轮已发送的学习记录详情'}
      </summary>
      <div className="mt-2 space-y-1 border-t border-[var(--border-soft)] pt-2">
        <p data-testid={`agent-learning-state-${status}-title`} className="text-[var(--secondary)]">
          {status === 'prepared'
            ? '准备发送（发送前预览，尚未发出）'
            : `本轮实际发送（记录编号 ${runId ?? '未知'}）`}
        </p>
        {Object.keys(state).map((group) => (
          <div key={group} data-testid={`agent-learning-state-group-${group}`} className="space-y-1">
            <p className="text-[var(--ink)]">
              {STATE_GROUP_LABELS[group] ?? group}
            </p>
            <dl className="space-y-1 pl-2">
              {fields
                .filter((field) => field.path === group || /^[^.[]+/.exec(field.path)?.[0] === group)
                .map((field, index) => {
                  const described = describeStateField(field)
                  return (
                    <div
                      key={`${field.path}#${index}`}
                      data-field-path={field.path}
                      data-field-provided={described.provided ? 'yes' : 'no'}
                    >
                      <dt className="inline break-all text-[var(--secondary)]">{field.path}：</dt>
                      <dd
                        className={
                          described.provided
                            ? 'inline break-all text-[var(--ink)]'
                            : 'inline break-all text-[var(--secondary)]'
                        }
                      >
                        {described.text}
                      </dd>
                    </div>
                  )
                })}
            </dl>
          </div>
        ))}
      </div>
    </details>
  )
}

/**
 * 确认前的变更预览：让用户**逐字**看到要写进去的内容。
 *
 * 为什么不是摘要：一次写入有副作用，而 160 字的单行 JSON 既看不到完整正文，
 * 也看不出到底改了哪几个字段。这里直接放服务端校验后的可见标题/正文（或具体 patch
 * 字段），长内容在固定高度里滚动，全文仍在 DOM 里可核对。
 *
 * 只展示内容，不做判定：不预选「接受」、不推断是否安全、不声称已保存。
 */
function ActionPreview({ preview }: { preview: ToolActionPreview }) {
  if (preview.kind === 'note-create') {
    return (
      <div
        data-testid="agent-action-preview"
        data-preview-kind="note-create"
        className="space-y-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-2"
      >
        <p className="text-[var(--secondary)]">会新建一篇笔记</p>
        <p
          data-testid="agent-action-preview-title"
          className="whitespace-pre-wrap break-words font-medium text-[var(--ink)]"
        >
          {preview.title || '（没有标题）'}
        </p>
        <p className="text-[var(--secondary)]">正文（{preview.body.length} 字）</p>
        <div
          data-testid="agent-action-preview-body"
          className="max-h-56 overflow-auto whitespace-pre-wrap break-words rounded-control bg-[var(--surface-soft)] px-2 py-1 leading-5 text-[var(--ink)]"
        >
          {preview.body || '（正文为空）'}
        </div>
      </div>
    )
  }

  return (
    <div
      data-testid="agent-action-preview"
      data-preview-kind="note-patch"
      className="space-y-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-2"
    >
      <p className="text-[var(--secondary)]">
        会改动这篇笔记：
        <span className="break-all text-[var(--ink)]">{preview.noteId ?? '（未给出标识）'}</span>
        {preview.expectedRevision !== null ? ` · 基于版本 ${preview.expectedRevision}` : ''}
      </p>
      {preview.fields.map((field) => (
        <div key={field.field} data-testid={`agent-action-preview-field-${field.field}`}>
          <p className="text-[var(--secondary)]">
            {field.field === 'title' ? '新的标题' : '新的正文'}
            {field.field === 'body' ? `（${field.value.length} 字）` : ''}
          </p>
          <div className="max-h-56 overflow-auto whitespace-pre-wrap break-words rounded-control bg-[var(--surface-soft)] px-2 py-1 leading-5 text-[var(--ink)]">
            {field.value || '（清空）'}
          </div>
        </div>
      ))}
    </div>
  )
}

/**
 * 动作面板：run 停下来等用户决定，或刚从服务端拿到这个动作的结果。
 *
 * 三类事实各自说话，不混在一起：
 * - **提议**（`tool_proposed`）：让人知道「要改什么」，只有带服务端 `actionId`
 *   的那一条才出现「接受/拒绝」；
 * - **这次决定**（confirm/reject 的 HTTP 响应）：只说「已确认，等结果」或「已拒绝」，
 *   绝不宣布「改好了」；
 * - **执行结果**（`tool_result` 的 applied / already_applied / failed）：这才是
 *   「改动完成/没有完成」的唯一来源。
 *
 * 关于 `callId`：它只用于关联遥测与展示（`data-call-id`），**不参与任何命令**。
 * 没有 `actionId` 的动作不会出现可点按钮。
 */
function ToolActionPanel({
  toolActions,
  feedback,
  awaitingConfirmation,
  onConfirm,
  onReject,
}: {
  toolActions: ToolActionView[]
  feedback: ToolActionFeedback | null
  awaitingConfirmation: boolean
  onConfirm: (actionId: string) => void
  onReject: (actionId: string) => void
}) {
  const working = feedback?.status === 'working' ? feedback.actionId : null
  const nothingToShow = toolActions.length === 0
  return (
    <section
      data-testid="agent-tool-actions"
      data-state={awaitingConfirmation ? 'awaiting_confirmation' : 'settled'}
      aria-label={awaitingConfirmation ? '等待确认的改动' : '这次对话里的内容改动'}
      className="space-y-2 rounded-card border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] p-3 text-xs"
    >
      <p className="font-semibold text-[var(--ink)]">
        {awaitingConfirmation ? '教练想改动你的学习内容，需要你确认' : '这次对话里的内容改动'}
      </p>
      {nothingToShow ? (
        <p className="leading-5 text-[var(--secondary)]">
          这次对话停在等待确认，但还没有读到要改动什么；如果一直停在这里，可以点「停止」。
        </p>
      ) : (
        <ul className="space-y-3">
          {toolActions.map((action) => {
            const state = describeActionState(action)
            const busy = working === action.actionId
            // 只有「这次对话仍在等确认」才给按钮：运行已经往下走了，再点也只是
            // 让服务端拒一次（RUN_CANCELLED / 已处理），那不是用户需要的动作。
            const canDecide =
              awaitingConfirmation && action.status === 'proposed' && Boolean(action.actionId)
            return (
              <li
                key={action.key}
                data-testid="agent-tool-action"
                data-status={action.status}
                data-action-id={action.actionId || undefined}
                data-fact-source={action.factSource}
                data-linked-by={action.linkedBy ?? undefined}
                data-call-id={action.callId ?? undefined}
                className="space-y-1 border-t border-[var(--border-soft)] pt-2 first:border-t-0 first:pt-0"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-1">
                  <p className="text-[var(--ink)]" title={action.tool ?? undefined}>
                    {describeTool(action.tool)}
                  </p>
                  <span
                    data-testid="agent-action-state"
                    data-tone={state.tone}
                    className={
                      state.tone === 'failed'
                        ? 'text-[var(--error-text)]'
                        : 'text-[var(--secondary)]'
                    }
                  >
                    {state.label}
                  </span>
                </div>
                {/* 有预览时「对象 + 版本」已经在预览里；不重复两遍同一事实。 */}
                {action.target && !action.preview ? (
                  <p
                    data-testid="agent-action-target"
                    className="break-all leading-5 text-[var(--secondary)]"
                  >
                    要改的内容：{action.target.resourceId}
                    {action.target.expectedRevision !== null
                      ? ` · 基于版本 ${action.target.expectedRevision}`
                      : ''}
                  </p>
                ) : null}
                {action.preview ? (
                  <ActionPreview preview={action.preview} />
                ) : action.summary ? (
                  <p className="break-all leading-5 text-[var(--secondary)]">{action.summary}</p>
                ) : null}
                {action.detail ? (
                  <p
                    data-testid="agent-action-detail"
                    className="leading-5 text-[var(--error-text)]"
                  >
                    {action.detail}
                  </p>
                ) : null}
                {action.resultNote ? (
                  <p data-testid="agent-action-result" className="leading-5 text-[var(--secondary)]">
                    结果：{action.resultNote}
                  </p>
                ) : null}
                {canDecide ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant="primary"
                      className="h-7 min-h-0 px-2 text-xs"
                      data-testid="agent-action-confirm"
                      disabled={busy}
                      onClick={() => onConfirm(action.actionId)}
                    >
                      {busy ? '处理中…' : '接受'}
                    </Button>
                    <Button
                      type="button"
                      variant="secondary"
                      className="h-7 min-h-0 px-2 text-xs"
                      data-testid="agent-action-reject"
                      disabled={busy}
                      onClick={() => onReject(action.actionId)}
                    >
                      拒绝
                    </Button>
                  </div>
                ) : action.status === 'proposed' && action.actionId ? (
                  <p
                    data-testid="agent-action-orphan"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这次对话已经不在等待确认，这条提议不会再执行。
                  </p>
                ) : action.status === 'proposed' ? (
                  <p
                    data-testid="agent-action-missing-id"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这是模型的工具调用记录（没有确认凭据），不在这里处理；需要你确认的改动会单独出现。
                  </p>
                ) : null}
                {action.requestUncertain ? (
                  <p
                    data-testid="agent-action-uncertain"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这次决定是否已经送达还不确定，不会自动重发；请看下面的状态说明。
                  </p>
                ) : null}
              </li>
            )
          })}
        </ul>
      )}
      {feedback ? (
        <p
          role={feedback.status === 'failed' ? 'alert' : 'status'}
          data-testid="agent-action-feedback"
          data-status={feedback.status}
          className="leading-5 text-[var(--secondary)]"
        >
          {feedback.status === 'working' ? '正在把你的决定告诉本地服务…' : feedback.message}
        </p>
      ) : null}
    </section>
  )
}

/**
 * 显式学习上下文：可选目标 + 可选的当前资料学习单元。
 *
 * 两个不变量：
 * - 列表与预览**按需加载**（展开时才读），面板打开不额外发请求；
 * - 选中后的预览正文就是发送内容（同一服务端解析函数），改动选择立即重新预览，
 *   因此"看到的是旧的、发出去是新的"这条路径被服务端 stamp 一起挡住。
 */
function LearningContextSection() {
  const { context, run } = useAgentSession()
  // 该 run 自己存下的、真正发出去的上下文（回读，不是重新解析）。
  const sentState = run?.run?.learningContext?.learningState ?? null
  const [open, setOpen] = useState(false)
  const [goals, setGoals] = useState<{ id: string; name: string }[] | null>(null)
  const [loaded, setLoaded] = useState(false)
  const documentId = useCurrentDocumentId()
  const [units, setUnits] = useState<{ id: string; title: string }[]>([])
  const bridge = useThreadWorkbenchBridge()

  const isThreadContext = Boolean(context.selection.studyThreadId)
  const threadPreview = context.preview?.thread ?? null

  function loadGoals(): void {
    listGoals()
      .then((result) => {
        setGoals(
          result.goals
            .filter((goal) => goal.lifecycleStatus !== 'archived')
            .map((goal) => ({ id: goal.id, name: goal.name ?? goal.id })),
        )
      })
      .catch(() => setGoals([]))
  }

  useEffect(() => {
    if (!open || !documentId) return
    let cancelled = false
    getLearningUnits(documentId)
      .then((result) => {
        if (!cancelled) setUnits(result.units.map((unit) => ({ id: unit.id, title: unit.title })))
      })
      .catch(() => {
        if (!cancelled) setUnits([])
      })
    return () => {
      cancelled = true
    }
  }, [open, documentId])

  function change(patchValue: Partial<AgentContextSelection>) {
    // A unit always belongs to the document open right now; the id is part of the
    // selection so the preview and the run agree on which document it is.
    const next: AgentContextSelection = { ...context.selection, ...patchValue }
    if ('learningUnitId' in patchValue) {
      next.documentId = patchValue.learningUnitId ? documentId : null
    }
    if (!next.documentId) next.learningUnitId = null
    void agentSession.setContext(next)
  }

  useEffect(() => {
    // The open document changed while a unit from the old one was selected: drop
    // the unit instead of sending a material from a document the user left.
    if (!open) return
    const { learningUnitId, documentId: selectedDocumentId } = context.selection
    if (learningUnitId && selectedDocumentId !== documentId) {
      void agentSession.setContext({
        ...context.selection,
        documentId,
        learningUnitId: null,
      })
    }
  }, [open, documentId, context.selection])

  const selectedGoal = goals?.find((goal) => goal.id === context.selection.goalId) ?? null
  const selectedUnit =
    units.find((unit) => unit.id === context.selection.learningUnitId) ?? null
  const summary =
    context.preview?.goal || context.preview?.material
      ? [
          context.preview.goal ? `目标「${context.preview.goal.name}」` : null,
          context.preview.material ? `单元「${context.preview.material.unitTitle}」` : null,
        ]
          .filter(Boolean)
          .join(' · ')
      : '不关联目标，也不附加资料'

  if (isThreadContext) {
    return (
      <section data-testid="agent-learning-context" className="shrink-0 border-b border-[var(--border)] px-3 py-2">
        <div className="flex items-center justify-between gap-2">
          <p data-testid="agent-context-summary" className="min-w-0 truncate text-xs text-[var(--secondary)]">
            {threadPreview
              ? `${
                  threadPreview.note?.revision
                    ? '已同步当前课题与最新草稿'
                    : '已同步当前课题（暂无草稿内容）'
                }${
                  threadPreview.checkpoints.length > 0
                    ? ` · ${threadPreview.checkpoints.length} 条学习记录`
                    : ''
                }`
              : `正在同步「${bridge.title ?? '当前课题'}」的学习内容…`}
          </p>
          <Button
            type="button"
            variant="ghost"
            className="h-7 min-h-0 shrink-0 px-2 text-xs"
            disabled={context.loading}
            onClick={() => void agentSession.confirmContext()}
          >
            刷新
          </Button>
        </div>
        {context.error ? (
          <p role="status" data-testid="agent-context-error" className="mt-2 text-xs leading-5 text-[var(--secondary)]">
            {context.error}
          </p>
        ) : null}
        {context.stale ? (
          <div className="mt-2 space-y-1">
            <p role="status" data-testid="agent-context-stale" className="text-xs leading-5 text-[var(--secondary)]">
              草稿或课题内容有更新，确认同步后再继续发送。
            </p>
            <Button
              variant="secondary"
              className="h-7 min-h-0 px-2 text-xs"
              data-testid="agent-context-confirm"
              onClick={() => void agentSession.confirmContext()}
              disabled={context.loading}
            >
              同步最新内容
            </Button>
          </div>
        ) : null}
      </section>
    )
  }

  return (
    <section data-testid="agent-learning-context" className="shrink-0 border-b border-[var(--border)] px-3 py-2">
      <button
        type="button"
        className="flex w-full items-center justify-between text-left text-xs text-[var(--secondary)]"
        aria-expanded={open}
        data-testid="agent-context-toggle"
        onClick={() => {
          const next = !open
          setOpen(next)
          if (next && !loaded) {
            setLoaded(true)
            loadGoals()
          }
        }}
      >
        <span>{open ? '收起学习上下文' : '选择学习上下文（可选）'}</span>
        <span aria-hidden="true">{open ? '−' : '＋'}</span>
      </button>
      <p data-testid="agent-context-summary" className="mt-1 text-xs leading-5 text-[var(--secondary)]">
        本次：{summary}
      </p>
      {open ? (
        <div className="mt-2 space-y-2">
          <label className="block text-xs text-[var(--secondary)]" htmlFor="agent-context-goal">学习目标</label>
          <select
            id="agent-context-goal"
            data-testid="agent-context-goal"
            value={context.selection.goalId ?? ''}
            onChange={(event) => change({ goalId: event.target.value || null })}
            className="w-full rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-sm text-[var(--ink)]"
          >
            <option value="">不关联目标</option>
            {(goals ?? []).map((goal) => (
              <option key={goal.id} value={goal.id}>{goal.name}</option>
            ))}
          </select>
          {goals !== null && goals.length === 0 ? (
            <p className="text-xs text-[var(--secondary)]">还没有可关联的目标；可以先去 /goals 建一个，或者直接提问。</p>
          ) : null}
          <label className="block text-xs text-[var(--secondary)]" htmlFor="agent-context-unit">当前资料的学习单元</label>
          <select
            id="agent-context-unit"
            data-testid="agent-context-unit"
            value={context.selection.learningUnitId ?? ''}
            onChange={(event) => change({ learningUnitId: event.target.value || null })}
            disabled={!documentId || units.length === 0}
            className="w-full rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-sm text-[var(--ink)]"
          >
            <option value="">不附加资料</option>
            {units.map((unit) => (
              <option key={unit.id} value={unit.id}>{unit.title}</option>
            ))}
          </select>
          {!documentId ? (
            <p className="text-xs text-[var(--secondary)]">当前页面没有资料；资料不是学习的前置条件，可以直接提问。</p>
          ) : null}
          {selectedGoal && !context.preview?.goal ? (
            <p className="text-xs text-[var(--secondary)]">正在准备「{selectedGoal.name}」的发送预览…</p>
          ) : null}
          {selectedUnit && !context.preview?.material ? (
            <p className="text-xs text-[var(--secondary)]">正在准备「{selectedUnit.title}」的发送预览…</p>
          ) : null}
        </div>
      ) : null}
      {context.loading ? (
        <p data-testid="agent-context-loading" className="mt-2 text-xs text-[var(--secondary)]">正在读取将要发送的内容…</p>
      ) : null}
      {context.error ? (
        <p role="status" data-testid="agent-context-error" className="mt-2 text-xs leading-5 text-[var(--secondary)]">
          {context.error}
        </p>
      ) : null}
      {context.stale ? (
        <div className="mt-2 space-y-1">
          <p role="status" data-testid="agent-context-stale" className="text-xs leading-5 text-[var(--secondary)]">
            学习上下文已经更新：下面是最新内容，确认后才能继续发送。
          </p>
          <Button
            variant="secondary"
            className="h-7 min-h-0 px-2 text-xs"
            data-testid="agent-context-confirm"
            onClick={() => void agentSession.confirmContext()}
            disabled={context.loading}
          >
            我确认，用上面的内容发送
          </Button>
        </div>
      ) : null}
      {context.preview?.goal || context.preview?.material || sentState ? (
        <div
          data-testid="agent-context-details"
          className="max-h-56 space-y-2 overflow-y-auto pr-1"
        >
      {context.preview?.goal ? (
        <dl
          data-testid="agent-context-goal-preview"
          className="mt-2 space-y-1 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
        >
          <div>
            <dt className="inline text-[var(--secondary)]">目标名称：</dt>
            <dd className="inline text-[var(--ink)]">{context.preview.goal.name}</dd>
          </div>
          {context.preview.goal.shortName ? (
            <div>
              <dt className="inline text-[var(--secondary)]">简称：</dt>
              <dd className="inline text-[var(--ink)]">{context.preview.goal.shortName}</dd>
            </div>
          ) : null}
          {context.preview.goal.goalKind ? (
            <div>
              <dt className="inline text-[var(--secondary)]">类型：</dt>
              <dd className="inline text-[var(--ink)]">{context.preview.goal.goalKind}</dd>
            </div>
          ) : null}
          {context.preview.goal.deadline ? (
            <div>
              <dt className="inline text-[var(--secondary)]">期望完成日期：</dt>
              <dd className="inline text-[var(--ink)]">{context.preview.goal.deadline}</dd>
            </div>
          ) : null}
          {context.preview.goal.description ? (
            <div>
              <dt className="inline text-[var(--secondary)]">说明：</dt>
              <dd className="inline text-[var(--ink)]">{context.preview.goal.description}</dd>
              {context.preview.goal.descriptionTruncated ? (
                <span className="text-[var(--secondary)]">（目标说明已截断）</span>
              ) : null}
            </div>
          ) : null}
        </dl>
      ) : null}
      {context.preview?.material ? (
        <div data-testid="agent-context-preview" className="mt-2 space-y-1">
          <p className="text-xs text-[var(--secondary)]">
            将发送「{context.preview.material.unitTitle}」的节选：{context.preview.material.charCount} 字
            {context.preview.material.truncated ? `（只发送前 ${context.preview.material.limitChars} 字，其余你看不到、模型也看不到）` : ''}
          </p>
          <p className="text-xs text-[var(--secondary)]">
            资料标题：{context.preview.material.documentTitle || '（读取不到标题）'} · 学习单元：
            {context.preview.material.unitTitle}
          </p>
          <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5 text-[var(--ink)]">
            {context.preview.material.excerpt}
          </pre>
          {context.preview.material.limitations.length ? (
            <ul data-testid="agent-context-limitations" className="space-y-1 text-xs leading-5 text-[var(--secondary)]">
              {context.preview.material.limitations.map((limitation) => (
                <li key={limitation}>材料限制：{limitation}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {context.preview?.learningState ? (
        <LearningStateView state={context.preview.learningState} status="prepared" />
      ) : null}
      {sentState && run ? (
        <LearningStateView state={sentState} status="sent" runId={run.runId} />
      ) : null}
        </div>
      ) : null}
    </section>
  )
}

/**
 * 教学节奏选项。`hint` 说明「选了它会怎样」，尤其要写明：切到直接讲解
 * **会结束当前独立练习**——这是学习者最需要提前知道的一件事（练习中途不会
 * 卡在「等你作答」）。文案是学习语言，不出内部枚举名。
 */
const TEACHING_MODE_OPTIONS: { mode: TeachingMode; label: string; hint: string }[] = [
  { mode: 'guided', label: '先诊后教', hint: '先出一道小题看我卡在哪，再按我的回答讲' },
  { mode: 'direct_answer', label: '直接拆解', hint: '直接讲清（会结束当前独立练习）' },
  { mode: 'independent_practice', label: '直接考我', hint: '先让我自己试，随时可以退出' },
]

const SUGGESTED_PROMPTS: Record<TeachingMode, readonly { label: string; prompt: string }[]> = {
  guided: [
    { label: '先诊再讲', prompt: '先出一道小问题诊断我对当前内容的理解，再按我的回答讲解。' },
    { label: '查漏补缺', prompt: '结合我最近的学习记录，挑一个最容易混淆的点考考我。' },
  ],
  direct_answer: [
    { label: '核心拆解', prompt: '用清晰的结构和一个具体例子，直接拆解当前的核心概念。' },
    { label: '对比区分', prompt: '对比这部分最容易混淆的两个概念，并列出适用条件。' },
  ],
  independent_practice: [
    { label: '出一道选择题', prompt: '围绕当前资料出一道交互选择题考我，先不要给答案。' },
    { label: '出一道简答题', prompt: '围绕当前要点出一道独立作答练习，我答完后再点评。' },
  ],
}

/** 线程里的建议：教练只谈当前草稿/资料，或出迁移题且不提前泄题。 */
const THREAD_SUGGESTED_PROMPTS: Record<TeachingMode, readonly { label: string; prompt: string }[]> = {
  guided: [
    { label: '请看我的草稿', prompt: '请看我当前的作品草稿，指出最关键的表达漏洞或证据边界问题，并告诉我先改哪一处。' },
    { label: '给我看个反例', prompt: '给我看一个具体的反例或边界情况，帮我分辨哪里容易混淆。' },
  ],
  direct_answer: [
    { label: '直接拆解卡点', prompt: '请结合我当前的线程问题和草稿，用步骤和正反边界直接拆解核心机理。' },
    { label: '生成图解对比卡', prompt: '请把当前问题的核心边界整理成一张互动图解卡，包含正反对比、推理步骤和 1 道检验题。' },
  ],
  independent_practice: [
    { label: '让我自己试讲', prompt: '先别给参考解，让我按现在的理解试讲一遍，你帮我听哪一步断了。' },
    { label: '考我一道迁移题', prompt: '保持核心规则不变但换一个新条件考我，先不要提前泄题答案。' },
  ],
}

function AgentComposer({ focusToken = 0 }: { focusToken?: number }) {
  const navigate = useNavigate()
  const location = useLocation()
  const bridge = useThreadWorkbenchBridge()
  const {
    sending,
    error,
    run: snapshot,
    messages,
    transcriptError,
    restoring,
    conversationId,
    blockedRunId,
    teachingMode,
    artifactIds,
    pendingArtifactIds,
    toolActions,
    actionFeedback,
  } = useAgentSession()
  const { note } = useAgentSession()
  const { context } = useAgentSession()
  const inThread = Boolean(context.selection.studyThreadId)
  const threadId = context.selection.studyThreadId ?? bridge.threadId
  const activeThreadMatches = Boolean(threadId && bridge.threadId === threadId)
  const challengeFactsView =
    activeThreadMatches && bridge.challengeSnapshot
      ? challengeFacts(bridge.challengeSnapshot)
      : null
  /**
   * 输入框的即时值：**本地状态驱动渲染**，同时写进 store 的持久单元。
   *
   * 为什么不用 store → 渲染：外部订阅的通知在 jsdom + `act` 下偶尔晚一帧，那一帧
   * 里发送键还是 `disabled`，“输入后立即点发送”就丢一次提交（实测可复现）。
   * 为什么不用 store 作为唯一值：面板会因导航卸载，输入值必须活过卸载。
   * 两者靠“写入只有一个入口（本组件的 onChange）”+ 发送成功后清空两者来保持一致。
   */
  const [draft, setDraft] = useState(() => agentSession.getDraft())
  const inputRef = useRef<HTMLTextAreaElement | null>(null)
  const scrollContainerRef = useRef<HTMLDivElement | null>(null)
  const replyEndRef = useRef<HTMLDivElement | null>(null)
  const lastFocusedTokenRef = useRef(0)

  const events = snapshot?.events ?? []
  const reply = events
    .filter((event) => event.type === 'text_delta')
    .map((event) => {
      const text = event.payload.text
      return typeof text === 'string' ? text : ''
    })
    .join('')

  const { autoScrollPaused, handleScroll, scrollToBottom } = useStreamingAutoscroll({
    containerRef: scrollContainerRef,
    endRef: replyEndRef,
    contentKey: `${messages.length}:${snapshot?.runId ?? ''}:${reply.length}`,
  })

  useEffect(() => {
    if (focusToken === 0 || focusToken === lastFocusedTokenRef.current) return
    lastFocusedTokenRef.current = focusToken
    inputRef.current?.focus()
    if (typeof replyEndRef.current?.scrollIntoView === 'function') {
      replyEndRef.current.scrollIntoView({ block: 'nearest' })
    }
  }, [focusToken])

  async function submit() {
    const accepted = await agentSession.send(draft)
    if (!accepted) return
    // 发出去的那一条不再留在输入框：本地与持久单元一起清空（旧行为）。
    setDraft('')
    agentSession.setDraft('')
  }

  useEffect(() => {
    // 恢复上次对话一次（StrictMode 双执行由 store 的幂等保证）；线程页由
    // StudyThreadPage 的 bindStudyThread 决定恢复哪条对话。
    if (!location.pathname.startsWith('/threads/')) {
      void agentSession.recover()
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
  }, [location.pathname])

  // 轮询只在当前 run 未到终态时进行；一条 run 结束前不允许再发一条，
  // 否则前一条就再也看不见、也无法从 UI 取消。
  const runActive = snapshot !== null && !TERMINAL_RUN_STATES.has(snapshot.state)

  const liveArtifactId =
    [...events]
      .reverse()
      .map((event) =>
        event.type === 'artifact_ready' && typeof event.payload?.artifactId === 'string'
          ? event.payload.artifactId
          : null,
      )
      .find((id): id is string => Boolean(id && id.trim())) ?? null
  // 刷新/重开面板后实时事件已不在内存；取服务端历史恢复出的本对话最后一张卡片。
  const latestArtifactId = liveArtifactId ?? artifactIds[artifactIds.length - 1] ?? null
  // Once the durable transcript contains this run's reply, the streamed copy is a
  // duplicate: the stored message is the fact.
  const runId = snapshot?.runId
  const transcriptHasRun = Boolean(
    runId &&
      messages.some(
        (message) =>
          message.role === 'assistant' &&
          message.refs.some(
            (ref) => ref.kind === 'agent_run' && ref.runId === runId,
          ),
      ),
  )

  const canSend = !(
    sending ||
    runActive ||
    !draft.trim() ||
    context.loading ||
    context.stale ||
    Boolean(context.error)
  )
  const canStop = Boolean(snapshot && !isTerminal(snapshot))

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <LearningContextSection />
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
      <div
        ref={scrollContainerRef}
        onScroll={handleScroll}
        data-testid="agent-messages"
        className="min-h-0 min-w-0 flex-1 space-y-3 overflow-y-auto overflow-x-hidden px-3 py-3 text-sm"
      >
        <div className="flex items-center justify-between">
          <p className="text-xs text-[var(--secondary)]" data-testid="agent-conversation-state">
            {conversationId ? '已恢复这次对话，可以接着问。' : '还没有对话，发送后开始。'}
          </p>
          {/* 线程对话由线程绑定：这里不提供“新对话”，否则会把学习记录和
              当前对话拆开（恢复/切换线程由 StudyThreadPage 负责）。 */}
          {!inThread ? (
            <Button
              variant="ghost"
              className="h-8 min-h-0 px-2 text-xs"
              data-testid="agent-new-conversation"
              onClick={() => agentSession.newConversation()}
              // A slow restore must not trap the user: the store's generation guard
              // makes abandoning it safe (a late restore result is dropped).
              disabled={sending || runActive}
            >
              新对话
            </Button>
          ) : null}
        </div>
        {inThread && activeThreadMatches && threadId ? (
          <div className="space-y-2">
            {challengeFactsView ? (
              <div
                data-testid="agent-thread-feedback-bridge"
                className="space-y-2 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-3 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-[var(--ink)]">
                    正式判定：{challengeFactsView.judgement}
                  </span>
                  <Button
                    type="button"
                    variant="secondary"
                    className="h-7 min-h-0 px-2 text-xs"
                    onClick={() =>
                      threadWorkbenchBridge.switchTab(threadId, 'explainer', { recordPrevious: true })
                    }
                  >
                    查看图解
                  </Button>
                </div>
                <p className="text-[var(--secondary)]">{challengeFactsView.hintStatus}</p>
                <p className="text-[var(--ink)]">
                  {challengeFactsView.feedback
                    ? `模型点评（待确认）：${challengeFactsView.feedback}`
                    : '暂无模型点评，可在中央校验区生成或查看图解。'}
                </p>
              </div>
            ) : bridge.challengePromptBody ? (
              <div
                data-testid="agent-thread-challenge-bridge"
                className="flex items-center justify-between gap-2 rounded-card border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] p-3 text-xs"
              >
                <div className="min-w-0">
                  <p className="font-medium text-[var(--ink)]">中央有待作答检验题</p>
                  <p className="truncate text-[var(--secondary)]">
                    {bridge.challengeHintUsed ? '作答前已查看过提示' : '尚未使用提示 · 请在中央作答'}
                  </p>
                </div>
                <Button
                  type="button"
                  variant="secondary"
                  className="h-7 min-h-0 shrink-0 px-2 text-xs"
                  onClick={() =>
                    threadWorkbenchBridge.switchTab(threadId, 'challenge', { recordPrevious: true })
                  }
                >
                  去中央作答
                </Button>
              </div>
            ) : null}
            {pendingArtifactIds.length > 0 ? (
              <div
                role="status"
                data-testid="agent-thread-artifact-notice"
                className="flex items-center justify-between gap-2 rounded-card border border-[var(--border)] bg-[var(--paper)] px-3 py-2 text-xs"
              >
                <span className="text-[var(--ink)]">
                  已生成 {pendingArtifactIds.length} 份交互图解（未打断当前编辑）
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  className="h-7 min-h-0 shrink-0 px-2 text-xs"
                  onClick={() => {
                    agentSession.markArtifactsViewed()
                    threadWorkbenchBridge.switchTab(threadId, 'explainer', { recordPrevious: true })
                  }}
                >
                  查看图解
                </Button>
              </div>
            ) : null}
            {bridge.newChallengeReady ? (
              <div
                role="status"
                data-testid="agent-thread-new-challenge-notice"
                className="flex items-center justify-between gap-2 rounded-card border border-[var(--border)] bg-[var(--paper)] px-3 py-2 text-xs"
              >
                <span className="text-[var(--ink)]">新检验题已就绪</span>
                <Button
                  type="button"
                  variant="secondary"
                  className="h-7 min-h-0 shrink-0 px-2 text-xs"
                  onClick={() =>
                    threadWorkbenchBridge.switchTab(threadId, 'challenge', { recordPrevious: true })
                  }
                >
                  去作答
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}
        {restoring ? (
          <p className="text-xs text-[var(--secondary)]">正在读取之前的对话…</p>
        ) : null}
        {transcriptError ? (
          <p role="status" className="text-xs leading-5 text-[var(--secondary)]">{transcriptError}</p>
        ) : null}
        {messages.length ? (
          <ol className="space-y-3" data-testid="agent-transcript">
            {messages.map((message) => (
              <MessageBubble
                key={message.id}
                message={message}
                onSaveNote={(item) => agentSession.openNoteDraft(item)}
                onCaptureCheckpoint={
                  inThread && activeThreadMatches ? bridge.onCaptureCheckpoint : null
                }
              />
            ))}
          </ol>
        ) : null}
        {snapshot ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-[var(--secondary)]" data-testid="agent-run-state" data-state={snapshot.state}>
                {RUN_STATE_LABELS[snapshot.state] ?? '处理中…'}
                {snapshot.error ? ` · ${snapshot.error}` : ''}
              </p>
              {canStop ? (
                <Button
                  type="button"
                  variant="ghost"
                  data-testid="agent-stop-streaming"
                  onClick={() => void agentSession.stop()}
                  className="h-8 min-h-0 px-2 text-xs text-[var(--error-text)] hover:bg-[var(--error-bg)]"
                >
                  <Icon icon={Square} className="h-5 w-5" iconClassName="fill-current" />
                  停止生成
                </Button>
              ) : null}
            </div>
            {snapshot.state === 'awaiting_confirmation' || toolActions.length > 0 ? (
              <ToolActionPanel
                toolActions={toolActions}
                feedback={actionFeedback}
                awaitingConfirmation={snapshot.state === 'awaiting_confirmation'}
                onConfirm={(actionId) => void agentSession.confirmToolAction(actionId)}
                onReject={(actionId) => void agentSession.rejectToolAction(actionId)}
              />
            ) : null}
            {!transcriptHasRun ? (
              <p className="whitespace-pre-wrap leading-6 text-[var(--ink)]" data-testid="agent-reply">
                {reply || '正在等待教练回复…'}
              </p>
            ) : null}
            {snapshot.run?.errorMessage ? (
              <p data-testid="agent-run-error" className="text-xs leading-5 text-[var(--secondary)]">
                {snapshot.run.errorMessage}
              </p>
            ) : null}
            {snapshot.run?.historyOmitted || snapshot.run?.historyHasOlder ? (
              <p data-testid="agent-history-budget" className="text-xs leading-5 text-[var(--secondary)]">
                这次只发送了最近 {snapshot.run?.historyMessages ?? 0} 条消息；
                更早的 {snapshot.run?.historyOmitted ?? 0} 条以上没有发送。
              </p>
            ) : null}
          </>
        ) : messages.length === 0 ? (
          <p data-testid="agent-empty-guidance" className="break-words text-xs leading-relaxed text-[var(--secondary)]">
            在这里向教练提问、检查草稿或请求出题。简短回复会直接显示在这里，长图解与笔记会在中央工作区打开。
          </p>
        ) : null}
        {latestArtifactId ? (
          <Button
            type="button"
            variant="secondary"
            className="h-7 min-h-0 px-2 text-xs"
            data-testid="agent-open-artifact"
            onClick={() => {
              // 线程内：切中央“图解”标签（不抢焦，只有用户点击才切）；并清掉未读提醒。
              if (inThread && threadId) {
                agentSession.markArtifactsViewed()
                threadWorkbenchBridge.switchTab(threadId, 'explainer', { recordPrevious: true })
                return
              }
              // 全局工作台：恢复出的历史卡片也能在这里重新打开。
              openContent({ kind: 'openui', id: latestArtifactId })
              if (location.pathname !== WORKSPACE_PATH) {
                navigate(WORKSPACE_PATH)
              }
            }}
          >
            {inThread ? '在中央查看图解' : '在工作区打开诊断卡'}
          </Button>
        ) : null}
        {note ? <NoteDraftEditor key={note.runId} note={note} /> : null}
        {error ? (
          <div role="alert" className="space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-[var(--secondary)]">
            <p>{error}</p>
            {blockedRunId ? (
              <Button
                variant="secondary"
                className="h-8 min-h-0 px-2 text-xs"
                data-testid="agent-stop-blocked"
                onClick={() => void agentSession.stopBlockedRun()}
              >
                停止之前的回复
              </Button>
            ) : null}
          </div>
        ) : null}
        <div ref={replyEndRef} />

      </div>
      {autoScrollPaused ? (
        <Button
          type="button"
          variant="secondary"
          data-testid="agent-scroll-to-bottom"
          onClick={scrollToBottom}
          className="absolute right-3 bottom-3 h-8 min-h-0 px-3 text-xs shadow-card"
        >
          <Icon icon={ArrowDown} className="h-5 w-5" />
          回到底部
        </Button>
      ) : null}
      </div>
      <form
        className="shrink-0 space-y-2 border-t border-[var(--border)] p-3"
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        <div data-testid="agent-teaching-mode" className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            {TEACHING_MODE_OPTIONS.map((option) => {
              const active = teachingMode === option.mode
              return (
                <button
                  key={option.mode}
                  type="button"
                  aria-pressed={active}
                  data-testid={`agent-mode-${option.mode}`}
                  title={option.hint}
                  onClick={() => agentSession.setTeachingMode(option.mode)}
                  className={cn(
                    'rounded-control border px-3 py-1 text-xs transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)]',
                    active
                      ? 'border-[var(--primary)] bg-[var(--surface-container)] font-semibold text-[var(--on-primary-fixed)]'
                      : 'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]',
                  )}
                >
                  {option.label}
                </button>
              )
            })}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <p data-testid="agent-mode-hint" className="text-xs leading-4 text-[var(--secondary)]">
              {TEACHING_MODE_OPTIONS.find((option) => option.mode === teachingMode)?.hint}
            </p>
            {/* 独立练习是个可以**结束**的状态，而不是只能等作答：一个自然出口，
                直接切到「直接拆解」，当前输入原样保留（不会丢草稿）。 */}
            {teachingMode === 'independent_practice' ? (
              <Button
                type="button"
                variant="ghost"
                className="h-8 min-h-0 px-2 text-xs underline underline-offset-2"
                data-testid="agent-end-practice"
                onClick={() => agentSession.setTeachingMode('direct_answer')}
              >
                结束练习，直接讲解
              </Button>
            ) : null}
          </div>
        </div>
        {!draft.trim() && !runActive && !sending ? (
          <div data-testid="agent-suggested-prompts" className="flex flex-wrap gap-2">
            {(inThread ? THREAD_SUGGESTED_PROMPTS : SUGGESTED_PROMPTS)[teachingMode].map((chip) => (
              <button
                key={chip.label}
                type="button"
                onClick={() => {
                  setDraft(chip.prompt)
                  agentSession.setDraft(chip.prompt)
                }}
                className="rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-1 text-xs text-[var(--secondary)] transition-colors hover:border-[var(--primary)] hover:bg-[var(--surface-container-low)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              >
                {chip.label}
              </button>
            ))}
          </div>
        ) : null}
        <label className="sr-only" htmlFor="agent-input">给教练的消息</label>
        <textarea
          id="agent-input"
          ref={inputRef}
          value={draft}
          aria-keyshortcuts="Control+Enter Meta+Enter"
          onChange={(event) => {
            const next = event.target.value
            setDraft(next)
            agentSession.setDraft(next)
          }}
          onKeyDown={(event) => {
            if (
              event.key === 'Enter' &&
              (event.ctrlKey || event.metaKey) &&
              !event.nativeEvent.isComposing &&
              event.nativeEvent.keyCode !== 229
            ) {
              event.preventDefault()
              if (canSend) {
                void submit()
              }
            }
          }}
          rows={3}
          placeholder="向教练提问…"
          className="w-full resize-none rounded-card border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ring)]"
        />
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="primary"
            type="submit"
            className="px-3"
            disabled={!canSend}
          >
            <Icon icon={Send} />{sending ? '发送中…' : '发送'}
          </Button>
          <Button
            type="button"
            variant="secondary"
            className={cn(
              'px-3',
              canStop && 'border-[var(--error-border)] text-[var(--error-text)] hover:bg-[var(--error-bg)]',
            )}
            onClick={() => void agentSession.stop()}
            disabled={!canStop}
          >
            <Icon icon={Square} iconClassName="fill-current" />停止
          </Button>
          {/* 与设计 A 的底栏一致：草稿只在本次工作台会话内保留，不落盘、不跨会话。 */}
          <span className="ml-auto text-xs text-[var(--secondary)]" data-testid="agent-session-note">仅本次工作台会话</span>
        </div>
        {runActive ? (
          <p role="status" data-testid="agent-run-active-notice" className="text-xs leading-5 text-[var(--secondary)]">
            教练还在回复上一条：等它完成，或先点“停止”再发送。
          </p>
        ) : null}
        {context.stale ? (
          <p role="status" data-testid="agent-send-blocked" className="text-xs leading-5 text-[var(--secondary)]">
            学习上下文已更新，先确认上面的发送预览再发送。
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
 * 壳层右栏：一块可拖动改宽度的面板 + 一个唯一开关。
 *
 * 打开时关闭按钮在面板标题**右端**；关闭后中央内容顶栏右端保留恢复入口
 * （见 `AgentToggle`）。开合与宽度是外壳布局偏好，跨模块、刷新后一致。
 */
export function AgentDock({ rail = false, toggleRef }: AgentDockProps) {
  const { agentOpen } = useChromeLayout()
  const focusSeq = useAgentFocusSeq()
  const wasOpenRef = useRef(agentOpen)
  const prevFocusSeqRef = useRef(focusSeq)
  const [focusToken, setFocusToken] = useState(0)
  const bridge = useThreadWorkbenchBridge()
  const pageLabel = pageTitleForPath(useLocation().pathname)
  const contextLabel =
    bridge.threadId && bridge.title ? `当前课题：${bridge.title}` : `当前位置：${pageLabel}`

  useEffect(() => {
    const openedNow = agentOpen && !wasOpenRef.current
    const focusRequested = agentOpen && focusSeq !== prevFocusSeqRef.current
    if (openedNow || focusRequested) {
      setFocusToken((token) => token + 1)
    }
    wasOpenRef.current = agentOpen
    prevFocusSeqRef.current = focusSeq
  }, [agentOpen, focusSeq])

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
          <>
            <div data-testid="agent-panel-header" className="flex h-9 shrink-0 items-center gap-2 border-b border-[var(--border)] px-2 md:px-3">
              <p className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--ink)]">教练</p>
              <Button variant="ghost" aria-label="关闭教练" title={`关闭教练（${formatPlatformShortcut('\\')} / Esc）`} className="h-8 min-h-0 w-8 shrink-0 p-0" onClick={close}>
                <Icon icon={X} />
              </Button>
            </div>
            <p className="shrink-0 border-b border-[var(--border)] px-3 py-2 text-xs text-[var(--secondary)]" data-testid="agent-context-page">
              {contextLabel}
            </p>
            <AgentPanel focusToken={focusToken} />
          </>
        ) : null}
      </aside>
    </>
  )
}
