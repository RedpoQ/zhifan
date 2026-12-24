/**
 * The read a thread entry already answered, made available to the shell readers
 * that want a slice of it (#1226).
 *
 * Opening a study thread issues two reads: a lightweight bootstrap for the first
 * screen, and one auxiliary projection for everything the workbench fills in
 * after first paint. Several shell readers want a slice of that second answer -
 * the thread list in the sidebar, the workspace layout snapshot, the thread's
 * transcript and card refs, and the coach's learning context. Without this
 * module each of them asks the server again within the same second.
 *
 * Rules this registry keeps:
 * - **One explicit binding.** A scope exists only while a thread page has bound
 *   its own navigation (`bindEntryReadScope`), and readers never search other
 *   threads' answers: no scope, no seed. Nothing here reads `location`, so a
 *   route change cannot leave a stale scope behind.
 * - **The reader drives the read.** A bound scope exposes the projection's
 *   single-flight promise; a reader that wants a slice awaits it instead of
 *   polling for a sibling effect to start one. First reader and thread page share
 *   the same request.
 * - **Slices a write can change are taken once.** A reader asking a second time
 *   wants current data, not the entry snapshot, so it reads the server.
 * - **Card refs are shared, but not forever.** Two panels showing the same
 *   conversation must not pay for the read twice; the refs live as long as this
 *   entry scope, and any thread write or navigation drops them.
 */
import type {
  ConversationArtifactRef,
  LearningContextPreview,
  MessageView,
} from '@/lib/clients/agent'
import type { ExplainerMiss, StudyThreadBootstrap, StudyThreadEntryExtras } from '@/lib/clients/study-threads'
import { MODEL_NOT_CONFIGURED_CODE } from '@/lib/api-errors'
import { threadSourceBindingKey } from '@/lib/study-thread/thread-source-state'
import type { WorkspaceSnapshotResponse } from '@/lib/clients/workspaces'

export type ThreadListSeed = {
  threads: unknown[]
  nextCursor: string | null
  limit: number
}

export type ConversationSeed = {
  conversationId: string
  messages: MessageView[]
  nextCursor: number
  hasMore: boolean
  artifacts: ConversationArtifactRef[]
  messagesTaken: boolean
}

type EntryScope = {
  threadId: string
  threadLimit: number
  ensureExtras: () => Promise<StudyThreadEntryExtras>
  waiting: Set<() => void> | null
  explainerMiss: { sourceKey: string; value: ExplainerMiss } | null
  threads: ThreadListSeed | null
  workspaceSnapshot: WorkspaceSnapshotResponse | null
  conversation: ConversationSeed | null
  learningContext: LearningContextPreview | null
  generation: number
  /** The generation whose projection is already parked, so a re-read cannot re-fill a taken slice. */
  parkedGeneration: number
}

let scope: EntryScope | null = null

export type EntryReadBinding = {
  deferUntilPaint?: boolean
  threadId: string
  /** The page size the projection was asked for; a different window reads on its own. */
  threadLimit: number
  /** The projection's single-flight read, owned by the client layer. */
  ensureExtras: () => Promise<StudyThreadEntryExtras>
}

/**
 * Declare the thread this navigation is entering, and how to read its projection.
 *
 * Called by the thread page while it renders, so every sibling effect in the same
 * commit already sees the binding. Binding the same thread again keeps the slices
 * already taken; binding a different one drops them.
 */
export function bindEntryReadScope(binding: EntryReadBinding): void {
  const park = (extras: StudyThreadEntryExtras, generation: number) => {
    // A generation that moved means a write landed while this read was in flight;
    // parking it would publish the answer that write invalidated.
    if (!scope || scope.generation !== generation) return
    if (scope.parkedGeneration === generation) return
    scope.parkedGeneration = generation
    seedThreadReads(extras)
  }
  const ensure = async () => {
    const bound = scope
    if (!bound) throw new Error('学习线程已切换')
    const waiting = bound.waiting
    if (waiting) {
      await new Promise<void>((resolve) => waiting.add(resolve))
      if (bound !== scope) throw new Error('学习线程已切换')
    }
    const generation = bound.generation
    const extras = await binding.ensureExtras()
    if (scope === bound) park(extras, generation)
    return extras
  }
  if (scope && scope.threadId === binding.threadId) {
    scope.threadLimit = binding.threadLimit
    scope.ensureExtras = ensure
    return
  }
  if (scope) releaseEntryReads(scope.threadId)
  scope = {
    waiting: binding.deferUntilPaint ? new Set() : null,
    explainerMiss: null,
    threadId: binding.threadId,
    threadLimit: binding.threadLimit,
    ensureExtras: ensure,
    threads: null,
    workspaceSnapshot: null,
    conversation: null,
    learningContext: null,
    generation: 0,
    parkedGeneration: -1,
  }
}

/**
 * Release the bound scope when the navigation that declared it goes away.
 *
 * Passing a thread id releases only that thread's scope, so a late unmount of
 * the page cannot drop a binding a newer navigation already took. Omitting it
 * releases whatever is bound - the shell calls it that way, because it knows the
 * route no longer names a thread without tracking which one it used to.
 */
export function unbindEntryReadScope(threadId?: string): void {
  if (threadId !== undefined && scope?.threadId !== threadId) return
  if (scope) releaseEntryReads(scope.threadId)
  scope = null
}

export function releaseEntryReads(threadId: string): void {
  if (scope?.threadId !== threadId || !scope.waiting) return
  for (const resume of scope.waiting) resume()
  scope.waiting = null
  scope.explainerMiss = null
}

function decodeMiss(raw: unknown): ExplainerMiss | null {
  if (!raw || typeof raw !== 'object' || !('status' in raw)) return null
  if (raw.status === 'missing') return { status: 'missing' }
  if (raw.status !== 'model_unavailable' || !('error' in raw)) return null
  const error = raw.error
  if (!error || typeof error !== 'object' || !('code' in error) || error.code !== MODEL_NOT_CONFIGURED_CODE) return null
  if (!('reason' in error) || typeof error.reason !== 'string') return null
  if (!('message' in error) || typeof error.message !== 'string') return null
  return { status: 'model_unavailable', reason: error.reason, message: error.message }
}

export function seedExplainerMiss(bootstrap: StudyThreadBootstrap, raw: unknown): void {
  const { threadId, threadRevision, bundle } = bootstrap
  if (!scope?.waiting || scope.threadId !== threadId) return
  if (bundle.thread.id !== threadId || bundle.thread.revision !== threadRevision || bundle.explainerGeneration) return
  const value = decodeMiss(raw)
  if (value) scope.explainerMiss = { sourceKey: threadSourceBindingKey(threadId, bundle.sourceState), value }
}

export function takeExplainerMiss(threadId: string, sourceKey: string): ExplainerMiss | null {
  if (scope?.threadId !== threadId || scope.explainerMiss?.sourceKey !== sourceKey) return null
  const { value } = scope.explainerMiss
  scope.explainerMiss = null
  return value
}

export function resetThreadReadSeedsForTests(): void {
  unbindEntryReadScope()
}

/** Park the projection's slices for the readers that want them. */
export function seedThreadReads(extras: StudyThreadEntryExtras): void {
  if (!scope || scope.threadId !== extras.threadId) return
  scope.threads = {
    threads: extras.threads.threads,
    nextCursor: extras.threads.nextCursor,
    limit: scope.threadLimit,
  }
  scope.workspaceSnapshot = extras.workspaceSnapshot
  scope.conversation = extras.conversation
    ? { ...extras.conversation, messagesTaken: false }
    : null
  scope.learningContext =
    extras.learningContext.status === 'ready' ? extras.learningContext.context : null
}

/**
 * Drop the slices a thread write invalidated, keeping the binding.
 *
 * The projection itself is invalidated by the client layer that owns it; this
 * only makes sure no reader gets a slice from before the write.
 */
export function dropThreadReadSeeds(threadId: string): void {
  if (!scope || scope.threadId !== threadId) return
  scope.explainerMiss = null
  scope.threads = null
  scope.workspaceSnapshot = null
  scope.conversation = null
  scope.learningContext = null
  scope.generation += 1
}

/** The bound scope's projection read, or `null` when nothing is bound. */
export function entryExtrasForScope(threadId: string): Promise<StudyThreadEntryExtras> | null {
  if (scope?.threadId !== threadId) return null
  return scope.ensureExtras()
}

/**
 * Wait for the bound scope's projection, treating a failed read as "no seed".
 *
 * A reader that wanted a slice must still be able to read the server when the
 * auxiliary projection failed: this answer is an optimization, never a
 * precondition for showing data.
 */
async function settleScope(): Promise<EntryScope | null> {
  const bound = scope
  if (!bound) return null
  try {
    await bound.ensureExtras()
  } catch {
    // A failed projection is not a reader's problem: it falls back to the server.
  }
  return scope === bound ? bound : null
}

export async function takeThreadListSeed(
  limit: number,
): Promise<{ threads: unknown[]; nextCursor: string | null } | null> {
  if (!scope || scope.threadLimit !== limit) return null
  const current = scope.threads ? scope : await settleScope()
  const list = current?.threads
  if (!list) return null
  current.threads = null
  return { threads: list.threads, nextCursor: list.nextCursor }
}

export async function takeWorkspaceSnapshotSeed(
  workspaceId: string | null,
): Promise<WorkspaceSnapshotResponse | null> {
  if (!scope) return null
  const current = scope.workspaceSnapshot ? scope : await settleScope()
  const snapshot = current?.workspaceSnapshot
  if (!snapshot) return null
  if (workspaceId && snapshot.workspaceId !== workspaceId) return null
  current.workspaceSnapshot = null
  return snapshot
}

export async function takeConversationTranscriptSeed(
  conversationId: string,
  cursor: number,
): Promise<{ messages: MessageView[]; nextCursor: number; hasMore: boolean } | null> {
  if (cursor !== 0) return null
  if (!scope) return null
  const current =
    scope?.conversation?.conversationId === conversationId ? scope : await settleScope()
  const conversation = current?.conversation
  if (!conversation || conversation.conversationId !== conversationId) return null
  if (conversation.messagesTaken) return null
  conversation.messagesTaken = true
  return {
    messages: conversation.messages,
    nextCursor: conversation.nextCursor,
    hasMore: conversation.hasMore,
  }
}

/**
 * Card refs for this conversation, while the entry scope that read them is bound.
 *
 * Shared rather than taken: two panels render the same conversation's cards, and
 * a generation only changes on a thread write or a navigation, both of which drop
 * the seed. That bound is what keeps a stale list from outliving its read.
 */
export async function takeConversationArtifactSeed(
  conversationId: string,
): Promise<ConversationArtifactRef[] | null> {
  if (!scope) return null
  const bound = scope.conversation?.conversationId === conversationId ? scope : await settleScope()
  const conversation = bound?.conversation
  if (!conversation || conversation.conversationId !== conversationId) return null
  return conversation.artifacts
}

export async function takeLearningContextSeed(
  studyThreadId: string,
): Promise<LearningContextPreview | null> {
  if (scope?.threadId !== studyThreadId) return null
  const current = scope.learningContext ? scope : await settleScope()
  if (current?.threadId !== studyThreadId || !current.learningContext) return null
  const context = current.learningContext
  current.learningContext = null
  return context
}

export function peekThreadReadSeedForTests(threadId: string): EntryScope | null {
  return scope?.threadId === threadId ? scope : null
}
