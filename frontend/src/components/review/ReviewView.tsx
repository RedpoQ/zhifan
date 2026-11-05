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
  type ReviewHint,
  type ReviewPrompt,
  type ReviewResponse,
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
                  <ul className="space-y-1">
                    {promptResponses.map((response) => (
                      <li key={response.id}>
                        <p>{response.body}</p>
                        <p className="text-muted-foreground">
                          自评：
                          {response.selfAssessment === null ? '未自评' : response.selfAssessment}
                          {' · '}
                          自动判定：未提供（本会话不产生正确性结论）
                        </p>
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
          </li>
        ))}
      </ul>
      <p className="text-muted-foreground">教学结束后回到同一会话；作答草稿仍由本视图保存。</p>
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
