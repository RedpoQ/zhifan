import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { ArrowDown, BookmarkPlus, LayoutGrid, Send, Square } from 'lucide-react'

import { ArtifactAnchorRow } from '@/components/layout/AgentArtifactAnchorRow'
import { CoachPanelHeader } from '@/components/layout/CoachPanelHeader'
import { useArtifactTitles } from '@/components/layout/use-artifact-titles'
import { ModelGuidance } from '@/components/model/ModelGuidance'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { agentSession } from '@/lib/agent/session-store'
import { getAgentCapability, type AgentCapability } from '@/lib/clients/agent'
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
  // 标签只是装饰：读不到标题，锚点仍然可用（入口身份是 artifact ID）。
  const artifactTitles = useArtifactTitles(
    snapshot.artifactIds.length > 0 && snapshot.conversationId?.trim()
      ? snapshot.conversationId
      : null,
  )

  const { autoScrollPaused, handleScroll, scrollToBottom } = useStreamingAutoscroll({
    containerRef: scrollContainerRef,
    endRef: messageEndRef,
    contentKey: `${snapshot.messages.length}:${snapshot.run?.runId ?? ''}:${running ? 1 : 0}`,
  })

  /**
   * 快捷问法只发送这句话本身，**不改教法**。
   *
   * 教法是 harness 按这句话与当前单元性质决定的内部决策（#174 裁决、DEF-04）：
   * 用户点「给我看个例子」时，暗示的是「我想看个例子」，不是「把教练切换到
   * 直接讲解模式」。所以这里没有 mode 参数，也不调用 `setTeachingMode`——
   * 想让某一排 chip 再顺手改教法，必须先把这条注释删掉。
   */
  async function sendText(prompt: string) {
    const trimmed = prompt.trim()
    if (!trimmed || busy) return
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
      <CoachPanelHeader threadId={threadId} />
      {unavailableReason ? (
        <div
          data-testid="thread-coach-unavailable"
          data-state={unavailableReason}
          className="space-y-2 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning-text)]"
        >
          <ModelGuidance reason={unavailableReason} actionVariant="primary" />
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            不依赖模型时仍可使用原文对照与作品笔记。
          </p>
        </div>
      ) : null}

      {!unavailableReason && snapshot.context.stale && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
        >
          <span>草稿或课题内容有更新，请确认发送预览。</span>
          <Button
            type="button"
            variant="secondary"
            disabled={snapshot.context.loading}
            onClick={() => void agentSession.confirmContext()}
          >
            确认发送预览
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
          <p id="thread-quick-ask-hint" className="text-xs leading-5 text-[var(--secondary)]">
            点一下就直接发给教练；「⋯」菜单里的预设问题只填进输入框，不会发送。
          </p>
          <div
            className="flex flex-wrap gap-2"
            role="group"
            aria-label="快捷问法"
            aria-describedby="thread-quick-ask-hint"
          >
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
                void sendText('给我看一个具体的反例或对比例子，帮助我看清这个边界。')
              }}
            >
              给我看个例子
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={() => {
                void sendText('先别直接给答案，让我按现在的理解自己重新试讲一遍，你帮我听哪里断了。')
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
        <div
          className="space-y-1 border-t border-[var(--border-soft)] pt-3"
          aria-label="互动图解区"
          data-testid="thread-coach-artifact-anchors"
        >
          {snapshot.artifactIds.map((artifactId, index) => (
            <ArtifactAnchorRow
              key={artifactId}
              threadId={threadId}
              artifactId={artifactId}
              index={index + 1}
              title={artifactTitles[artifactId]}
              testId={`thread-coach-artifact-anchor-${index + 1}`}
              className="rounded-card border border-[var(--brand-border)] bg-[var(--panel-bg)] py-2"
            />
          ))}
        </div>
      )}
    </div>
  )
}
