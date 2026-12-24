/**
 * 面板测试的生成编排替身（#1229）。
 *
 * 出题的真实链路是「会话 → 轮询 → 读题包」，而面板测试关心的是**面板行为**
 * （按钮可用性、相位文案、草稿保留、取消按钮）。它们本来就以 `vi.mock` 替掉
 * `@/lib/clients/study-threads` 的 `generatePracticePack` 来控制出题结果，这里把
 * 编排层的发起/恢复入口接回同一个 mock：一次同步返回就当作一次已完成的会话。
 *
 * 用法是**只覆盖这两个入口**，其余导出（`isPackRetryableWithSameKey`、
 * `newPracticePackRequestKey`、`PracticePackGenerationUnproductive`）保持真实：
 *
 * ```ts
 * vi.mock('@/lib/study-thread/practice-pack-generation', async (importOriginal) => {
 *   const actual = await importOriginal<typeof import('@/lib/study-thread/practice-pack-generation')>()
 *   const { practicePackGenerationShim } = await import('@/test/practice-pack-session-shim')
 *   return { ...actual, ...practicePackGenerationShim }
 * })
 * ```
 *
 * 会话语义本身（重复点击合并、刷新续接、取消精确到 id）由
 * `lib/study-thread/practice-pack-generation.test.ts` 与
 * `lib/clients/practice-pack-sessions.test.ts` 覆盖，不在这里重复断言。
 */
import { generatePracticePack, type PracticePack } from '@/lib/clients/study-threads'
import type {
  PracticePackSession,
  PracticePackSessionResolution,
} from '@/lib/clients/practice-pack-sessions'

function completedSession(threadId: string, pack: PracticePack | null): PracticePackSession {
  return {
    sessionId: `mock-session-${threadId}`,
    state: 'completed',
    threadId,
    regenerate: false,
    focusHint: null,
    packId: pack?.packId ?? null,
    errorCode: null,
    errorReason: null,
    errorMessage: null,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    finishedAt: '2026-01-01T00:00:00Z',
  }
}

interface RunInput {
  regenerate?: boolean
  focusHint?: string
  idempotencyKey?: string
}

interface RunOptions {
  signal?: AbortSignal
  onSession?: (session: PracticePackSession) => void
}

/** 面板遥测：替身做了哪些请求，供「没有在途就不发请求」这类断言读取。 */
export const practicePackGenerationCalls = {
  started: 0,
  resumed: 0,
  cancelled: [] as string[],
  reset() {
    this.started = 0
    this.resumed = 0
    this.cancelled = []
  },
}

export const practicePackGenerationShim = {
  async runPracticePackGeneration(
    threadId: string,
    input: RunInput,
    options: RunOptions = {},
  ): Promise<PracticePackSessionResolution> {
    practicePackGenerationCalls.started += 1
    const response = await generatePracticePack(threadId, {
      ...(input.focusHint ? { focusHint: input.focusHint } : {}),
      ...(input.regenerate ? { regenerate: true } : {}),
      ...(input.idempotencyKey ? { idempotencyKey: input.idempotencyKey } : {}),
    })
    if (options.signal?.aborted) throw new DOMException('取消。', 'AbortError')
    const session = completedSession(threadId, response?.pack ?? null)
    options.onSession?.(session)
    return { session, pack: response?.pack ?? null, submissions: {} }
  },

  async resumePracticePackGeneration(
    threadId: string,
    _sessionId: string,
    options: RunOptions = {},
  ): Promise<PracticePackSessionResolution> {
    practicePackGenerationCalls.resumed += 1
    const response = await generatePracticePack(threadId, {})
    if (options.signal?.aborted) throw new DOMException('取消。', 'AbortError')
    const session = completedSession(threadId, response?.pack ?? null)
    options.onSession?.(session)
    return { session, pack: response?.pack ?? null, submissions: {} }
  },

  async cancelPracticePackGeneration(
    _threadId: string,
    sessionId: string,
  ): Promise<PracticePackSession> {
    practicePackGenerationCalls.cancelled.push(sessionId)
    return completedSession('', null)
  },
} as const
