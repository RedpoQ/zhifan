/**
 * 面板测试的生成编排替身（#1229）。
 *
 * 出题的真实链路是「会话 → 轮询 → 读题包」，而面板测试关心的是**面板行为**
 * （按钮可用性、相位文案、草稿保留）。它们本来就以 `vi.mock` 替掉
 * `@/lib/clients/study-threads` 的 `generatePracticePack` 来控制出题结果，这里把
 * 编排层的入口接回同一个 mock：一次同步返回就当作一次已完成的会话。
 *
 * 会话语义本身（重复点击合并、刷新续接、取消精确到 id）由
 * `lib/study-thread/practice-pack-generation.test.ts` 与
 * `lib/clients/practice-pack-sessions.test.ts` 覆盖，不在这里重复断言。
 */
import { generatePracticePack, type PracticePack } from '@/lib/clients/study-threads'
import type { PracticePackSession } from '@/lib/clients/practice-pack-sessions'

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

export const practicePackGenerationShim = {
  async runPracticePackGeneration(
    threadId: string,
    input: { regenerate?: boolean; focusHint?: string; idempotencyKey?: string },
    options: { onSession?: (session: PracticePackSession) => void } = {},
  ) {
    const response = await generatePracticePack(threadId, {
      ...(input.focusHint ? { focusHint: input.focusHint } : {}),
      ...(input.regenerate ? { regenerate: true } : {}),
      ...(input.idempotencyKey ? { idempotencyKey: input.idempotencyKey } : {}),
    })
    const session = completedSession(threadId, response?.pack ?? null)
    options.onSession?.(session)
    return {
      session,
      pack: response?.pack ?? null,
      submissions: {},
    }
  },

  async resumePracticePackGeneration() {
    throw new DOMException('测试没有在途会话。', 'AbortError')
  },

  readLatestPracticePackSession: async () => null,

  cancelPracticePackGeneration: async () => completedSession('', null),

  newPracticePackRequestKey: () => 'mock-request-key',
} as const
