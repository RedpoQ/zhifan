import { useLocation, useNavigate } from 'react-router-dom'

import { useAgentThreadScope } from '@/components/layout/use-agent-thread-scope'
import { Button } from '@/components/ui/button'
import { agentSession } from '@/lib/agent/session-store'
import type { AgentEvent } from '@/lib/clients/agent'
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
  )
}

/**
 * 产物入口：本对话最后一张 OpenUI 卡片。
 *
 * 线程内切中央「图解」标签并清掉未读提醒（只有用户点击才跳，绝不抢焦）；
 * 全局工作台里恢复出的历史卡片也能在这里重新打开。
 */
export function AgentArtifactOpen() {
  const navigate = useNavigate()
  const location = useLocation()
  const { snapshot, inThread, threadId } = useAgentThreadScope()
  const { artifactIds } = snapshot
  const events = snapshot.run?.events ?? []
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
  if (!latestArtifactId) return null
  return (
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
  )
}
