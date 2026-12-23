/**
 * 巩固测验面板接入出题会话（#1229）：刷新续接与「不为用户开一次」。
 *
 * 这里断言的是面板与会话编排之间的接线，不是会话语义本身（那在
 * `lib/study-thread/practice-pack-generation.test.ts`）：面板收到 bundle 的在途
 * 投影时必须**继续观察**，收到空白时必须一个请求都不发。
 */
import { render, screen, waitFor } from '@testing-library/react'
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
  sessions.runPracticePackGeneration.mockReset()
  sessions.resumePracticePackGeneration.mockReset()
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
