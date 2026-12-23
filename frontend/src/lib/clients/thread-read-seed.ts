import type {
  ConversationArtifactRef,
  LearningContextPreview,
  MessageView,
} from '@/lib/clients/agent'
import type { WorkspaceSnapshotResponse } from '@/lib/clients/workspaces'

/**
 * Seed registry for the reads a thread entry already answered (#1226).
 *
 * Opening a study thread answers one bootstrap read. Several shell readers want
 * a slice of that same answer, and each of them used to ask the server again
 * within the same second: the thread list in the sidebar, the workspace layout
 * snapshot, the thread's transcript and card refs, and the coach's learning
 * context. This module is where the bootstrap parks those slices so those
 * readers take the answer that already arrived instead of repeating it.
 *
 * Rules this registry keeps:
 * - A seed belongs to one bootstrap generation. Anything that invalidates the
 *   bootstrap drops the seeds with it, so a stale slice can never outlive the
 *   read it came from.
 * - Slices that a write can change (transcript, thread list, layout snapshot,
 *   learning context) are taken once. A reader asking a second time wants
 *   current data, not the entry snapshot.
 * - Card refs are append-only within a generation, so they stay readable until
 *   the generation changes; two panels showing the same conversation must not
 *   pay for the read twice.
 * - A shell reader that starts while an entry read is in flight waits for it
 *   rather than issuing its own request. With no entry read in flight it reads
 *   the server as before.
 */

export type ThreadReadSeed = {
  threadId: string
  generation: number
  threads: ThreadListSeed | null
  workspaceSnapshot: WorkspaceSnapshotSeed | null
  conversation: ConversationSeed | null
  learningContext: LearningContextPreview | null
}

export type ThreadListSeed = {
  threads: unknown[]
  nextCursor: string | null
  limit: number
}

export type WorkspaceSnapshotSeed = WorkspaceSnapshotResponse

export type ConversationSeed = {
  conversationId: string
  messages: MessageView[]
  nextCursor: number
  hasMore: boolean
  artifacts: ConversationArtifactRef[]
  messagesTaken: boolean
}

const seeds = new Map<string, ThreadReadSeed>()
const pendingEntries = new Set<Promise<unknown>>()

export type SeedThreadReadsInput = {
  threadId: string
  threadLimit: number
  threads: unknown[]
  nextCursor: string | null
  workspaceSnapshot: WorkspaceSnapshotResponse | null
  conversation: {
    conversationId: string
    messages: MessageView[]
    nextCursor: number
    hasMore: boolean
    artifacts: ConversationArtifactRef[]
  } | null
  learningContext: LearningContextPreview | null
}

export function seedThreadReads(input: SeedThreadReadsInput): void {
  const existing = seeds.get(input.threadId)
  const generation = existing ? existing.generation : 0
  seeds.set(input.threadId, {
    threadId: input.threadId,
    generation,
    threads: {
      threads: input.threads,
      nextCursor: input.nextCursor,
      limit: input.threadLimit,
    },
    workspaceSnapshot: input.workspaceSnapshot,
    conversation: input.conversation
      ? { ...input.conversation, messagesTaken: false }
      : null,
    learningContext: input.learningContext,
  })
}

export function dropThreadReadSeeds(threadId: string): void {
  const seed = seeds.get(threadId)
  if (!seed) return
  seed.threads = null
  seed.workspaceSnapshot = null
  seed.conversation = null
  seed.learningContext = null
  seed.generation += 1
  seeds.delete(threadId)
}

export function resetThreadReadSeedsForTests(): void {
  seeds.clear()
  pendingEntries.clear()
}

/**
 * Register the entry read so shell readers starting in the same commit wait for
 * it instead of racing it. Returns a function that closes the registration.
 */
export function trackPendingEntryRead<T>(promise: Promise<T>): Promise<T> {
  const tracked = promise.then(
    (value) => {
      pendingEntries.delete(tracked)
      return value
    },
    (reason: unknown) => {
      pendingEntries.delete(tracked)
      throw reason
    },
  )
  pendingEntries.add(tracked)
  return tracked
}

/**
 * How long a shell reader waits for the entry read that is already on its way.
 *
 * Sibling effects do not run in a fixed order, so a sidebar or layout reader can
 * ask before the thread page has issued its entry read. On a thread route that
 * entry read is certain to start, so waiting for it costs the few milliseconds
 * the request was going to take anyway; the window only bounds the wait when
 * that read never arrives (it failed, or the route hands off elsewhere).
 */
const ENTRY_READ_WINDOW_MS = 500
const ENTRY_READ_POLL_MS = 8

function onThreadRoute(): boolean {
  if (typeof window === 'undefined') return false
  return /^\/threads\/[^/]+/.test(window.location.pathname)
}

function anySeed(): boolean {
  return seeds.size > 0
}

async function awaitEntryReads(): Promise<void> {
  if (pendingEntries.size === 0 && (anySeed() || !onThreadRoute())) return
  const deadline = Date.now() + ENTRY_READ_WINDOW_MS
  while (!anySeed() && pendingEntries.size === 0 && Date.now() < deadline) {
    await new Promise((resolve) => window.setTimeout(resolve, ENTRY_READ_POLL_MS))
  }
  if (pendingEntries.size > 0) await Promise.allSettled([...pendingEntries])
}

export async function takeThreadListSeed(
  limit: number,
): Promise<{ threads: unknown[]; nextCursor: string | null } | null> {
  await awaitEntryReads()
  for (const seed of seeds.values()) {
    const list = seed.threads
    // Bare names only answer the same window they were read for: a caller that
    // asks for a different page size needs its own cursor, and claiming the
    // entry list answers it would hand back a page that ends somewhere else.
    if (!list || list.limit !== limit) continue
    seed.threads = null
    return { threads: list.threads, nextCursor: list.nextCursor }
  }
  return null
}

export async function takeWorkspaceSnapshotSeed(
  workspaceId: string | null,
): Promise<WorkspaceSnapshotResponse | null> {
  await awaitEntryReads()
  for (const seed of seeds.values()) {
    const snapshot = seed.workspaceSnapshot
    if (!snapshot) continue
    if (workspaceId && snapshot.workspaceId !== workspaceId) continue
    seed.workspaceSnapshot = null
    return snapshot
  }
  return null
}

export async function takeConversationTranscriptSeed(
  conversationId: string,
  cursor: number,
): Promise<{ messages: MessageView[]; nextCursor: number; hasMore: boolean } | null> {
  if (cursor !== 0) return null
  await awaitEntryReads()
  for (const seed of seeds.values()) {
    const conversation = seed.conversation
    if (!conversation || conversation.conversationId !== conversationId) continue
    if (conversation.messagesTaken) continue
    conversation.messagesTaken = true
    return {
      messages: conversation.messages,
      nextCursor: conversation.nextCursor,
      hasMore: conversation.hasMore,
    }
  }
  return null
}

export function peekConversationArtifactSeed(
  conversationId: string,
): ConversationArtifactRef[] | null {
  for (const seed of seeds.values()) {
    const conversation = seed.conversation
    if (!conversation || conversation.conversationId !== conversationId) continue
    return conversation.artifacts
  }
  return null
}

export async function takeLearningContextSeed(
  studyThreadId: string,
): Promise<LearningContextPreview | null> {
  await awaitEntryReads()
  const seed = seeds.get(studyThreadId)
  if (!seed?.learningContext) return null
  const context = seed.learningContext
  seed.learningContext = null
  return context
}

export function peekThreadReadSeedForTests(threadId: string): ThreadReadSeed | null {
  return seeds.get(threadId) ?? null
}
