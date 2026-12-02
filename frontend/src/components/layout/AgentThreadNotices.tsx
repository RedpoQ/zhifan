import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

import { useAgentThreadScope } from '@/components/layout/use-agent-thread-scope'
import { Button } from '@/components/ui/button'
import { agentSession } from '@/lib/agent/session-store'
import { listConversationArtifacts, type AgentEvent } from '@/lib/clients/agent'
import { WORKSPACE_PATH } from '@/lib/routes'
import { challengeFacts } from '@/lib/study-thread/challenge-snapshot'
import {
  threadWorkbenchBridge,
  type PracticeSuggestionRef,
} from '@/lib/study-thread/thread-workbench-bridge'
import { openContent } from '@/lib/workspace/open-content'

/**
 * 线程消息横幅：中央的检验题、待查看的图解、新题就绪。
 *
 * 这些提示只在「面板正在看这个线程」时出现，跳转一律经 `threadWorkbenchBridge`，
 * 不直接改中央视图，也就不会抢走用户正在编辑的焦点。
 */

const PRACTICE_SUGGESTION_TOOLS = new Set([
  'study_thread.suggest_practice',
  'mcp__zhifan__study_thread_suggest_practice',
])

type PracticeSuggestionIdentity = {
  threadId: string
  questionId: string
}

type PracticeSuggestion = PracticeSuggestionRef & PracticeSuggestionIdentity

function parsePracticeSuggestion(result: unknown): PracticeSuggestionIdentity | null {
  let envelope: unknown = result
  if (typeof result === 'string') {
    try {
      envelope = JSON.parse(result)
    } catch {
      return null
    }
  }
  if (
    typeof envelope !== 'object' || envelope === null ||
    !('tool' in envelope) || typeof envelope.tool !== 'string' ||
    !PRACTICE_SUGGESTION_TOOLS.has(envelope.tool) ||
    !('payload' in envelope) || typeof envelope.payload !== 'object' || envelope.payload === null
  ) return null
  const payload = envelope.payload
  if (
    !('status' in payload) || payload.status !== 'suggested' ||
    !('threadId' in payload) || typeof payload.threadId !== 'string' || !payload.threadId.trim() ||
    !('questionId' in payload) || typeof payload.questionId !== 'string' || !payload.questionId.trim()
  ) return null
  return { threadId: payload.threadId, questionId: payload.questionId }
}

function latestPracticeSuggestion(
  events: readonly AgentEvent[],
  threadId: string,
  consumed: PracticeSuggestionRef | null,
): PracticeSuggestion | null {
  for (const event of [...events].reverse()) {
    if (
      event.type !== 'tool_result' ||
      typeof event.payload.tool !== 'string' || !PRACTICE_SUGGESTION_TOOLS.has(event.payload.tool) ||
      event.payload.ok === false ||
      (consumed?.runId === event.runId && consumed.seq === event.seq)
    ) continue
    const suggestion = parsePracticeSuggestion(event.payload.result)
    if (suggestion?.threadId === threadId) {
      return { ...suggestion, runId: event.runId, seq: event.seq }
    }
  }
  return null
}

/** 线程内的检验题/图解提醒。不是线程对话时整体不渲染。 */
export function AgentThreadNotices() {
  const { snapshot, bridge, inThread, threadId, activeThreadMatches } = useAgentThreadScope()
  const { pendingArtifactIds } = snapshot
  if (!inThread || !activeThreadMatches || !threadId) return null
  const practiceSuggestion = latestPracticeSuggestion(
    snapshot.run?.events ?? [], threadId, bridge.consumedPracticeSuggestion,
  )
  const challengeFactsView = bridge.challengeSnapshot ? challengeFacts(bridge.challengeSnapshot) : null
  return (
    <div className="space-y-2">
      {!bridge.challengePromptBody && practiceSuggestion ? (
        <div
          role="status"
          data-testid="agent-thread-practice-suggestion"
          className="flex items-center justify-between gap-2 rounded-card border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] p-3 text-xs"
        >
          <span className="text-[var(--ink)]">有一道本单元正式练习可作答</span>
          <Button
            type="button"
            variant="secondary"
            className="h-7 min-h-0 shrink-0 px-2 text-xs"
            onClick={() => threadWorkbenchBridge.requestPractice(
              threadId,
              practiceSuggestion.questionId,
              { runId: practiceSuggestion.runId, seq: practiceSuggestion.seq },
            )}
          >
            去中央作答
          </Button>
        </div>
      ) : challengeFactsView ? (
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
              // 「查看图解」得真的打开一张图解：定位到最新那一份，而不是回到本节讲解。
              threadWorkbenchBridge.openArtifact(
                threadId,
                pendingArtifactIds[pendingArtifactIds.length - 1],
              )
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
  )
}

/**
 * 产物入口：本对话的图解锚点。
 *
 * 线程内一行一个入口（不再把整张 OpenUI 卡塞进窄栏），点击经
 * `threadWorkbenchBridge.openArtifact` 让中央「建模理解」定位到**这一份**工件；
 * 不抢焦、不打断当前编辑，未读提醒也只由用户的点击清掉。全局工作台里恢复出的
 * 历史卡片仍可在这里重新打开。
 *
 * 入口集合来自会话事实（`snapshot.artifactIds`：实时 `artifact_ready` + 消息 refs
 * + 服务端窄投影），这里不另建一份清单；标题只是标签，读不到就只写序号。
 */
export function AgentArtifactAnchors() {
  const navigate = useNavigate()
  const location = useLocation()
  const { snapshot, inThread, threadId } = useAgentThreadScope()
  const { artifactIds } = snapshot
  // 没有工件就不发请求：标签是装饰，入口本身来自 `artifactIds`。
  const titles = useArtifactTitles(
    artifactIds.length > 0 && snapshot.conversationId?.trim() ? snapshot.conversationId : null,
  )
  if (artifactIds.length === 0) return null

  if (!inThread || !threadId) {
    const latestArtifactId = artifactIds[artifactIds.length - 1]
    return (
      <div className="px-3 py-2">
        <Button
          type="button"
          variant="secondary"
          className="h-7 min-h-0 px-2 text-xs"
          data-testid="agent-open-artifact"
          onClick={() => {
            // 全局工作台：恢复出的历史卡片也能在这里重新打开。
            openContent({ kind: 'openui', id: latestArtifactId })
            if (location.pathname !== WORKSPACE_PATH) {
              navigate(WORKSPACE_PATH)
            }
          }}
        >
          在工作区打开诊断卡
        </Button>
      </div>
    )
  }

  return (
    <div
      className="shrink-0 border-b border-[var(--border-soft)] px-3 py-2"
      aria-label="图解入口"
      data-testid="agent-artifact-anchors"
    >
      <p className="mb-1 flex items-center justify-between gap-2 text-xs text-[var(--secondary)]">
        <span>图解（点一下在中央定位）</span>
        <span data-testid="agent-artifact-anchor-count">共 {artifactIds.length} 份</span>
      </p>
      {/*
        入口会随会话增长（28 份时曾把教练正文整个挤出面板）：列表自己有界可滚，
        面板标题与下方教练正文各自留空间。键盘 Tab 进入列表时浏览器自动把该行
        滚到可见区，所以最后一行的鼠标与键盘访问都不依赖滚动条。
      */}
      <div
        className="max-h-[min(38vh,11rem)] space-y-1 overflow-y-auto"
        data-testid="agent-artifact-anchor-list"
      >
        {artifactIds.map((artifactId, index) => {
          const title = titles[artifactId]
          const label = title ? `图解 ${index + 1}：${title}` : `图解 ${index + 1}`
          return (
            <Button
              key={artifactId}
              type="button"
              variant="ghost"
              className="h-auto min-h-8 w-full justify-between gap-2 px-2 py-1 text-left text-xs"
              data-testid={`agent-artifact-anchor-${index + 1}`}
              data-artifact-id={artifactId}
              aria-label={`在中央查看${label}`}
              title={title ? `${title} → 定位到中央` : '定位到中央'}
              onClick={() => {
                agentSession.markArtifactsViewed()
                threadWorkbenchBridge.openArtifact(threadId, artifactId)
              }}
            >
              <span className="min-w-0 truncate">{label}</span>
              <span className="shrink-0 text-[var(--muted)]">定位到中央 →</span>
            </Button>
          )
        })}
      </div>
    </div>
  )
}

/** 没有标题时的稳定空表：不给渲染一个每次新建的对象。 */
const NO_TITLES: Record<string, string> = {}

/**
 * 图解入口的标签来源：会话 artifact 窄投影里的标题。
 *
 * 只是装饰：读不到就不显示标题，入口本身（artifact ID）照常可用，不弹错。
 * 结果连同它属于哪个会话一起存，换对话后旧标题不会冒充成这一份工件的名字。
 */
function useArtifactTitles(conversationId: string | null): Record<string, string> {
  const [read, setRead] = useState<{ conversationId: string; titles: Record<string, string> } | null>(
    null,
  )

  useEffect(() => {
    if (!conversationId) return
    const controller = new AbortController()
    listConversationArtifacts(conversationId, controller.signal)
      .then((refs) => {
        if (controller.signal.aborted) return
        const titles: Record<string, string> = {}
        for (const ref of refs) {
          const title = typeof ref.title === 'string' ? ref.title.trim() : ''
          if (ref.artifactId && title) titles[ref.artifactId] = title
        }
        setRead({ conversationId, titles })
      })
      .catch(() => {
        if (!controller.signal.aborted) setRead({ conversationId, titles: {} })
      })
    return () => {
      controller.abort()
    }
  }, [conversationId])

  return read && read.conversationId === conversationId ? read.titles : NO_TITLES
}
