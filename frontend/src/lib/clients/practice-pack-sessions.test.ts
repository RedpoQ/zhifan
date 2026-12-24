import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  PRACTICE_PACK_SESSION_POLL_MS,
  cancelPracticePackSession,
  getPracticePackSession,
  isSettledPackSession,
  isUnproductivePackSession,
  pollPracticePackSession,
  readPracticePackSession,
  resolvePracticePackSession,
  startPracticePackSession,
  type PracticePackSession,
} from './practice-pack-sessions'

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function respond(status: number, body: unknown) {
  return {
    status,
    contentType: 'application/json',
    text: JSON.stringify(body),
  }
}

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
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    finishedAt: null,
    ...overrides,
  }
}

beforeEach(() => {
  transport.send.mockReset()
})

describe('出题会话 client', () => {
  it('发起时只声明本线程与两个开关，等后端返回会话', async () => {
    transport.send.mockResolvedValue(respond(200, session()))

    const started = await startPracticePackSession(THREAD_ID, {
      regenerate: true,
      idempotencyKey: 'ask-1',
    })

    expect(started.state).toBe('running')
    const [request] = transport.send.mock.calls[0] as [
      { method: string; path: string; json: Record<string, unknown> },
    ]
    expect(request.method).toBe('POST')
    expect(request.path).toBe('/api/study-threads/thread-1/practice-pack/sessions')
    expect(request.json).toEqual({ regenerate: true, idempotencyKey: 'ask-1' })
  })

  it('从未出题时读回 null，而不是造一个假会话', async () => {
    transport.send.mockResolvedValue(respond(200, { ...session(), sessionId: null, state: 'idle' }))

    await expect(readPracticePackSession(THREAD_ID)).resolves.toBeNull()
  })

  it('读回在途会话时保留它的身份，刷新才有东西可续', async () => {
    transport.send.mockResolvedValue(respond(200, session()))

    const resumed = await readPracticePackSession(THREAD_ID)

    expect(resumed?.sessionId).toBe('pps_1')
    expect(resumed?.state).toBe('running')
  })

  it('取消按会话 id 精确取消，不按线程', async () => {
    transport.send.mockResolvedValue(respond(200, session({ state: 'cancelled' })))

    await cancelPracticePackSession(THREAD_ID, 'pps_1')

    const [request] = transport.send.mock.calls[0] as [{ method: string; path: string }]
    expect(request.method).toBe('POST')
    expect(request.path).toBe('/api/study-threads/thread-1/practice-pack/sessions/pps_1/cancel')
  })

  it('把后端的冻结码与 reason 交给调用方，不自己编', async () => {
    transport.send.mockResolvedValue(
      respond(503, {
        detail: {
          code: 'MODEL_NOT_CONFIGURED',
          message: '还没有可用的模型。',
          details: { reason: 'no_credential' },
        },
      }),
    )

    await expect(
      startPracticePackSession(THREAD_ID, {}),
    ).rejects.toMatchObject({
      code: 'MODEL_NOT_CONFIGURED',
      reason: 'no_credential',
      status: 503,
    })
  })

  it('只有 running 还会前进', () => {
    expect(isSettledPackSession(session())).toBe(false)
    for (const state of ['completed', 'failed', 'cancelled', 'interrupted'] as const) {
      expect(isSettledPackSession(session({ state }))).toBe(true)
    }
  })

  it('取消、中断、失败都是「旧题仍可练」', () => {
    expect(isUnproductivePackSession(session({ state: 'cancelled' }))).toBe(true)
    expect(isUnproductivePackSession(session({ state: 'interrupted' }))).toBe(true)
    expect(isUnproductivePackSession(session({ state: 'failed' }))).toBe(true)
    expect(isUnproductivePackSession(session({ state: 'completed' }))).toBe(false)
  })

  it('轮询到收敛才返回，每一拍都回调', async () => {
    transport.send
      .mockResolvedValueOnce(respond(200, session()))
      .mockResolvedValueOnce(respond(200, session({ state: 'completed', packId: 'pack-1' })))
    const ticks: string[] = []

    const settled = await pollPracticePackSession(THREAD_ID, 'pps_1', {
      intervalMs: 1,
      onTick: (tick) => ticks.push(tick.state),
    })

    expect(ticks).toEqual(['running', 'completed'])
    expect(settled.packId).toBe('pack-1')
  })

  it('轮询节奏是后端预算驱动的常量，不是自造的等待上限', () => {
    expect(PRACTICE_PACK_SESSION_POLL_MS).toBeGreaterThan(0)
  })

  it('中止后不再发起新请求', async () => {
    transport.send.mockResolvedValue(respond(200, session()))
    const controller = new AbortController()
    controller.abort()

    await expect(
      pollPracticePackSession(THREAD_ID, 'pps_1', {
        signal: controller.signal,
        onTick: () => {},
      }),
    ).rejects.toBeInstanceOf(DOMException)
    expect(transport.send).not.toHaveBeenCalled()
  })

  it('完成后题包仍从既有读接口拿，不复制第二份投影', async () => {
    const read = vi.fn().mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: { packId: 'pack-1', items: [] },
      submissions: {},
    })

    const resolution = await resolvePracticePackSession(
      THREAD_ID,
      session({ state: 'completed', packId: 'pack-1' }),
      read,
    )

    expect(read).toHaveBeenCalledWith(THREAD_ID, undefined)
    expect(resolution.pack?.packId).toBe('pack-1')
    expect(resolution.session.packId).toBe('pack-1')
  })

  it('生成中按预览路由读，一拍同时回答状态与首题', async () => {
    transport.send
      .mockResolvedValueOnce(
        respond(200, {
          ...session(),
          preview: {
            kind: 'true_false',
            prompt: '两个变量同时变化。',
            options: [
              { key: 'true', label: '正确' },
              { key: 'false', label: '错误' },
            ],
          },
        }),
      )
      .mockResolvedValueOnce(respond(200, { ...session({ state: 'completed' }), preview: null }))
    const previews: unknown[] = []

    const settled = await pollPracticePackSession(THREAD_ID, 'pps_1', {
      intervalMs: 1,
      onTick: () => {},
      onPreview: (preview) => previews.push(preview),
    })

    expect(transport.send.mock.calls[0][0].path).toBe(
      '/api/study-threads/thread-1/practice-pack/sessions/pps_1/preview',
    )
    expect(previews).toEqual([
      {
        kind: 'true_false',
        prompt: '两个变量同时变化。',
        options: [
          { key: 'true', label: '正确' },
          { key: 'false', label: '错误' },
        ],
      },
      null,
    ])
    expect(settled.state).toBe('completed')
  })

  it('预览只取题干、题型与选项标签，多给的字段不进面板', async () => {
    transport.send
      .mockResolvedValueOnce(
        respond(200, {
          ...session(),
          preview: {
            kind: 'single_choice',
            prompt: '因果方向是？',
            options: [
              { key: 'A', label: '甲导致乙', isCorrect: true, explanation: '箭头同向。' },
            ],
            itemId: 'should-not-be-used',
            noteTakeaway: '甲到乙。',
          },
        }),
      )
      .mockResolvedValueOnce(respond(200, { ...session({ state: 'completed' }), preview: null }))
    const previews: unknown[] = []

    await pollPracticePackSession(THREAD_ID, 'pps_1', {
      intervalMs: 1,
      onTick: () => {},
      onPreview: (preview) => previews.push(preview),
    })

    expect(previews[0]).toEqual({
      kind: 'single_choice',
      prompt: '因果方向是？',
      options: [{ key: 'A', label: '甲导致乙' }],
    })
  })

  it('预览读失败时这一拍退回读会话，状态不因此读不到', async () => {
    transport.send
      .mockResolvedValueOnce(respond(500, { detail: 'boom' }))
      .mockResolvedValueOnce(respond(200, session({ state: 'completed', packId: 'pack-1' })))
    const previews: unknown[] = []

    const settled = await pollPracticePackSession(THREAD_ID, 'pps_1', {
      intervalMs: 1,
      onTick: () => {},
      onPreview: (preview) => previews.push(preview),
    })

    expect(transport.send.mock.calls[1][0].path).toBe(
      '/api/study-threads/thread-1/practice-pack/sessions/pps_1',
    )
    expect(previews).toEqual([null])
    expect(settled.state).toBe('completed')
  })

  it('读一个具体会话时按 id 读，便于多窗口各自跟随', async () => {
    transport.send.mockResolvedValue(respond(200, session()))

    await getPracticePackSession(THREAD_ID, 'pps_1')

    const [request] = transport.send.mock.calls[0] as [{ method: string; path: string }]
    expect(request.method).toBe('GET')
    expect(request.path).toBe('/api/study-threads/thread-1/practice-pack/sessions/pps_1')
  })
})
