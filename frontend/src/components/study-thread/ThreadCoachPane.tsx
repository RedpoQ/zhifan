import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { ArrowDown, BookmarkPlus, LayoutGrid, RefreshCw, Send, Square } from 'lucide-react'

import { ModelGuidance } from '@/components/model/ModelGuidance'
import { ThreadOpenUICard } from '@/components/study-thread/ThreadOpenUICard'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { agentSession } from '@/lib/agent/session-store'
import { getAgentCapability, type AgentCapability, type TeachingMode } from '@/lib/clients/agent'
import { normalizeModelReason, type ModelUnavailableReason } from '@/lib/model-guidance'
import { useStreamingAutoscroll } from '@/lib/use-streaming-autoscroll'

type ThreadCoachPaneProps = {
  threadId: string
  isPrimaryFocus?: boolean
  startingChallenge?: boolean
  onPrepareSend: () => Promise<void>
  onStartNewConditionChallenge: () => Promise<void>
  onCaptureCheckpoint: (quote: string) => void
}

const MODE_OPTIONS: Array<{ value: TeachingMode; label: string }> = [
  { value: 'guided', label: '先诊后教' },
  { value: 'direct_answer', label: '直接拆解' },
  { value: 'independent_practice', label: '独立试讲' },
]

function deriveUnavailableReason(capability: AgentCapability | null): ModelUnavailableReason | null {
  if (!capability) return null
  if (!capability.runtime_ready) return 'no_runtime'
  if (!capability.profile_ready) return 'no_profile'
  if (capability.reason === 'no_active_provider' || capability.selectionReady === false) {
    return 'no_active_provider'
  }
  if (capability.credential_configured === false) return 'no_credential'
  if (capability.reason) {
    const normalized = normalizeModelReason(capability.reason)
    if (normalized !== 'unknown') return normalized
  }
  return null
}

export function ThreadCoachPane({
  threadId,
  isPrimaryFocus = true,
  startingChallenge = false,
  onPrepareSend,
  onStartNewConditionChallenge,
  onCaptureCheckpoint,
}: ThreadCoachPaneProps) {
  const snapshot = useSyncExternalStore(
    agentSession.subscribe,
    agentSession.getSnapshot,
    agentSession.getSnapshot,
  )
  const [input, setInput] = useState('')
  const [capability, setCapability] = useState<AgentCapability | null>(null)
  const [preparing, setPreparing] = useState(false)
  const scrollContainerRef = useRef<HTMLDivElement | null>(null)
  const messageEndRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    let cancelled = false
    getAgentCapability()
      .then((cap) => {
        if (!cancelled) setCapability(cap)
      })
      .catch(() => {
        // Capability check is advisory; actual send surfaces exact error.
      })
    return () => {
      cancelled = true
    }
  }, [threadId])

  const running =
    snapshot.run !== null &&
    snapshot.run.state !== 'completed' &&
    snapshot.run.state !== 'failed' &&
    snapshot.run.state !== 'cancelled' &&
    snapshot.run.state !== 'interrupted'

  const busy = snapshot.sending || running || preparing
  const unavailableReason = deriveUnavailableReason(capability)

  const { autoScrollPaused, handleScroll, scrollToBottom } = useStreamingAutoscroll({
    containerRef: scrollContainerRef,
    endRef: messageEndRef,
    contentKey: `${snapshot.messages.length}:${snapshot.run?.runId ?? ''}:${running ? 1 : 0}`,
  })

  async function sendText(prompt: string, modeOverride?: TeachingMode) {
    const trimmed = prompt.trim()
    if (!trimmed || busy) return
    if (modeOverride && snapshot.teachingMode !== modeOverride) {
      agentSession.setTeachingMode(modeOverride)
    }
    setPreparing(true)
    try {
      await onPrepareSend()
      const accepted = await agentSession.send(trimmed)
      if (accepted && prompt === input) {
        setInput('')
      }
    } finally {
      setPreparing(false)
    }
  }

  return (
    <div className="flex flex-col gap-3">
      {unavailableReason ? (
        <div
          data-testid="thread-coach-unavailable"
          data-state={unavailableReason}
          className="space-y-2 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning-text)]"
        >
          <ModelGuidance reason={unavailableReason} actionVariant="primary" />
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            无 Key 时仍可使用原文对照与作品笔记。
          </p>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2">
          <div className="flex flex-wrap items-center gap-1" role="group" aria-label="教学节奏">
            {MODE_OPTIONS.map((option) => {
              const active = snapshot.teachingMode === option.value
              return (
                <Button
                  key={option.value}
                  type="button"
                  variant={active ? 'secondary' : 'ghost'}
                  aria-pressed={active}
                  onClick={() => agentSession.setTeachingMode(option.value)}
                >
                  {option.label}
                </Button>
              )
            })}
          </div>
          <Button
            type="button"
            variant="ghost"
            disabled={snapshot.context.loading}
            onClick={() => {
              void agentSession.confirmContext()
            }}
          >
            <Icon icon={RefreshCw} className="h-5 w-5" />
            同步最新内容
          </Button>
        </div>
      )}

      {!unavailableReason && snapshot.context.preview?.thread && (
        <div
          data-testid="thread-coach-context-status"
          className="text-xs text-[var(--secondary)]"
        >
          <span>
            {snapshot.context.preview.thread.note?.revision
              ? '教练已同步当前课题与最新草稿'
              : '教练已同步当前课题（暂无草稿内容）'}
            {snapshot.context.preview.thread.checkpoints.length > 0
              ? ` · 已包含最近 ${snapshot.context.preview.thread.checkpoints.length} 条学习记录`
              : ''}
          </span>
        </div>
      )}

      {!unavailableReason && snapshot.context.stale && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
        >
          <span>草稿或课题刚刚更新，教练还没有读到最新版本。</span>
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              void agentSession.confirmContext()
            }}
          >
            同步最新内容并继续
          </Button>
        </div>
      )}

      {snapshot.error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          <span>{snapshot.error}</span>
          {snapshot.blockedRunId && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                void agentSession.stopBlockedRun()
              }}
            >
              停止阻塞中的回答
            </Button>
          )}
        </div>
      )}

      {snapshot.transcriptError && (
        <p role="alert" className="text-xs text-[var(--error-text)]">
          {snapshot.transcriptError}
        </p>
      )}

      {(!unavailableReason || snapshot.messages.length > 0) && (
        <div className="relative">
          <div
            ref={scrollContainerRef}
            onScroll={handleScroll}
            className="max-h-96 min-h-48 space-y-3 overflow-y-auto rounded-card bg-[var(--surface)] p-3"
          >
            {snapshot.restoring ? (
              <p className="text-xs text-[var(--muted)]">正在读取之前的教练对话…</p>
            ) : snapshot.messages.length === 0 ? (
              <p className="text-xs leading-relaxed text-[var(--secondary)]">
                写下你的理解或卡点发给教练。
              </p>
            ) : (
              snapshot.messages.map((msg) => {
                const isUser = msg.role === 'user'
                return (
                  <div
                    key={msg.id}
                    className={
                      isUser
                        ? 'ml-6 rounded-card bg-[var(--brand-blue-soft)] p-3 text-sm text-[var(--ink)]'
                        : 'mr-4 border-l-2 border-[var(--border)] bg-[var(--panel-bg)] p-3 text-sm text-[var(--ink)]'
                    }
                  >
                    <div className="mb-1 flex items-center justify-between gap-2 text-xs text-[var(--muted)]">
                      <span>{isUser ? '你' : 'AI 教练'}</span>
                      {!isUser && msg.content.trim() && (
                        <button
                          type="button"
                          onClick={() => onCaptureCheckpoint(msg.content.slice(0, 240))}
                          className="inline-flex min-h-11 items-center gap-1 rounded-control px-3 py-1 text-xs font-medium text-[var(--primary)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] sm:min-h-9"
                        >
                          <Icon icon={BookmarkPlus} className="h-5 w-5" />
                          记为经过
                        </button>
                      )}
                    </div>
                    <p className="whitespace-pre-wrap leading-relaxed">{msg.content}</p>
                  </div>
                )
              })
            )}
            <div ref={messageEndRef} />
          </div>
          {autoScrollPaused && (
            <Button
              type="button"
              variant="secondary"
              data-testid="scroll-to-bottom"
              onClick={scrollToBottom}
              className="absolute right-3 bottom-3 h-8 min-h-0 px-3 text-xs shadow-card"
            >
              <Icon icon={ArrowDown} className="h-5 w-5" />
              回到底部
            </Button>
          )}
        </div>
      )}

      {!unavailableReason && (
        <>
          <div className="flex flex-wrap gap-2" aria-label="快捷教学切换">
            <Button
              type="button"
              variant="secondary"
              disabled={busy}
              onClick={() => {
                void sendText('请看我当前的作品草稿，找出最关键的表达漏洞或证据边界问题，并告诉我先改哪一处。')
              }}
            >
              请看我的草稿
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={busy}
              onClick={() => {
                void sendText(
                  '请把当前问题和草稿的核心边界整理成一张互动图解卡，包含正反对照、关键步骤和 1 道诊断检验题。',
                )
              }}
            >
              <Icon icon={LayoutGrid} className="h-5 w-5" />
              生成互动图解卡
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={() => {
                void sendText('给我看一个具体的反例或对比例子，帮助我看清这个边界。', 'direct_answer')
              }}
            >
              给我看个例子
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={() => {
                void sendText('先别直接给答案，让我按现在的理解自己重新试讲一遍，你帮我听哪里断了。', 'independent_practice')
              }}
            >
              让我自己试一试
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={startingChallenge}
              onClick={() => {
                void onStartNewConditionChallenge()
              }}
            >
              {startingChallenge ? '出题中…' : '换个情境考我'}
            </Button>
          </div>

          <form
            className="space-y-2"
            onSubmit={(event) => {
              event.preventDefault()
              void sendText(input)
            }}
          >
            <label htmlFor="thread-coach-input" className="sr-only">
              向 AI 教练提问或试讲你的想法
            </label>
            <textarea
              id="thread-coach-input"
              rows={3}
              value={input}
              aria-keyshortcuts="Control+Enter Meta+Enter"
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={(event) => {
                if (
                  event.key === 'Enter' &&
                  (event.ctrlKey || event.metaKey) &&
                  !event.nativeEvent.isComposing &&
                  event.nativeEvent.keyCode !== 229
                ) {
                  event.preventDefault()
                  if (!busy && input.trim()) {
                    void sendText(input)
                  }
                }
              }}
              placeholder="写下你现在的解释、卡点，或让教练对照草稿指出漏洞…"
              className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] p-3 text-sm text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            />
            <div className="flex items-center justify-end gap-2">
              {running && (
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => {
                    void agentSession.stop()
                  }}
                >
                  <Icon icon={Square} className="h-5 w-5" iconClassName="fill-current" />
                  停止生成
                </Button>
              )}
              <Button
                type="submit"
                variant={isPrimaryFocus ? 'primary' : 'default'}
                disabled={busy || !input.trim()}
              >
                <Icon icon={Send} className="h-5 w-5" />
                {preparing ? '同步草稿…' : snapshot.sending ? '发送中…' : '发给教练'}
              </Button>
            </div>
          </form>
        </>
      )}

      {snapshot.artifactIds.length > 0 && (
        <div className="space-y-3 border-t border-[var(--border-soft)] pt-3" aria-label="互动图解区">
          {snapshot.artifactIds.map((artifactId) => (
            <div key={artifactId} className="overflow-hidden rounded-card border border-[var(--brand-border)] bg-[var(--panel-bg)]">
              <ThreadOpenUICard artifactId={artifactId} />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
