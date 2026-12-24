import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  PracticePackGenerationUnproductive,
  newPracticePackRequestKey,
  resumePracticePackGeneration,
  runPracticePackGeneration,
} from './practice-pack-generation'
import type { PracticePackSession } from '@/lib/clients/practice-pack-sessions'

const sessions = vi.hoisted(() => ({
  startPracticePackSession: vi.fn(),
  readPracticePackSession: vi.fn(),
  getPracticePackSession: vi.fn(),
  cancelPracticePackSession: vi.fn(),
  pollPracticePackSession: vi.fn(),
  resolvePracticePackSession: vi.fn(),
}))

vi.mock('@/lib/clients/practice-pack-sessions', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/practice-pack-sessions')>()
  return { ...actual, ...sessions }
})

const THREAD_ID = 'thread-1'

function session(overrides: Partial<PracticePackSession> = {}): PracticePackSession {
  return {
    sessionId: 'pps_1',
    state: 'running',
    threadId: THREAD_ID,
    regenerate: false,
    focusHint: null,
    packId: null,
    errorCode: null,
    errorReason: null,
    errorMessage: null,
    createdAt: 't',
    updatedAt: 't',
    finishedAt: null,
    ...overrides,
  }
}

beforeEach(() => {
  for (const mock of Object.values(sessions)) mock.mockReset()
})

describe('题包生成的会话编排', () => {
  it('发起之后交给会话裁决，完成后题包从既有读接口拿', async () => {
    sessions.startPracticePackSession.mockResolvedValue(session())
    sessions.pollPracticePackSession.mockResolvedValue(session({ state: 'completed', packId: 'pack-1' }))
    sessions.resolvePracticePackSession.mockResolvedValue({
      session: session({ state: 'completed', packId: 'pack-1' }),
      pack: { packId: 'pack-1', items: [] },
      submissions: {},
    })

    const resolution = await runPracticePackGeneration(THREAD_ID, { idempotencyKey: 'ask-1' })

    expect(sessions.startPracticePackSession).toHaveBeenCalledTimes(1)
    expect(sessions.pollPracticePackSession).toHaveBeenCalledTimes(1)
    expect(resolution.pack?.packId).toBe('pack-1')
  })

  it('每一拍都把会话交回调用方，面板据此画状态', async () => {
    const ticks: string[] = []
    sessions.startPracticePackSession.mockResolvedValue(session())
    sessions.pollPracticePackSession.mockImplementation(async (_t, _id, handlers) => {
      handlers.onTick(session({ state: 'completed', packId: 'pack-1' }))
      return session({ state: 'completed', packId: 'pack-1' })
    })
    sessions.resolvePracticePackSession.mockResolvedValue({
      session: session({ state: 'completed' }),
      pack: { packId: 'pack-1', items: [] },
      submissions: {},
    })

    await runPracticePackGeneration(THREAD_ID, {}, { onSession: (s) => ticks.push(s.state) })

    expect(ticks).toEqual(['running', 'completed'])
  })

  it('失败不吞掉：抛出终态，题包不被读取', async () => {
    sessions.startPracticePackSession.mockResolvedValue(session())
    sessions.pollPracticePackSession.mockResolvedValue(
      session({ state: 'failed', errorCode: 'MODEL_GENERATION_FAILED', errorMessage: '这次出题失败。' }),
    )

    await expect(runPracticePackGeneration(THREAD_ID, {})).rejects.toBeInstanceOf(
      PracticePackGenerationUnproductive,
    )
    expect(sessions.resolvePracticePackSession).not.toHaveBeenCalled()
  })

  it('中断说的是「后端重启」而不是失败，旧题仍可练', async () => {
    sessions.startPracticePackSession.mockResolvedValue(session())
    sessions.pollPracticePackSession.mockResolvedValue(session({ state: 'interrupted' }))

    await expect(runPracticePackGeneration(THREAD_ID, {})).rejects.toThrow(/中断/)
  })

  it('取消收敛成 AbortError，不当作生成失败', async () => {
    sessions.startPracticePackSession.mockResolvedValue(session())
    sessions.pollPracticePackSession.mockResolvedValue(session({ state: 'cancelled' }))

    await expect(runPracticePackGeneration(THREAD_ID, {})).rejects.toMatchObject({
      name: 'AbortError',
    })
  })

  it('恢复只观察已有会话，从不新开一次', async () => {
    sessions.getPracticePackSession.mockResolvedValue(
      session({ state: 'completed', packId: 'pack-1' }),
    )
    sessions.resolvePracticePackSession.mockResolvedValue({
      session: session({ state: 'completed' }),
      pack: { packId: 'pack-1', items: [] },
      submissions: {},
    })

    await resumePracticePackGeneration(THREAD_ID, 'pps_1')

    expect(sessions.startPracticePackSession).not.toHaveBeenCalled()
    expect(sessions.getPracticePackSession).toHaveBeenCalledTimes(1)
  })

  it('生成中把首题交给调用方，收敛后再清空', async () => {
    sessions.startPracticePackSession.mockResolvedValue(session())
    sessions.pollPracticePackSession.mockImplementation(async (_t, _id, handlers) => {
      handlers.onPreview?.({
        kind: 'true_false',
        prompt: '两个变量同时变化。',
        options: [
          { key: 'true', label: '正确' },
          { key: 'false', label: '错误' },
        ],
      })
      handlers.onTick(session({ state: 'completed', packId: 'pack-1' }))
      return session({ state: 'completed', packId: 'pack-1' })
    })
    sessions.resolvePracticePackSession.mockResolvedValue({
      session: session({ state: 'completed' }),
      pack: { packId: 'pack-1', items: [] },
      submissions: {},
    })
    const previews: unknown[] = []

    await runPracticePackGeneration(THREAD_ID, {}, {
      onPreview: (preview) => previews.push(preview),
    })

    expect(previews[0]).toEqual({
      kind: 'true_false',
      prompt: '两个变量同时变化。',
      options: [
        { key: 'true', label: '正确' },
        { key: 'false', label: '错误' },
      ],
    })
    expect(previews.at(-1)).toBeNull()
    const handlers = sessions.pollPracticePackSession.mock.calls[0][2] as { onPreview?: unknown }
    expect(handlers.onPreview).toBeTypeOf('function')
  })

  it('刷新后的恢复不请求预览：半截题不是可恢复的事实', async () => {
    sessions.getPracticePackSession.mockResolvedValue(session())
    sessions.pollPracticePackSession.mockResolvedValue(
      session({ state: 'completed', packId: 'pack-1' }),
    )
    sessions.resolvePracticePackSession.mockResolvedValue({
      session: session({ state: 'completed' }),
      pack: { packId: 'pack-1', items: [] },
      submissions: {},
    })
    const previews: unknown[] = []

    await resumePracticePackGeneration(THREAD_ID, 'pps_1', {
      onPreview: (preview) => previews.push(preview),
    })

    const handlers = sessions.pollPracticePackSession.mock.calls[0][2] as { onPreview?: unknown }
    expect(handlers.onPreview).toBeUndefined()
    expect(previews).toEqual([])
  })

  it('请求键每次点击一个新值，同一键可复用于重试', () => {
    expect(newPracticePackRequestKey()).not.toBe(newPracticePackRequestKey())
  })

  it('已经中止时一个请求都不发', async () => {
    const controller = new AbortController()
    controller.abort()

    await expect(
      runPracticePackGeneration(THREAD_ID, {}, { signal: controller.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' })
    expect(sessions.startPracticePackSession).not.toHaveBeenCalled()
  })
})
