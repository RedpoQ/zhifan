/**
 * 巩固测验面板接入出题会话（#1229）：刷新续接与「不为用户开一次」。
 *
 * 这里断言的是面板与会话编排之间的接线，不是会话语义本身（那在
 * `lib/study-thread/practice-pack-generation.test.ts`）：面板收到 bundle 的在途
 * 投影时必须**继续观察**，收到空白时必须一个请求都不发。
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import {
  getPracticePack,
  type PracticePack,
  type PracticePackReadResponse,
} from '@/lib/clients/study-threads'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'

const sessions = vi.hoisted(() => ({
  runPracticePackGeneration: vi.fn(),
  resumePracticePackGeneration: vi.fn(),
  cancelPracticePackGeneration: vi.fn(),
}))

vi.mock('@/lib/study-thread/practice-pack-generation', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/study-thread/practice-pack-generation')>()
  return { ...actual, ...sessions }
})

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getPracticePack: vi.fn(),
    generatePracticePack: vi.fn(),
    submitPracticePackItem: vi.fn(),
    recordPracticePackCoachReveal: vi.fn(),
    recordPracticePackHintExposure: vi.fn(),
    requestPracticePackRetestVariant: vi.fn(),
    submitPracticePackRetestVariant: vi.fn(),
  }
})

const getPackMock = vi.mocked(getPracticePack)
const THREAD_ID = 'thread-session-pane'

function pack(prompt = '题目一', id = 'pack-1'): PracticePack {
  return {
    packId: id,
    unitId: null,
    items: [
      {
        itemId: `${id}-item-1`,
        questionId: `${id}-q-1`,
        kind: 'single_choice',
        prompt,
        options: [
          { key: 'A', label: '甲' },
          { key: 'B', label: '乙' },
        ],
      },
    ],
  }
}

function readResponse(next: PracticePack | null): PracticePackReadResponse {
  return {
    threadId: THREAD_ID,
    unitId: null,
    status: next ? 'ready' : 'missing',
    pack: next,
    submissions: {},
  }
}

function renderPane(inFlight: { sessionId: string; state: string; regenerate: boolean; focusHint: string | null; startedAt: string } | null) {
  return render(
    <MemoryRouter>
      <ThreadPracticePackPane
        threadId={THREAD_ID}
        threadRevision={1}
        checkpoints={[]}
        onAppendToNote={() => true}
        inFlightGeneration={inFlight}
      />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  for (const mock of Object.values(sessions)) mock.mockReset()
  sessions.cancelPracticePackGeneration.mockResolvedValue(null)
  getPackMock.mockReset()
  paneContentStore.resetForTests()
})

describe('巩固测验面板的出题会话接线', () => {
  it('bundle 说在途时继续观察，不新开一次出题', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    sessions.resumePracticePackGeneration.mockResolvedValue({
      session: {
        sessionId: 'pps_1',
        state: 'completed',
        threadId: THREAD_ID,
        regenerate: false,
        focusHint: null,
        packId: 'pack-1',
        errorCode: null,
        errorReason: null,
        errorMessage: null,
        createdAt: 't',
        updatedAt: 't',
        finishedAt: 't',
      },
      pack: pack('续接到的题目'),
      submissions: {},
    })

    renderPane({
      sessionId: 'pps_1',
      state: 'running',
      regenerate: false,
      focusHint: null,
      startedAt: 't',
    })

    expect(await screen.findByText('续接到的题目')).toBeInTheDocument()
    expect(sessions.resumePracticePackGeneration).toHaveBeenCalledTimes(1)
    expect(sessions.resumePracticePackGeneration.mock.calls[0][1]).toBe('pps_1')
    expect(sessions.runPracticePackGeneration).not.toHaveBeenCalled()
  })

  it('bundle 没有在途时不发任何出题请求，也不替用户开一次', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))

    renderPane(null)

    expect(await screen.findByText('已有题目')).toBeInTheDocument()
    await waitFor(() => {
      expect(sessions.runPracticePackGeneration).not.toHaveBeenCalled()
      expect(sessions.resumePracticePackGeneration).not.toHaveBeenCalled()
    })
  })
})

describe('面板的请求键与取消（#1229 独审）', () => {
  function completed(prompt: string) {
    return {
      session: {
        sessionId: 'pps_1',
        state: 'completed' as const,
        threadId: THREAD_ID,
        regenerate: false,
        focusHint: null,
        packId: 'pack-1',
        errorCode: null,
        errorReason: null,
        errorMessage: null,
        createdAt: 't',
        updatedAt: 't',
        finishedAt: 't',
      },
      pack: pack(prompt),
      submissions: {},
    }
  }

  it('后端明确失败后重试换新键，不让同一个结论把重试钉死', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    // 第一次：会话已经落到 failed，这是**明确答复**，不是结果未知。
    const failure = Object.assign(new Error('这次出题失败。'), {
      name: 'StudyThreadApiError',
      code: 'MODEL_GENERATION_FAILED',
    })
    sessions.runPracticePackGeneration.mockRejectedValueOnce(failure)
    sessions.runPracticePackGeneration.mockResolvedValueOnce(completed('重试后的题目'))

    renderPane(null)
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))
    await screen.findByTestId('practice-failure')

    fireEvent.click(screen.getByRole('button', { name: '重试出题' }))
    expect(await screen.findByText('重试后的题目')).toBeInTheDocument()

    const firstKey = sessions.runPracticePackGeneration.mock.calls[0][1].idempotencyKey
    const retryKey = sessions.runPracticePackGeneration.mock.calls[1][1].idempotencyKey
    expect(firstKey).toBeTruthy()
    expect(retryKey).toBeTruthy()
    expect(retryKey).not.toBe(firstKey)
  })

  it('答复丢了（结果未知）时重试复用原键，后端才认得出是同一次请求', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    // 传输层失败没有 code：后端可能已经发布了题包，答复只是没回来。
    sessions.runPracticePackGeneration.mockRejectedValueOnce(new Error('fetch failed'))
    sessions.runPracticePackGeneration.mockResolvedValueOnce(completed('取回的题目'))

    renderPane(null)
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))
    await screen.findByTestId('practice-failure')

    fireEvent.click(screen.getByRole('button', { name: '重试出题' }))
    expect(await screen.findByText('取回的题目')).toBeInTheDocument()

    const firstKey = sessions.runPracticePackGeneration.mock.calls[0][1].idempotencyKey
    const retryKey = sessions.runPracticePackGeneration.mock.calls[1][1].idempotencyKey
    expect(retryKey).toBe(firstKey)
  })

  function runningSession(sessionId: string) {
    return {
      sessionId,
      state: 'running' as const,
      threadId: THREAD_ID,
      regenerate: true,
      focusHint: null,
      packId: null,
      errorCode: null,
      errorReason: null,
      errorMessage: null,
      createdAt: 't',
      updatedAt: 't',
      finishedAt: null,
    }
  }

  it('取消按这一次的会话 id；收到 cancelled 才退回旧题，不提前伪报', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    // 这一次出题的轮询在会话被取消后抛出 AbortError —— 后端给的是 cancelled。
    sessions.runPracticePackGeneration.mockImplementation(
      async (_threadId, _input, options) => {
        options.onSession?.(runningSession('pps_42'))
        await new Promise(() => {})
      },
    )
    sessions.cancelPracticePackGeneration.mockImplementation(async () => {
      // 后端确认已取消；面板要等这一拍收敛才退回。
      return { ...runningSession('pps_42'), state: 'cancelled' }
    })

    renderPane(null)
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))
    await screen.findByTestId('practice-regenerating')

    fireEvent.click(screen.getByTestId('practice-cancel-generate'))

    await waitFor(() => {
      expect(sessions.cancelPracticePackGeneration).toHaveBeenCalledTimes(1)
    })
    expect(sessions.cancelPracticePackGeneration.mock.calls[0][1]).toBe('pps_42')
    // 还在等终态：相位不提前回到空闲，按钮显示正在取消。
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating')
    expect(screen.getByTestId('practice-cancel-generate')).toHaveTextContent('正在取消')
    expect(await screen.findByText('已有题目')).toBeInTheDocument()
  })

  it('服务端已经正式发布时取消如实读正式题包，不报「已取消」', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    let publish!: (value: unknown) => void
    sessions.runPracticePackGeneration.mockImplementation(
      (_threadId, _input, options) =>
        new Promise((resolve) => {
          publish = resolve
          options.onSession?.(runningSession('pps_done'))
        }),
    )
    // 取消晚了一步：后端说这次尝试已经 completed。
    sessions.cancelPracticePackGeneration.mockResolvedValue({
      ...runningSession('pps_done'),
      state: 'completed',
      packId: 'pack-2',
    })

    renderPane(null)
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))
    await screen.findByTestId('practice-regenerating')

    fireEvent.click(screen.getByTestId('practice-cancel-generate'))
    await waitFor(() => {
      expect(sessions.cancelPracticePackGeneration).toHaveBeenCalledTimes(1)
    })

    // 后端已经发布：这一次出题按完成收尾，读正式题包。
    publish({
      session: { ...runningSession('pps_done'), state: 'completed', packId: 'pack-2' },
      pack: pack('正式发布的题目', 'pack-2'),
      submissions: {},
    })

    expect(await screen.findByText('正式发布的题目')).toBeInTheDocument()
    expect(screen.queryByTestId('practice-failure')).not.toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('ready')
  })

  it('取消没送达时继续追踪并提示，可以再取消一次', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    sessions.runPracticePackGeneration.mockImplementation(
      async (_threadId, _input, options) => {
        options.onSession?.(runningSession('pps_flaky'))
        await new Promise(() => {})
      },
    )
    sessions.cancelPracticePackGeneration.mockRejectedValueOnce(new Error('fetch failed'))

    renderPane(null)
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))
    await screen.findByTestId('practice-regenerating')

    fireEvent.click(screen.getByTestId('practice-cancel-generate'))

    expect(await screen.findByTestId('practice-cancel-failed')).toHaveTextContent(
      '取消没能送达',
    )
    // 没取消成就是还在生成：不退回空闲，也不冒充失败。
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating')
    expect(screen.getByTestId('practice-cancel-generate')).toHaveTextContent('取消')
    expect(screen.queryByTestId('practice-failure')).not.toBeInTheDocument()

    // 再点一次会重新发同一张尝试的取消。
    sessions.cancelPracticePackGeneration.mockResolvedValue({
      ...runningSession('pps_flaky'),
      state: 'cancelled',
    })
    fireEvent.click(screen.getByTestId('practice-cancel-generate'))
    await waitFor(() => {
      expect(sessions.cancelPracticePackGeneration).toHaveBeenCalledTimes(2)
    })
  })

  it('取消早于会话 id 时按到达的 id 精确取消，且第二次点击不会抹掉它', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    sessions.runPracticePackGeneration.mockImplementation(
      async (_threadId, _input, options) => {
        await gate
        options.onSession?.(runningSession('pps_late'))
        await new Promise(() => {})
      },
    )
    sessions.cancelPracticePackGeneration.mockResolvedValue({
      ...runningSession('pps_late'),
      state: 'cancelled',
    })

    renderPane(null)
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))
    await screen.findByTestId('practice-regenerating')

    fireEvent.click(screen.getByTestId('practice-cancel-generate'))
    // 再点生成：相位仍在生成中，不能清掉上一个还没送达的取消意图。
    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    expect(sessions.cancelPracticePackGeneration).not.toHaveBeenCalled()

    release()
    await waitFor(() => {
      expect(sessions.cancelPracticePackGeneration).toHaveBeenCalledTimes(1)
    })
    expect(sessions.cancelPracticePackGeneration.mock.calls[0][1]).toBe('pps_late')
  })

  it('收到 cancelled 终态后回到旧题组，既不报失败也不报成功', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    let settleCancelled!: (reason: unknown) => void
    sessions.runPracticePackGeneration.mockImplementation(
      (_threadId, _input, options) =>
        new Promise((_resolve, reject) => {
          options.onSession?.(runningSession('pps_c'))
          settleCancelled = reject
        }),
    )
    sessions.cancelPracticePackGeneration.mockResolvedValue({
      ...runningSession('pps_c'),
      state: 'cancelled',
    })

    renderPane(null)
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))
    await screen.findByTestId('practice-regenerating')
    fireEvent.click(screen.getByTestId('practice-cancel-generate'))
    await waitFor(() => {
      expect(sessions.cancelPracticePackGeneration).toHaveBeenCalledTimes(1)
    })

    // 轮询看到 cancelled 后抛出 AbortError：退回旧题组。
    settleCancelled(new DOMException('出题已取消。', 'AbortError'))

    await waitFor(() => {
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('ready')
    })
    expect(screen.queryByTestId('practice-failure')).not.toBeInTheDocument()
    expect(await screen.findByText('已有题目')).toBeInTheDocument()
  })
})

describe('面板显示这次出题已经完整的第一题（#1231）', () => {
  it('生成中先显示首题题干与选项，且不带任何作答控件', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    sessions.runPracticePackGeneration.mockImplementation(async (_threadId, _input, options) => {
      options.onPreview?.({
        kind: 'true_false',
        prompt: '两个变量同时变化。',
        options: [
          { key: 'true', label: '正确' },
          { key: 'false', label: '错误' },
        ],
      })
      await new Promise(() => {})
    })

    renderPane(null)
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))

    const card = await screen.findByTestId('practice-first-question')
    expect(card).toHaveTextContent('两个变量同时变化。')
    expect(card).toHaveTextContent('正确')
    expect(within(card).queryAllByRole('button')).toHaveLength(0)
    expect(within(card).queryAllByRole('radio')).toHaveLength(0)
    expect(within(card).queryAllByRole('textbox')).toHaveLength(0)
  })

  it('刷新续接时不请求也不显示预览：它不是一个可以恢复的事实', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    sessions.resumePracticePackGeneration.mockImplementation(async () => {
      await new Promise(() => {})
    })

    renderPane({
      sessionId: 'pps_1',
      state: 'running',
      regenerate: false,
      focusHint: null,
      startedAt: 't',
    })

    await waitFor(() => {
      expect(sessions.resumePracticePackGeneration).toHaveBeenCalledTimes(1)
    })
    const options = sessions.resumePracticePackGeneration.mock.calls[0][2] as {
      onPreview?: unknown
    }
    expect(options.onPreview).toBeUndefined()
    expect(screen.queryByTestId('practice-first-question')).toBeNull()
  })
})
