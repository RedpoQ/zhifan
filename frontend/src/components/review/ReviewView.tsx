/**
 * ReviewView 骨架（W6-02）。
 *
 * 形状来自 W3 的 `lib/workspace/view-adapter.ts`（契约 §1.6）与 W0 的内容注册表。
 * 本文件只导出渲染器；adapter 在 `review-session-adapter.ts`，注册表条目在
 * `review-registry.ts`，由 W0/W3 调用
 * `registry.register('review', reviewViewRegistryEntry)` 挂载（不挂路由）。
 *
 * 本骨架刻意只读：
 * - 它展示真实会话的 scope、生命周期、题目、提示与回答，且提示与回答分栏呈现；
 * - 它不提供“提交评分/已掌握”按钮，因为后端没有这种语义（completed ≠ mastered）；
 * - 作答输入框只是本地草稿，用于 `isDirty()/serializeState()` 与 W6-04 的作答组件
 *   接入；本轮不发写请求，避免出现“看起来能保存但其实没保存”的假交互。
 */

import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react'

import {
  LEGACY_REVIEW_STATUS_LABELS,
  REVIEW_COMPLETION_NOTICE,
  type ReviewFeedback,
  type ReviewHint,
  type ReviewNextSuggestion,
  type ReviewPrompt,
  type ReviewResponse,
  type ReviewSelfAssessment,
  type ReviewSession,
  type ReviewTeachingSegment,
} from '@/lib/clients/review'

import type { TabRendererProps } from '@/components/workspace-host/registry'

import { ReviewSessionAdapter } from './review-session-adapter'

function scopeSummary(session: ReviewSession): string {
  const scope = session.scope as Record<string, unknown>
  const parts = Object.entries(scope)
    .filter(([, value]) => value !== null && value !== undefined)
    .map(([key, value]) => `${key}=${String(value)}`)
  return parts.length > 0 ? parts.join(' · ') : '（范围字段缺失）'
}

const STATE_LABELS: Record<ReviewSession['state'], string> = {
  prepared: '已准备',
  active: '复习中',
  completed: '本次复习已完成',
  abandoned: '已放弃',
}

const SELF_ASSESSMENT_LABELS: Record<ReviewSelfAssessment, string> = {
  understood: '记得（自报）',
  partial: '部分记得（自报）',
  unsure: '不确定（自报）',
}

const FEEDBACK_SOURCE_LABELS: Record<ReviewFeedback['sourceType'], string> = {
  model_inference: '模型反馈',
  user_report: '用户补充',
}

/** Explainable reason -> user-facing sentence. Unknown codes are shown as-is. */
const SUGGESTION_REASON_LABELS: Record<string, string> = {
  no_explicit_due_date: '还没有明确的检查时间（不会因此被排成最差）',
  explicit_due_at: '已手动指定检查时间',
  teaching_segment_closed: '转教学已经结束',
  unanswered_prompt: '还有题目没有作答',
  hint_was_used: '本次使用过提示',
  self_reported_partial: '自评为「部分记得」',
  self_reported_unsure: '自评为「不确定」',
  session_state_prepared: '会话尚未开始',
  session_state_active: '会话仍在进行',
  session_state_completed: '会话已结束',
  session_state_abandoned: '会话已放弃',
}

function suggestionReasonLabel(reason: string): string {
  return SUGGESTION_REASON_LABELS[reason] ?? reason
}

function PromptList({
  prompts,
  hints,
  responses,
  selectedPromptId,
  onSelect,
}: {
  prompts: ReviewPrompt[]
  hints: ReviewHint[]
  responses: ReviewResponse[]
  selectedPromptId: string | null
  onSelect: (promptId: string) => void
}) {
  if (prompts.length === 0) {
    return (
      <p className="text-sm text-muted-foreground" data-testid="review-empty-prompts">
        还没有题目。题目与提示由作答组件（W6-04）接入后写入。
      </p>
    )
  }
  return (
    <ol className="space-y-3">
      {prompts.map((prompt) => {
        const promptHints = hints.filter((hint) => hint.promptId === prompt.id)
        const promptResponses = responses.filter((response) => response.promptId === prompt.id)
        const selected = prompt.id === selectedPromptId
        return (
          <li
            key={prompt.id}
            data-testid="review-prompt"
            data-selected={selected ? 'true' : 'false'}
            className="rounded-md border border-border p-3"
          >
            <button
              type="button"
              onClick={() => onSelect(prompt.id)}
              className="w-full text-left text-sm font-medium"
            >
              {prompt.sequence}. {prompt.body}
            </button>
            <div className="mt-2 space-y-2 text-xs">
              <section data-testid="review-hints">
                <h3 className="font-medium">提示（{promptHints.length}）</h3>
                {promptHints.length === 0 ? (
                  <p className="text-muted-foreground">本次没有使用提示。</p>
                ) : (
                  <ul className="list-disc pl-4">
                    {promptHints.map((hint) => (
                      <li key={hint.id}>
                        {hint.level === null ? '' : `第 ${hint.level} 层：`}
                        {hint.body}
                      </li>
                    ))}
                  </ul>
                )}
              </section>
              <section data-testid="review-responses">
                <h3 className="font-medium">我的回答（{promptResponses.length}）</h3>
                {promptResponses.length === 0 ? (
                  <p className="text-muted-foreground">还没有保存的回答。</p>
                ) : (
                  <ul className="space-y-2">
                    {promptResponses.map((response) => (
                      <li key={response.id}>
                        <p>{response.body}</p>
                        <p className="text-muted-foreground" data-testid="review-self-assessment">
                          自评：
                          {response.selfAssessment === null
                            ? '未自评'
                            : SELF_ASSESSMENT_LABELS[response.selfAssessment]}
                          {' · '}
                          来源：用户自报（不是自动判定）
                        </p>
                        <div data-testid="review-feedback" className="mt-1 space-y-1">
                          <p className="text-muted-foreground">
                            反馈（{response.feedbacks.length}）：
                          </p>
                          {response.feedbacks.length === 0 ? (
                            <p className="text-muted-foreground">暂无模型或用户补充反馈。</p>
                          ) : (
                            <ul className="space-y-1">
                              {response.feedbacks.map((feedback) => (
                                <li key={feedback.id}>
                                  <span className="font-medium">
                                    {FEEDBACK_SOURCE_LABELS[feedback.sourceType]}
                                  </span>
                                  {feedback.verdict === null ? '' : `（结论：${feedback.verdict}）`}
                                  ：{feedback.body}
                                  {feedback.modelRef === null ? '' : ` · ${feedback.modelRef}`}
                                </li>
                              ))}
                            </ul>
                          )}
                          <p className="text-muted-foreground">
                            反馈是带来源的记录，不构成本会话的掌握结论。
                          </p>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>
          </li>
        )
      })}
    </ol>
  )
}

function TeachingSegmentList({ segments }: { segments: ReviewTeachingSegment[] }) {
  if (segments.length === 0) return null
  return (
    <section data-testid="review-teaching-segments" className="space-y-1 text-xs">
      <h2 className="text-sm font-medium">转教学记录</h2>
      <ul className="space-y-1">
        {segments.map((segment) => (
          <li key={segment.id}>
            {segment.state === 'open' ? '进行中' : '已结束'}：{segment.reason}
            {segment.artifactKind ? `（${segment.artifactKind}:${segment.artifactId}）` : ''}
            {segment.draftRef === null ? '' : ` · 草稿引用：${segment.draftRef}`}
          </li>
        ))}
      </ul>
      <p className="text-muted-foreground">
        教学结束后回到同一会话与同一活动；作答草稿仍由本视图按草稿引用恢复。
      </p>
    </section>
  )
}

function NextSuggestionPanel({ suggestion }: { suggestion: ReviewNextSuggestion | null }) {
  if (suggestion === null) {
    return (
      <section data-testid="review-next-suggestion" className="space-y-1 text-xs">
        <h2 className="text-sm font-medium">下次检查建议</h2>
        <p className="text-muted-foreground">建议暂时不可用；会话内容不受影响。</p>
      </section>
    )
  }
  return (
    <section data-testid="review-next-suggestion" className="space-y-1 text-xs">
      <h2 className="text-sm font-medium">下次检查建议</h2>
      <p data-testid="review-suggestion-due">
        时间：{suggestion.dueAt ?? '未设定明确时间'}
        {suggestion.dueAt === null ? '（未知不会排成最差，也不会伪造掌握率）' : ''}
      </p>
      <ul className="list-disc pl-4 text-muted-foreground">
        {suggestion.reasons.map((reason) => (
          <li key={reason}>{suggestionReasonLabel(reason)}</li>
        ))}
      </ul>
      <p className="text-muted-foreground" data-testid="review-suggestion-evidence">
        题目 {suggestion.evidence.promptCount} · 未作答{' '}
        {suggestion.evidence.unansweredPromptCount} · 提示 {suggestion.evidence.hintCount} ·
        回答 {suggestion.evidence.responseCount} · 转教学{' '}
        {suggestion.evidence.teachingSegmentCount}
      </p>
      <p className="text-muted-foreground">
        可以稍后由用户推迟或忽略；这里没有掌握率或科学最优间隔的结论。
      </p>
    </section>
  )
}

/** 复习会话的只读骨架。写操作（开始/作答/转教学）在 W6-04/W6-06 接入。 */
export function ReviewView({ adapter }: { adapter: ReviewSessionAdapter }) {
  const snapshot = useSyncExternalStore(adapter.subscribe, adapter.getSnapshot, adapter.getSnapshot)
  const [draft, setDraft] = useState(() => adapter.getViewState().draft)
  const [selectedPromptId, setSelectedPromptId] = useState<string | null>(
    () => adapter.getViewState().selectedPromptId,
  )

  const onDraftChange = useCallback(
    (value: string) => {
      setDraft(value)
      adapter.setDraft(value)
    },
    [adapter],
  )

  const onSelectPrompt = useCallback(
    (promptId: string) => {
      setSelectedPromptId(promptId)
      adapter.selectPrompt(promptId)
    },
    [adapter],
  )

  if (snapshot.status === 'loading' || snapshot.status === 'idle') {
    return (
      <div className="p-4 text-sm text-muted-foreground" data-testid="review-view-loading">
        正在读取复习会话…
      </div>
    )
  }

  if (snapshot.status === 'error') {
    return (
      <div className="space-y-2 p-4 text-sm" data-testid="review-view-error">
        <p role="status">{snapshot.error.message}</p>
        <p className="text-muted-foreground">
          {snapshot.error.code === 'RESOURCE_NOT_FOUND'
            ? '这个复习会话可能已被删除；其他标签不受影响。'
            : '可以稍后重试；失败只影响这个分区。'}
        </p>
      </div>
    )
  }

  const session = snapshot.session
  const records = session.records ?? {
    prompts: [],
    hints: [],
    responses: [],
    teachingSegments: [],
  }

  return (
    <div className="space-y-4 p-4" data-testid="review-view" data-state={session.state}>
      <header className="space-y-1">
        <h1 className="text-base font-semibold">{session.title ?? '复习会话'}</h1>
        <p className="text-xs text-muted-foreground" data-testid="review-scope">
          范围：{session.scopeKind}（{scopeSummary(session)}）
        </p>
        <p className="text-xs" data-testid="review-state">
          状态：{STATE_LABELS[session.state]} · revision {session.revision}
          {session.activityId ? ` · 活动 ${session.activityId}` : ''}
        </p>
        {session.state === 'completed' || session.state === 'abandoned' ? (
          <p className="rounded border border-border bg-muted px-2 py-1 text-xs" data-testid="review-completion-notice">
            {REVIEW_COMPLETION_NOTICE}
          </p>
        ) : null}
      </header>

      <PromptList
        prompts={records.prompts}
        hints={records.hints}
        responses={records.responses}
        selectedPromptId={selectedPromptId}
        onSelect={onSelectPrompt}
      />

      <label className="block space-y-1 text-sm">
        <span className="font-medium">作答草稿（本地）</span>
        <textarea
          value={draft}
          onChange={(event) => onDraftChange(event.target.value)}
          rows={4}
          className="w-full rounded border border-border bg-background p-2 text-sm"
          placeholder="先写下你的回答；提交能力在 W6-04 接入。"
          data-testid="review-draft"
        />
      </label>

      <TeachingSegmentList segments={records.teachingSegments} />

      <NextSuggestionPanel suggestion={snapshot.suggestion} />

      <p className="text-xs text-muted-foreground" data-testid="review-legacy-note">
        旧资料的 weakness／recall 复习仍由原服务处理，状态不变；本视图不复制旧任务状态。
        旧状态文案：{Object.values(LEGACY_REVIEW_STATUS_LABELS).join(' / ')}
      </p>
    </div>
  )
}

/**
 * 宿主渲染入口：为每次挂载创建独立 adapter，并在卸载（或换内容）时确定性释放。
 * 关闭标签必须走 `release()`，否则快速切换时旧请求会写进已关闭的分区。
 */
export function ReviewTabRenderer({ content, paneId, tabId }: TabRendererProps) {
  const adapter = useMemo(
    () => new ReviewSessionAdapter({ paneId, tabId }),
    [paneId, tabId],
  )

  // Loading is keyed on the ContentRef identity the host passes (the same value
  // W3's own adapter mount depends on). Releasing stays on unmount only: a
  // content change must reuse the adapter instead of poisoning it.
  useEffect(() => {
    void adapter.load(content)
  }, [adapter, content])

  useEffect(() => () => adapter.release(), [adapter])

  return <ReviewView adapter={adapter} />
}
