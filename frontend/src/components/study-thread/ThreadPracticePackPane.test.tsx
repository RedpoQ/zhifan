import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import {
  generatePracticePack,
  getPracticePack,
  recordPracticePackCoachReveal,
  recordPracticePackHintExposure,
  requestPracticePackRetestVariant,
  StudyThreadApiError,
  submitPracticePackItem,
  submitPracticePackRetestVariant,
  type PracticePack,
  type PracticePackItemKind,
  type PracticePackReadResponse,
  type PracticePackResponse,
  type PracticePackRetestVariantResult,
  type SubmitPracticePackItemResult,
  type SubmitPracticePackRetestVariantResult,
} from '@/lib/clients/study-threads'
import { agentSession } from '@/lib/agent/session-store'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { workspaceStore } from '@/lib/workspace/workspace-store'


// #1229：出题走会话链（发起 → 轮询 → 读题包）。这些用例断言的是面板行为，所以
// 把编排层接到同一个 `generatePracticePack` mock 上：一次返回即一次已完成的会话。
// 会话语义本身在 `lib/study-thread/practice-pack-generation.test.ts` 里断言。
vi.mock('@/lib/study-thread/practice-pack-generation', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('@/lib/study-thread/practice-pack-generation')>()
  const { practicePackGenerationShim } = await import('@/test/practice-pack-session-shim')
  return { ...actual, ...practicePackGenerationShim }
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
const generatePackMock = vi.mocked(generatePracticePack)
const submitItemMock = vi.mocked(submitPracticePackItem)
const revealMock = vi.mocked(recordPracticePackCoachReveal)
const hintExposureMock = vi.mocked(recordPracticePackHintExposure)
const retestVariantMock = vi.mocked(requestPracticePackRetestVariant)
const submitRetestVariantMock = vi.mocked(submitPracticePackRetestVariant)

const THREAD_ID = 'thread-practice-1'

function PracticeNoteHarness({
  onAppendToNote,
  initialBody = '',
}: {
  onAppendToNote: (text: string) => boolean | void
  initialBody?: string
}) {
  const [noteSync, setNoteSync] = useState({
    available: true,
    body: initialBody,
    dirty: false,
    saving: false,
    saveError: null as string | null,
    hasConflict: false,
  })
  return (
    <MemoryRouter>
      <ThreadPracticePackPane
        threadId={THREAD_ID}
        checkpoints={[]}
        onAppendToNote={(text) => {
          const result = onAppendToNote(text)
          if (result !== false) {
            setNoteSync((prev) => ({
              ...prev,
              body: prev.body.trim() ? `${prev.body.trimEnd()}\n\n${text.trim()}` : text.trim(),
            }))
          }
          return result
        }}
        noteSync={noteSync}
      />
    </MemoryRouter>
  )
}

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

function renderPane(
  onOpenExplainer?: () => void,
  options: {
    modelBlockedReason?: import('@/lib/model-guidance').ModelUnavailableReason | null
    hasMaterial?: boolean
    sourceState?: import('@/lib/clients/study-threads').SourceState
    onBindMaterial?: () => void
    onOpenSource?: () => void
    onAppendToNote?: (text: string) => boolean | void
    onOpenNote?: () => void
    onContinueLearning?: () => void
  } = {},
) {
  return render(
    <MemoryRouter>
      <ThreadPracticePackPane
        threadId={THREAD_ID}
        checkpoints={[]}
        onAppendToNote={options.onAppendToNote ?? vi.fn()}
        onOpenExplainer={onOpenExplainer}
        onOpenNote={options.onOpenNote}
        onContinueLearning={options.onContinueLearning}
        modelBlockedReason={options.modelBlockedReason}
        hasMaterial={options.hasMaterial}
        sourceState={options.sourceState}
        onBindMaterial={options.onBindMaterial}
        onOpenSource={options.onOpenSource}
      />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  window.localStorage.clear()
  workspaceStore.reset()
  paneContentStore.resetForTests()
  vi.restoreAllMocks()
  getPackMock.mockReset()
  generatePackMock.mockReset()
  submitItemMock.mockReset()
  revealMock.mockReset()
  hintExposureMock.mockReset()
  retestVariantMock.mockReset()
  submitRetestVariantMock.mockReset()
  hintExposureMock.mockResolvedValue({
    status: 'applied',
    threadId: THREAD_ID,
    packId: 'pack-1',
    observationId: 'obs-hint-1',
    tag: 'hint_exposed',
    tagLabel: '已查看提示',
    independentMastery: false,
  })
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
    // 首次出题是内容寻址，不额外付一次模型调用；但每次点击带自己的请求名
    // （#1229），答复丢了重发同一次点击才认得出是同一次。
    expect(generatePackMock).toHaveBeenCalledTimes(1)
    const [, firstInput] = generatePackMock.mock.calls[0]
    expect(firstInput).not.toMatchObject({ regenerate: true })
    expect(typeof (firstInput as { idempotencyKey?: string }).idempotencyKey).toBe('string')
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
      selectedKeys: ['B'],
      selectedLabels: ['不能'],
      correctKeys: ['B'],
      correctLabels: ['不能'],
      answerText: '',
      expectedAnswer: '',
      judged: true,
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
      selectedKeys: ['A'],
      selectedLabels: ['能'],
      correctKeys: ['B'],
      correctLabels: ['不能'],
      answerText: '',
      expectedAnswer: '',
      judged: true,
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
    fireEvent.click(screen.getByRole('button', { name: '回到 1. 讲解' }))
    expect(openExplainer).toHaveBeenCalledTimes(1)
  })

  it('答错且未看提示时，可切到下一道未作答的题，先前的作答保留', async () => {
    getPackMock.mockResolvedValue(readResponse(twoItemPack()))
    submitItemMock.mockResolvedValue(wrongItem1())

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: /^能$/ }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()

    const nextStep = screen.getByTestId('practice-next-step')
    expect(nextStep).toHaveTextContent('上面的解释可以对照着看')
    expect(screen.queryByRole('button', { name: '换一组练习继续' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '下一题' }))

    expect(screen.getByText('哪种说法更稳妥？').closest('li')).toHaveFocus()
    expect(screen.getByRole('button', { name: /观察到的相关不等于因果/ })).toBeEnabled()

    // 切回第 1 题，先前的回执与解释仍在
    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（需复盘）' }))
    expect(screen.getByText('参考答案：不能')).toBeInTheDocument()
    expect(screen.getByTestId('practice-review-receipt')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '下一题' })).toBeInTheDocument()
  })

  it('看过提示后仍先给下一题，换组仍作次要操作且失败保留旧题包', async () => {
    getPackMock.mockResolvedValue(readResponse(twoItemPack('先想清楚因果方向')))
    submitItemMock.mockResolvedValue(wrongItem1(true))
    generatePackMock.mockRejectedValueOnce(new Error('fetch failed'))

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: '查看提示' }))
    fireEvent.click(screen.getByRole('button', { name: /^能$/ }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()

    const nextStep = screen.getByTestId('practice-next-step')
    expect(nextStep).toHaveTextContent('这次作答用过提示')
    expect(within(nextStep).getByRole('button', { name: '下一题' })).toBeEnabled()
    expect(within(nextStep).queryByRole('button', { name: '换一组练习继续' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))

    const confirm = await screen.findByTestId('practice-regenerate-confirm')
    expect(confirm).toHaveTextContent(/已作答 1 \/ 2 题/)
    expect(generatePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(confirm).getByRole('button', { name: '继续换组' }))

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

    await screen.findByText('哪种说法更稳妥？')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（需复盘）' }))
    expect(await screen.findByTestId('practice-next-step')).toHaveTextContent('这次作答用过提示')
    expect(screen.getByRole('button', { name: '下一题' })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: '下一题' }))
    expect(screen.getByText('哪种说法更稳妥？').closest('li')).toHaveFocus()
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
    expect(screen.queryByRole('button', { name: '下一题' })).not.toBeInTheDocument()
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
      selectedKeys: ['B'],
      selectedLabels: ['不能'],
      correctKeys: ['B'],
      correctLabels: ['不能'],
      answerText: '',
      expectedAnswer: '',
      judged: true,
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

describe('ThreadPracticePackPane 题型扩展（W4）', () => {
  function mixedPack(): PracticePack {
    return {
      packId: 'pack-mixed',
      hint: null,
      items: [
        {
          itemId: 'item-mc',
          questionId: 'q-mc',
          kind: 'multiple_choice',
          prompt: '图 3 里哪些关系有原文依据？',
          options: [
            { key: 'A', label: '甲先于乙' },
            { key: 'B', label: '乙影响甲' },
            { key: 'C', label: '两者有因果关系' },
          ],
        },
        {
          itemId: 'item-sa',
          questionId: 'q-sa',
          kind: 'short_answer',
          prompt: '用自己的话说明因果链为什么不能颠倒。',
          options: [],
        },
      ],
    }
  }

  it('多选勾选后按所选键集合提交，回执按正确键集合标出答案', async () => {
    getPackMock.mockResolvedValue(readResponse(mixedPack()))
    submitItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item-mc',
      questionId: 'q-mc',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'wrong',
      selectedKey: 'A',
      selectedLabel: '甲先于乙',
      selectedKeys: ['A'],
      selectedLabels: ['甲先于乙'],
      correctKey: 'A\nC',
      correctLabel: '甲先于乙\n两者有因果关系',
      correctKeys: ['A', 'C'],
      correctLabels: ['甲先于乙', '两者有因果关系'],
      correctExplanation: '原文给了两条依据。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: true,
      review: null,
    })

    renderPane()
    expect(await screen.findByText('图 3 里哪些关系有原文依据？')).toBeInTheDocument()
    expect(screen.getByText('（可多选）')).toBeInTheDocument()
    expect(screen.getByTestId('mc-checkbox-A')).toBeInTheDocument()
    expect(screen.queryByText('多选')).not.toBeInTheDocument()

    const submit = screen.getByRole('button', { name: '提交答案' })
    expect(submit).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    expect(screen.getByRole('button', { name: '提交答案' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock).toHaveBeenCalledWith(
      THREAD_ID,
      'item-mc',
      expect.objectContaining({ selectedKeys: ['A'] }),
    )
  })

  it('简答题提交文本，不当作判错，并显示未自动判定', async () => {
    getPackMock.mockResolvedValue(readResponse(mixedPack()))
    submitItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item-sa',
      questionId: 'q-sa',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'unknown',
      selectedKey: '',
      selectedLabel: '',
      selectedKeys: [],
      selectedLabels: [],
      correctKey: '',
      correctLabel: '因为甲先发生，乙是结果。',
      correctKeys: [],
      correctLabels: [],
      correctExplanation: '因为甲先发生，乙是结果。',
      answerText: '因为甲先发生，乙是结果',
      expectedAnswer: '因为甲先发生，乙是结果。',
      judged: false,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    })

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    const textarea = await screen.findByTestId('practice-answer-text-item-sa')
    expect(screen.queryByText('简答')).not.toBeInTheDocument()

    const submit = screen.getByRole('button', { name: '提交答案' })
    expect(submit).toBeDisabled()

    fireEvent.change(textarea, { target: { value: '因为甲先发生，乙是结果' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock).toHaveBeenCalledWith(
      THREAD_ID,
      'item-sa',
      expect.objectContaining({ text: '因为甲先发生，乙是结果' }),
    )
    expect(await screen.findByTestId('practice-not-judged')).toBeInTheDocument()
    expect(screen.getByText('参考要点')).toBeInTheDocument()
    expect(screen.queryByText('回答正确')).not.toBeInTheDocument()
    // 未自动判定不会声称排进了下次复查。
    expect(screen.queryByTestId('practice-review-receipt')).not.toBeInTheDocument()
  })

  it('未自动判定的回执是中性的，判错回执仍带警告与失败叉号', async () => {
    getPackMock.mockResolvedValue(readResponse(mixedPack()))
    submitItemMock
      .mockResolvedValueOnce({
        status: 'applied',
        itemId: 'item-sa',
        questionId: 'q-sa',
        unitId: 'unit-1',
        cardId: 'card-1',
        result: 'unknown',
        selectedKey: '',
        selectedLabel: '',
        selectedKeys: [],
        selectedLabels: [],
        correctKey: '',
        correctLabel: '因为甲先发生，乙是结果。',
        correctKeys: [],
        correctLabels: [],
        correctExplanation: '因为甲先发生，乙是结果。',
        answerText: '因为甲先发生，乙是结果',
        expectedAnswer: '因为甲先发生，乙是结果。',
        judged: false,
        hintUsed: false,
        wrongOrHint: false,
        review: null,
      })
      .mockResolvedValueOnce({
        status: 'applied',
        itemId: 'item-mc',
        questionId: 'q-mc',
        unitId: 'unit-1',
        cardId: 'card-1',
        result: 'wrong',
        selectedKey: 'A',
        selectedLabel: '甲先于乙',
        selectedKeys: ['A'],
        selectedLabels: ['甲先于乙'],
        correctKey: 'A\nC',
        correctLabel: '甲先于乙\n两者有因果关系',
        correctKeys: ['A', 'C'],
        correctLabels: ['甲先于乙', '两者有因果关系'],
        correctExplanation: '原文给了两条依据。',
        answerText: '',
        expectedAnswer: '',
        judged: true,
        hintUsed: false,
        wrongOrHint: true,
        review: null,
      })

    renderPane()

    // 1. 简答题：服务端只存档、不判定，回执必须是中性呈现。
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    const textarea = await screen.findByTestId('practice-answer-text-item-sa')
    fireEvent.change(textarea, { target: { value: '因为甲先发生，乙是结果' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))

    const unjudgedBanner = screen.getByTestId('practice-verdict-banner')
    expect(unjudgedBanner).toHaveAttribute('data-tone', 'unjudged')
    // 中性回执：既没有警告色（--warning-*），也没有错误色（--error-*），更没有判错的红色叉号。
    // 图标按真实渲染出的 svg 类名断言（lucide 0.554 里 XCircle 输出 `lucide-circle-x`）。
    expect(unjudgedBanner.className).not.toContain('warning')
    expect(unjudgedBanner.className).not.toContain('error')
    expect(unjudgedBanner.querySelector('svg.lucide-circle-x')).toBeNull()
    expect(unjudgedBanner.querySelector('svg.lucide-notebook-pen')).not.toBeNull()

    // 2. 多选判错：失败标记必须还在，不能被中性回执改造误伤。
    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（未作答）' }))
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(2))

    const wrongBanner = await screen.findByTestId('practice-verdict-banner')
    expect(wrongBanner).toHaveAttribute('data-tone', 'wrong')
    expect(wrongBanner.className).toContain('warning')
    expect(wrongBanner.querySelector('svg.lucide-circle-x')).not.toBeNull()
  })

  it('已存题包里出现本界面不认识的题型时，给显式说明而不是一张没有控件的空卡', async () => {
    // 后端的准入清单是第一道闸，但题包是**已存数据**：旧快照或被缩小的 `PACK_KINDS`
    // 都可能让一个这里没登记的 kind 落到 UI 上。这种形状在类型上不可达、运行时可达，
    // 所以要构造它。旧渲染会把它归进选择题分支，结果是一张没有任何可点控件、
    // 也没有一句话说明的死卡。
    const unknownKind = 'matching_pair' as PracticePackItemKind
    getPackMock.mockResolvedValue(
      readResponse({
        packId: 'pack-unknown',
        hint: null,
        items: [
          {
            itemId: 'item-unknown',
            questionId: 'q-unknown',
            kind: unknownKind,
            prompt: '把左右两侧的因果关系配对。',
            options: [],
          },
        ],
      }),
    )

    renderPane()

    expect(await screen.findByText('把左右两侧的因果关系配对。')).toBeInTheDocument()
    const notice = screen.getByTestId('practice-unsupported-kind')
    expect(notice).toHaveTextContent('matching_pair')
    expect(screen.getByText('未知题型')).toBeInTheDocument()
    // 没有假控件：不给一个提交不了的空选项区，也不给作答框。
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.queryAllByRole('button', { name: /提交/ })).toHaveLength(0)
    expect(submitItemMock).not.toHaveBeenCalled()
  })
})

describe('ThreadPracticePackPane 提示三态与整组作用域（#797）', () => {
  function receipt(
    itemId: string,
    questionId: string,
    hintState: {
      state: 'shown' | 'not_recorded' | 'unknown'
      source: string
      scope: { kind: string; packId?: string; groupScoped?: boolean }
    },
  ) {
    return {
      status: 'applied',
      itemId,
      questionId,
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'wrong',
      selectedKey: 'A',
      selectedLabel: '能',
      selectedKeys: ['A'],
      selectedLabels: ['能'],
      correctKey: 'B',
      correctLabel: '不能',
      correctKeys: ['B'],
      correctLabels: ['不能'],
      correctExplanation: '相关性不排除混杂因素。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: hintState.state === 'shown',
      hintState,
      wrongOrHint: true,
      review: null,
    }
  }

  it('同组展示提示只影响之后提交，不倒推更早作答，也不推断每题分别求助', async () => {
    getPackMock.mockResolvedValue(readResponse(twoItemPack('先想清楚因果方向')))
    submitItemMock.mockImplementation(async (_threadId, itemId, input) => {
      const state = input.hintUsed ? 'shown' : 'not_recorded'
      return receipt(itemId, itemId === 'item-1' ? 'q-1' : 'q-2', {
        state,
        source: 'practice_pack',
        scope: { kind: 'practice_pack_group', packId: 'pack-2', groupScoped: true },
      })
    })

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: /^能$/ }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock.mock.calls[0][2]).toMatchObject({ hintUsed: false })
    expect(await screen.findByText(/本次未记录使用提示。/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '查看提示' }))
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    fireEvent.click(screen.getByRole('button', { name: /相关一定来自因果/ }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(2))
    expect(submitItemMock.mock.calls[1][2]).toMatchObject({ hintUsed: true })
    expect(
      await screen.findByText(/本组已展示提示，这次提交按提示辅助记录。/),
    ).toBeInTheDocument()
    expect(screen.queryByText(/这次作答用过提示。/)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（需复盘）' }))
    expect(screen.getByText(/本次未记录使用提示。/)).toBeInTheDocument()
  })

  it('旧回执缺少提示字段时显示未知，不当作已记录未看提示', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(twoItemPack()),
      submissions: {
        'item-1': receipt('item-1', 'q-1', {
          state: 'unknown',
          source: 'practice_pack',
          scope: { kind: 'practice_pack_group', packId: 'pack-2', groupScoped: true },
        }),
      },
    })
    submitItemMock.mockResolvedValue(
      receipt('item-2', 'q-2', {
        state: 'not_recorded',
        source: 'practice_pack',
        scope: { kind: 'practice_pack_group', packId: 'pack-2', groupScoped: true },
      }),
    )

    renderPane()

    await screen.findByText('哪种说法更稳妥？')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（需复盘）' }))
    expect(
      await screen.findByText(/本次提示状态未知（旧记录未保存提示字段）。/),
    ).toBeInTheDocument()
    expect(screen.queryByText(/本次未记录使用提示。/)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    fireEvent.click(screen.getByRole('button', { name: /观察到的相关不等于因果/ }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock.mock.calls[0][2]).toMatchObject({ hintUsed: false })
  })
})

describe('ThreadPracticePackPane 题号导航、进度与简答提交（#893）', () => {
  function shortAnswerPack(): PracticePack {
    return {
      packId: 'pack-sa',
      hint: null,
      items: [
        {
          itemId: 'item-sa-1',
          questionId: 'q-sa-1',
          kind: 'short_answer',
          prompt: '先说明甲为什么先发生。',
          options: [],
        },
        {
          itemId: 'item-sa-2',
          questionId: 'q-sa-2',
          kind: 'short_answer',
          prompt: '再说明乙如何受影响。',
          options: [],
        },
      ],
    }
  }

  function shortAnswerReceipt(itemId: string, questionId: string, answerText: string) {
    return {
      status: 'applied',
      itemId,
      questionId,
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'unknown',
      selectedKey: '',
      selectedLabel: '',
      selectedKeys: [],
      selectedLabels: [],
      correctKey: '',
      correctLabel: '参考要点。',
      correctKeys: [],
      correctLabels: [],
      correctExplanation: '参考要点。',
      answerText,
      expectedAnswer: '参考要点。',
      judged: false,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    }
  }

  it('题号导航点击后聚焦目标题，进度条 aria-valuenow/valuemax 跟随作答数', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(twoItemPack()),
      submissions: { 'item-1': wrongItem1() },
    })

    renderPane()
    await screen.findByText('哪种说法更稳妥？')

    const progressbar = screen.getByRole('progressbar', { name: '本组练习完成进度' })
    expect(progressbar).toHaveAttribute('aria-valuemin', '0')
    expect(progressbar).toHaveAttribute('aria-valuemax', '2')
    expect(progressbar).toHaveAttribute('aria-valuenow', '1')
    expect(screen.getByText('进度：1 / 2 题已作答')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    expect(screen.getByText('哪种说法更稳妥？').closest('li')).toHaveFocus()
  })

  it('简答支持 Ctrl/Cmd+Enter 提交，IME 组合期不提交', async () => {
    getPackMock.mockResolvedValue(readResponse(shortAnswerPack()))
    submitItemMock.mockImplementation(async (_threadId, itemId) =>
      shortAnswerReceipt(
        itemId,
        itemId === 'item-sa-1' ? 'q-sa-1' : 'q-sa-2',
        itemId === 'item-sa-1' ? '甲先发生' : '乙是结果',
      ),
    )

    renderPane()
    const first = await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.change(first, { target: { value: '甲先发生' } })
    fireEvent.keyDown(first, { key: 'Enter', ctrlKey: true, isComposing: true })
    expect(submitItemMock).not.toHaveBeenCalled()

    fireEvent.keyDown(first, { key: 'Enter', ctrlKey: true })
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock).toHaveBeenLastCalledWith(
      THREAD_ID,
      'item-sa-1',
      expect.objectContaining({ text: '甲先发生' }),
    )

    fireEvent.click(await screen.findByRole('button', { name: '下一题' }))
    const second = await screen.findByTestId('practice-answer-text-item-sa-2')
    fireEvent.change(second, { target: { value: '乙是结果' } })
    fireEvent.keyDown(second, { key: 'Enter', metaKey: true })
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(2))
    expect(submitItemMock).toHaveBeenLastCalledWith(
      THREAD_ID,
      'item-sa-2',
      expect.objectContaining({ text: '乙是结果' }),
    )
  })

  it('题号导航与单题横幅同口径：待判断是中性色，只有判错才显示需复盘', async () => {
    const legacyPending = {
      ...shortAnswerReceipt('item-2', 'q-2', '甲先发生'),
      result: 'unknown',
      // 旧简答回执可能完全没有 judged 字段，不能因此当作已判定的 unknown。
      judged: undefined,
    }
    getPackMock.mockResolvedValue({
      ...readResponse(twoItemPack()),
      submissions: {
        'item-1': wrongItem1(),
        'item-2': legacyPending,
      },
    })

    renderPane()
    await screen.findByText('相关性能否直接推出因果？')

    const wrongNav = screen.getByRole('button', { name: '跳到第 1 题（需复盘）' })
    expect(wrongNav.className).toContain('warning')
    expect(wrongNav.querySelector('svg.lucide-circle-x')).not.toBeNull()

    const pendingNav = screen.getByRole('button', { name: '跳到第 2 题（待判断）' })
    expect(pendingNav.className).not.toContain('warning')
    expect(pendingNav.className).not.toContain('error')
    expect(pendingNav.querySelector('svg.lucide-notebook-pen')).not.toBeNull()
    expect(pendingNav.querySelector('svg.lucide-circle-x')).toBeNull()

    fireEvent.click(pendingNav)
    const pendingBanner = await screen.findByTestId('practice-verdict-banner')
    expect(pendingBanner).toHaveAttribute('data-tone', 'unjudged')
    expect(pendingBanner.textContent).toContain('已记录作答')
    expect(pendingBanner.textContent).toContain('待判断')
    expect(pendingBanner.className).not.toContain('warning')
    expect(screen.queryByText('需复盘', { exact: false, selector: '[data-testid="practice-verdict-banner"]' })).toBeNull()
  })

  it('单题聚焦步进隐藏多余题型徽章，答对后原地看反馈并一键下一题', async () => {
    getPackMock.mockResolvedValue(readResponse(twoItemPack()))
    submitItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item-1',
      questionId: 'q-1',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'correct',
      selectedKey: 'B',
      selectedLabel: '不能',
      selectedKeys: ['B'],
      selectedLabels: ['不能'],
      correctKey: 'B',
      correctLabel: '不能',
      correctKeys: ['B'],
      correctLabels: ['不能'],
      correctExplanation: '相关不等于因果。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    })

    renderPane()
    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()
    // 单题聚焦：第 2 题此时不在瀑布流里同时摊开，且不显示多余题型胶囊。
    expect(screen.queryByText('哪种说法更稳妥？')).not.toBeInTheDocument()
    expect(screen.queryByText('判断')).not.toBeInTheDocument()
    expect(screen.queryByText('单选')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '跳到第 1 题（未作答）' })).toHaveAttribute('aria-current', 'step')

    fireEvent.click(screen.getByRole('button', { name: /^不能$/ }))
    expect(await screen.findByText('回答正确')).toBeInTheDocument()
    // 原地保留当前题反馈
    expect(screen.getByText('相关性能否直接推出因果？')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '下一题' }))
    expect(await screen.findByText('哪种说法更稳妥？')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '跳到第 2 题（未作答）' })).toHaveAttribute('aria-current', 'step')
  })

  it('学习记录默认折叠，展开显示对/错状态、题干摘要与时间，不再显示孤立挑战结果', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(twoItemPack()),
      submissions: { 'item-1': wrongItem1() },
    })

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[
            {
              id: 'cp-1',
              threadId: THREAD_ID,
              sequence: 1,
              entryKind: 'challenge_result',
              learnerQuote: '能',
              source: null,
              evidenceQuote: null,
              checkpointSummary: null,
              nextAction: null,
              noteId: null,
              noteRevision: null,
              reviewSessionId: null,
              promptId: 'q-1',
              responseId: null,
              createdAt: '2026-12-17T08:30:00Z',
            },
          ]}
          onAppendToNote={vi.fn()}
        />
      </MemoryRouter>,
    )

    await screen.findByText('哪种说法更稳妥？')
    const details = screen.getByTestId('practice-learning-records')
    expect(details).not.toHaveAttribute('open')
    expect(details).toHaveTextContent('学习记录（1 条）')
    expect(details).not.toHaveTextContent('挑战结果')

    const item = screen.getByTestId('practice-learning-record-item')
    expect(item).toHaveTextContent('待补')
    expect(item).toHaveTextContent('相关性能否直接推出因果？')
    expect(item.querySelector('time')).toHaveAttribute('dateTime', '2026-12-17T08:30:00Z')
  })
})

describe('ThreadPracticePackPane 判定徽章不污染可访问名称（#905）', () => {
  function trueFalsePack(): PracticePack {
    return {
      packId: 'pack-tf-905',
      hint: null,
      items: [
        {
          itemId: 'item-tf',
          questionId: 'q-tf',
          kind: 'true_false',
          prompt: '相关性可以直接推导因果性。',
          options: [
            { key: 'true', label: '正确' },
            { key: 'false', label: '错误' },
          ],
        },
      ],
    }
  }

  function receipt(selectedKey: 'true' | 'false', correctKey: 'true' | 'false', result: 'correct' | 'wrong') {
    const labelOf = (key: 'true' | 'false') => (key === 'true' ? '正确' : '错误')
    return {
      status: 'applied' as const,
      itemId: 'item-tf',
      questionId: 'q-tf',
      unitId: 'unit-1',
      cardId: 'card-1',
      result,
      selectedKey,
      selectedLabel: labelOf(selectedKey),
      selectedKeys: [selectedKey],
      selectedLabels: [labelOf(selectedKey)],
      correctKey,
      correctLabel: labelOf(correctKey),
      correctKeys: [correctKey],
      correctLabels: [labelOf(correctKey)],
      correctExplanation: '相关性不排除混杂因素。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: result === 'wrong',
      review: null,
    }
  }

  it('判错后正确项徽章「正确」与错选项徽章「已选」都不进入按钮可访问名', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(trueFalsePack()),
      submissions: { 'item-tf': receipt('true', 'false', 'wrong') },
    })

    renderPane()
    await screen.findByText('相关性可以直接推导因果性。')

    expect(screen.getByText('已选')).toBeInTheDocument()
    const chosen = screen.getByRole('button', { name: '正确' })
    const correct = screen.getByRole('button', { name: '错误' })
    expect(chosen).toBeDisabled()
    expect(correct).toBeDisabled()
    expect(screen.queryByRole('button', { name: /已选/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /错误正确/ })).toBeNull()
  })

  it('判对后正确项徽章「正确」不进入按钮可访问名', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(trueFalsePack()),
      submissions: { 'item-tf': receipt('false', 'false', 'correct') },
    })

    renderPane()
    await screen.findByText('相关性可以直接推导因果性。')

    expect(screen.getByRole('button', { name: '错误' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '正确' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /错误正确/ })).toBeNull()
  })
})

describe('ThreadPracticePackPane 微反馈与草稿恢复（P0-2b / P2）', () => {
  function mixedFourPack(): PracticePack {
    return {
      packId: 'pack-p2',
      hint: null,
      items: [
        {
          itemId: 'item-sc',
          questionId: 'q-sc',
          kind: 'single_choice',
          prompt: '单选题干',
          options: [
            { key: 'A', label: '单选甲' },
            { key: 'B', label: '单选乙' },
          ],
        },
        {
          itemId: 'item-mc',
          questionId: 'q-mc',
          kind: 'multiple_choice',
          prompt: '多选题干',
          options: [
            { key: 'A', label: '多选甲' },
            { key: 'B', label: '多选乙' },
          ],
        },
        {
          itemId: 'item-sa',
          questionId: 'q-sa',
          kind: 'short_answer',
          prompt: '简答题干',
          options: [],
        },
      ],
    }
  }

  it('生成等待期提示 20–40 秒预期，多选方形复选框与单选圆形区分，记入笔记变为已记入 ✓ 并跨挂载保留草稿', async () => {
    let resolveGenerate!: (value: ReturnType<typeof generateResponse>) => void
    getPackMock.mockResolvedValue(readResponse(null))
    generatePackMock.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveGenerate = resolve
        }),
    )
    submitItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item-sc',
      questionId: 'q-sc',
      unitId: null,
      cardId: null,
      result: 'correct',
      selectedKey: 'A',
      selectedLabel: '单选甲',
      selectedKeys: ['A'],
      selectedLabels: ['单选甲'],
      correctKey: 'A',
      correctLabel: '单选甲',
      correctKeys: ['A'],
      correctLabels: ['单选甲'],
      correctExplanation: '单选解析。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: false,
      noteTakeaway: '记住单选要点',
      review: null,
    })

    const onAppendToNote = vi.fn().mockReturnValue(true)
    const first = render(<PracticeNoteHarness onAppendToNote={onAppendToNote} />)

    fireEvent.click(await screen.findByRole('button', { name: '生成本节练习' }))
    expect(await screen.findByTestId('practice-generating')).toHaveTextContent(
      /正在出题，通常需要 20–40 秒/,
    )

    const generatedPack = mixedFourPack()
    resolveGenerate(generateResponse(generatedPack))

    await screen.findByText('单选题干')
    const radio = screen.getByTestId('sc-radio-A')
    expect(radio.className).toContain('rounded-full')

    fireEvent.click(screen.getByRole('button', { name: /单选甲/ }))
    const noteBtn = await screen.findByRole('button', { name: '记入笔记' })
    fireEvent.click(noteBtn)
    expect(onAppendToNote).toHaveBeenCalledTimes(1)
    const notedBtn = await screen.findByRole('button', { name: '已记入 ✓' })
    expect(notedBtn).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: '下一题' }))
    await screen.findByText('多选题干')
    const checkbox = screen.getByTestId('mc-checkbox-A')
    expect(checkbox.className).toContain('rounded-[3px]')
    expect(checkbox.className).not.toContain('rounded-sm')
    expect(checkbox.className).not.toContain('rounded-full')
    fireEvent.click(screen.getByRole('button', { name: /多选甲/ }))

    fireEvent.click(screen.getByRole('button', { name: '跳到第 3 题（未作答）' }))
    const textarea = await screen.findByTestId('practice-answer-text-item-sa')
    fireEvent.change(textarea, { target: { value: '切页前的简答草稿' } })

    first.unmount()

    getPackMock.mockResolvedValue({
      ...readResponse(generatedPack),
      submissions: {
        'item-sc': {
          status: 'applied',
          itemId: 'item-sc',
          questionId: 'q-sc',
          unitId: null,
          cardId: null,
          result: 'correct',
          selectedKey: 'A',
          selectedLabel: '单选甲',
          selectedKeys: ['A'],
          selectedLabels: ['单选甲'],
          correctKey: 'A',
          correctLabel: '单选甲',
          correctKeys: ['A'],
          correctLabels: ['单选甲'],
          correctExplanation: '单选解析。',
          answerText: '',
          expectedAnswer: '',
          judged: true,
          hintUsed: false,
          wrongOrHint: false,
          noteTakeaway: '记住单选要点',
          review: null,
        },
      },
    })

    render(
      <PracticeNoteHarness
        onAppendToNote={onAppendToNote}
        initialBody={'【练习复盘】单选题干\n要点：记住单选要点'}
      />,
    )

    // Restores directly to the first unanswered question (item-mc) with draft pick preserved.
    await screen.findByText('多选题干')
    expect(screen.getByRole('button', { name: /多选甲/ })).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getByRole('button', { name: '跳到第 3 题（未作答）' }))
    expect(await screen.findByTestId('practice-answer-text-item-sa')).toHaveValue('切页前的简答草稿')

    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（回答正确）' }))
    expect(await screen.findByRole('button', { name: '已记入 ✓' })).toBeDisabled()
  })
})

describe('ThreadPracticePackPane 记入笔记状态（#939）', () => {
  const PROMPT = '相关性能否直接推出因果？'
  const TAKEAWAY = '记住单选要点'
  const ENTRY = `【练习复盘】${PROMPT}\n要点：${TAKEAWAY}`

  type NoteSync = {
    available: boolean
    body: string
    dirty: boolean
    saving: boolean
    saveError: string | null
    hasConflict: boolean
    onRetrySave?: () => void
  }

  async function openWithVerdict(
    noteSync: NoteSync,
    onAppendToNote = vi.fn().mockReturnValue(true),
  ) {
    getPackMock.mockResolvedValue(readResponse(pack(PROMPT)))
    submitItemMock.mockResolvedValue({
      ...wrongItem1(),
      noteTakeaway: TAKEAWAY,
    })
    const tree = (nextNoteSync: NoteSync) => (
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={onAppendToNote}
          noteSync={nextNoteSync}
        />
      </MemoryRouter>
    )
    const view = render(tree(noteSync))
    fireEvent.click(await screen.findByRole('button', { name: '能' }))
    await screen.findByTestId('practice-verdict-banner')
    return {
      view,
      onAppendToNote,
      rerender: (next: NoteSync) => view.rerender(tree(next)),
    }
  }

  function baseSync(overrides: Partial<NoteSync> = {}): NoteSync {
    return {
      available: true,
      body: '其它用户段落。',
      dirty: false,
      saving: false,
      saveError: null,
      hasConflict: false,
      ...overrides,
    }
  }

  it('按当前笔记正文区分未记入、草稿已追加、保存中、保存失败、保存成功与笔记不可用', async () => {
    const retry = vi.fn()
    const { rerender, onAppendToNote } = await openWithVerdict(baseSync())

    const ready = await screen.findByRole('button', { name: '记入笔记' })
    expect(ready).toBeEnabled()
    expect(ready).toHaveAttribute('data-note-entry-state', 'ready')
    fireEvent.click(ready)
    expect(onAppendToNote).toHaveBeenCalledWith(ENTRY)

    rerender(baseSync({ body: `其它用户段落。\n\n${ENTRY}`, dirty: true }))
    const appended = await screen.findByRole('button', { name: '已记入（待保存）' })
    expect(appended).toBeDisabled()
    expect(appended).toHaveAttribute('data-note-entry-state', 'appended')

    rerender(baseSync({ body: `其它用户段落。\n\n${ENTRY}`, dirty: true, saving: true }))
    const saving = await screen.findByRole('button', { name: '保存中…' })
    expect(saving).toBeDisabled()
    expect(saving).toHaveAttribute('data-note-entry-state', 'saving')

    rerender(
      baseSync({
        body: `其它用户段落。\n\n${ENTRY}`,
        dirty: true,
        saveError: '网络异常（HTTP 503）',
        onRetrySave: retry,
      }),
    )
    const failed = await screen.findByRole('button', { name: '已追加 · 保存失败' })
    expect(failed).toBeDisabled()
    expect(failed).toHaveAttribute('data-note-entry-state', 'failed')
    fireEvent.click(screen.getByTestId('practice-retry-note-save-item-1'))
    expect(retry).toHaveBeenCalledTimes(1)
    expect(onAppendToNote).toHaveBeenCalledTimes(1)

    rerender(baseSync({ body: `其它用户段落。\n\n${ENTRY}` }))
    const saved = await screen.findByRole('button', { name: '已记入 ✓' })
    expect(saved).toBeDisabled()
    expect(saved).toHaveAttribute('data-note-entry-state', 'saved')

    rerender(baseSync({ available: false, body: '' }))
    const unavailable = await screen.findByRole('button', { name: '记入笔记' })
    expect(unavailable).toBeDisabled()
    expect(unavailable).toHaveAttribute('data-note-entry-state', 'unavailable')
    expect(unavailable).not.toHaveTextContent('已记入')
  })

  it('拿不到笔记状态时不走兼容路径误报成功', async () => {
    getPackMock.mockResolvedValue(readResponse(pack(PROMPT)))
    submitItemMock.mockResolvedValue({
      ...wrongItem1(),
      noteTakeaway: TAKEAWAY,
    })
    const onAppendToNote = vi.fn()
    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={onAppendToNote}
        />
      </MemoryRouter>,
    )
    fireEvent.click(await screen.findByRole('button', { name: '能' }))
    await screen.findByTestId('practice-verdict-banner')
    const button = await screen.findByTestId('practice-append-note-item-1')
    expect(button).toHaveAttribute('data-note-entry-state', 'unavailable')
    expect(button).toBeDisabled()
    expect(button).not.toHaveTextContent('已记入')
    fireEvent.click(button)
    expect(onAppendToNote).not.toHaveBeenCalled()
  })

  it('相似题干但不同要点的条目不会误判为已记入', async () => {
    await openWithVerdict(
      baseSync({
        body: `其它用户段落。\n\n【练习复盘】${PROMPT}\n要点：另一个完全不同的要点。`,
      }),
    )
    const add = await screen.findByRole('button', { name: '记入笔记' })
    expect(add).toBeEnabled()
    expect(add).toHaveAttribute('data-note-entry-state', 'ready')
  })
})

describe('无模型降级：先说明可用条件，不留重复失败按钮（#946）', () => {
  it('明确无模型且有资料时先说明限制，原文是首要动作，配置是次要动作', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    const onOpenSource = vi.fn()

    renderPane(undefined, {
      modelBlockedReason: 'no_profile',
      hasMaterial: true,
      onOpenSource,
    })

    const guidance = await screen.findByTestId('practice-model-blocked')
    expect(within(guidance).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_profile',
    )
    const settings = screen.getByRole('link', { name: '去设置配置模型' })
    expect(settings).toHaveAttribute('href', '/settings?tab=settings-learning')
    expect(settings.className).not.toContain('bg-[var(--primary)]')
    expect(screen.queryByRole('button', { name: '生成本节练习' })).not.toBeInTheDocument()

    const readSource = screen.getByRole('button', { name: '查看原文对照' })
    expect(readSource.className).toContain('bg-[var(--primary)]')
    readSource.focus()
    expect(document.activeElement).toBe(readSource)
    fireEvent.click(readSource)
    expect(onOpenSource).toHaveBeenCalledTimes(1)
    expect(generatePackMock).not.toHaveBeenCalled()
  })

  it('首次出题因模型未配置失败后，不再保留生成或重试按钮', async () => {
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
    expect(screen.getAllByTestId('model-guidance')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: '生成本节练习' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '重试出题' })).not.toBeInTheDocument()
    expect(generatePackMock).toHaveBeenCalledTimes(1)
  })

  it('已有题包在明确无模型时仍可作答，且不展示换组入口', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    submitItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item-1',
      questionId: 'q-1',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'correct',
      selectedKey: 'B',
      selectedLabel: '不能',
      selectedKeys: ['B'],
      selectedLabels: ['不能'],
      correctKeys: ['B'],
      correctLabels: ['不能'],
      answerText: '',
      expectedAnswer: '',
      judged: true,
      correctKey: 'B',
      correctLabel: '不能',
      correctExplanation: '相关性不排除混杂因素。',
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    })

    renderPane(undefined, { modelBlockedReason: 'no_credential', hasMaterial: true })

    expect(await screen.findByText('已有题目')).toBeInTheDocument()
    expect(
      within(await screen.findByTestId('practice-model-blocked')).getByTestId('model-guidance'),
    ).toHaveAttribute('data-model-reason', 'no_credential')
    expect(screen.getByRole('link', { name: '去设置填 API Key' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '换一组练习' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /不能/ }))
    expect(await screen.findByText('回答正确')).toBeInTheDocument()
    expect(submitItemMock).toHaveBeenCalledTimes(1)
  })

  it('临时连不上 Provider 时保留重试，不冒充未配置模型', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    generatePackMock
      .mockRejectedValueOnce(
        new StudyThreadApiError('连不上 Provider，请检查网络与地址', 'PROVIDER_UNAVAILABLE', 502),
      )
      .mockResolvedValueOnce(generateResponse(pack('重试后的题目', 'pack-2')))

    renderPane()

    fireEvent.click(await screen.findByRole('button', { name: '生成本节练习' }))

    const alert = await screen.findByTestId('practice-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'message')
    expect(alert).toHaveTextContent('连不上 Provider')
    expect(screen.queryByTestId('model-guidance')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '生成本节练习' })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: '生成本节练习' }))
    expect(await screen.findByText('重试后的题目')).toBeInTheDocument()
    expect(generatePackMock).toHaveBeenCalledTimes(2)
  })

  it('模型明确阻塞时错题反馈不留教练入口，仍可回到讲解查看作答', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    submitItemMock.mockResolvedValue(wrongItem1())
    const openExplainer = vi.fn()

    renderPane(openExplainer, { modelBlockedReason: 'no_profile', hasMaterial: true })
    fireEvent.click(await screen.findByRole('button', { name: /^能$/ }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()

    expect(screen.queryByTestId('practice-ask-coach')).not.toBeInTheDocument()
    expect(screen.queryByText('让教练点破盲区')).not.toBeInTheDocument()
    expect(screen.queryByTestId('coach-review-trigger')).not.toBeInTheDocument()
    fireEvent.click(screen.getByTestId('practice-back-to-model'))
    expect(openExplainer).toHaveBeenCalledTimes(1)
  })

  it('非模型失败消息在能力就绪时保留重试，模型明确阻塞后不留下必然失败的出题重试', async () => {
    getPackMock.mockResolvedValue(readResponse(pack('已有题目')))
    generatePackMock.mockRejectedValue(
      new StudyThreadApiError('连不上 Provider，请检查网络与地址', 'PROVIDER_UNAVAILABLE', 502),
    )
    const view = (modelBlockedReason: 'no_profile' | null) => (
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          modelBlockedReason={modelBlockedReason}
          hasMaterial
        />
      </MemoryRouter>
    )

    const { rerender } = render(view(null))
    fireEvent.click(await screen.findByRole('button', { name: '换一组练习' }))
    const failure = await screen.findByTestId('practice-failure')
    expect(failure).toHaveAttribute('data-failure-kind', 'message')
    expect(within(failure).getByRole('button', { name: '重试出题' })).toBeInTheDocument()

    rerender(view('no_profile'))
    expect(
      within(screen.getByTestId('practice-failure')).queryByRole('button', { name: '重试出题' }),
    ).not.toBeInTheDocument()
    expect(screen.getByTestId('practice-failure')).toHaveTextContent('连不上 Provider')
  })
})

describe('ThreadPracticePackPane 未提交草稿与换组保护（#943）', () => {
  function mixedDraftPack(packId = 'pack-draft'): PracticePack {
    return {
      packId,
      hint: '先想清楚因果方向',
      items: [
        {
          itemId: 'item-mc',
          questionId: 'q-mc',
          kind: 'multiple_choice',
          prompt: '图 3 里哪些关系有原文依据？',
          options: [
            { key: 'A', label: '甲先于乙' },
            { key: 'B', label: '乙影响甲' },
            { key: 'C', label: '两者有因果关系' },
          ],
        },
        {
          itemId: 'item-sa',
          questionId: 'q-sa',
          kind: 'short_answer',
          prompt: '用自己的话说明因果链为什么不能颠倒。',
          options: [],
        },
      ],
    }
  }

  function mcReceipt() {
    return {
      status: 'applied',
      itemId: 'item-mc',
      questionId: 'q-mc',
      unitId: null,
      cardId: null,
      result: 'wrong',
      selectedKey: 'A',
      selectedLabel: '甲先于乙',
      selectedKeys: ['A'],
      selectedLabels: ['甲先于乙'],
      correctKey: 'A\nC',
      correctLabel: '甲先于乙\n两者有因果关系',
      correctKeys: ['A', 'C'],
      correctLabels: ['甲先于乙', '两者有因果关系'],
      correctExplanation: '原文给了两条依据。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: true,
      review: null,
    }
  }

  function localDraftEntries(): Record<string, string> {
    const entries: Record<string, string> = {}
    for (let index = 0; index < window.localStorage.length; index += 1) {
      const key = window.localStorage.key(index)
      if (!key || !key.includes('practice-draft')) continue
      entries[key] = window.localStorage.getItem(key) ?? ''
    }
    return entries
  }

  function simulateRefresh(): void {
    const entries = localDraftEntries()
    paneContentStore.resetForTests()
    for (const [key, value] of Object.entries(entries)) {
      window.localStorage.setItem(key, value)
    }
  }

  it('刷新后恢复多选勾选与简答草稿，且不重放提交', async () => {
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-refresh')))

    const first = renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    expect(screen.getByRole('button', { name: /甲先于乙/ })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    const textarea = await screen.findByTestId('practice-answer-text-item-sa')
    fireEvent.change(textarea, { target: { value: '刷新前的简答草稿' } })
    expect(Object.keys(localDraftEntries()).length).toBeGreaterThan(0)

    first.unmount()
    simulateRefresh()
    renderPane()

    await screen.findByText('图 3 里哪些关系有原文依据？')
    expect(screen.getByRole('button', { name: /甲先于乙/ })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    expect(await screen.findByTestId('practice-answer-text-item-sa')).toHaveValue(
      '刷新前的简答草稿',
    )
    expect(submitItemMock).not.toHaveBeenCalled()
  })

  it('刷新后保留已使用提示事实并在提交时发送 hintUsed:true', async () => {
    const withHint = { ...mixedDraftPack('pack-hint-refresh'), hint: '先想清楚因果方向' }
    getPackMock.mockResolvedValue(readResponse(withHint))
    submitItemMock.mockResolvedValue(mcReceipt())

    const first = renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: '查看提示' }))
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    expect(screen.getByRole('button', { name: /甲先于乙/ })).toHaveAttribute('aria-pressed', 'true')

    first.unmount()
    simulateRefresh()
    renderPane()

    await screen.findByText('图 3 里哪些关系有原文依据？')
    expect(screen.getByRole('button', { name: /甲先于乙/ })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock).toHaveBeenCalledWith(
      THREAD_ID,
      'item-mc',
      expect.objectContaining({ selectedKeys: ['A'], hintUsed: true }),
    )
    expect(
      await screen.findByText(/本组已展示提示，也可以直接接着做下一题。/),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '下一题' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '下一题' }))
    expect(await screen.findByTestId('practice-answer-text-item-sa')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /换一组练习/ })).toBeInTheDocument()
  })

  it('草稿本机写入失败时显示暂存失败提示', async () => {
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-draft-fail')))
    const setItemSpy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    try {
      renderPane()
      await screen.findByText('图 3 里哪些关系有原文依据？')
      fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
      const notice = await screen.findByTestId('practice-draft-save-failed')
      expect(notice).toHaveTextContent('草稿未能暂存到本机')
      setItemSpy.mockRestore()
      fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
      await waitFor(() =>
        expect(screen.queryByTestId('practice-draft-save-failed')).not.toBeInTheDocument(),
      )
    } finally {
      setItemSpy.mockRestore()
    }
  })

  it('换组后迟到的旧提交结果被忽略，不写入新题包', async () => {
    let resolveOld!: (value: ReturnType<typeof mcReceipt>) => void
    const oldSubmit = new Promise<ReturnType<typeof mcReceipt>>((resolve) => {
      resolveOld = resolve
    })
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-old')))
    submitItemMock.mockReturnValueOnce(oldSubmit)

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))

    // 提交在飞时 UI 已禁止换组（W2）；这里直接经 store 切到新题包，保留
    // expectedPackKey 对迟到回执的 store 层防护。
    await act(async () => {
      const token = paneContentStore.beginPracticeGeneration(THREAD_ID)
      paneContentStore.resolvePracticeGeneration(
        THREAD_ID,
        newShortAnswerPack('pack-new'),
        token,
      )
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()

    await act(async () => {
      resolveOld(mcReceipt())
      await Promise.resolve()
    })
    const practice = paneContentStore.read(THREAD_ID).practice
    expect(practice.pack?.packId).toBe('pack-new')
    expect(practice.submissions).toEqual({})
    expect(practice.submitFailure).toBeNull()
  })

  it('换组后迟到的旧提交失败被忽略，不在新题包上显示失败提示', async () => {
    let rejectOld!: (reason?: unknown) => void
    const oldSubmit = new Promise<never>((_resolve, reject) => {
      rejectOld = reject
    })
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-old')))
    submitItemMock.mockReturnValueOnce(oldSubmit)

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))

    // 提交在飞时 UI 已禁止换组（W2）；这里直接经 store 切到新题包，保留
    // expectedPackKey 对迟到失败的 store 层防护。
    await act(async () => {
      const token = paneContentStore.beginPracticeGeneration(THREAD_ID)
      paneContentStore.resolvePracticeGeneration(
        THREAD_ID,
        newShortAnswerPack('pack-new'),
        token,
      )
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()

    await act(async () => {
      rejectOld(new Error('network'))
      await Promise.resolve()
    })
    expect(paneContentStore.read(THREAD_ID).practice.submitFailure).toBeNull()
    expect(screen.queryByTestId('practice-submit-failure')).toBeNull()
  })

  it('全部已答且无草稿时换组仍先确认，取消不发请求', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    submitItemMock.mockResolvedValue(wrongItem1())
    generatePackMock.mockResolvedValue(generateResponse(pack('新题目', 'pack-2')))

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: /^能$/ }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    expect(dialog).toHaveTextContent(/已作答 1 \/ 1/)
    expect(generatePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: '取消' }))
    expect(generatePackMock).not.toHaveBeenCalled()
    expect(screen.getByText('参考答案：不能')).toBeInTheDocument()
  })

  it('换组前先说明影响：取消不发请求，失败保留旧题/作答/草稿，成功才清旧状态', async () => {
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-old')))
    submitItemMock.mockResolvedValue(mcReceipt())
    generatePackMock.mockRejectedValueOnce(new Error('fetch failed'))
    generatePackMock.mockResolvedValueOnce(
      generateResponse({
        packId: 'pack-new',
        hint: null,
        items: [
          {
            itemId: 'item-new',
            questionId: 'q-new',
            kind: 'short_answer',
            prompt: '新题组题目',
            options: [],
          },
        ],
      }),
    )

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')

    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    fireEvent.change(await screen.findByTestId('practice-answer-text-item-sa'), {
      target: { value: '未提交简答' },
    })

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    expect(dialog).toHaveTextContent(/未提交的草稿/)
    expect(generatePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: '取消' }))
    expect(screen.queryByTestId('practice-regenerate-confirm')).not.toBeInTheDocument()
    expect(generatePackMock).not.toHaveBeenCalled()
    expect(screen.getByTestId('practice-answer-text-item-sa')).toHaveValue('未提交简答')

    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（未作答）' }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const progressDialog = await screen.findByTestId('practice-regenerate-confirm')
    expect(progressDialog).toHaveTextContent(/1 \/ 2/)
    expect(progressDialog).toHaveTextContent(/未提交的草稿/)
    expect(generatePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(progressDialog).getByRole('button', { name: '继续换组' }))

    await waitFor(() => expect(generatePackMock).toHaveBeenCalledTimes(1))
    expect(await screen.findByTestId('practice-failure')).toHaveTextContent(
      '生成练习失败，已有题目已保留，可重试。',
    )
    const afterFailure = paneContentStore.read(THREAD_ID).practice
    expect(afterFailure.pack?.packId).toBe('pack-old')
    expect(afterFailure.submissions['item-mc']).toBeDefined()
    expect(afterFailure.draftTexts['item-sa']).toBe('未提交简答')

    fireEvent.click(screen.getByRole('button', { name: '重试出题' }))
    const retryDialog = await screen.findByTestId('practice-regenerate-confirm')
    expect(generatePackMock).toHaveBeenCalledTimes(1)
    fireEvent.click(within(retryDialog).getByRole('button', { name: '取消' }))
    expect(generatePackMock).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const successDialog = await screen.findByTestId('practice-regenerate-confirm')
    fireEvent.click(within(successDialog).getByRole('button', { name: '继续换组' }))
    await waitFor(() => expect(generatePackMock).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()

    const afterSuccess = paneContentStore.read(THREAD_ID).practice
    expect(afterSuccess.draftPicks).toEqual({})
    expect(afterSuccess.draftTexts).toEqual({})
    expect(afterSuccess.submissions).toEqual({})
    expect(localDraftEntries()).toEqual({})
  })

  it('存储不可用时仍可作答，不虚报持久化', async () => {
    const getItemSpy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('storage disabled')
    })
    const setItemSpy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('storage disabled')
    })
    try {
      getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-no-storage')))
      submitItemMock.mockResolvedValue(mcReceipt())

      renderPane()
      await screen.findByText('图 3 里哪些关系有原文依据？')
      fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
      expect(screen.getByRole('button', { name: /甲先于乙/ })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
      expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['A'])
      expect(localDraftEntries()).toEqual({})
      fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
      await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
      expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()
      expect(paneContentStore.read(THREAD_ID).practice.submissions['item-mc']).toBeDefined()
      expect(localDraftEntries()).toEqual({})
    } finally {
      getItemSpy.mockRestore()
      setItemSpy.mockRestore()
    }
  })

  function deferredGeneration() {
    let resolve!: (value: ReturnType<typeof generateResponse>) => void
    let reject!: (reason?: unknown) => void
    const promise = new Promise<ReturnType<typeof generateResponse>>((res, rej) => {
      resolve = res
      reject = rej
    })
    return { promise, resolve, reject }
  }

  function newShortAnswerPack(packId = 'pack-race-new'): PracticePack {
    return {
      packId,
      hint: null,
      items: [
        {
          itemId: 'item-new',
          questionId: 'q-new',
          kind: 'short_answer',
          prompt: '新题组题目',
          options: [],
        },
      ],
    }
  }

  it('换组生成期间冻结多选：不产生新草稿与提交请求，新题包返回后切换且无残留', async () => {
    const generation = deferredGeneration()
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-race-mc')))
    generatePackMock.mockReturnValueOnce(generation.promise)
    submitItemMock.mockResolvedValue(mcReceipt())

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    expect(localDraftEntries()).toEqual({})

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )
    const status = await screen.findByTestId('practice-regenerating')
    expect.soft(status).toHaveTextContent(/只读/)

    const option = screen.getByRole('button', { name: /甲先于乙/ })
    fireEvent.click(option)
    const submit = screen.getByRole('button', { name: '提交答案' })
    fireEvent.click(submit)

    expect(screen.getByText('图 3 里哪些关系有原文依据？')).toBeInTheDocument()
    expect.soft(option).toBeDisabled()
    expect.soft(submit).toBeDisabled()
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftPicks).toEqual({})
    expect.soft(localDraftEntries()).toEqual({})
    expect.soft(submitItemMock).not.toHaveBeenCalled()

    await act(async () => {
      generation.resolve(generateResponse(newShortAnswerPack()))
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
    const after = paneContentStore.read(THREAD_ID).practice
    expect(after.phase).toBe('ready')
    expect(after.pack?.packId).toBe('pack-race-new')
    expect(after.draftPicks).toEqual({})
    expect(after.draftTexts).toEqual({})
    expect(localDraftEntries()).toEqual({})
    expect(submitItemMock).not.toHaveBeenCalled()
  })

  it('换组生成期间冻结简答输入、提交按钮与 Ctrl/Meta+Enter', async () => {
    const generation = deferredGeneration()
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-race-sa')))
    generatePackMock.mockReturnValueOnce(generation.promise)
    submitItemMock.mockResolvedValue(mcReceipt())

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    await screen.findByText('用自己的话说明因果链为什么不能颠倒。')

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )
    const textarea = await screen.findByTestId('practice-answer-text-item-sa')
    fireEvent.change(textarea, { target: { value: '生成中输入的简答' } })
    const submit = screen.getByRole('button', { name: '提交答案' })
    fireEvent.click(submit)
    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true })
    fireEvent.keyDown(textarea, { key: 'Enter', metaKey: true })

    expect.soft(textarea).toHaveAttribute('readonly')
    expect.soft(submit).toBeDisabled()
    expect.soft(textarea).toHaveValue('')
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftTexts).toEqual({})
    expect.soft(localDraftEntries()).toEqual({})
    expect.soft(submitItemMock).not.toHaveBeenCalled()

    await act(async () => {
      generation.resolve(generateResponse(newShortAnswerPack('pack-race-sa-new')))
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
    expect(screen.queryByText('用自己的话说明因果链为什么不能颠倒。')).not.toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts).toEqual({})
    expect(localDraftEntries()).toEqual({})
  })

  it('换组生成期间提示不可展开，不改变提示暴露持久化', async () => {
    const generation = deferredGeneration()
    getPackMock.mockResolvedValue(
      readResponse({ ...mixedDraftPack('pack-race-hint'), hint: '先想清楚因果方向' }),
    )
    generatePackMock.mockReturnValueOnce(generation.promise)

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )

    const hintButton = screen.getByRole('button', { name: '查看提示' })
    fireEvent.click(hintButton)
    expect.soft(hintButton).toBeDisabled()
    expect.soft(screen.queryByText('提示：先想清楚因果方向')).not.toBeInTheDocument()
    expect.soft(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBeNull()
    expect.soft(localDraftEntries()).toEqual({})

    await act(async () => {
      generation.resolve(generateResponse(newShortAnswerPack('pack-race-hint-new')))
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBeNull()
  })

  it('已展开提示在生成期间保持可读且不可收起', async () => {
    const generation = deferredGeneration()
    getPackMock.mockResolvedValue(
      readResponse({ ...mixedDraftPack('pack-race-hint-open'), hint: '先想清楚因果方向' }),
    )
    generatePackMock.mockReturnValueOnce(generation.promise)

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: '查看提示' }))
    expect(screen.getByText('提示：先想清楚因果方向')).toBeInTheDocument()
    const entriesBefore = localDraftEntries()

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )
    const hintButton = screen.getByRole('button', { name: '收起提示' })
    fireEvent.click(hintButton)
    expect.soft(hintButton).toBeDisabled()
    expect.soft(screen.getByText('提示：先想清楚因果方向')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBe(
      'id:pack-race-hint-open',
    )
    expect.soft(localDraftEntries()).toEqual(entriesBefore)

    await act(async () => {
      generation.resolve(generateResponse(newShortAnswerPack('pack-race-hint-next')))
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
    expect(screen.queryByText('提示：先想清楚因果方向')).not.toBeInTheDocument()
  })

  it('已有草稿与作答在生成期间只读保留，失败后恢复交互、草稿与作答并可重试', async () => {
    const generation = deferredGeneration()
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-race-keep')))
    submitItemMock.mockResolvedValue(mcReceipt())
    generatePackMock.mockReturnValueOnce(generation.promise)

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    await screen.findByTestId('practice-verdict-banner')

    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    const textarea = await screen.findByTestId('practice-answer-text-item-sa')
    fireEvent.change(textarea, { target: { value: '确认前的简答草稿' } })
    const entriesBefore = localDraftEntries()
    expect(entriesBefore).not.toEqual({})

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    fireEvent.click(within(dialog).getByRole('button', { name: '继续换组' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )

    expect(screen.getByText('用自己的话说明因果链为什么不能颠倒。')).toBeInTheDocument()
    const frozenTextarea = screen.getByTestId('practice-answer-text-item-sa')
    expect(frozenTextarea).toHaveValue('确认前的简答草稿')
    fireEvent.change(frozenTextarea, { target: { value: '生成中覆盖' } })
    fireEvent.keyDown(frozenTextarea, { key: 'Enter', ctrlKey: true })
    fireEvent.keyDown(frozenTextarea, { key: 'Enter', metaKey: true })
    expect.soft(frozenTextarea).toHaveAttribute('readonly')
    expect.soft(frozenTextarea).toHaveValue('确认前的简答草稿')
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa']).toBe(
      '确认前的简答草稿',
    )
    expect.soft(localDraftEntries()).toEqual(entriesBefore)
    expect.soft(submitItemMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      generation.reject(new Error('fetch failed'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-failure')).toHaveTextContent(
      '生成练习失败，已有题目已保留，可重试。',
    )
    const afterFailure = paneContentStore.read(THREAD_ID).practice
    expect(afterFailure.phase).toBe('failed')
    expect(afterFailure.pack?.packId).toBe('pack-race-keep')
    expect(afterFailure.submissions['item-mc']).toBeDefined()
    expect(afterFailure.draftTexts['item-sa']).toBe('确认前的简答草稿')
    expect(localDraftEntries()).toEqual(entriesBefore)

    const recoveredTextarea = screen.getByTestId('practice-answer-text-item-sa')
    expect(recoveredTextarea).not.toHaveAttribute('readonly')
    fireEvent.change(recoveredTextarea, { target: { value: '失败后继续写' } })
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa']).toBe('失败后继续写')
    expect(screen.getByRole('button', { name: '重试出题' })).toBeEnabled()
  })

  it('已有草稿确认换组后生成期间拦截新写入，成功才切换并清理已确认旧草稿', async () => {
    const generation = deferredGeneration()
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-race-success')))
    submitItemMock.mockResolvedValue(mcReceipt())
    generatePackMock.mockReturnValueOnce(generation.promise)

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    fireEvent.click(within(dialog).getByRole('button', { name: '继续换组' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )

    const option = screen.getByRole('button', { name: /乙影响甲/ })
    fireEvent.click(option)
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['A'])
    expect(submitItemMock).not.toHaveBeenCalled()

    await act(async () => {
      generation.resolve(generateResponse(newShortAnswerPack('pack-race-success-new')))
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
    const after = paneContentStore.read(THREAD_ID).practice
    expect(after.pack?.packId).toBe('pack-race-success-new')
    expect(after.draftPicks).toEqual({})
    expect(after.draftTexts).toEqual({})
    expect(localDraftEntries()).toEqual({})
  })

  it('生成中卸载再挂载同一线程仍保持只读保护，旧生成完成后正确切换', async () => {
    const generation = deferredGeneration()
    getPackMock.mockResolvedValueOnce(readResponse(mixedDraftPack('pack-race-remount')))
    generatePackMock.mockReturnValueOnce(generation.promise)

    const first = renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )
    first.unmount()

    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-race-remount')))
    renderPane()
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating')
    await screen.findByText('图 3 里哪些关系有原文依据？')
    const option = screen.getByRole('button', { name: /甲先于乙/ })
    expect(option).toBeDisabled()
    fireEvent.click(option)
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks).toEqual({})
    expect(localDraftEntries()).toEqual({})

    await act(async () => {
      generation.resolve(generateResponse(newShortAnswerPack('pack-race-remount-new')))
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.pack?.packId).toBe(
      'pack-race-remount-new',
    )
    expect(localDraftEntries()).toEqual({})
  })

  it('生成期间冻结记入笔记、重试保存与让教练点破盲区等旧题写入入口', async () => {
    const generation = deferredGeneration()
    getPackMock.mockResolvedValue(readResponse(pack('相关性能否直接推出因果？', 'pack-race-note')))
    submitItemMock.mockResolvedValue({ ...wrongItem1(), noteTakeaway: '记住要点' })
    generatePackMock.mockReturnValueOnce(generation.promise)
    const onAppendToNote = vi.fn().mockReturnValue(true)
    const onRetrySave = vi.fn()
    const tree = (noteSync: {
      available: boolean
      body: string
      dirty: boolean
      saving: boolean
      saveError: string | null
      hasConflict: boolean
      onRetrySave?: () => void
    }) => (
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={onAppendToNote}
          noteSync={noteSync}
        />
      </MemoryRouter>
    )
    const baseSync = {
      available: true,
      body: '其它用户段落。',
      dirty: false,
      saving: false,
      saveError: null as string | null,
      hasConflict: false,
    }
    const view = render(tree(baseSync))

    fireEvent.click(await screen.findByRole('button', { name: '能' }))
    await screen.findByTestId('practice-verdict-banner')
    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    fireEvent.click(within(dialog).getByRole('button', { name: '继续换组' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )

    const appendNote = screen.getByTestId('practice-append-note-item-1')
    const askCoach = screen.getByTestId('practice-ask-coach')
    fireEvent.click(appendNote)
    fireEvent.click(askCoach)
    expect.soft(appendNote).toBeDisabled()
    expect.soft(askCoach).toBeDisabled()
    expect.soft(onAppendToNote).not.toHaveBeenCalled()

    view.rerender(
      tree({
        ...baseSync,
        body: '其它用户段落。\n\n【练习复盘】相关性能否直接推出因果？\n要点：记住要点',
        dirty: true,
        saveError: '网络异常（HTTP 503）',
        onRetrySave,
      }),
    )
    const retrySave = screen.getByTestId('practice-retry-note-save-item-1')
    fireEvent.click(retrySave)
    expect.soft(retrySave).toBeDisabled()
    expect.soft(onRetrySave).not.toHaveBeenCalled()

    await act(async () => {
      generation.resolve(generateResponse(newShortAnswerPack('pack-race-note-new')))
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
  })

  it('无模型时即使留有未提交草稿也不展示换组入口，草稿仍保留（#943 + #946）', async () => {
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-blocked-draft')))

    renderPane(undefined, { modelBlockedReason: 'no_profile', hasMaterial: true })
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    fireEvent.change(await screen.findByTestId('practice-answer-text-item-sa'), {
      target: { value: '无模型时的未提交草稿' },
    })

    expect(screen.queryByRole('button', { name: '换一组练习' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('practice-regenerate-confirm')).not.toBeInTheDocument()
    expect(generatePackMock).not.toHaveBeenCalled()
    expect(Object.keys(localDraftEntries()).length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（未作答）' }))
    expect(screen.getByRole('button', { name: /甲先于乙/ })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    expect(await screen.findByTestId('practice-answer-text-item-sa')).toHaveValue(
      '无模型时的未提交草稿',
    )
  })

  it('提交在飞时禁止换组：不弹确认也不发请求，提交完成后恢复且已答进度仍先确认', async () => {
    let resolveSubmit!: (value: ReturnType<typeof wrongItem1>) => void
    const pendingSubmit = new Promise<ReturnType<typeof wrongItem1>>((resolve) => {
      resolveSubmit = resolve
    })
    getPackMock.mockResolvedValue(
      readResponse(pack('相关性能否直接推出因果？', 'pack-pending-submit')),
    )
    submitItemMock.mockReturnValueOnce(pendingSubmit)
    generatePackMock.mockResolvedValueOnce(generateResponse(pack('新题目', 'pack-2')))

    renderPane()
    await screen.findByText('相关性能否直接推出因果？')
    fireEvent.click(screen.getByRole('button', { name: '能' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))

    const regenerate = screen.getByRole('button', { name: '换一组练习' })
    expect(regenerate).toBeDisabled()
    fireEvent.click(regenerate)
    expect(screen.queryByTestId('practice-regenerate-confirm')).not.toBeInTheDocument()
    expect(generatePackMock).not.toHaveBeenCalled()

    await act(async () => {
      resolveSubmit(wrongItem1())
      await Promise.resolve()
    })
    await screen.findByTestId('practice-verdict-banner')
    expect(regenerate).toBeEnabled()

    fireEvent.click(regenerate)
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    expect(dialog).toHaveTextContent(/已作答 1 \/ 1/)
    expect(generatePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: '继续换组' }))
    expect(await screen.findByText('新题目')).toBeInTheDocument()
    expect(generatePackMock).toHaveBeenCalledTimes(1)
  })

  it('提交在飞时即使已有草稿也不弹确认，提交失败后换组入口恢复', async () => {
    let rejectSubmit!: (reason?: unknown) => void
    const pendingSubmit = new Promise<never>((_resolve, reject) => {
      rejectSubmit = reject
    })
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-pending-submit-draft')))
    submitItemMock.mockReturnValueOnce(pendingSubmit)

    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    fireEvent.change(await screen.findByTestId('practice-answer-text-item-sa'), {
      target: { value: '仍在的简答草稿' },
    })
    fireEvent.click(screen.getByRole('button', { name: '跳到第 1 题（未作答）' }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))

    const regenerate = screen.getByRole('button', { name: '换一组练习' })
    expect(regenerate).toBeDisabled()
    fireEvent.click(regenerate)
    expect(screen.queryByTestId('practice-regenerate-confirm')).not.toBeInTheDocument()
    expect(generatePackMock).not.toHaveBeenCalled()

    await act(async () => {
      rejectSubmit(new Error('network'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-submit-failure')).toBeInTheDocument()
    expect(regenerate).toBeEnabled()
    fireEvent.click(regenerate)
    expect(await screen.findByTestId('practice-regenerate-confirm')).toHaveTextContent(
      /未提交的草稿/,
    )
    expect(generatePackMock).not.toHaveBeenCalled()
  })

  it('提交在飞时卸载再挂载仍禁止换组，成功回执记录判定并清理在飞事实', async () => {
    let resolveSubmit!: (value: ReturnType<typeof wrongItem1>) => void
    const pendingSubmit = new Promise<ReturnType<typeof wrongItem1>>((resolve) => {
      resolveSubmit = resolve
    })
    getPackMock.mockResolvedValue(
      readResponse(pack('相关性能否直接推出因果？', 'pack-remount-submit')),
    )
    submitItemMock.mockReturnValueOnce(pendingSubmit)
    generatePackMock.mockResolvedValueOnce(generateResponse(pack('新题目', 'pack-2')))

    const first = renderPane()
    await screen.findByText('相关性能否直接推出因果？')
    fireEvent.click(screen.getByRole('button', { name: '能' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    first.unmount()

    getPackMock.mockResolvedValue(
      readResponse(pack('相关性能否直接推出因果？', 'pack-remount-submit')),
    )
    renderPane()
    await screen.findByText('相关性能否直接推出因果？')
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toEqual({
      itemId: 'item-1',
      packKey: 'id:pack-remount-submit',
    })
    const regenerate = screen.getByRole('button', { name: '换一组练习' })
    expect(regenerate).toBeDisabled()
    expect(screen.getByRole('button', { name: '能' })).toBeDisabled()
    fireEvent.click(regenerate)
    expect(screen.queryByTestId('practice-regenerate-confirm')).not.toBeInTheDocument()
    expect(generatePackMock).not.toHaveBeenCalled()

    await act(async () => {
      resolveSubmit(wrongItem1())
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toBeNull()
    expect(regenerate).toBeEnabled()

    fireEvent.click(regenerate)
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    expect(dialog).toHaveTextContent(/已作答 1 \/ 1/)
    expect(generatePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: '继续换组' }))
    expect(await screen.findByText('新题目')).toBeInTheDocument()
    expect(generatePackMock).toHaveBeenCalledTimes(1)
  })

  it('提交在飞时卸载再挂载仍禁止换组，失败回执显示提示并恢复入口', async () => {
    let rejectSubmit!: (reason?: unknown) => void
    const pendingSubmit = new Promise<never>((_resolve, reject) => {
      rejectSubmit = reject
    })
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-remount-fail')))
    submitItemMock.mockReturnValueOnce(pendingSubmit)

    const first = renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    first.unmount()

    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-remount-fail')))
    renderPane()
    await screen.findByText('图 3 里哪些关系有原文依据？')
    const regenerate = screen.getByRole('button', { name: '换一组练习' })
    expect(regenerate).toBeDisabled()
    expect(
      within(screen.getByTestId('practice-active-item')).getByRole('button', { name: '正在提交…' }),
    ).toBeDisabled()
    fireEvent.click(regenerate)
    expect(screen.queryByTestId('practice-regenerate-confirm')).not.toBeInTheDocument()
    expect(generatePackMock).not.toHaveBeenCalled()
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toEqual({
      itemId: 'item-mc',
      packKey: 'id:pack-remount-fail',
    })

    await act(async () => {
      rejectSubmit(new Error('network'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-submit-failure')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toBeNull()
    expect(regenerate).toBeEnabled()
    fireEvent.click(regenerate)
    expect(await screen.findByTestId('practice-regenerate-confirm')).toHaveTextContent(
      /未提交的草稿/,
    )
    expect(generatePackMock).not.toHaveBeenCalled()
  })

  it('生成期间冻结教练点评入口：触发、重试与刷新按钮都 disabled 且点击不发请求', async () => {
    const startCoachReview = vi.spyOn(agentSession, 'startCoachReview').mockResolvedValueOnce({
      ok: false,
      kind: 'thread_revision_stale',
      message: '线程版本已过期。',
      reason: 'thread_revision_stale',
    })
    const onRefreshThread = vi.fn()
    const generation = deferredGeneration()
    getPackMock.mockResolvedValue(readResponse(mixedDraftPack('pack-race-coach')))
    submitItemMock.mockResolvedValue(mcReceipt())
    generatePackMock.mockReturnValueOnce(generation.promise)

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          threadRevision={4}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          onRefreshThread={onRefreshThread}
        />
      </MemoryRouter>,
    )
    await screen.findByText('图 3 里哪些关系有原文依据？')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await screen.findByTestId('practice-verdict-banner')

    fireEvent.click(screen.getByTestId('coach-review-trigger'))
    await screen.findByTestId('coach-review-error')
    expect(screen.getByTestId('coach-review-retry')).toBeEnabled()
    expect(screen.getByTestId('coach-review-refresh')).toBeEnabled()
    expect(startCoachReview).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    fireEvent.click(within(dialog).getByRole('button', { name: '继续换组' }))
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating'),
    )

    const trigger = screen.getByTestId('coach-review-trigger')
    const retry = screen.getByTestId('coach-review-retry')
    const refresh = screen.getByTestId('coach-review-refresh')
    expect(trigger).toBeDisabled()
    expect(retry).toBeDisabled()
    expect(refresh).toBeDisabled()
    fireEvent.click(trigger)
    fireEvent.click(retry)
    fireEvent.click(refresh)
    expect(startCoachReview).toHaveBeenCalledTimes(1)
    expect(onRefreshThread).not.toHaveBeenCalled()

    await act(async () => {
      generation.resolve(generateResponse(newShortAnswerPack('pack-race-coach-new')))
      await Promise.resolve()
    })
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
  })
})

describe('ThreadPracticePackPane 提交在飞冻结草稿（#964）', () => {
  function submitRacePack(packId = 'pack-submit-race'): PracticePack {
    return {
      packId,
      hint: '先想清楚因果方向',
      items: [
        {
          itemId: 'item-sa-1',
          questionId: 'q-sa-1',
          kind: 'short_answer',
          prompt: '先说明甲为什么先发生。',
          options: [],
        },
        {
          itemId: 'item-mc',
          questionId: 'q-mc',
          kind: 'multiple_choice',
          prompt: '图 3 里哪些关系有原文依据？',
          options: [
            { key: 'A', label: '选项甲' },
            { key: 'B', label: '选项乙' },
            { key: 'C', label: '选项丙' },
          ],
        },
        {
          itemId: 'item-sa-2',
          questionId: 'q-sa-2',
          kind: 'short_answer',
          prompt: '再说明乙如何受影响。',
          options: [],
        },
      ],
    }
  }

  function textReceipt(itemId: string, questionId: string, answerText: string) {
    return {
      status: 'applied' as const,
      itemId,
      questionId,
      unitId: null,
      cardId: null,
      result: 'unknown' as const,
      selectedKey: '',
      selectedLabel: '',
      selectedKeys: [],
      selectedLabels: [],
      correctKey: '',
      correctLabel: '参考要点。',
      correctKeys: [],
      correctLabels: [],
      correctExplanation: '参考要点。',
      answerText,
      expectedAnswer: '参考要点。',
      judged: false,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    }
  }

  function raceMcReceipt() {
    return {
      status: 'applied' as const,
      itemId: 'item-mc',
      questionId: 'q-mc',
      unitId: null,
      cardId: null,
      result: 'wrong' as const,
      selectedKey: 'A',
      selectedLabel: '选项甲',
      selectedKeys: ['A'],
      selectedLabels: ['选项甲'],
      correctKey: 'A\nC',
      correctLabel: '选项甲\n选项丙',
      correctKeys: ['A', 'C'],
      correctLabels: ['选项甲', '选项丙'],
      correctExplanation: '原文给了两条依据。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: true,
      review: null,
    }
  }

  function deferred<T>() {
    let resolve!: (value: T) => void
    let reject!: (reason?: unknown) => void
    const promise = new Promise<T>((res, rej) => {
      resolve = res
      reject = rej
    })
    return { promise, resolve, reject }
  }

  function localDraftEntries(): Record<string, string> {
    const entries: Record<string, string> = {}
    for (let index = 0; index < window.localStorage.length; index += 1) {
      const key = window.localStorage.key(index)
      if (!key || !key.includes('practice-draft')) continue
      entries[key] = window.localStorage.getItem(key) ?? ''
    }
    return entries
  }

  it('按钮提交在飞时冻结简答输入、拒绝 later edits，成功后显示真正提交的正文', async () => {
    const submission = deferred<ReturnType<typeof textReceipt>>()
    getPackMock.mockResolvedValue(readResponse(submitRacePack()))
    submitItemMock.mockReturnValueOnce(submission.promise)

    renderPane()
    const textarea = await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.change(textarea, { target: { value: 'original' } })
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-1']).toBe('original')
    const storageBeforeSubmit = localDraftEntries()
    expect(Object.keys(storageBeforeSubmit).length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(textarea).toHaveAttribute('readonly'))
    expect(textarea).toHaveValue('original')

    fireEvent.compositionStart(textarea)
    fireEvent.change(textarea, { target: { value: 'original plus edits' } })
    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true })
    fireEvent.keyDown(textarea, { key: 'Enter', metaKey: true })
    fireEvent.compositionEnd(textarea, { data: 'original plus edits' })

    expect.soft(textarea).toHaveAttribute('readonly')
    expect.soft(textarea).toHaveValue('original')
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-1']).toBe('original')
    expect.soft(localDraftEntries()).toEqual(storageBeforeSubmit)
    expect.soft(submitItemMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      submission.resolve(textReceipt('item-sa-1', 'q-sa-1', 'original'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()
    expect(screen.getByTestId('practice-answer-text-item-sa-1')).toHaveValue('original')
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toBeNull()
    expect(paneContentStore.read(THREAD_ID).practice.submissions['item-sa-1']?.answerText).toBe(
      'original',
    )
  })

  it('提交失败后简答恢复可编辑并保留原始草稿', async () => {
    const submission = deferred<ReturnType<typeof textReceipt>>()
    getPackMock.mockResolvedValue(readResponse(submitRacePack()))
    submitItemMock.mockReturnValueOnce(submission.promise)

    renderPane()
    const textarea = await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.change(textarea, { target: { value: 'original' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))

    fireEvent.change(textarea, { target: { value: 'original plus edits' } })
    expect.soft(textarea).toHaveValue('original')
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-1']).toBe('original')

    await act(async () => {
      submission.reject(new Error('network'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-submit-failure')).toBeInTheDocument()
    const restored = screen.getByTestId('practice-answer-text-item-sa-1')
    expect(restored).not.toHaveAttribute('readonly')
    expect(restored).toHaveValue('original')
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-1']).toBe('original')

    fireEvent.change(restored, { target: { value: 'original retry' } })
    expect(restored).toHaveValue('original retry')
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-1']).toBe(
      'original retry',
    )
    expect(Object.values(localDraftEntries()).join('\n')).toContain('original retry')
  })

  it('Ctrl+Enter 与 Meta+Enter 提交在飞期间输入冻结，IME 组合期间不绕过提交', async () => {
    const first = deferred<ReturnType<typeof textReceipt>>()
    const second = deferred<ReturnType<typeof textReceipt>>()
    getPackMock.mockResolvedValue(readResponse(submitRacePack()))
    submitItemMock.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)

    renderPane()
    const textarea = await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.change(textarea, { target: { value: 'original' } })

    fireEvent.compositionStart(textarea)
    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true })
    fireEvent.keyDown(textarea, { key: 'Enter', metaKey: true })
    expect(submitItemMock).not.toHaveBeenCalled()
    fireEvent.compositionEnd(textarea)
    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true, isComposing: true })
    expect(submitItemMock).not.toHaveBeenCalled()

    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true })
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock).toHaveBeenLastCalledWith(
      THREAD_ID,
      'item-sa-1',
      expect.objectContaining({ text: 'original' }),
    )
    const storageWhileFirstPending = localDraftEntries()

    fireEvent.change(textarea, { target: { value: 'ctrl edits' } })
    fireEvent.compositionStart(textarea)
    fireEvent.change(textarea, { target: { value: 'ime edits' } })
    fireEvent.keyDown(textarea, { key: 'Enter', metaKey: true })
    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true })
    fireEvent.compositionEnd(textarea, { data: 'ime edits' })

    expect.soft(textarea).toHaveAttribute('readonly')
    expect.soft(textarea).toHaveValue('original')
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-1']).toBe('original')
    expect.soft(localDraftEntries()).toEqual(storageWhileFirstPending)
    expect.soft(submitItemMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      first.resolve(textReceipt('item-sa-1', 'q-sa-1', 'original'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '跳到第 3 题（未作答）' }))
    const secondTextarea = await screen.findByTestId('practice-answer-text-item-sa-2')
    fireEvent.change(secondTextarea, { target: { value: 'second original' } })
    fireEvent.keyDown(secondTextarea, { key: 'Enter', metaKey: true })
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(2))
    expect(submitItemMock).toHaveBeenLastCalledWith(
      THREAD_ID,
      'item-sa-2',
      expect.objectContaining({ text: 'second original' }),
    )

    fireEvent.change(secondTextarea, { target: { value: 'second later edits' } })
    expect.soft(secondTextarea).toHaveAttribute('readonly')
    expect.soft(secondTextarea).toHaveValue('second original')
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-2']).toBe(
      'second original',
    )
    expect.soft(submitItemMock).toHaveBeenCalledTimes(2)

    await act(async () => {
      second.resolve(textReceipt('item-sa-2', 'q-sa-2', 'second original'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()
    expect(screen.getByTestId('practice-answer-text-item-sa-2')).toHaveValue('second original')
  })

  it('提交在飞时重挂载仍只读并保留原稿，成功回执显示真正提交正文', async () => {
    const submission = deferred<ReturnType<typeof textReceipt>>()
    getPackMock.mockResolvedValue(readResponse(submitRacePack('pack-race-remount')))
    submitItemMock.mockReturnValueOnce(submission.promise)

    const first = renderPane()
    const textarea = await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.change(textarea, { target: { value: 'original' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    first.unmount()

    getPackMock.mockResolvedValue(readResponse(submitRacePack('pack-race-remount')))
    renderPane()
    const remounted = await screen.findByTestId('practice-answer-text-item-sa-1')
    expect.soft(remounted).toHaveAttribute('readonly')
    expect.soft(remounted).toHaveValue('original')
    expect.soft(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toEqual({
      itemId: 'item-sa-1',
      packKey: 'id:pack-race-remount',
    })
    const storageWhilePending = localDraftEntries()

    fireEvent.compositionStart(remounted)
    fireEvent.change(remounted, { target: { value: 'remount edits' } })
    fireEvent.keyDown(remounted, { key: 'Enter', ctrlKey: true })
    fireEvent.compositionEnd(remounted, { data: 'remount edits' })
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa-1', 'store direct edits')

    expect.soft(remounted).toHaveValue('original')
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-1']).toBe('original')
    expect.soft(localDraftEntries()).toEqual(storageWhilePending)
    expect.soft(submitItemMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      submission.resolve(textReceipt('item-sa-1', 'q-sa-1', 'original'))
      await Promise.resolve()
    })
    fireEvent.click(await screen.findByRole('button', { name: '跳到第 1 题（待判断）' }))
    expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()
    expect(screen.getByTestId('practice-answer-text-item-sa-1')).toHaveValue('original')
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toBeNull()
    expect(submitItemMock).toHaveBeenCalledTimes(1)
  })

  it('提交在飞时重挂载仍只读，失败后恢复可编辑并保留原稿', async () => {
    const submission = deferred<ReturnType<typeof textReceipt>>()
    getPackMock.mockResolvedValue(readResponse(submitRacePack('pack-race-remount-fail')))
    submitItemMock.mockReturnValueOnce(submission.promise)

    const first = renderPane()
    const textarea = await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.change(textarea, { target: { value: 'original' } })
    fireEvent.keyDown(textarea, { key: 'Enter', metaKey: true })
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    first.unmount()

    getPackMock.mockResolvedValue(readResponse(submitRacePack('pack-race-remount-fail')))
    renderPane()
    const remounted = await screen.findByTestId('practice-answer-text-item-sa-1')
    expect.soft(remounted).toHaveAttribute('readonly')
    expect.soft(remounted).toHaveValue('original')
    fireEvent.change(remounted, { target: { value: 'remount edits' } })
    expect.soft(remounted).toHaveValue('original')

    await act(async () => {
      submission.reject(new Error('network'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-submit-failure')).toBeInTheDocument()
    const restored = screen.getByTestId('practice-answer-text-item-sa-1')
    expect(restored).not.toHaveAttribute('readonly')
    expect(restored).toHaveValue('original')
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toBeNull()
    fireEvent.change(restored, { target: { value: 'edited after failure' } })
    expect(restored).toHaveValue('edited after failure')
  })

  it('提交在飞只冻结正在提交的题目：其他题目的草稿仍可编辑并持久化', async () => {
    const submission = deferred<ReturnType<typeof textReceipt>>()
    getPackMock.mockResolvedValue(readResponse(submitRacePack('pack-race-scope')))
    submitItemMock.mockReturnValueOnce(submission.promise)

    renderPane()
    const textarea = await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.change(textarea, { target: { value: 'original' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(textarea).toHaveAttribute('readonly'))

    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    const option = screen.getByRole('button', { name: /选项乙/ })
    expect(option).toBeEnabled()
    fireEvent.click(option)
    expect(option).toHaveAttribute('aria-pressed', 'true')
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['B'])

    fireEvent.click(screen.getByRole('button', { name: '跳到第 3 题（未作答）' }))
    const other = await screen.findByTestId('practice-answer-text-item-sa-2')
    expect(other).not.toHaveAttribute('readonly')
    fireEvent.change(other, { target: { value: '其他题目草稿' } })
    expect(other).toHaveValue('其他题目草稿')
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-2']).toBe('其他题目草稿')
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa-1']).toBe('original')
    expect(Object.values(localDraftEntries()).join('\n')).toContain('其他题目草稿')

    await act(async () => {
      submission.resolve(textReceipt('item-sa-1', 'q-sa-1', 'original'))
      await Promise.resolve()
    })
    fireEvent.click(await screen.findByRole('button', { name: '跳到第 1 题（待判断）' }))
    expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()
    expect(screen.getByTestId('practice-answer-text-item-sa-1')).toHaveValue('original')
    const after = paneContentStore.read(THREAD_ID).practice
    expect(after.draftTexts['item-sa-1']).toBeUndefined()
    expect(after.draftTexts['item-sa-2']).toBe('其他题目草稿')
    expect(after.draftPicks['item-mc']).toEqual(['B'])
  })

  it('多选提交在飞时冻结勾选与直接写入；成功后按服务端选择显示，失败保留勾选', async () => {
    const submission = deferred<ReturnType<typeof raceMcReceipt>>()
    getPackMock.mockResolvedValue(readResponse(submitRacePack('pack-race-mc')))
    submitItemMock.mockReturnValueOnce(submission.promise)

    renderPane()
    await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    const optionA = screen.getByRole('button', { name: /选项甲/ })
    fireEvent.click(optionA)
    expect(optionA).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    expect(submitItemMock).toHaveBeenLastCalledWith(
      THREAD_ID,
      'item-mc',
      expect.objectContaining({ selectedKeys: ['A'] }),
    )
    const storageWhilePending = localDraftEntries()

    expect(optionA).toBeDisabled()
    expect(screen.getByRole('button', { name: /选项乙/ })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: /选项乙/ }))
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'B')
    expect.soft(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['A'])
    expect.soft(localDraftEntries()).toEqual(storageWhilePending)
    expect.soft(submitItemMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      submission.resolve(raceMcReceipt())
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-verdict-banner')).toBeInTheDocument()
    const practice = paneContentStore.read(THREAD_ID).practice
    expect(practice.pendingSubmission).toBeNull()
    expect(practice.draftPicks['item-mc']).toBeUndefined()
    expect(practice.submissions['item-mc']?.selectedKeys).toEqual(['A'])
    expect(screen.getByRole('button', { name: /选项甲/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: /选项乙/ })).toHaveAttribute('aria-pressed', 'false')
  })

  it('多选提交失败后保留原勾选并恢复可切换，重试提交反映真实勾选', async () => {
    const submission = deferred<ReturnType<typeof raceMcReceipt>>()
    getPackMock.mockResolvedValue(readResponse(submitRacePack('pack-race-mc-fail')))
    submitItemMock
      .mockReturnValueOnce(submission.promise)
      .mockResolvedValueOnce(raceMcReceipt())

    renderPane()
    await screen.findByTestId('practice-answer-text-item-sa-1')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    fireEvent.click(screen.getByRole('button', { name: /选项甲/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))

    await act(async () => {
      submission.reject(new Error('network'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-submit-failure')).toBeInTheDocument()
    const optionA = screen.getByRole('button', { name: /选项甲/ })
    const optionB = screen.getByRole('button', { name: /选项乙/ })
    expect(optionA).toBeEnabled()
    expect(optionA).toHaveAttribute('aria-pressed', 'true')
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['A'])

    fireEvent.click(optionB)
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['A', 'B'])
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(2))
    expect(submitItemMock).toHaveBeenLastCalledWith(
      THREAD_ID,
      'item-mc',
      expect.objectContaining({ selectedKeys: ['A', 'B'] }),
    )
  })

  it('单选/判断点击即提交期间不产生第二次提交或草稿改动', async () => {
    const submission = deferred<ReturnType<typeof wrongItem1>>()
    getPackMock.mockResolvedValue(
      readResponse(pack('相关性能否直接推出因果？', 'pack-race-tf')),
    )
    submitItemMock
      .mockReturnValueOnce(submission.promise)
      .mockResolvedValueOnce(wrongItem1())

    renderPane()
    await screen.findByText('相关性能否直接推出因果？')
    fireEvent.click(screen.getByRole('button', { name: '能' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(1))
    const yes = screen.getByRole('button', { name: '能' })
    const no = screen.getByRole('button', { name: '不能' })
    expect(yes).toBeDisabled()
    expect(no).toBeDisabled()
    fireEvent.click(no)
    expect.soft(submitItemMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      submission.reject(new Error('network'))
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-submit-failure')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '不能' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: '不能' }))
    await waitFor(() => expect(submitItemMock).toHaveBeenCalledTimes(2))
  })
})


describe('ThreadPracticePackPane 完成后的小结与下一步（#948）', () => {
  function deferred<T>() {
    let resolve!: (value: T) => void
    let reject!: (reason?: unknown) => void
    const promise = new Promise<T>((res, rej) => {
      resolve = res
      reject = rej
    })
    return { promise, resolve, reject }
  }

  function summaryPack(packId = 'pack-summary-4'): PracticePack {
    return {
      packId,
      hint: '先想清楚因果方向',
      items: [
        {
          itemId: 'item-1',
          questionId: 'q-1',
          kind: 'true_false',
          prompt: '第 1 题：相关能否直接推出因果？',
          options: [
            { key: 'A', label: '能' },
            { key: 'B', label: '不能' },
          ],
        },
        {
          itemId: 'item-2',
          questionId: 'q-2',
          kind: 'single_choice',
          prompt: '第 2 题：哪种说法更稳妥？',
          options: [
            { key: 'A', label: '说法甲' },
            { key: 'B', label: '说法乙' },
          ],
        },
        {
          itemId: 'item-3',
          questionId: 'q-3',
          kind: 'multiple_choice',
          prompt: '第 3 题：哪些有原文依据？',
          options: [
            { key: 'A', label: '依据一' },
            { key: 'B', label: '依据二' },
            { key: 'C', label: '依据三' },
          ],
        },
        {
          itemId: 'item-4',
          questionId: 'q-4',
          kind: 'short_answer',
          prompt: '第 4 题：用自己的话说明理由。',
          options: [],
        },
      ],
    }
  }

  function twoObjectivePack(packId = 'pack-summary-two'): PracticePack {
    return {
      packId,
      hint: null,
      items: [
        {
          itemId: 'item-1',
          questionId: 'q-1',
          kind: 'true_false',
          prompt: '第 1 题：相关能否直接推出因果？',
          options: [
            { key: 'A', label: '能' },
            { key: 'B', label: '不能' },
          ],
        },
        {
          itemId: 'item-2',
          questionId: 'q-2',
          kind: 'single_choice',
          prompt: '第 2 题：哪种说法更稳妥？',
          options: [
            { key: 'A', label: '说法甲' },
            { key: 'B', label: '说法乙' },
          ],
        },
      ],
    }
  }

  function summaryReceipt(
    itemId: string,
    questionId: string,
    options: {
      result?: 'correct' | 'wrong' | 'unknown'
      judged?: boolean
      hintUsed?: boolean | null
      hintState?: {
        state: 'shown' | 'not_recorded' | 'unknown'
        source: string
        scope: { kind: string; groupScoped?: boolean }
      }
      review?: { cardId: string | null; scheduled: boolean; dueAt?: string | null } | null
      answerText?: string
    } = {},
  ): SubmitPracticePackItemResult {
    const result = options.result ?? 'correct'
    const judged = options.judged ?? result !== 'unknown'
    const hintUsed = options.hintUsed === undefined ? false : options.hintUsed
    const isShort = judged === false
    const hintState =
      options.hintState ??
      (hintUsed === true
        ? {
            state: 'shown' as const,
            source: 'practice_pack',
            scope: { kind: 'practice_pack_group', groupScoped: true },
          }
        : hintUsed === false
          ? {
              state: 'not_recorded' as const,
              source: 'practice_pack',
              scope: { kind: 'practice_pack_group', groupScoped: true },
            }
          : undefined)
    return {
      status: 'applied',
      itemId,
      questionId,
      unitId: 'unit-1',
      cardId: options.review?.cardId ?? null,
      result,
      selectedKey: result === 'wrong' ? 'A' : 'B',
      selectedLabel: result === 'wrong' ? '能' : '不能',
      selectedKeys: result === 'wrong' ? ['A'] : ['B'],
      selectedLabels: result === 'wrong' ? ['能'] : ['不能'],
      correctKey: isShort ? '参考要点。' : 'B',
      correctLabel: isShort ? '参考要点。' : '不能',
      correctKeys: isShort ? [] : ['B'],
      correctLabels: isShort ? [] : ['不能'],
      correctExplanation: isShort ? '参考要点。' : '相关性不排除混杂因素。',
      answerText: isShort ? options.answerText ?? '我的简答' : '',
      expectedAnswer: isShort ? '参考要点。' : '',
      judged,
      hintUsed,
      ...(hintState ? { hintState } : {}),
      wrongOrHint: result === 'wrong' || hintUsed === true,
      review: options.review ?? null,
    }
  }

  function completedResponse(packId = 'pack-summary-4') {
    return {
      ...readResponse(summaryPack(packId)),
      submissions: {
        'item-1': summaryReceipt('item-1', 'q-1'),
        'item-2': summaryReceipt('item-2', 'q-2'),
        'item-3': summaryReceipt('item-3', 'q-3'),
        'item-4': summaryReceipt('item-4', 'q-4', {
          result: 'unknown',
          judged: false,
          answerText: '这是简答',
        }),
      },
    }
  }

  it('看过提示后答错仍有下一题，并按未答题定位而不是已答数加一', async () => {
    const nextPack = summaryPack('pack-next-with-hint')
    getPackMock.mockResolvedValue({
      ...readResponse(nextPack),
      submissions: {
        'item-3': summaryReceipt('item-3', 'q-3'),
      },
    })
    submitItemMock.mockResolvedValue(
      summaryReceipt('item-1', 'q-1', {
        result: 'wrong',
        hintUsed: true,
        hintState: {
          state: 'shown',
          source: 'practice_pack',
          scope: { kind: 'practice_pack_group', groupScoped: true },
        },
        review: { cardId: 'card-1', scheduled: true },
      }),
    )

    renderPane()
    await screen.findByText('第 1 题：相关能否直接推出因果？')
    fireEvent.click(screen.getByRole('button', { name: '查看提示' }))
    fireEvent.click(screen.getByRole('button', { name: '能' }))
    expect(await screen.findByText('参考答案：不能')).toBeInTheDocument()

    const nextStep = screen.getByTestId('practice-next-step')
    expect(nextStep).toHaveTextContent('本组已展示提示')
    const next = within(nextStep).getByRole('button', { name: '下一题' })
    expect(within(nextStep).queryByRole('button', { name: '换一组练习继续' })).toBeNull()
    fireEvent.click(next)
    expect(screen.getByText('第 2 题：哪种说法更稳妥？').closest('li')).toHaveFocus()
  })

  it('三道客观题答对加一道未判简答显示小结，不报 100% 掌握，题量来自当前题包', async () => {
    getPackMock.mockResolvedValue(completedResponse())
    renderPane()

    const summary = await screen.findByTestId('practice-summary')
    expect(summary).toHaveTextContent('客观题答对 3 道，简答待自查 1 道')
    expect(summary).toHaveTextContent('共 4 道')
    expect(summary).not.toHaveTextContent(/100%/)
    expect(summary).not.toHaveTextContent(/掌握/)
  })

  it('不同题量不写死四道：三题题包按实际数量汇总', async () => {
    const pack3 = summaryPack('pack-summary-3')
    pack3.items = pack3.items.filter((item) => item.itemId !== 'item-3')
    getPackMock.mockResolvedValue({
      ...readResponse(pack3),
      submissions: {
        'item-1': summaryReceipt('item-1', 'q-1'),
        'item-2': summaryReceipt('item-2', 'q-2'),
        'item-4': summaryReceipt('item-4', 'q-4', { result: 'unknown', judged: false }),
      },
    })
    renderPane()

    const summary = await screen.findByTestId('practice-summary')
    expect(summary).toHaveTextContent('客观题答对 2 道，简答待自查 1 道')
    expect(summary).toHaveTextContent('共 3 道')
    expect(summary).not.toHaveTextContent('共 4 道')
  })

  it('未提交草稿不算完成，不展示小结', async () => {
    const pack3 = summaryPack('pack-summary-draft')
    pack3.items = pack3.items.filter((item) => item.itemId !== 'item-3')
    getPackMock.mockResolvedValue({
      ...readResponse(pack3),
      submissions: {
        'item-1': summaryReceipt('item-1', 'q-1'),
        'item-2': summaryReceipt('item-2', 'q-2'),
      },
    })
    renderPane()
    const textarea = await screen.findByTestId('practice-answer-text-item-4')
    fireEvent.change(textarea, { target: { value: '还没提交的草稿' } })

    expect(screen.queryByTestId('practice-summary')).toBeNull()
    expect(screen.getByText('进度：2 / 3 题已作答')).toBeInTheDocument()
  })

  it('错误、提示辅助、提示状态未知和未判定可区分，提示标记不重复计入总题数', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(summaryPack('pack-summary-facets')),
      submissions: {
        'item-1': summaryReceipt('item-1', 'q-1', {
          result: 'wrong',
          hintUsed: true,
          hintState: {
            state: 'shown',
            source: 'practice_pack',
            scope: { kind: 'practice_pack_group', groupScoped: true },
          },
          review: { cardId: 'card-1', scheduled: true },
        }),
        'item-2': summaryReceipt('item-2', 'q-2', {
          hintUsed: null,
          hintState: {
            state: 'unknown',
            source: 'practice_pack',
            scope: { kind: 'practice_pack_group', groupScoped: true },
          },
        }),
        'item-3': summaryReceipt('item-3', 'q-3'),
        'item-4': summaryReceipt('item-4', 'q-4', { result: 'unknown', judged: false }),
      },
    })
    renderPane()

    const summary = await screen.findByTestId('practice-summary')
    expect(summary).toHaveTextContent('客观题答对 2 道，待复盘 1 道，简答待自查 1 道')
    expect(summary).toHaveTextContent('共 4 道')
    expect(summary).toHaveTextContent('提示辅助 1 道')
    expect(summary).toHaveTextContent('提示状态未知 1 道')
    expect(summary).toHaveTextContent('已安排复查 1 道')
    expect(summary).toHaveTextContent('不重复计题')
  })

  it('仅有真实排期回执时才显示已安排，不用本地时间伪造', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(summaryPack('pack-summary-no-schedule')),
      submissions: {
        'item-1': summaryReceipt('item-1', 'q-1', {
          result: 'wrong',
          review: null,
        }),
        'item-2': summaryReceipt('item-2', 'q-2', {
          review: { cardId: 'card-2', dueAt: '2026-12-20T00:00:00Z', scheduled: false },
        }),
        'item-3': summaryReceipt('item-3', 'q-3'),
        'item-4': summaryReceipt('item-4', 'q-4', { result: 'unknown', judged: false }),
      },
    })
    renderPane()

    const summary = await screen.findByTestId('practice-summary')
    expect(summary).not.toHaveTextContent(/已安排/)
    expect(summary).not.toHaveTextContent(/已排期/)
  })

  it('有错误可直达首道待复盘题并把键盘焦点放到该题', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(summaryPack('pack-summary-review')),
      submissions: {
        'item-1': summaryReceipt('item-1', 'q-1'),
        'item-2': summaryReceipt('item-2', 'q-2', { result: 'wrong' }),
        'item-3': summaryReceipt('item-3', 'q-3', { result: 'wrong' }),
        'item-4': summaryReceipt('item-4', 'q-4', { result: 'unknown', judged: false }),
      },
    })
    renderPane()
    const summary = await screen.findByTestId('practice-summary')
    fireEvent.click(within(summary).getByRole('button', { name: '复盘首道错题' }))
    expect(screen.getByText('第 2 题：哪种说法更稳妥？').closest('li')).toHaveFocus()
  })

  it('无错误但有未判题时可核对参考要点并定位到该题', async () => {
    getPackMock.mockResolvedValue(completedResponse('pack-summary-check'))
    renderPane()
    const summary = await screen.findByTestId('practice-summary')
    fireEvent.click(within(summary).getByRole('button', { name: '核对参考要点' }))
    expect(
      screen.getByText('第 4 题：用自己的话说明理由。').closest('li'),
    ).toHaveFocus()
  })

  it('全部完成且无待复盘或未判题时可查看笔记或继续学习', async () => {
    const onOpenNote = vi.fn()
    const onContinueLearning = vi.fn()
    getPackMock.mockResolvedValue({
      ...readResponse(twoObjectivePack('pack-summary-clean')),
      submissions: {
        'item-1': summaryReceipt('item-1', 'q-1'),
        'item-2': summaryReceipt('item-2', 'q-2'),
      },
    })
    renderPane(undefined, { onOpenNote, onContinueLearning })

    const summary = await screen.findByTestId('practice-summary')
    fireEvent.click(within(summary).getByRole('button', { name: '查看笔记' }))
    expect(onOpenNote).toHaveBeenCalledTimes(1)
    fireEvent.click(within(summary).getByRole('button', { name: '继续学习' }))
    expect(onContinueLearning).toHaveBeenCalledTimes(1)
    expect(within(summary).getByRole('button', { name: '换一组练习继续' })).toBeEnabled()
  })

  it('刷新已完成题包仍能直接看到小结，读题期间不提前伪造', async () => {
    const completed = completedResponse('pack-summary-refresh')
    const firstRead = deferred<PracticePackReadResponse>()
    getPackMock.mockReturnValueOnce(firstRead.promise)
    const first = renderPane()
    expect(screen.queryByTestId('practice-summary')).toBeNull()
    await act(async () => {
      firstRead.resolve(completed)
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-summary')).toHaveTextContent(
      '客观题答对 3 道，简答待自查 1 道',
    )

    first.unmount()
    paneContentStore.resetForTests()
    const secondRead = deferred<PracticePackReadResponse>()
    getPackMock.mockReturnValueOnce(secondRead.promise)
    renderPane()
    expect(screen.queryByTestId('practice-summary')).toBeNull()
    await act(async () => {
      secondRead.resolve(completed)
      await Promise.resolve()
    })
    expect(await screen.findByTestId('practice-summary')).toHaveTextContent(
      '客观题答对 3 道，简答待自查 1 道',
    )
  })

  it('换组后不携带旧题包统计，新题组未作答时不显示小结', async () => {
    getPackMock.mockResolvedValue(completedResponse('pack-summary-before-switch'))
    const generation = deferred<PracticePackResponse>()
    generatePackMock.mockReturnValueOnce(generation.promise)
    renderPane()
    expect(await screen.findByTestId('practice-summary')).toHaveTextContent(
      '客观题答对 3 道，简答待自查 1 道',
    )

    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))
    const confirm = await screen.findByTestId('practice-regenerate-confirm')
    fireEvent.click(within(confirm).getByRole('button', { name: '继续换组' }))
    await act(async () => {
      generation.resolve(
        generateResponse({
          packId: 'pack-summary-after-switch',
          hint: null,
          items: [
            {
              itemId: 'new-item-1',
              questionId: 'new-q-1',
              kind: 'single_choice',
              prompt: '新题组的第一题',
              options: [
                { key: 'A', label: '新甲' },
                { key: 'B', label: '新乙' },
              ],
            },
          ],
        }),
      )
      await Promise.resolve()
    })

    expect(await screen.findByText('新题组的第一题')).toBeInTheDocument()
    expect(screen.queryByTestId('practice-summary')).toBeNull()
    expect(screen.queryByText(/客观题答对 3 道/)).toBeNull()
    expect(screen.getByText('进度：0 / 1 题已作答')).toBeInTheDocument()
  })

  it('刷新读题失败不沿用旧小结，也不伪造完成', async () => {
    getPackMock.mockResolvedValueOnce(completedResponse('pack-summary-before-failure'))
    const first = renderPane()
    expect(await screen.findByTestId('practice-summary')).toBeInTheDocument()
    first.unmount()
    paneContentStore.resetForTests()

    const failingRead = deferred<PracticePackReadResponse>()
    getPackMock.mockReturnValueOnce(failingRead.promise)
    renderPane()
    expect(screen.queryByTestId('practice-summary')).toBeNull()
    await waitFor(() => expect(getPackMock).toHaveBeenCalledTimes(2))
    await act(async () => {
      failingRead.reject(new Error('network'))
      await Promise.resolve()
    })
    await waitFor(() =>
      expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('idle'),
    )
    expect(screen.queryByTestId('practice-summary')).toBeNull()
    expect(screen.queryByText(/客观题答对/)).toBeNull()
    expect(screen.queryByText(/100%/)).toBeNull()
  })
})


describe('ThreadPracticePackPane 深链焦点与身份守卫（#949）', () => {
  function deepLinkPack(): PracticePack {
    return {
      packId: 'pack-949-focus',
      hint: null,
      items: [
        {
          itemId: 'item-1',
          questionId: 'q-1',
          kind: 'true_false',
          prompt: '第 1 题：深链第一题',
          options: [
            { key: 'A', label: '能' },
            { key: 'B', label: '不能' },
          ],
        },
        {
          itemId: 'item-2',
          questionId: 'q-2',
          kind: 'single_choice',
          prompt: '第 2 题：深链第二题',
          options: [
            { key: 'A', label: '说法甲' },
            { key: 'B', label: '说法乙' },
          ],
        },
      ],
    }
  }

  function deepLinkSubmission(itemId: string) {
    return {
      status: 'applied' as const,
      itemId,
      questionId: `q-${itemId}`,
      unitId: null,
      cardId: null,
      result: 'correct' as const,
      selectedKey: 'A',
      selectedLabel: '说法甲',
      selectedKeys: ['A'],
      selectedLabels: ['说法甲'],
      correctKey: 'A',
      correctLabel: '说法甲',
      correctKeys: ['A'],
      correctLabels: ['说法甲'],
      correctExplanation: '解释。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    }
  }

  it('题包响应身份与当前线程不符时忽略该题包，不展示串线程的进度', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(deepLinkPack()),
      threadId: 'other-thread',
      submissions: { 'item-1': deepLinkSubmission('item-1') },
    })

    renderPane()

    expect(await screen.findByText('尚未生成本节练习题。')).toBeInTheDocument()
    expect(screen.queryByText('第 1 题：深链第一题')).toBeNull()
    expect(paneContentStore.read(THREAD_ID).practice.pack).toBeNull()
  })

  it('深链 itemId 落点题卡获得键盘焦点', async () => {
    getPackMock.mockResolvedValue(readResponse(deepLinkPack()))

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 1, itemId: 'item-2', summary: false }}
          onFocusRequestHandled={vi.fn()}
        />
      </MemoryRouter>,
    )

    const active = await screen.findByTestId('practice-active-item')
    await waitFor(() => expect(active).toHaveFocus())
    expect(active).toHaveTextContent('第 2 题：深链第二题')
  })

  it('深链 summary 落点获得键盘焦点', async () => {
    getPackMock.mockResolvedValue({
      ...readResponse(deepLinkPack()),
      submissions: {
        'item-1': deepLinkSubmission('item-1'),
        'item-2': deepLinkSubmission('item-2'),
      },
    })

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 2, itemId: null, summary: true }}
          onFocusRequestHandled={vi.fn()}
        />
      </MemoryRouter>,
    )

    const summary = await screen.findByTestId('practice-summary')
    await waitFor(() => expect(summary).toHaveFocus())
    expect(summary).toHaveTextContent('共 2 道')
    expect(summary).not.toHaveTextContent(/掌握|100%/)
  })
  it('warm-cache-summary', async () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, deepLinkPack(), {'item-1': deepLinkSubmission('item-1')})
    getPackMock.mockResolvedValue({
      ...readResponse(deepLinkPack()),
      submissions: {
        'item-1': deepLinkSubmission('item-1'),
        'item-2': deepLinkSubmission('item-2'),
      },
    })

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 2, itemId: null, summary: true }}
          onFocusRequestHandled={vi.fn()}
        />
      </MemoryRouter>,
    )

    const summary = await screen.findByTestId('practice-summary')
    await waitFor(() => expect(summary).toHaveFocus())
    expect(summary).toHaveTextContent('共 2 道')
    expect(summary).not.toHaveTextContent(/掌握|100%/)
  })

  function deferredRead() {
    let resolve!: (value: PracticePackReadResponse) => void
    let reject!: (reason?: unknown) => void
    const promise = new Promise<PracticePackReadResponse>((res, rej) => {
      resolve = res
      reject = rej
    })
    return { promise, resolve, reject }
  }

  function twoItemPackV2(): PracticePack {
    return {
      packId: 'pack-949-v2',
      hint: null,
      items: [
        {
          itemId: 'item-a',
          questionId: 'q-a',
          kind: 'true_false',
          prompt: '新包第 A 题',
          options: [
            { key: 'A', label: '甲' },
            { key: 'B', label: '乙' },
          ],
        },
        {
          itemId: 'item-b',
          questionId: 'q-b',
          kind: 'single_choice',
          prompt: '新包第 B 题',
          options: [
            { key: 'A', label: '丙' },
            { key: 'B', label: '丁' },
          ],
        },
      ],
    }
  }

  it('旧缓存部分完成时服务端完成数据到达前不消费，到达后小结只聚焦一次', async () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, deepLinkPack(), {
      'item-1': deepLinkSubmission('item-1'),
    })
    const read = deferredRead()
    getPackMock.mockReturnValue(read.promise)
    const handled = vi.fn()

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 3, itemId: null, summary: true }}
          onFocusRequestHandled={handled}
        />
      </MemoryRouter>,
    )

    expect(await screen.findByText('第 2 题：深链第二题')).toBeInTheDocument()
    expect(screen.queryByTestId('practice-summary')).toBeNull()
    await waitFor(() => expect(getPackMock).toHaveBeenCalledTimes(1))
    // 旧缓存还未等到服务端最新数据：不能把定位请求提前标记为已处理。
    expect(handled).not.toHaveBeenCalled()

    await act(async () => {
      read.resolve({
        ...readResponse(deepLinkPack()),
        submissions: {
          'item-1': deepLinkSubmission('item-1'),
          'item-2': deepLinkSubmission('item-2'),
        },
      })
    })

    const summary = await screen.findByTestId('practice-summary')
    await waitFor(() => expect(summary).toHaveFocus())
    expect(handled).toHaveBeenCalledTimes(1)
    expect(handled).toHaveBeenCalledWith(3)
    expect(getPackMock).toHaveBeenCalledTimes(1)
  })

  it('刷新后缓存已完成题包时 summary 深链仍聚焦小结且只消费一次', async () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, deepLinkPack(), {
      'item-1': deepLinkSubmission('item-1'),
      'item-2': deepLinkSubmission('item-2'),
    })
    getPackMock.mockResolvedValue({
      ...readResponse(deepLinkPack()),
      submissions: {
        'item-1': deepLinkSubmission('item-1'),
        'item-2': deepLinkSubmission('item-2'),
      },
    })
    const handled = vi.fn()

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 4, itemId: null, summary: true }}
          onFocusRequestHandled={handled}
        />
      </MemoryRouter>,
    )

    const summary = await screen.findByTestId('practice-summary')
    await waitFor(() => expect(summary).toHaveFocus())
    expect(handled).toHaveBeenCalledTimes(1)
  })

  it('旧缓存显示完整小结但服务端已换组且未完成时，不提前消费也不聚焦旧小结', async () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, deepLinkPack(), {
      'item-1': deepLinkSubmission('item-1'),
      'item-2': deepLinkSubmission('item-2'),
    })
    const read = deferredRead()
    getPackMock.mockReturnValue(read.promise)
    const handled = vi.fn()

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 5, itemId: null, summary: true }}
          onFocusRequestHandled={handled}
        />
      </MemoryRouter>,
    )

    expect(await screen.findByTestId('practice-summary')).toBeInTheDocument()
    await waitFor(() => expect(getPackMock).toHaveBeenCalledTimes(1))
    expect(handled).not.toHaveBeenCalled()

    await act(async () => {
      read.resolve({
        ...readResponse(twoItemPackV2()),
        submissions: {},
      })
    })

    await waitFor(() => expect(screen.queryByTestId('practice-summary')).toBeNull())
    expect(await screen.findByText('新包第 A 题')).toBeInTheDocument()
    expect(handled).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId('practice-active-item')).not.toHaveFocus()
    expect(getPackMock).toHaveBeenCalledTimes(1)
  })

  it('缓存旧题包换成新题包后按 itemId 定位到新包题目', async () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, deepLinkPack(), {
      'item-1': deepLinkSubmission('item-1'),
    })
    const read = deferredRead()
    getPackMock.mockReturnValue(read.promise)
    const handled = vi.fn()

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 6, itemId: 'item-b', summary: false }}
          onFocusRequestHandled={handled}
        />
      </MemoryRouter>,
    )

    expect(await screen.findByText('第 2 题：深链第二题')).toBeInTheDocument()
    await waitFor(() => expect(getPackMock).toHaveBeenCalledTimes(1))
    expect(handled).not.toHaveBeenCalled()

    await act(async () => {
      read.resolve({
        ...readResponse(twoItemPackV2()),
        submissions: { 'item-a': deepLinkSubmission('item-a') },
      })
    })

    const active = await screen.findByTestId('practice-active-item')
    await waitFor(() => expect(active).toHaveTextContent('新包第 B 题'))
    await waitFor(() => expect(active).toHaveFocus())
    expect(handled).toHaveBeenCalledTimes(1)
    expect(handled).toHaveBeenCalledWith(6)
    expect(getPackMock).toHaveBeenCalledTimes(1)
  })

  it('换组后目标 itemId 不在新题包时终止定位且不落到别的题', async () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, deepLinkPack(), {
      'item-1': deepLinkSubmission('item-1'),
    })
    const read = deferredRead()
    getPackMock.mockReturnValue(read.promise)
    const handled = vi.fn()

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 7, itemId: 'item-2', summary: false }}
          onFocusRequestHandled={handled}
        />
      </MemoryRouter>,
    )

    await waitFor(() => expect(getPackMock).toHaveBeenCalledTimes(1))
    expect(handled).not.toHaveBeenCalled()

    await act(async () => {
      read.resolve({
        ...readResponse(twoItemPackV2()),
        submissions: { 'item-a': deepLinkSubmission('item-a') },
      })
    })

    expect(await screen.findByText('新包第 B 题')).toBeInTheDocument()
    await waitFor(() => expect(handled).toHaveBeenCalledTimes(1))
    expect(handled).toHaveBeenCalledWith(7)
    expect(screen.getByTestId('practice-active-item')).not.toHaveFocus()
    expect(getPackMock).toHaveBeenCalledTimes(1)
  })

  it('读取失败时空题包定位请求明确终止，不重复读取也不聚焦', async () => {
    getPackMock.mockRejectedValue(new Error('network'))
    const handled = vi.fn()

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 8, itemId: null, summary: true }}
          onFocusRequestHandled={handled}
        />
      </MemoryRouter>,
    )

    await waitFor(() => expect(handled).toHaveBeenCalledTimes(1))
    expect(handled).toHaveBeenCalledWith(8)
    expect(getPackMock).toHaveBeenCalledTimes(1)
    expect(screen.queryByTestId('practice-summary')).toBeNull()
    expect(screen.queryByTestId('practice-active-item')).toBeNull()
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('idle')
  })

  it('空题包（idle）时题包定位请求明确终止，不等待也不重复聚焦', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    const handled = vi.fn()

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 9, itemId: 'item-2', summary: false }}
          onFocusRequestHandled={handled}
        />
      </MemoryRouter>,
    )

    await waitFor(() => expect(handled).toHaveBeenCalledTimes(1))
    expect(handled).toHaveBeenCalledWith(9)
    expect(getPackMock).toHaveBeenCalledTimes(1)
    expect(screen.queryByTestId('practice-active-item')).toBeNull()
  })

  it('新数据到达前用户已手动跳题时不抢回焦点', async () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, deepLinkPack(), {
      'item-1': deepLinkSubmission('item-1'),
    })
    const read = deferredRead()
    getPackMock.mockReturnValue(read.promise)
    const handled = vi.fn()

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId={THREAD_ID}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
          focusRequest={{ id: 10, itemId: null, summary: true }}
          onFocusRequestHandled={handled}
        />
      </MemoryRouter>,
    )

    await waitFor(() => expect(getPackMock).toHaveBeenCalledTimes(1))
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    const active = screen.getByTestId('practice-active-item')
    expect(active).toHaveTextContent('第 2 题：深链第二题')
    expect(active).toHaveFocus()

    await act(async () => {
      read.resolve({
        ...readResponse(deepLinkPack()),
        submissions: {
          'item-1': deepLinkSubmission('item-1'),
          'item-2': deepLinkSubmission('item-2'),
        },
      })
    })

    const summary = await screen.findByTestId('practice-summary')
    await waitFor(() => expect(handled).toHaveBeenCalledTimes(1))
    expect(summary).not.toHaveFocus()
    expect(screen.getByTestId('practice-active-item')).toHaveFocus()
    expect(getPackMock).toHaveBeenCalledTimes(1)
  })
})

describe('ThreadPracticePackPane 高度填充布局（#1016）', () => {
  function shortAnswerPack(prompt = '用自己的话说明因果链为什么不能颠倒。'): PracticePack {
    return {
      packId: 'pack-height-sa',
      hint: null,
      items: [
        {
          itemId: 'item-sa',
          questionId: 'q-sa',
          kind: 'short_answer',
          prompt,
          options: [],
        },
      ],
    }
  }

  function choicePack(): PracticePack {
    return {
      packId: 'pack-height-choice',
      hint: null,
      items: [
        {
          itemId: 'item-mc',
          questionId: 'q-mc',
          kind: 'multiple_choice',
          prompt: '图 3 里哪些关系有原文依据？',
          options: [
            { key: 'A', label: '甲先于乙' },
            { key: 'B', label: '乙影响甲' },
          ],
        },
      ],
    }
  }

  it('简答题：纵向弹性链把剩余高度交给题卡，输入区随卡增高且提交仍在卡内', async () => {
    getPackMock.mockResolvedValue(readResponse(shortAnswerPack()))
    renderPane()

    const textarea = await screen.findByTestId('practice-answer-text-item-sa')
    const pane = screen.getByTestId('practice-pack-pane')
    const body = screen.getByTestId('practice-pack-body')
    const list = screen.getByTestId('practice-item-list')
    const active = screen.getByTestId('practice-active-item')
    const answerArea = screen.getByTestId('practice-short-answer')

    for (const node of [pane, body, list, active, answerArea]) {
      expect(node).toHaveClass('flex', 'flex-col')
    }
    for (const node of [pane, body, list, active, answerArea]) {
      expect(node.className).toMatch(/\bflex-1\b/)
    }
    expect(textarea).toHaveAttribute('rows', '4')
    expect(textarea.className).toMatch(/\bflex-1\b/)
    expect(textarea).toHaveClass('min-h-24')
    expect(active).toContainElement(textarea)
    expect(active.className).not.toMatch(/\boverflow-hidden\b|\bmax-h-/)

    const submit = within(active).getByRole('button', { name: '提交答案' })
    expect(submit).toBeDisabled()
    fireEvent.change(textarea, { target: { value: '因果顺序由原文给出。' } })
    expect(submit).toBeEnabled()
    expect(within(active).getByTestId('practice-answer-text-item-sa')).toHaveValue(
      '因果顺序由原文给出。',
    )
  })

  it('选择题：选项保持从上排列的网格，题卡本身吸收剩余高度且不裁切长题面', async () => {
    const longPrompt = '图 3 里哪些关系有原文依据？'.repeat(40)
    getPackMock.mockResolvedValue(
      readResponse({
        ...choicePack(),
        items: [{ ...choicePack().items[0], prompt: longPrompt }],
      }),
    )
    renderPane()

    const optionA = await screen.findByRole('button', { name: /甲先于乙/ })
    const active = screen.getByTestId('practice-active-item')
    const optionsGrid = optionA.parentElement

    expect(active).toHaveClass('flex', 'flex-col')
    expect(active.className).toMatch(/\bflex-1\b/)
    expect(active).toContainElement(optionA)
    expect(within(active).getByText(longPrompt)).toBeInTheDocument()
    expect(active.className).not.toMatch(/\boverflow-hidden\b|\bmax-h-|\bline-clamp-/)
    expect(optionsGrid).not.toBeNull()
    expect(optionsGrid?.className).toContain('grid')
    expect(optionsGrid?.className).toContain('sm:grid-cols-2')
    expect(optionsGrid?.className).not.toMatch(/\bflex-1\b/)
  })

  it('作答后判定区与长题面一起撑开题卡，不隐藏或裁切内容', async () => {
    const longPrompt = '请说明这一章里因果链的推导前提。'.repeat(20)
    getPackMock.mockResolvedValue(readResponse(shortAnswerPack(longPrompt)))
    submitItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item-sa',
      questionId: 'q-sa',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'unknown',
      selectedKey: '',
      selectedLabel: '',
      selectedKeys: [],
      selectedLabels: [],
      correctKey: '',
      correctLabel: '因为前提先成立。',
      correctKeys: [],
      correctLabels: [],
      correctExplanation: '因为前提先成立，结论才成立。',
      answerText: '前提先成立',
      expectedAnswer: '因为前提先成立。',
      judged: false,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    })
    renderPane()

    const textarea = await screen.findByTestId('practice-answer-text-item-sa')
    fireEvent.change(textarea, { target: { value: '前提先成立' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    const verdictBanner = await screen.findByTestId('practice-verdict-banner')
    const active = screen.getByTestId('practice-active-item')
    expect(active).toContainElement(verdictBanner)
    expect(within(active).getByText(longPrompt)).toBeInTheDocument()
    expect(verdictBanner).toHaveTextContent('因为前提先成立，结论才成立。')
    expect(active.className).not.toMatch(/\boverflow-hidden\b|\bmax-h-|\boverflow-y-auto\b/)
  })
})

describe('ThreadPracticePackPane 资料状态与自由课题提示（#1060）', () => {
  it('sourceState 为 none 时展示非强制绑定提示且不阻塞生成入口', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    const onBindMaterial = vi.fn()
    renderPane(undefined, {
      sourceState: { status: 'none', source: null, detail: null },
      onBindMaterial,
    })

    const hint = await screen.findByTestId('practice-free-topic-hint')
    expect(hint).toHaveTextContent('无资料也可继续生成练习、作答与记笔记')
    expect(screen.getByRole('button', { name: '生成本节练习' })).toBeEnabled()

    const bindBtn = within(hint).getByRole('button', { name: '去绑定资料' })
    expect(bindBtn.className).not.toContain('bg-[var(--primary)]')
    fireEvent.click(bindBtn)
    expect(onBindMaterial).toHaveBeenCalledOnce()
  })

  it('sourceState 为 missing 时不误导展示查看原文对照，给出失效原因与重新绑定入口', async () => {
    getPackMock.mockResolvedValue(readResponse(null))
    const onBindMaterial = vi.fn()
    renderPane(undefined, {
      modelBlockedReason: 'no_credential',
      hasMaterial: true,
      onOpenSource: vi.fn(),
      sourceState: {
        status: 'missing',
        source: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        detail: 'document_not_found',
      },
      onBindMaterial,
    })

    const invalid = await screen.findByTestId('practice-source-invalid')
    expect(invalid).toHaveTextContent('关联资料已缺失')
    expect(screen.queryByRole('button', { name: '查看原文对照' })).not.toBeInTheDocument()

    fireEvent.click(within(invalid).getByRole('button', { name: '重新绑定资料' }))
    expect(onBindMaterial).toHaveBeenCalledOnce()
  })
})

describe('ThreadPracticePackPane 中央工作台防剧透上下文默认同步（#1069）', () => {
  it('未配置任何开关时也把未作答题目以剥离题干的形式同步给中央工作台', async () => {
    threadWorkbenchBridge.resetForTests()
    getPackMock.mockResolvedValue(readResponse(pack()))
    renderPane()

    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()
    await waitFor(() => {
      expect(
        threadWorkbenchBridge.getCentralWorkbench(THREAD_ID)?.practiceItem?.itemId,
      ).toBe('item-1')
    })
    const central = threadWorkbenchBridge.getCentralWorkbench(THREAD_ID)
    expect(central?.tab).toBe('challenge')
    expect(central?.practiceItem?.prompt).toBeNull()
    expect(central?.practiceItem?.visibleOptions).toEqual([])
    expect(central?.practiceItem?.attemptCount).toBe(0)
  })
})

describe('ThreadPracticePackPane 教练直接讲默认放行（#1072）', () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    threadWorkbenchBridge.resetForTests()
    revealMock.mockResolvedValue({
      status: 'applied',
      threadId: THREAD_ID,
      itemId: 'item-1',
      packId: 'pack-1',
      observationId: 'observation-1',
      tag: 'coach_revealed_needs_review',
      tagLabel: '教练已讲 · 需回看',
      independentMastery: false,
    })
  })

  it('未配置任何开关时也显示入口，点击后挂出需回看标签并把完整题干与选项放行给教练', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    renderPane()

    const button = await screen.findByTestId('practice-ask-coach-reveal')
    expect(button).toHaveTextContent('不会，请教练直接讲（记为需回看）')
    expect(screen.queryByTestId('practice-needs-review-tag')).not.toBeInTheDocument()

    fireEvent.click(button)

    expect(await screen.findByTestId('practice-needs-review-tag')).toHaveTextContent(
      '教练已讲 · 需回看',
    )
    await waitFor(() => {
      expect(revealMock).toHaveBeenCalledTimes(1)
    })
    expect(revealMock).toHaveBeenCalledWith(THREAD_ID, 'item-1', expect.any(String))
    const central = threadWorkbenchBridge.getCentralWorkbench(THREAD_ID)
    expect(central?.practiceItem?.revealRequested).toBe(true)
    expect(central?.practiceItem?.hintViewed).toBe(true)
    expect(central?.practiceItem?.prompt).toBe('相关性能否直接推出因果？')
    expect(central?.practiceItem?.visibleOptions).toEqual([
      { key: 'A', label: '能' },
      { key: 'B', label: '不能' },
    ])
  })

  it('重复点击同一题的入口时复用同一个幂等键，不产生第二条观测请求标识', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    renderPane()

    const button = await screen.findByTestId('practice-ask-coach-reveal')
    fireEvent.click(button)
    await waitFor(() => {
      expect(revealMock).toHaveBeenCalledTimes(1)
    })
    fireEvent.click(screen.getByTestId('practice-ask-coach-reveal'))
    await waitFor(() => {
      expect(revealMock).toHaveBeenCalledTimes(2)
    })
    expect(revealMock.mock.calls[0][2]).toBe(revealMock.mock.calls[1][2])
  })

  it('已请求过的题在重新挂载后仍保留需回看标签', async () => {
    getPackMock.mockResolvedValue(readResponse(pack()))
    const first = renderPane()

    fireEvent.click(await screen.findByTestId('practice-ask-coach-reveal'))
    expect(await screen.findByTestId('practice-needs-review-tag')).toBeInTheDocument()
    first.unmount()

    renderPane()

    expect(await screen.findByTestId('practice-needs-review-tag')).toHaveTextContent(
      '教练已讲 · 需回看',
    )
  })
})

describe('ThreadPracticePackPane 服务端派生的需回看状态（#1075）', () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    threadWorkbenchBridge.resetForTests()
  })

  it('清空 sessionStorage 后仍按服务端 coachRevealed 显示标签并放行 revealRequested', async () => {
    const serverRevealed = pack()
    serverRevealed.items = [
      {
        ...serverRevealed.items[0],
        needsReview: true,
        coachRevealed: true,
        lastRevealedAt: '2026-01-01T00:00:00+00:00',
      },
    ]
    getPackMock.mockResolvedValue(readResponse(serverRevealed))
    renderPane()

    expect(await screen.findByTestId('practice-needs-review-tag')).toHaveTextContent(
      '教练已讲 · 需回看',
    )
    await waitFor(() => {
      const central = threadWorkbenchBridge.getCentralWorkbench(THREAD_ID)
      expect(central?.practiceItem?.revealRequested).toBe(true)
      expect(central?.practiceItem?.hintViewed).toBe(true)
      expect(central?.practiceItem?.prompt).toBe('相关性能否直接推出因果？')
    })
  })

  it('服务端未暴露的题不显示标签、不放行 revealRequested', async () => {
    const serverPack = pack()
    serverPack.items = [
      {
        ...serverPack.items[0],
        needsReview: false,
        coachRevealed: false,
        lastRevealedAt: null,
      },
    ]
    getPackMock.mockResolvedValue(readResponse(serverPack))
    renderPane()

    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()
    await waitFor(() => {
      expect(
        threadWorkbenchBridge.getCentralWorkbench(THREAD_ID)?.practiceItem?.itemId,
      ).toBe('item-1')
    })
    expect(screen.queryByTestId('practice-needs-review-tag')).not.toBeInTheDocument()
    const central = threadWorkbenchBridge.getCentralWorkbench(THREAD_ID)
    expect(central?.practiceItem?.revealRequested).toBe(false)
    expect(central?.practiceItem?.hintViewed).toBe(false)
    expect(central?.practiceItem?.prompt).toBeNull()
  })

  it('查看提示时按题包稳定幂等键落库，失败不阻塞界面', async () => {
    getPackMock.mockResolvedValue(readResponse(twoItemPack('先想清楚因果方向')))
    hintExposureMock.mockRejectedValueOnce(new Error('network down'))
    renderPane()

    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '查看提示' }))
    expect(screen.getByText('提示：先想清楚因果方向')).toBeInTheDocument()
    expect(hintExposureMock).toHaveBeenCalledTimes(1)
    const firstKey = hintExposureMock.mock.calls[0][1]
    expect(hintExposureMock.mock.calls[0][0]).toBe(THREAD_ID)
    expect(firstKey).toContain(THREAD_ID)
    expect(firstKey).toContain('pack-2')

    fireEvent.click(screen.getByRole('button', { name: '收起提示' }))
    expect(hintExposureMock).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: '查看提示' }))
    expect(screen.getByText('提示：先想清楚因果方向')).toBeInTheDocument()
    expect(hintExposureMock).toHaveBeenCalledTimes(2)
    expect(hintExposureMock.mock.calls[1][1]).toBe(firstKey)
  })

  it('切换到未经服务端暴露的新题组后不再显示上一组的需回看标签', async () => {
    const revealedPack = pack('旧题组题干', 'pack-1')
    revealedPack.items = [
      {
        ...revealedPack.items[0],
        needsReview: true,
        coachRevealed: true,
        lastRevealedAt: '2026-01-01T00:00:00+00:00',
      },
    ]
    getPackMock.mockResolvedValueOnce(readResponse(revealedPack))
    generatePackMock.mockResolvedValue(
      generateResponse(pack('新题组题干', 'pack-2')),
    )
    renderPane()

    expect(await screen.findByTestId('practice-needs-review-tag')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '换一组练习' }))

    expect(await screen.findByText('新题组题干')).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.queryByTestId('practice-needs-review-tag')).not.toBeInTheDocument()
    })
  })
})

describe('ThreadPracticePackPane 独立复测变体（#1078）', () => {
  function serverRevealedPack(): PracticePack {
    const next = pack()
    next.items = [
      {
        ...next.items[0],
        needsReview: true,
        coachRevealed: true,
        lastRevealedAt: '2026-01-01T00:00:00+00:00',
      },
    ]
    return next
  }

  function retestVariantResult(): PracticePackRetestVariantResult {
    return {
      status: 'applied',
      threadId: THREAD_ID,
      sourcePackId: 'pack-1',
      sourceItemId: 'item-1',
      sourceQuestionId: 'q-1',
      variantId: 'retest-variant-1',
      itemId: 'retest-variant-1-item-1',
      questionId: 'retest-variant-1-q-1',
      generatedAt: '2026-01-02T00:00:00+00:00',
      idempotencyKey: 'retest-variant-key',
      variant: {
        itemId: 'retest-variant-1-item-1',
        questionId: 'retest-variant-1-q-1',
        kind: 'single_choice',
        prompt: '换成不同场景后的独立复测题。',
        options: [
          { key: 'A', label: '甲因导致乙果' },
          { key: 'B', label: '乙因导致甲果' },
        ],
      },
    }
  }

  beforeEach(() => {
    window.sessionStorage.clear()
    threadWorkbenchBridge.resetForTests()
  })

  it('需回看题卡渲染重新独立测一次按钮，普通题卡不渲染', async () => {
    getPackMock.mockResolvedValue(readResponse(serverRevealedPack()))
    renderPane()
    expect(await screen.findByTestId('practice-retest-variant-button')).toHaveTextContent(
      '重新独立测一次',
    )

    getPackMock.mockResolvedValue(readResponse(pack()))
    paneContentStore.resetForTests()
    renderPane()
    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()
    expect(screen.queryByTestId('practice-retest-variant-button')).not.toBeInTheDocument()
  })

  it('点击后展示变体题干与选项并聚焦，0 次尝试前中央工作台不泄露题干', async () => {
    getPackMock.mockResolvedValue(readResponse(serverRevealedPack()))
    retestVariantMock.mockResolvedValue(retestVariantResult())
    renderPane()

    fireEvent.click(await screen.findByTestId('practice-retest-variant-button'))

    const variantCard = await screen.findByTestId('practice-retest-variant')
    expect(variantCard).toHaveTextContent('换成不同场景后的独立复测题。')
    expect(variantCard).toHaveTextContent('甲因导致乙果')
    expect(variantCard).toHaveTextContent('乙因导致甲果')
    expect(retestVariantMock).toHaveBeenCalledWith(THREAD_ID, 'item-1', expect.any(String))
    const key = retestVariantMock.mock.calls[0][2]
    expect(key).toContain(THREAD_ID)
    expect(key).toContain('item-1')
    await waitFor(() => {
      expect(document.activeElement).toBe(variantCard)
    })
    await waitFor(() => {
      const central = threadWorkbenchBridge.getCentralWorkbench(THREAD_ID)
      expect(central?.practiceItem?.itemId).toBe('retest-variant-1-item-1')
      expect(central?.practiceItem?.kind).toBe('single_choice')
      expect(central?.practiceItem?.prompt).toBeNull()
      expect(central?.practiceItem?.visibleOptions).toEqual([])
      expect(central?.practiceItem?.attemptCount).toBe(0)
      expect(central?.practiceItem?.revealRequested).toBe(false)
      expect(central?.practiceItem?.hintViewed).toBe(false)
    })
  })

  it('重复点击同一题的重新独立测一次复用同一幂等键', async () => {
    getPackMock.mockResolvedValue(readResponse(serverRevealedPack()))
    retestVariantMock.mockResolvedValue(retestVariantResult())
    renderPane()

    const button = await screen.findByTestId('practice-retest-variant-button')
    fireEvent.click(button)
    expect(await screen.findByTestId('practice-retest-variant')).toBeInTheDocument()
    fireEvent.click(button)
    await waitFor(() => {
      expect(retestVariantMock).toHaveBeenCalledTimes(2)
    })
    expect(retestVariantMock.mock.calls[1][2]).toBe(retestVariantMock.mock.calls[0][2])
  })

  it('无可用模型时显示明确错误且不替换为原题重做', async () => {
    getPackMock.mockResolvedValue(readResponse(serverRevealedPack()))
    retestVariantMock.mockRejectedValue(
      new StudyThreadApiError(
        '还没有可用的模型。',
        'MODEL_NOT_CONFIGURED',
        503,
        { reason: 'no_credential' },
      ),
    )
    renderPane()

    fireEvent.click(await screen.findByTestId('practice-retest-variant-button'))

    const error = await screen.findByTestId('practice-retest-error')
    expect(error).toHaveTextContent('还没有可用的模型。')
    expect(screen.queryByTestId('practice-retest-variant')).not.toBeInTheDocument()
    expect(screen.getByTestId('practice-active-item')).toHaveTextContent(
      '相关性能否直接推出因果？',
    )
    expect(generatePackMock).not.toHaveBeenCalled()
    await waitFor(() => {
      expect(
        threadWorkbenchBridge.getCentralWorkbench(THREAD_ID)?.practiceItem?.itemId,
      ).toBe('item-1')
    })
  })
})

describe('ThreadPracticePackPane 独立复测变体作答与核销（#1079）', () => {
  function serverRevealedPack(hint: string | null = null): PracticePack {
    const next = pack()
    next.hint = hint
    next.items = [
      {
        ...next.items[0],
        needsReview: true,
        coachRevealed: true,
        lastRevealedAt: '2026-01-01T00:00:00+00:00',
      },
    ]
    return next
  }

  function retestVariantResult(
    kind: 'single_choice' | 'short_answer' = 'single_choice',
  ): PracticePackRetestVariantResult {
    return {
      status: 'applied',
      threadId: THREAD_ID,
      sourcePackId: 'pack-1',
      sourceItemId: 'item-1',
      sourceQuestionId: 'q-1',
      variantId: 'retest-variant-1',
      itemId: 'retest-variant-1-item-1',
      questionId: 'retest-variant-1-q-1',
      generatedAt: '2026-01-02T00:00:00+00:00',
      idempotencyKey: 'retest-variant-key',
      variant:
        kind === 'short_answer'
          ? {
              itemId: 'retest-variant-1-item-1',
              questionId: 'retest-variant-1-q-1',
              kind: 'short_answer',
              prompt: '用一句话说明温度与反应速率的关系。',
              options: [],
            }
          : {
              itemId: 'retest-variant-1-item-1',
              questionId: 'retest-variant-1-q-1',
              kind: 'single_choice',
              prompt: '换成不同场景后的独立复测题。',
              options: [
                { key: 'A', label: '甲因导致乙果' },
                { key: 'B', label: '乙因导致甲果' },
              ],
            },
    }
  }

  function variantVerdict(
    overrides: Partial<SubmitPracticePackRetestVariantResult> = {},
  ): SubmitPracticePackRetestVariantResult {
    return {
      status: 'applied',
      threadId: THREAD_ID,
      sourceItemId: 'item-1',
      variantId: 'retest-variant-1',
      itemId: 'retest-variant-1-item-1',
      questionId: 'retest-variant-1-q-1',
      unitId: null,
      cardId: null,
      result: 'correct',
      selectedKey: 'A',
      selectedKeys: ['A'],
      selectedLabel: '甲因导致乙果',
      correctKey: 'A',
      correctKeys: ['A'],
      correctLabel: '甲因导致乙果',
      correctExplanation: '温度升高通常加快反应。',
      judged: true,
      hintUsed: false,
      firstAttempt: true,
      unaided: true,
      reviewState: 'cleared_independently',
      needsReview: false,
      coachRevealed: false,
      lastRevealedAt: '2026-01-01T00:00:00+00:00',
      wrongOrHint: false,
      observationId: 'obs-variant-1',
      attemptId: 'attempt-variant-1',
      review: null,
      ...overrides,
    }
  }

  beforeEach(() => {
    window.sessionStorage.clear()
    threadWorkbenchBridge.resetForTests()
  })

  it('首次无提示答对后清除需回看标签且不被 sessionStorage 残留标回', async () => {
    const revealed = serverRevealedPack()
    window.sessionStorage.setItem(
      'zhifan.practice-coach-reveals',
      JSON.stringify({ 'id:pack-1:item-1': true }),
    )
    getPackMock.mockResolvedValue(readResponse(revealed))
    retestVariantMock.mockResolvedValue(retestVariantResult())
    submitRetestVariantMock.mockResolvedValue(variantVerdict())
    renderPane()

    fireEvent.click(await screen.findByTestId('practice-retest-variant-button'))
    const variantCard = await screen.findByTestId('practice-retest-variant')
    const option = within(variantCard).getByTestId('practice-retest-option-A')
    expect(option.tagName).toBe('BUTTON')
    fireEvent.click(option)

    expect(await within(variantCard).findByTestId('practice-retest-verdict')).toHaveTextContent(
      '回答正确',
    )
    expect(submitRetestVariantMock).toHaveBeenCalledWith(
      THREAD_ID,
      'item-1',
      'retest-variant-1',
      expect.objectContaining({
        selectedKeys: ['A'],
        hintUsed: false,
        idempotencyKey: expect.any(String),
      }),
    )
    await waitFor(() => {
      expect(screen.queryByTestId('practice-needs-review-tag')).not.toBeInTheDocument()
    })
    expect(screen.queryByTestId('practice-retest-variant-button')).not.toBeInTheDocument()
    expect(window.sessionStorage.getItem('zhifan.practice-coach-reveals')).toContain(
      'id:pack-1:item-1',
    )
    expect(
      paneContentStore.read(THREAD_ID).practice.pack?.items[0].needsReview,
    ).toBe(false)
    expect(
      paneContentStore.read(THREAD_ID).practice.pack?.items[0].coachRevealed,
    ).toBe(false)
  })

  it('变体答错保持需回看标签并展示判题结果', async () => {
    getPackMock.mockResolvedValue(readResponse(serverRevealedPack()))
    retestVariantMock.mockResolvedValue(retestVariantResult())
    submitRetestVariantMock.mockResolvedValue(
      variantVerdict({
        result: 'wrong',
        selectedKey: 'B',
        selectedKeys: ['B'],
        selectedLabel: '乙因导致甲果',
        correctKey: 'A',
        correctKeys: ['A'],
        correctLabel: '甲因导致乙果',
        firstAttempt: true,
        unaided: true,
        reviewState: 'needs_review',
        needsReview: true,
        coachRevealed: true,
        lastRevealedAt: '2026-01-02T00:00:00+00:00',
        wrongOrHint: true,
      }),
    )
    renderPane()

    fireEvent.click(await screen.findByTestId('practice-retest-variant-button'))
    const variantCard = await screen.findByTestId('practice-retest-variant')
    fireEvent.click(within(variantCard).getByTestId('practice-retest-option-B'))

    expect(await within(variantCard).findByTestId('practice-retest-verdict')).toHaveTextContent(
      '参考答案：甲因导致乙果',
    )
    expect(screen.getByTestId('practice-needs-review-tag')).toBeInTheDocument()
    expect(screen.getByTestId('practice-retest-variant-button')).toBeInTheDocument()
  })

  it('查看提示后提交变体按用提示记录并保留标签', async () => {
    getPackMock.mockResolvedValue(readResponse(serverRevealedPack('先想清楚因果方向')))
    retestVariantMock.mockResolvedValue(retestVariantResult())
    submitRetestVariantMock.mockResolvedValue(
      variantVerdict({
        hintUsed: true,
        unaided: false,
        reviewState: 'needs_review',
        needsReview: true,
        coachRevealed: true,
        lastRevealedAt: '2026-01-02T00:00:00+00:00',
      }),
    )
    renderPane()

    fireEvent.click(await screen.findByRole('button', { name: '查看提示' }))
    fireEvent.click(await screen.findByTestId('practice-retest-variant-button'))
    const variantCard = await screen.findByTestId('practice-retest-variant')
    fireEvent.click(within(variantCard).getByTestId('practice-retest-option-A'))

    expect(await within(variantCard).findByTestId('practice-retest-verdict')).toBeInTheDocument()
    expect(submitRetestVariantMock).toHaveBeenCalledWith(
      THREAD_ID,
      'item-1',
      'retest-variant-1',
      expect.objectContaining({ hintUsed: true }),
    )
    expect(screen.getByTestId('practice-needs-review-tag')).toBeInTheDocument()
  })

  it('服务端已核销时不被 sessionStorage 旧记录重新标回', async () => {
    const clearedPack = pack()
    clearedPack.items = [
      {
        ...clearedPack.items[0],
        needsReview: false,
        coachRevealed: false,
        lastRevealedAt: '2026-01-01T00:00:00+00:00',
      },
    ]
    window.sessionStorage.setItem(
      'zhifan.practice-coach-reveals',
      JSON.stringify({ 'id:pack-1:item-1': true }),
    )
    getPackMock.mockResolvedValue(readResponse(clearedPack))
    renderPane()

    expect(await screen.findByText('相关性能否直接推出因果？')).toBeInTheDocument()
    expect(screen.queryByTestId('practice-needs-review-tag')).not.toBeInTheDocument()
    expect(screen.queryByTestId('practice-retest-variant-button')).not.toBeInTheDocument()
  })

  it('简答变体提供文本作答并提交', async () => {
    getPackMock.mockResolvedValue(readResponse(serverRevealedPack()))
    retestVariantMock.mockResolvedValue(retestVariantResult('short_answer'))
    submitRetestVariantMock.mockResolvedValue(
      variantVerdict({
        result: 'unknown',
        judged: false,
        selectedKey: '',
        selectedKeys: [],
        selectedLabel: '',
        correctKey: '温度升高通常加快反应。',
        correctKeys: [],
        correctLabel: '温度升高通常加快反应。',
        correctExplanation: '温度升高通常加快反应。',
        reviewState: 'needs_review',
        needsReview: true,
        coachRevealed: true,
      }),
    )
    renderPane()

    fireEvent.click(await screen.findByTestId('practice-retest-variant-button'))
    const variantCard = await screen.findByTestId('practice-retest-variant')
    const input = within(variantCard).getByTestId('practice-retest-text-input')
    fireEvent.change(input, { target: { value: '温度升高通常加快反应。' } })
    fireEvent.click(within(variantCard).getByRole('button', { name: '提交答案' }))

    expect(await within(variantCard).findByTestId('practice-retest-verdict')).toBeInTheDocument()
    expect(submitRetestVariantMock).toHaveBeenCalledWith(
      THREAD_ID,
      'item-1',
      'retest-variant-1',
      expect.objectContaining({ text: '温度升高通常加快反应。' }),
    )
  })
})
