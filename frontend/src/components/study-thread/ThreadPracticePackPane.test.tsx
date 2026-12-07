import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import {
  generatePracticePack,
  getPracticePack,
  StudyThreadApiError,
  submitPracticePackItem,
  type PracticePack,
  type PracticePackReadResponse,
  type PracticePackResponse,
} from '@/lib/clients/study-threads'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getPracticePack: vi.fn(),
    generatePracticePack: vi.fn(),
    submitPracticePackItem: vi.fn(),
  }
})

const getPackMock = vi.mocked(getPracticePack)
const generatePackMock = vi.mocked(generatePracticePack)
const submitItemMock = vi.mocked(submitPracticePackItem)

const THREAD_ID = 'thread-practice-1'

function pack(prompt = '相关性能否直接推出因果？', packId = 'pack-1'): PracticePack {
  return {
    packId,
    hint: null,
    items: [
      {
        itemId: 'item-1',
        questionId: 'q-1',
        kind: 'true_false',
        prompt,
        options: [
          { key: 'A', label: '能' },
          { key: 'B', label: '不能' },
        ],
      },
    ],
  }
}

function twoItemPack(hint: string | null = null): PracticePack {
  return {
    packId: 'pack-2',
    hint,
    items: [
      {
        itemId: 'item-1',
        questionId: 'q-1',
        kind: 'true_false',
        prompt: '相关性能否直接推出因果？',
        options: [
          { key: 'A', label: '能' },
          { key: 'B', label: '不能' },
        ],
      },
      {
        itemId: 'item-2',
        questionId: 'q-2',
        kind: 'single_choice',
        prompt: '哪种说法更稳妥？',
        options: [
          { key: 'A', label: '观察到的相关不等于因果' },
          { key: 'B', label: '相关一定来自因果' },
        ],
      },
    ],
  }
}

function wrongItem1(hintUsed = false) {
  return {
    status: 'applied',
    itemId: 'item-1',
    questionId: 'q-1',
    unitId: 'unit-1',
    cardId: 'card-1',
    result: 'wrong',
    selectedKey: 'A',
    selectedLabel: '能',
    correctKey: 'B',
    correctLabel: '不能',
    correctExplanation: '相关性不排除混杂因素。',
    hintUsed,
    wrongOrHint: true,
    review: null,
  }
}

function readResponse(nextPack: PracticePack | null): PracticePackReadResponse {
  return {
    threadId: THREAD_ID,
    unitId: null,
    status: nextPack ? 'ready' : 'missing',
    pack: nextPack,
    submissions: {},
  }
}

function generateResponse(nextPack: PracticePack): PracticePackResponse {
  return { threadId: THREAD_ID, unitId: null, status: 'ready', pack: nextPack }
}

function renderPane(onOpenExplainer?: () => void) {
  return render(
    <MemoryRouter>
      <ThreadPracticePackPane
        threadId={THREAD_ID}
        checkpoints={[]}
        onAppendToNote={vi.fn()}
        onOpenExplainer={onOpenExplainer}
      />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  paneContentStore.resetForTests()
  getPackMock.mockReset()
  generatePackMock.mockReset()
  submitItemMock.mockReset()
})

describe('ThreadPracticePackPane 内容状态（#189）', () => {
  it('未生成时给出主操作，生成成功后题目进入已就绪', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    generatePackMock.mockResolvedValue(generateResponse(pack()))

    renderPane()

    const generate = await screen.findByRole('button', { name: '生成本节练习' })
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('idle')

    fireEvent.click(generate)

    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('ready')
    // 首次出题是内容寻址，不额外付一次模型调用。
    expect(generatePackMock).toHaveBeenCalledWith(THREAD_ID, {})
  })

  it('首次出题走内容寻址，已有题包时「换一组」真的追加新版本', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    generatePackMock.mockResolvedValue(generateResponse(pack('新题目', 'pack-2')))

    renderPane()
    expect(await screen.findByText('已有题目')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))

    expect(await screen.findByText('新题目')).toBeInTheDocument()
    expect(generatePackMock).toHaveBeenCalledTimes(1)
    const [, input] = generatePackMock.mock.calls[0]
    expect(input).toMatchObject({ regenerate: true })
    expect(typeof (input as { idempotencyKey?: string }).idempotencyKey).toBe('string')
    expect((input as { idempotencyKey?: string }).idempotencyKey).not.toBe('')
  })

  it('出题失败保留已有题目、给出重试，且不显示原始 HTTP 文案', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    generatePackMock.mockRejectedValueOnce(new Error('HTTP 502 Bad Gateway'))
    generatePackMock.mockResolvedValueOnce(generateResponse(pack('重试后的题目', 'pack-2')))

    renderPane()
    expect(await screen.findByText('已有题目')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))

    const alert = await screen.findByTestId('practice-failure')
    expect(alert).toHaveTextContent('生成练习失败，已有题目已保留，可重试。')
    expect(alert).not.toHaveTextContent('502')
    // 旧题目仍在，可继续作答
    expect(screen.getByText('已有题目')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('failed')

    fireEvent.click(screen.getByRole('button', { name: '重试出题' }))
    expect(await screen.findByText('重试后的题目')).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.queryByTestId('practice-failure')).not.toBeInTheDocument()
    })
  })

  it('模型未配置时复用 ModelGuidance，而不是把后端码值当文案', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    generatePackMock.mockRejectedValue(
      new StudyThreadApiError('还没有可用的模型。', 'MODEL_NOT_CONFIGURED', 503, {
        reason: 'no_active_provider',
      }),
    )

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: '生成本节练习' }))

    const alert = await screen.findByTestId('practice-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'model')
    expect(alert).toHaveTextContent('还没有选择 Agent 使用的提供商')
    expect(alert).not.toHaveTextContent('MODEL_NOT_CONFIGURED')
  })

  it('submits two same-tick clicks as one practice answer', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    submitItemMock.mockResolvedValue(wrongItem1())
    renderPane()
    const option = await screen.findByRole('button', { name: '能' })
    act(() => {
      fireEvent.click(option)
      fireEvent.click(option)
    })

    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()
    expect(submitItemMock).toHaveBeenCalledTimes(1)
    expect(submitItemMock.mock.calls[0][2].idempotencyKey).toBeTruthy()
  })

  it('看过的提示收起后再答仍按已用提示提交', async () => {
    const withHint = { ...pack(), hint: '先想清楚因果方向' }
    getPackMock.mockResolvedValue(readResponse(withHint))
    submitItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item-1',
      questionId: 'q-1',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'correct',
      selectedKey: 'B',
      selectedLabel: '不能',
      correctKey: 'B',
      correctLabel: '不能',
      correctExplanation: '相关性不排除混杂因素。',
      hintUsed: true,
      wrongOrHint: true,
    })

    const first = renderPane()
    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '查看提示' }))
    expect(screen.getByText('提示：先想清楚因果方向')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '收起提示' }))
    expect(screen.queryByText('提示：先想清楚因果方向')).not.toBeInTheDocument()
    first.unmount()
    renderPane()
    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /不能/ }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock).toHaveBeenCalledWith(
      THREAD_ID,
      'item-1',
      expect.objectContaining({ hintUsed: true }),
    )
  })

  it('错题反馈提供建模回跳，没有排期回执时不声称已排期', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    submitItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item-1',
      questionId: 'q-1',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'wrong',
      selectedKey: 'A',
      selectedLabel: '能',
      correctKey: 'B',
      correctLabel: '不能',
      correctExplanation: '相关性不排除混杂因素。',
      hintUsed: false,
      wrongOrHint: true,
      review: null,
    })
    const openExplainer = vi.fn()
    renderPane(openExplainer)
    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /^能$/ }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()
    expect(screen.getByTestId('practice-review-receipt')).toHaveTextContent('本次没有复查排期回执。')
    fireEvent.click(screen.getByRole('button', { name: '回到 1. 建模理解' }))
    expect(openExplainer).toHaveBeenCalledTimes(1)
  })

  it('答错且未看提示时，可聚焦到下一道未作答的题，先前的作答保留', async () => {
    getPackMock.mockResolvedValue(readResponse(twoItemPack()))
    submitItemMock.mockResolvedValue(wrongItem1())

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: /^能$/ }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()

    const nextStep = screen.getByTestId('practice-next-step')
    expect(nextStep).toHaveTextContent('上面的解释可以对照着看')
    expect(screen.queryByRole('button', { name: '换一组练习继续' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '接着练下一题' }))

    expect(screen.getByText('哪种说法更稳妥？').closest('li')).toHaveFocus()
    // 上一题的回执与解释仍在，下一题仍是未作答、可点
    expect(screen.getByText('参考答案：不能')).toBeInTheDocument()
    expect(screen.getByTestId('practice-review-receipt')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /观察到的相关不等于因果/ })).toBeEnabled()
    expect(screen.getByRole('button', { name: '接着练下一题' })).toBeInTheDocument()
  })

  it('没有可独立重做的题时，复用换一组练习，失败保留旧题包', async () => {
    getPackMock.mockResolvedValue(readResponse(twoItemPack('先想清楚因果方向')))
    submitItemMock.mockResolvedValue(wrongItem1(true))
    generatePackMock.mockRejectedValueOnce(new Error('fetch failed'))

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: '查看提示' }))
    fireEvent.click(screen.getByRole('button', { name: /^能$/ }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()

    const nextStep = screen.getByTestId('practice-next-step')
    expect(nextStep).toHaveTextContent('这次作答用过提示')
    expect(screen.queryByRole('button', { name: '接着练下一题' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '换一组练习继续' }))

    await waitFor(() => expect(generatePackMock).toHaveBeenCalledTimes(1))
    expect(generatePackMock.mock.calls[0][1]).toMatchObject({ regenerate: true })
    expect(await screen.findByTestId('practice-failure')).toHaveTextContent(
      '生成练习失败，已有题目已保留，可重试。',
    )
    expect(screen.getByText('相关性能否直接推出因果？')).toBeInTheDocument()
  })

  it('已保存的提示作答重新打开后，后续同组作答仍记录提示', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(twoItemPack('先想清楚因果方向')),
      submissions: { 'item-1': wrongItem1(true) },
    })
    submitItemMock.mockResolvedValue({ ...wrongItem1(true), itemId: 'item-2', questionId: 'q-2' })
    renderPane()

    expect(await screen.findByTestId('practice-next-step')).toHaveTextContent('这次作答用过提示')
    expect(screen.queryByRole('button', { name: '接着练下一题' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /观察到的相关不等于因果/ }))
    expect(submitItemMock).toHaveBeenCalledWith(THREAD_ID, 'item-2', expect.objectContaining({ hintUsed: true }))
  })

  it('本组题目全部作答时，不再给出未作答的下一题', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    submitItemMock.mockResolvedValue(wrongItem1())

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: /^能$/ }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()

    const nextStep = screen.getByTestId('practice-next-step')
    expect(nextStep).toHaveTextContent('本组题目已全部作答')
    expect(screen.queryByRole('button', { name: '接着练下一题' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '换一组练习继续' })).toBeEnabled()
  })

  it('作答失败不影响题包相位，题包仍可继续作答', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    submitItemMock.mockRejectedValueOnce(new Error('fetch failed'))
    submitItemMock.mockResolvedValueOnce({
      status: 'applied',
      itemId: 'item-1',
      questionId: 'q-1',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'correct',
      selectedKey: 'B',
      selectedLabel: '不能',
      correctKey: 'B',
      correctLabel: '不能',
      correctExplanation: '相关性不排除混杂因素。',
      hintUsed: false,
      wrongOrHint: false,
    })

    renderPane()
    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /不能/ }))

    const alert = await screen.findByTestId('practice-submit-failure')
    expect(alert).toHaveTextContent('提交作答失败，请重试。')
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('ready')

    fireEvent.click(screen.getByRole('button', { name: /不能/ }))

    expect(await screen.findByText('回答正确')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.submissions['item-1']).toBeDefined()
    await waitFor(() => {
      expect(screen.queryByTestId('practice-submit-failure')).not.toBeInTheDocument()
    })
  })
})
