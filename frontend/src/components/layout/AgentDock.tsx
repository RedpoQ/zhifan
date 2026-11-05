import { useEffect, useRef, useState } from 'react'
import { Bot, Send, Square, X } from 'lucide-react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { cancelRun, createRun, getRun, getRunEvents } from '@/lib/clients/agent'
import { AgentRunTracker, type RunTrackerSnapshot } from '@/lib/clients/agent-runs'
import { getConfigStatus } from '@/lib/desktop-config-api'
import { cn } from '@/lib/utils'

/**
 * 右侧全局 Agent 入口。
 *
 * 边界（`DESKTOP_V1_CONTRACTS.md` §4：`components/agent/**` 归 W2）：
 * - 这里是**壳层的抽屉与就绪判定**，不是第二套 Agent 领域 UI；
 * - 未配置模型时不发任何 `/api/agent/*` 请求，只显示明确空状态与设置入口；
 * - 已配置时复用既有 client（`lib/clients/agent`）与 `AgentRunTracker` 轮询，
 *   不在这里自建计时器或事件去重规则。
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

function AgentPanel() {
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

  return <AgentComposer />
}

function AgentComposer() {
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [snapshot, setSnapshot] = useState<RunTrackerSnapshot | null>(null)
  const trackerRef = useRef<AgentRunTracker | null>(null)

  useEffect(
    () => () => {
      trackerRef.current?.stop()
      trackerRef.current = null
    },
    [],
  )

  async function send() {
    const text = input.trim()
    if (!text || sending) return
    setSending(true)
    setError(null)
    try {
      const run = await createRun({ input: text })
      setInput('')
      trackerRef.current?.stop()
      const tracker = new AgentRunTracker(AGENT_RUN_SOURCE, run.runId, run)
      trackerRef.current = tracker
      tracker.subscribe(setSnapshot)
      tracker.start()
    } catch (reason) {
      setError(describeError(reason))
    } finally {
      setSending(false)
    }
  }

  function stop() {
    const tracker = trackerRef.current
    if (!tracker) return
    tracker.stop()
    void Promise.resolve(cancelRun(tracker.getSnapshot().runId)).catch((reason: unknown) => setError(describeError(reason)))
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
            在这里提问或让它操作应用。回答与工具反馈只显示在本抽屉，长内容会作为内容视图在中央工作区打开。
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
          value={input}
          onChange={(event) => setInput(event.target.value)}
          rows={3}
          placeholder="例如：解释这段内容，或把要点整理成一篇笔记"
          className="w-full resize-none rounded-xl border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)]"
        />
        <div className="flex items-center gap-2">
          <Button type="submit" disabled={sending || !input.trim()}>
            <Send aria-hidden="true" className="h-4 w-4" />{sending ? '发送中…' : '发送'}
          </Button>
          <Button type="button" variant="ghost" onClick={stop} disabled={!snapshot || isTerminal(snapshot)}>
            <Square aria-hidden="true" className="h-4 w-4" />停止
          </Button>
        </div>
      </form>
    </div>
  )
}

/**
 * 壳层右栏：常驻一个 Agent 开关，抽屉从右侧展开。
 * 抽屉关闭时面板不挂载，所以不会为了“预读状态”发请求。
 */
export function AgentDock() {
  const [open, setOpen] = useState(false)

  return (
    // sticky 会自建层叠上下文：z-30 保证抽屉盖住 sticky TopNav（z-10）。
    <div className="sticky top-0 z-30 flex h-dvh shrink-0 flex-col">
      <div className="flex w-12 flex-col items-center gap-2 border-l border-[var(--border)] bg-[var(--panel-bg)] py-3">
        <Button
          variant="ghost"
          aria-label={open ? '收起 Agent' : '打开 Agent'}
          aria-expanded={open}
          aria-controls="agent-dock"
          title="Agent"
          className="h-10 w-10 p-0"
          onClick={() => setOpen(!open)}
        >
          <Bot aria-hidden="true" className="h-5 w-5" />
        </Button>
      </div>
      <aside
        id="agent-dock"
        aria-label="Agent"
        className={cn(
          'absolute right-12 top-0 z-20 h-dvh w-[min(24rem,calc(100vw-6rem))] flex-col border-l border-[var(--border)] bg-[var(--panel-bg)] shadow-[0_18px_38px_rgba(17,24,39,0.12)]',
          open ? 'flex' : 'hidden',
        )}
      >
        <header className="flex shrink-0 items-center justify-between border-b border-[var(--border)] px-3 py-2">
          <p className="text-sm font-semibold text-[var(--ink)]">Agent</p>
          <Button variant="ghost" aria-label="关闭 Agent" className="h-9 w-9 p-0" onClick={() => setOpen(false)}>
            <X aria-hidden="true" className="h-4 w-4" />
          </Button>
        </header>
        {open ? <AgentPanel /> : null}
      </aside>
    </div>
  )
}
