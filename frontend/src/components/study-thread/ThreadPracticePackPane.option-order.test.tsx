import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import {
  getPracticePack,
  submitPracticePackItem,
  type PracticePack,
  type PracticePackReadResponse,
} from '@/lib/clients/study-threads'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'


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
  }
})

const getPackMock = vi.mocked(getPracticePack)
const submitItemMock = vi.mocked(submitPracticePackItem)

const THREAD_ID = 'thread-option-order'

/**
 * 三道单选题：载荷顺序是 甲/乙/丙（key A/B/C）。#782 要求显示顺序不能透露
 * 「正确答案总在第几项」，所以面板按 `itemId` + key 稳定打乱后再渲染；这个
 * fixture 的稳定顺序是 乙(key B)、丙(key C)、甲(key A)。
 */
function causalPack(): PracticePack {
  return {
    packId: 'pack-causal',
    hint: null,
    items: [
      {
        itemId: 'item-causal',
        questionId: 'q-causal',
        kind: 'single_choice',
        prompt: '图 3 的箭头指向哪一边？',
        options: [
          { key: 'A', label: '甲先于乙' },
          { key: 'B', label: '乙先于甲' },
          { key: 'C', label: '两者同时发生' },
        ],
      },
    ],
  }
}

function readResponse(pack: PracticePack): PracticePackReadResponse {
  return {
    threadId: THREAD_ID,
    unitId: null,
    status: 'ready',
    pack,
    submissions: {},
  }
}

function submittedReceipt(key: string, label: string) {
  return {
    status: 'applied',
    itemId: 'item-causal',
    questionId: 'q-causal',
    unitId: null,
    cardId: null,
    result: 'correct',
    selectedKey: key,
    selectedLabel: label,
    correctKey: key,
    correctLabel: label,
    correctExplanation: '图中箭头从甲指向乙。',
    hintUsed: false,
    wrongOrHint: false,
    review: null,
  }
}

function renderPane() {
  return render(
    <MemoryRouter>
      <ThreadPracticePackPane
        threadId={THREAD_ID}
        checkpoints={[]}
        onAppendToNote={vi.fn()}
      />
    </MemoryRouter>,
  )
}

function renderedOptionLabels(): string[] {
  return screen
    .getAllByRole('button')
    .map((button) => button.textContent ?? '')
    .filter((text) => text.startsWith('A.') || text.startsWith('B.') || text.startsWith('C.'))
}

beforeEach(() => {
  paneContentStore.resetForTests()
  getPackMock.mockReset()
  submitItemMock.mockReset()
  getPackMock.mockResolvedValue(readResponse(causalPack()))
})

describe('题包选项顺序（#782）', () => {
  it('显示顺序与载荷顺序不同，字母按显示位置递增', async () => {
    renderPane()

    await waitFor(() => expect(renderedOptionLabels()).toHaveLength(3))
    // Payload order is 甲/乙/丙; the stable display order is 乙/丙/甲, so the
    // position of the correct answer is not the model's ordering.
    expect(renderedOptionLabels()).toEqual([
      'A.乙先于甲',
      'B.两者同时发生',
      'C.甲先于乙',
    ])
  })

  it('提交的是选项自己的 key，不是显示位置', async () => {
    submitItemMock.mockResolvedValue(submittedReceipt('A', '甲先于乙'))
    renderPane()

    const correctOption = await screen.findByRole('button', { name: /甲先于乙/ })
    // 甲先于乙 is key A but the third *displayed* option.
    expect(correctOption.textContent).toContain('C.')
    fireEvent.click(correctOption)

    await waitFor(() =>
      expect(submitItemMock).toHaveBeenCalledWith(
        THREAD_ID,
        'item-causal',
        expect.objectContaining({ selectedKeys: ['A'] }),
      ),
    )
  })

  it('重新挂载后同一题包的显示顺序不变', async () => {
    const first = renderPane()
    await waitFor(() => expect(renderedOptionLabels()).toHaveLength(3))
    const order = renderedOptionLabels()
    first.unmount()

    renderPane()
    await waitFor(() => expect(renderedOptionLabels()).toHaveLength(3))
    expect(renderedOptionLabels()).toEqual(order)
  })
})
