/**
 * `review` 内容的 ViewAdapter（W6-02）。
 *
 * 单独成文件：`ReviewView.tsx` 只导出 React 组件，避免 Fast Refresh 把 adapter
 * 工厂当成组件边界。宿主注册在 `components/workspace-host/registry.ts`（W0/W3），
 * 本文件不注册任何东西。
 *
 * 生命周期细则：
 * - `load()` 可能在用户快速切换标签时被丢弃，因此 `release()` 之后再 resolve
 *   的响应**不会**写入快照；
 * - `serializeState()` 只序列化可 JSON 化的本地状态（会话 ID、选中题目、草稿），
 *   不把服务端会话复制一份进工作区快照；
 * - `readContext()` 在有会话时带上当前 `revision`，供 W3 组装
 *   `ContextEnvelope.target.expectedRevision`。
 */

import {
  ReviewApiError,
  getReviewNextSuggestion,
  getReviewSession,
  type ReviewNextSuggestion,
  type ReviewSession,
} from '@/lib/clients/review'
import type { ContentRef } from '@/lib/workspace/content-ref'
import type { ViewAdapter, ViewAdapterInit } from '@/lib/workspace/view-adapter'

export const REVIEW_RENDERER_KEY = 'review'
const STATE_SCHEMA_VERSION = 1

export type ReviewViewState = {
  schemaVersion: typeof STATE_SCHEMA_VERSION
  sessionId: string | null
  selectedPromptId: string | null
  draft: string
}

export type ReviewViewSnapshot =
  | { status: 'idle'; session: null; suggestion: null; error: null }
  | { status: 'loading'; session: null; suggestion: null; error: null }
  | {
      status: 'ready'
      session: ReviewSession
      /** Explainable follow-up check; `null` when it could not be read. */
      suggestion: ReviewNextSuggestion | null
      error: null
    }
  | { status: 'error'; session: null; suggestion: null; error: ReviewApiError }

const IDLE: ReviewViewSnapshot = {
  status: 'idle',
  session: null,
  suggestion: null,
  error: null,
}

function initialState(): ReviewViewState {
  return {
    schemaVersion: STATE_SCHEMA_VERSION,
    sessionId: null,
    selectedPromptId: null,
    draft: '',
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function toReviewApiError(error: unknown): ReviewApiError {
  if (error instanceof ReviewApiError) return error
  const message = error instanceof Error && error.message ? error.message : '复习会话加载失败'
  return new ReviewApiError(message, null, 0)
}

export class ReviewSessionAdapter implements ViewAdapter {
  readonly rendererKey = REVIEW_RENDERER_KEY

  private readonly init: ViewAdapterInit
  private readonly listeners = new Set<() => void>()
  private snapshot: ReviewViewSnapshot = IDLE
  private state: ReviewViewState = initialState()
  private ref: ContentRef | null = null
  private requestId = 0

  constructor(init: ViewAdapterInit) {
    this.init = init
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  getSnapshot = (): ReviewViewSnapshot => this.snapshot

  getViewState = (): ReviewViewState => this.state

  private setSnapshot(next: ReviewViewSnapshot): void {
    this.snapshot = next
    for (const listener of this.listeners) listener()
  }

  private setState(next: Partial<ReviewViewState>): void {
    this.state = { ...this.state, ...next }
    for (const listener of this.listeners) listener()
  }

  async load(ref: ContentRef): Promise<void> {
    const token = ++this.requestId
    if (ref.kind !== 'review') {
      this.setSnapshot({
        status: 'error',
        session: null,
        suggestion: null,
        error: new ReviewApiError('这块内容不是复习会话。', 'RESOURCE_NOT_FOUND', 400),
      })
      return
    }
    this.ref = ref
    this.setState({ sessionId: ref.id })
    this.setSnapshot({ status: 'loading', session: null, suggestion: null, error: null })
    // The session is required; the follow-up suggestion is explanatory. A
    // suggestion failure must not hide the session or fake an empty one.
    const [sessionResult, suggestionResult] = await Promise.allSettled([
      getReviewSession(ref.id),
      getReviewNextSuggestion(ref.id),
    ])
    // The tab may have closed or switched while the requests were in flight:
    // never write a stale response into the adapter.
    if (token !== this.requestId) return
    if (sessionResult.status === 'rejected') {
      this.setSnapshot({
        status: 'error',
        session: null,
        suggestion: null,
        error: toReviewApiError(sessionResult.reason),
      })
      return
    }
    const session = sessionResult.value
    const activePrompt = session.records?.prompts[0]?.id ?? null
    this.setState({
      sessionId: session.id,
      selectedPromptId: this.state.selectedPromptId ?? activePrompt,
    })
    this.setSnapshot({
      status: 'ready',
      session,
      suggestion: suggestionResult.status === 'fulfilled' ? suggestionResult.value : null,
      error: null,
    })
  }

  readContext(): { paneId: string; tabId: string; resource: ContentRef; expectedRevision?: number } | null {
    if (!this.ref || this.ref.kind !== 'review') return null
    const session = this.snapshot.status === 'ready' ? this.snapshot.session : null
    return {
      paneId: this.init.paneId,
      tabId: this.init.tabId,
      resource: this.ref,
      ...(session ? { expectedRevision: session.revision } : {}),
    }
  }

  serializeState(): unknown {
    return { ...this.state }
  }

  restoreState(state: unknown): void {
    if (!isRecord(state)) return
    if (state.schemaVersion !== STATE_SCHEMA_VERSION) return
    this.setState({
      sessionId: typeof state.sessionId === 'string' ? state.sessionId : null,
      selectedPromptId:
        typeof state.selectedPromptId === 'string' ? state.selectedPromptId : null,
      draft: typeof state.draft === 'string' ? state.draft : '',
    })
  }

  isDirty(): boolean {
    return this.state.draft.trim().length > 0
  }

  setDraft(draft: string): void {
    this.setState({ draft })
  }

  selectPrompt(promptId: string | null): void {
    this.setState({ selectedPromptId: promptId })
  }

  release(): void {
    // Invalidate in-flight loads instead of permanently poisoning the adapter,
    // so React StrictMode's simulated unmount/remount can still load.
    this.requestId += 1
  }
}

