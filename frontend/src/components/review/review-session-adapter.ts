/**
 * `review` 内容的 ViewAdapter（W6-02/W6-04）。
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
 *
 * 写路径（#120）：状态转换与写入仍只由 `review_session_service` 决定，这里只把
 * 已有端点接到工作区，并按服务端返回的会话更新视图。写入状态与读取状态分开：
 * 一次失败的写入不该把已经读到的会话替换成整页错误。
 */

import {
  ReviewApiError,
  activateReviewSession,
  closeReviewSession,
  getReviewNextSuggestion,
  getReviewSession,
  recordReviewResponse,
  type ReviewNextSuggestion,
  type ReviewSelfAssessment,
  type ReviewSession,
} from '@/lib/clients/review'
import { responseDedupeKey, reviewWriteFailure } from '@/lib/review/review-facts'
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

/** 写入（激活 / 作答 / 收尾）的独立状态：失败只影响这次写入，不替换已读到的会话。 */
export type ReviewWriteState = { pending: boolean; error: string | null }

const IDLE_WRITE: ReviewWriteState = { pending: false, error: null }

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
  private write: ReviewWriteState = IDLE_WRITE
  private state: ReviewViewState = initialState()
  private ref: ContentRef | null = null
  private requestId = 0
  private pendingWrite: { intent: string; result: Promise<void> } | null = null
  /** 已经尝试过自动开始的那几个 `会话@revision`，避免失败后无限重试。 */
  private readonly activationAttempts = new Set<string>()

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

  getWriteState = (): ReviewWriteState => this.write

  getViewState = (): ReviewViewState => this.state

  /** 视图订阅用的稳定选择器：草稿与选中题目只有这一份真源。 */
  getDraft = (): string => this.state.draft

  getSelectedPromptId = (): string | null => this.state.selectedPromptId

  private notify(): void {
    for (const listener of this.listeners) listener()
  }

  private setSnapshot(next: ReviewViewSnapshot): void {
    this.snapshot = next
    this.notify()
  }

  private setState(next: Partial<ReviewViewState>): void {
    this.state = { ...this.state, ...next }
    this.notify()
  }

  private setWrite(next: Partial<ReviewWriteState>): void {
    this.write = { ...this.write, ...next }
    this.notify()
  }

  /** 已读到的会话；还没读到或读失败时为 `null`。 */
  private readySession(): ReviewSession | null {
    return this.snapshot.status === 'ready' ? this.snapshot.session : null
  }

  private currentSuggestion(): ReviewNextSuggestion | null {
    return this.snapshot.status === 'ready' ? this.snapshot.suggestion : null
  }

  /**
   * 写入之后统一更新视图：服务端返回的会话就是这一次的事实，不本地推测状态。
   * `suggestion` 单独传，因为收尾响应不带下次检查建议。
   */
  private applySession(session: ReviewSession, suggestion: ReviewNextSuggestion | null): void {
    const firstPromptId = session.records?.prompts[0]?.id ?? null
    this.setState({
      sessionId: session.id,
      selectedPromptId: this.state.selectedPromptId ?? firstPromptId,
    })
    this.setSnapshot({ status: 'ready', session, suggestion, error: null })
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
    try {
      const { session, suggestion } = await this.readSession(ref.id)
      // The tab may have closed or switched while the requests were in flight:
      // never write a stale response into the adapter.
      if (token !== this.requestId) return
      this.applySession(session, suggestion)
    } catch (reason) {
      if (token !== this.requestId) return
      this.setSnapshot({
        status: 'error',
        session: null,
        suggestion: null,
        error: toReviewApiError(reason),
      })
    }
  }

  /**
   * 会话是必需的，下次检查建议只是解释：建议读取失败时保留会话，不伪造空建议。
   */
  private async readSession(
    sessionId: string,
  ): Promise<{ session: ReviewSession; suggestion: ReviewNextSuggestion | null }> {
    const [sessionResult, suggestionResult] = await Promise.allSettled([
      getReviewSession(sessionId),
      getReviewNextSuggestion(sessionId),
    ])
    if (sessionResult.status === 'rejected') throw sessionResult.reason
    return {
      session: sessionResult.value,
      suggestion: suggestionResult.status === 'fulfilled' ? suggestionResult.value : null,
    }
  }

  /**
   * 静默重读已打开的会话（写入之后用）。返回是否读回成功：调用方据此决定
   * 「写入成功但没读回」要不要说出来，而不是让页面停在旧内容上不吭声。
   * 读失败时不改写视图：页面上的会话仍是上一次读到的事实。
   */
  private async refresh(): Promise<boolean> {
    const sessionId = this.readySession()?.id ?? this.state.sessionId
    if (!sessionId) return false
    const token = this.requestId
    try {
      const { session, suggestion } = await this.readSession(sessionId)
      if (token !== this.requestId) return false
      this.applySession(session, suggestion)
      return true
    } catch {
      // 保留上一次真实状态；下一次交互会再读一次。
      return false
    }
  }

  /** 只重读建议：收尾响应已经带回会话本身。 */
  private async refreshSuggestion(): Promise<void> {
    const session = this.readySession()
    if (!session) return
    const token = this.requestId
    try {
      const suggestion = await getReviewNextSuggestion(session.id)
      if (token === this.requestId) this.applySession(session, suggestion)
    } catch {
      // 建议读不到时保留现有面板，不影响会话。
    }
  }

  private runWrite(intent: string, work: (isCurrent: () => boolean) => Promise<void>): Promise<void> {
    if (this.pendingWrite) {
      return this.pendingWrite.intent === intent ? this.pendingWrite.result : Promise.resolve()
    }
    const token = this.requestId
    const isCurrent = () => token === this.requestId
    const result = Promise.resolve().then(async () => {
      if (!isCurrent()) return
      try {
        await work(isCurrent)
        if (isCurrent()) this.setWrite(IDLE_WRITE)
      } catch (reason) {
        if (!isCurrent()) return
        this.setWrite({ pending: false, error: reviewWriteFailure(reason) })
        const code = reason instanceof ReviewApiError ? reason.code : null
        if (code === 'REVISION_CONFLICT' || code === 'INVALID_SESSION_TRANSITION') {
          await this.refresh()
        }
      }
    }).finally(() => {
      if (this.pendingWrite?.result === result) this.pendingWrite = null
    })
    this.pendingWrite = { intent, result }
    this.setWrite({ pending: true, error: null })
    return result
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

  /**
   * `prepared` 会话在打开时就开始：入口本身就是「开始这回复习」。同一个
   * `会话@revision` 只尝试一次，失败后交给用户重试，不自动循环。
   */
  async ensureActive(): Promise<void> {
    const session = this.readySession()
    if (!session || session.state !== 'prepared') return
    const attempt = `${session.id}@${session.revision}`
    if (this.activationAttempts.has(attempt) || this.write.pending) return
    this.activationAttempts.add(attempt)
    await this.runWrite(`activate:${attempt}`, async (isCurrent) => {
      const active = await activateReviewSession(session.id, session.revision)
      if (isCurrent()) this.applySession(active, this.currentSuggestion())
    })
  }

  /** 开始失败后的显式重试：清掉这次 `会话@revision` 的尝试记录，再走同一条写路径。 */
  async retryActivation(): Promise<void> {
    const session = this.readySession()
    if (!session) return
    this.activationAttempts.delete(`${session.id}@${session.revision}`)
    await this.ensureActive()
  }

  /**
   * 保存一条作答。幂等键由会话、题目与内容派生（`responseDedupeKey`）：
   * 同一次提交重试只会拿到 `already_applied`，不会多出一条回答。
   * 写入成功后清空草稿并回读，界面上的回答永远是服务端记录的那条。
   */
  submitAnswer(
    body: string,
    selfAssessment: ReviewSelfAssessment | null = null,
  ): Promise<void> {
    const session = this.readySession()
    const text = body.trim()
    if (!session || session.state !== 'active' || !text) return Promise.resolve()
    const promptId = this.state.selectedPromptId
    const hintUsed = (session.records?.hints ?? []).some(
      (hint) => hint.promptId === promptId,
    )
    const dedupeKey = responseDedupeKey({
      sessionId: session.id,
      promptId,
      body: text,
      selfAssessment,
    })
    return this.runWrite(dedupeKey, async (isCurrent) => {
      await recordReviewResponse(session.id, {
        body: text,
        promptId: promptId ?? undefined,
        sourceType: 'user_report',
        hintUsed,
        dedupeKey,
        ...(selfAssessment === null ? {} : { selfAssessment }),
      })
      if (!isCurrent()) return
      if (this.state.draft.trim() === text) this.setState({ draft: '' })
      if (!(await this.refresh()) && isCurrent()) {
        // 写入已经被后端接受，但这一页没能读回会话：如实说清楚，不假装失败，
        // 也不在本地拼一条「看起来像服务端记录」的回答。
        throw new Error('回答已经保存，但没能重新读回这次会话。重新打开这个标签可以确认它。')
      }
    })
  }

  /** 结束这一轮（`completed` 只表示活动结束，不是掌握）。 */
  async endSession(state: 'completed' | 'abandoned' = 'completed'): Promise<void> {
    const session = this.readySession()
    if (!session || session.state !== 'active') return
    await this.runWrite(`end:${session.id}:${session.revision}:${state}`, async (isCurrent) => {
      const ended = await closeReviewSession(session.id, session.revision, state)
      if (!isCurrent()) return
      this.applySession(ended, this.currentSuggestion())
      await this.refreshSuggestion()
    })
  }

  release(): void {
    // Invalidate in-flight loads instead of permanently poisoning the adapter,
    // so React StrictMode's simulated unmount/remount can still load.
    this.requestId += 1
    this.pendingWrite = null
    this.write = IDLE_WRITE
  }
}

