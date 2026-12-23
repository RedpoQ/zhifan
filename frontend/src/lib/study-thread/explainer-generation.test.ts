import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ArtifactApiError,
  type UnitExplainerResponse,
} from '@/lib/clients/artifacts'
import {
  cancelExplainerSession,
  getExplainerSession,
  isSettledSession,
  isUnproductiveSession,
  pollExplainerSession,
  readExplainerPreview,
  readExplainerSession,
  startExplainerSession,
  type ExplainerSession,
} from '@/lib/clients/explainer-sessions'
import {
  cancelExplainerGeneration,
  ExplainerGenerationUnproductive,
  newExplainerRequestKey,
  resumeExplainerGeneration,
  runExplainerGeneration,
} from '@/lib/study-thread/explainer-generation'

/**
 * #1228：讲解生成是一个可恢复的会话，不再是一个挂到模型答完的请求。
 *
 * 断言的是契约（路径、幂等语义、收敛条件、取消会到达后端），不是实现细节：
 * 会话行存在哪、用 setTimeout 还是 setInterval 都不是这里要锁的东西。
 */

const transport = vi.hoisted(() => ({ send: vi.fn(), kind: 'http' as const }))
const artifacts = vi.hoisted(() => ({ getUnitExplanation: vi.fn() }))

vi.mock('@/lib/transport', () => ({ getTransport: () => transport }))

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getUnitExplanation: artifacts.getUnitExplanation }
})

function respond(status: number, body: unknown) {
  return {
    status,
    contentType: 'application/json',
    text: typeof body === 'string' ? body : JSON.stringify(body),
  }
}

function session(overrides: Partial<ExplainerSession> = {}): ExplainerSession {
  return {
    sessionId: 'exs_1',
    state: 'running',
    artifactId: null,
    artifactRevision: null,
    forceInteractive: false,
    regenerate: false,
    errorCode: null,
    errorMessage: null,
    createdAt: '2026-12-23T00:00:00+00:00',
    updatedAt: '2026-12-23T00:00:00+00:00',
    finishedAt: null,
    ...overrides,
  }
}

function explainer(): UnitExplainerResponse {
  return {
    status: 'generated',
    complexity: 'interactive',
    provenance: 'ai',
    materialScope: 'none',
    artifact: {
      artifactId: 'art_1',
      kind: 'interactive_html',
      title: '讲解',
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '{}',
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: 't',
      updatedAt: 't',
      document: {
        kind: 'interactive_html',
        complexity: 'interactive',
        title: '讲解',
        summaryMarkdown: '正文',
        html: '<p>正文</p>',
        fallbackBlocks: [],
        provenance: 'ai',
      },
    },
  }
}

beforeEach(() => {
  transport.send.mockReset()
  artifacts.getUnitExplanation.mockReset()
})

describe('讲解会话客户端', () => {
  it('发起生成会带上绑定的线程，并原样返回会话', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session()))

    const started = await startExplainerSession({ studyThreadId: 'thread-1' })

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/artifacts/explainers/sessions',
      json: { studyThreadId: 'thread-1', forceInteractive: false, regenerate: false },
    })
    expect(started.state).toBe('running')
  })

  it('重复发起同一个绑定不会自己再造一份状态：后端说什么就是什么', async () => {
    const running = session()
    transport.send.mockResolvedValue(respond(200, running))

    const first = await startExplainerSession({ learningUnitId: 'unit-1' })
    const second = await startExplainerSession({ learningUnitId: 'unit-1' })

    expect(first.sessionId).toBe(second.sessionId)
  })

  it('从未生成过时读到 null，而不是一条错误', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session({ sessionId: null, state: 'idle' })))

    await expect(readExplainerSession({ studyThreadId: 'thread-1' })).resolves.toBeNull()
  })

  it('后端重启留下的中断会话照常可读，错误码来自冻结集合', async () => {
    transport.send.mockResolvedValueOnce(
      respond(
        200,
        session({ state: 'interrupted', errorCode: 'RUN_INTERRUPTED', finishedAt: 't' }),
      ),
    )

    const read = await getExplainerSession('exs_1')

    expect(read.state).toBe('interrupted')
    expect(read.errorCode).toBe('RUN_INTERRUPTED')
  })

  it('取消打的是会话自己的取消路由', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, session({ state: 'cancelled', errorCode: 'RUN_CANCELLED', finishedAt: 't' })),
    )

    const cancelled = await cancelExplainerSession('exs_1')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/artifacts/explainers/sessions/exs_1/cancel',
    })
    expect(cancelled.state).toBe('cancelled')
  })

  it('错误体里的冻结码与领域文案被原样保留', async () => {
    transport.send.mockResolvedValue(
      respond(409, { detail: { code: 'CONVERSATION_BUSY', message: '太忙了' } }),
    )

    const refused = expect(
      startExplainerSession({ learningUnitId: 'unit-1' }),
    ).rejects.toBeInstanceOf(ArtifactApiError)
    await refused
    await expect(startExplainerSession({ learningUnitId: 'unit-1' })).rejects.toMatchObject({
      code: 'CONVERSATION_BUSY',
      status: 409,
      message: '太忙了',
    })
  })

  it('非 JSON 错误体不透传原始文本，只留 HTTP 状态', async () => {
    transport.send.mockResolvedValueOnce(respond(502, '<html>gateway exploded</html>'))

    const failure = startExplainerSession({ learningUnitId: 'unit-1' })

    await expect(failure).rejects.not.toThrow(/gateway exploded/u)
    await expect(failure).rejects.toMatchObject({ code: null, status: 502 })
  })
})

describe('轮询到收敛', () => {
  it('只有 running 还没结束，其余都是终态', () => {
    expect(isSettledSession(session())).toBe(false)
    for (const state of ['completed', 'failed', 'cancelled', 'interrupted'] as const) {
      expect(isSettledSession(session({ state }))).toBe(true)
    }
  })

  it('取消、中断、失败都算「这次没产出」，都保留旧内容可读', () => {
    expect(isUnproductiveSession(session({ state: 'cancelled' }))).toBe(true)
    expect(isUnproductiveSession(session({ state: 'interrupted' }))).toBe(true)
    expect(isUnproductiveSession(session({ state: 'failed' }))).toBe(true)
    expect(isUnproductiveSession(session({ state: 'completed' }))).toBe(false)
    expect(isUnproductiveSession(session({ state: 'running' }))).toBe(false)
  })

  it('每一拍都把最新会话交给调用方，收敛后停止', async () => {
    transport.send
      .mockResolvedValueOnce(respond(200, session()))
      .mockResolvedValueOnce(
        respond(
          200,
          session({ state: 'completed', artifactId: 'art_1', artifactRevision: 1, finishedAt: 't' }),
        ),
      )
    const ticks: string[] = []

    const settled = await pollExplainerSession('exs_1', {
      onTick: (s) => ticks.push(s.state),
      intervalMs: 0,
    })

    expect(ticks).toEqual(['running', 'completed'])
    expect(settled.artifactRevision).toBe(1)
    expect(transport.send).toHaveBeenCalledTimes(2)
  })

  it('中止后不再发起新的轮询', async () => {
    transport.send.mockResolvedValue(respond(200, session()))
    const controller = new AbortController()

    const polled = pollExplainerSession('exs_1', {
      onTick: () => controller.abort(),
      signal: controller.signal,
      intervalMs: 0,
    })

    await expect(polled).rejects.toThrow(/取消/u)
    expect(transport.send).toHaveBeenCalledTimes(1)
  })
})

describe('一次生成的完整链路', () => {
  it('完成之后从既有读接口取正文，不复制解码逻辑', async () => {
    transport.send
      .mockResolvedValueOnce(respond(200, session()))
      .mockResolvedValueOnce(
        respond(
          200,
          session({ state: 'completed', artifactId: 'art_1', artifactRevision: 1, finishedAt: 't' }),
        ),
      )
    artifacts.getUnitExplanation.mockResolvedValueOnce(explainer())
    const seen: string[] = []

    const result = await runExplainerGeneration(
      { studyThreadId: 'thread-1' },
      { onSession: s => seen.push(s.state), intervalMs: 0 },
    )

    expect(result.artifact.document.summaryMarkdown).toBe('正文')
    expect(seen).toEqual(['running', 'completed'])
    expect(artifacts.getUnitExplanation).toHaveBeenCalledWith(
      { studyThreadId: 'thread-1' },
      undefined,
    )
  })

  it('失败时抛出带会话的失败，旧讲解不会被要求重取', async () => {
    transport.send.mockResolvedValueOnce(
      respond(
        200,
        session({
          state: 'failed',
          errorCode: 'PROVIDER_UNAVAILABLE',
          errorMessage: '这次讲解生成失败，旧版本仍然可以阅读。',
          finishedAt: 't',
        }),
      ),
    )

    const failed = runExplainerGeneration({ learningUnitId: 'unit-1' })

    await expect(failed).rejects.toBeInstanceOf(ExplainerGenerationUnproductive)
    await expect(failed).rejects.toMatchObject({
      session: { state: 'failed', errorCode: 'PROVIDER_UNAVAILABLE' },
    })
    expect(artifacts.getUnitExplanation).not.toHaveBeenCalled()
  })

  it('中断与失败分开说明，都指向「已显示的版本仍然可读」', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, session({ state: 'interrupted', errorCode: 'RUN_INTERRUPTED', finishedAt: 't' })),
    )

    await expect(runExplainerGeneration({ learningUnitId: 'unit-1' })).rejects.toThrow(
      /后端重启/u,
    )
  })

  it('取消不取正文，也不当成失败呈现', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, session({ state: 'cancelled', errorCode: 'RUN_CANCELLED', finishedAt: 't' })),
    )

    const cancelled = runExplainerGeneration({ learningUnitId: 'unit-1' })

    await expect(cancelled).rejects.toThrow(/取消/u)
    await expect(cancelled).rejects.not.toBeInstanceOf(ExplainerGenerationUnproductive)
    expect(artifacts.getUnitExplanation).not.toHaveBeenCalled()
  })

  it('发起生成会带上这一次点击的请求键', async () => {
    transport.send
      .mockResolvedValueOnce(respond(200, session()))
      .mockResolvedValueOnce(
        respond(200, session({ state: 'completed', artifactId: 'art_1', finishedAt: 't' })),
      )
    artifacts.getUnitExplanation.mockResolvedValueOnce(explainer())

    await runExplainerGeneration(
      { studyThreadId: 'thread-1', idempotencyKey: 'ask-1' },
      { intervalMs: 0 },
    )

    expect(transport.send).toHaveBeenNthCalledWith(1, {
      method: 'POST',
      path: '/api/artifacts/explainers/sessions',
      json: {
        studyThreadId: 'thread-1',
        forceInteractive: false,
        regenerate: false,
        idempotencyKey: 'ask-1',
      },
    })
  })

  it('每次点击给出的键都不同，重试才复用', () => {
    expect(newExplainerRequestKey()).not.toBe(newExplainerRequestKey())
  })

  it('恢复只观察已知会话，不创建新的生成', async () => {
    transport.send
      .mockResolvedValueOnce(respond(200, session({ sessionId: 'exs_running' })))
      .mockResolvedValueOnce(
        respond(200, session({ sessionId: 'exs_running', state: 'completed', finishedAt: 't' })),
      )
    artifacts.getUnitExplanation.mockResolvedValueOnce(explainer())

    const resumed = await resumeExplainerGeneration(
      'exs_running',
      { studyThreadId: 'thread-1' },
      { intervalMs: 0 },
    )

    expect(resumed.artifact.document.summaryMarkdown).toBe('正文')
    // 只有读取：没有一次 POST /sessions，也就没有发起任何新工作。
    expect(transport.send).toHaveBeenNthCalledWith(1, {
      method: 'GET',
      path: '/api/artifacts/explainers/sessions/exs_running',
    })
    expect(
      transport.send.mock.calls.filter(([request]) => request.method === 'POST'),
    ).toHaveLength(0)
  })

  it('恢复时后端已结束的会话直接给出终态，不轮询也不新开', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, session({ sessionId: 'exs_done', state: 'cancelled', finishedAt: 't' })),
    )

    await expect(
      resumeExplainerGeneration('exs_done', { studyThreadId: 'thread-1' }),
    ).rejects.toThrow(/取消/u)
    expect(transport.send).toHaveBeenCalledTimes(1)
    expect(artifacts.getUnitExplanation).not.toHaveBeenCalled()
  })

  it('取消永远按会话 id，不按绑定', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session({ sessionId: 'exs_other' })))

    await cancelExplainerGeneration('exs_other')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/artifacts/explainers/sessions/exs_other/cancel',
    })
  })

  it('已经中止的调用不发起任何请求', async () => {
    const controller = new AbortController()
    controller.abort()

    await expect(
      runExplainerGeneration({ learningUnitId: 'unit-1' }, { signal: controller.signal }),
    ).rejects.toThrow(/取消/u)
    expect(transport.send).not.toHaveBeenCalled()
  })
})

describe('生成中的首次内容预览（#1230）', () => {
  /**
   * 按路径排队而不是按调用顺序：轮询自己也在读会话，按顺序排队会让「第几个请求
   * 是预览」取决于轮询节拍，那样的断言锁的是实现顺序，不是行为。
   */
  function route(handlers: {
    session: unknown[]
    preview?: () => unknown
    explanation?: () => unknown
  }) {
    const remaining = [...handlers.session]
    transport.send.mockImplementation(async (request: { path: string }) => {
      if (request.path.endsWith('/preview')) {
        return handlers.preview ? handlers.preview() : respond(200, { preview: null })
      }
      if (request.path === '/api/artifacts/explainers/sessions') return respond(200, session())
      if (request.path === '/api/artifacts/explainers/sessions/exs_1') {
        return respond(200, remaining.length > 1 ? remaining.shift() : remaining[0])
      }
      return respond(200, {})
    })
  }

  const completed = () =>
    session({ state: 'completed', artifactId: 'art_1', artifactRevision: 1, finishedAt: 't' })

  it('预览打的是会话自己的预览路由，读不到正文就是 null', async () => {
    transport.send.mockResolvedValueOnce(respond(200, { preview: null }))

    const preview = await readExplainerPreview('exs_1')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/api/artifacts/explainers/sessions/exs_1/preview',
    })
    expect(preview).toBeNull()
  })

  it('预览只有标题与正文，空正文不算预览', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, { preview: { title: '二分查找', text: '取中点比较。' } }),
    )
    expect(await readExplainerPreview('exs_1')).toEqual({
      title: '二分查找',
      text: '取中点比较。',
    })

    transport.send.mockResolvedValueOnce(respond(200, { preview: { title: 'T', text: '' } }))
    expect(await readExplainerPreview('exs_1')).toBeNull()
  })

  it('读到空预览时把清空交给调用方，旧正文不会留在面板上', async () => {
    // 同一次生成里，模型重试会让会话的预览先变成空、再出现新的一段。后端
    // 换了 attempt，前端必须跟着清掉旧块，否则面板会把上一次被拒的句子
    // 摆在新句子前面。
    let previewCalls = 0
    route({
      session: [session(), session(), completed()],
      preview: () => {
        previewCalls += 1
        return previewCalls === 1
          ? respond(200, { preview: { title: '第一次', text: '被拒的句子。' } })
          : respond(200, { preview: null })
      },
    })
    artifacts.getUnitExplanation.mockResolvedValueOnce(explainer())
    const previews: (string | null)[] = []

    await runExplainerGeneration(
      { studyThreadId: 'thread-1' },
      { onPreview: p => previews.push(p?.text ?? null), intervalMs: 0 },
    )

    expect(previews).toContain('被拒的句子。')
    expect(previews).toContain(null)
    expect(previews[previews.length - 1]).toBeNull()
  })

  it('生成中把读到的预览交给调用方，收敛后再清空一次', async () => {
    route({
      session: [session(), completed()],
      preview: () => respond(200, { preview: { title: '二分查找', text: '取中点比较。' } }),
    })
    artifacts.getUnitExplanation.mockResolvedValueOnce(explainer())
    const previews: (string | null)[] = []

    await runExplainerGeneration(
      { studyThreadId: 'thread-1' },
      { onPreview: p => previews.push(p?.text ?? null), intervalMs: 0 },
    )

    expect(previews[0]).toBe('取中点比较。')
    expect(previews[previews.length - 1]).toBeNull()
  })

  it('预览读失败不影响这次生成，也不当成失败呈现', async () => {
    route({
      session: [session(), completed()],
      preview: () => respond(500, { detail: { code: 'INTERNAL' } }),
    })
    artifacts.getUnitExplanation.mockResolvedValueOnce(explainer())
    const previews: (string | null)[] = []

    const result = await runExplainerGeneration(
      { studyThreadId: 'thread-1' },
      { onPreview: p => previews.push(p?.text ?? null), intervalMs: 0 },
    )

    expect(result.status).toBe('generated')
    expect(previews).toEqual([null])
  })

  it('失败不留预览：失败文案与半句正文不能同时出现', async () => {
    route({
      session: [
        session(),
        session({ state: 'failed', errorCode: 'PROVIDER_UNAVAILABLE', finishedAt: 't' }),
      ],
      preview: () => respond(200, { preview: { title: '二分查找', text: '取中点比较。' } }),
    })
    const previews: (string | null)[] = []

    await expect(
      runExplainerGeneration(
        { learningUnitId: 'unit-1' },
        { onPreview: p => previews.push(p?.text ?? null), intervalMs: 0 },
      ),
    ).rejects.toBeInstanceOf(ExplainerGenerationUnproductive)

    expect(previews[0]).toBe('取中点比较。')
    expect(previews[previews.length - 1]).toBeNull()
  })
})
