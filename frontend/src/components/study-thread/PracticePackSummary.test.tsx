import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { PracticePackSummary } from '@/components/study-thread/PracticePackSummary'
import type {
  PracticePack,
  SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'

function objectiveItem(itemId: string, kind: 'true_false' | 'single_choice' | 'multiple_choice') {
  return {
    itemId,
    questionId: `q-${itemId}`,
    kind,
    prompt: `题目 ${itemId}`,
    options: [
      { key: 'A', label: '选项甲' },
      { key: 'B', label: '选项乙' },
    ],
  }
}

function shortItem(itemId: string) {
  return {
    itemId,
    questionId: `q-${itemId}`,
    kind: 'short_answer' as const,
    prompt: `简答 ${itemId}`,
    options: [],
  }
}

function packOf(items: PracticePack['items']): PracticePack {
  return { packId: 'pack-summary-test', hint: null, items }
}

function resultOf(
  itemId: string,
  options: {
    result?: 'correct' | 'wrong' | 'unknown'
    judged?: boolean
    hintUsed?: boolean | null
    hintState?: 'shown' | 'not_recorded' | 'unknown'
    scheduled?: boolean
    dueAt?: string | null
  } = {},
): SubmitPracticePackItemResult {
  const result = options.result ?? 'correct'
  const judged = options.judged ?? result !== 'unknown'
  const hintUsed = options.hintUsed === undefined ? false : options.hintUsed
  const hintState = options.hintState
    ? {
        state: options.hintState,
        source: 'practice_pack',
        scope: { kind: 'practice_pack_group', groupScoped: true },
      }
    : undefined
  return {
    status: 'applied',
    itemId,
    questionId: `q-${itemId}`,
    unitId: 'unit-1',
    cardId: null,
    result,
    selectedKey: 'A',
    selectedLabel: '选项甲',
    selectedKeys: ['A'],
    selectedLabels: ['选项甲'],
    correctKey: 'B',
    correctLabel: '选项乙',
    correctKeys: ['B'],
    correctLabels: ['选项乙'],
    correctExplanation: '解释',
    answerText: judged ? '' : '我的简答',
    expectedAnswer: judged ? '' : '参考要点',
    judged,
    hintUsed,
    ...(hintState ? { hintState } : {}),
    wrongOrHint: result === 'wrong' || hintUsed === true,
    review:
      options.scheduled === undefined
        ? null
        : {
            cardId: options.scheduled ? 'card-1' : null,
            scheduled: options.scheduled,
            dueAt: options.dueAt ?? null,
          },
  }
}

describe('PracticePackSummary 统计口径（#948）', () => {
  it('三道客观题答对加一道未判简答给出准确文案，不写死题量也不报掌握率', () => {
    const pack = packOf([
      objectiveItem('item-1', 'true_false'),
      objectiveItem('item-2', 'single_choice'),
      objectiveItem('item-3', 'multiple_choice'),
      shortItem('item-4'),
    ])
    render(
      <PracticePackSummary
        pack={pack}
        results={{
          'item-1': resultOf('item-1'),
          'item-2': resultOf('item-2'),
          'item-3': resultOf('item-3'),
          'item-4': resultOf('item-4', { result: 'unknown', judged: false }),
        }}
        onFocusItem={vi.fn()}
      />,
    )

    const panel = screen.getByTestId('practice-summary')
    expect(panel).toHaveTextContent('客观题答对 3 道，简答待自查 1 道')
    expect(panel).toHaveTextContent('共 4 道')
    expect(panel).not.toHaveTextContent(/100%|掌握/)
  })

  it('不同题量按当前题包计算', () => {
    const pack = packOf([
      objectiveItem('item-1', 'true_false'),
      objectiveItem('item-2', 'single_choice'),
      shortItem('item-3'),
    ])
    render(
      <PracticePackSummary
        pack={pack}
        results={{
          'item-1': resultOf('item-1'),
          'item-2': resultOf('item-2'),
          'item-3': resultOf('item-3', { result: 'unknown', judged: false }),
        }}
        onFocusItem={vi.fn()}
      />,
    )

    const panel = screen.getByTestId('practice-summary')
    expect(panel).toHaveTextContent('客观题答对 2 道，简答待自查 1 道')
    expect(panel).toHaveTextContent('共 3 道')
    expect(panel).not.toHaveTextContent('共 4 道')
  })

  it('错误、提示辅助、提示状态未知与未判定分开统计，提示标记不重复计题', () => {
    const pack = packOf([
      objectiveItem('item-1', 'true_false'),
      objectiveItem('item-2', 'single_choice'),
      objectiveItem('item-3', 'multiple_choice'),
      shortItem('item-4'),
    ])
    render(
      <PracticePackSummary
        pack={pack}
        results={{
          'item-1': resultOf('item-1', {
            result: 'wrong',
            hintUsed: true,
            hintState: 'shown',
            scheduled: true,
          }),
          'item-2': resultOf('item-2', { hintUsed: null, hintState: 'unknown' }),
          'item-3': resultOf('item-3', { hintState: 'not_recorded' }),
          'item-4': resultOf('item-4', { result: 'unknown', judged: false }),
        }}
        onFocusItem={vi.fn()}
      />,
    )

    const panel = screen.getByTestId('practice-summary')
    expect(panel).toHaveTextContent('客观题答对 2 道，待复盘 1 道，简答待自查 1 道')
    expect(panel).toHaveTextContent('共 4 道')
    expect(panel).toHaveTextContent('提示辅助 1 道')
    expect(panel).toHaveTextContent('提示状态未知 1 道')
    expect(panel).toHaveTextContent('已安排复查 1 道')
    expect(panel).toHaveTextContent('不重复计题')
  })

  it('仅真实 scheduled=true 的回执计入已安排，scheduled=false 或空回执不计', () => {
    const pack = packOf([
      objectiveItem('item-1', 'true_false'),
      objectiveItem('item-2', 'single_choice'),
    ])
    const { rerender } = render(
      <PracticePackSummary
        pack={pack}
        results={{
          'item-1': resultOf('item-1', {
            result: 'wrong',
            scheduled: false,
            dueAt: '2026-12-20T00:00:00Z',
          }),
          'item-2': resultOf('item-2', { result: 'wrong' }),
        }}
        onFocusItem={vi.fn()}
      />,
    )
    expect(screen.getByTestId('practice-summary')).not.toHaveTextContent(/已安排/)

    rerender(
      <PracticePackSummary
        pack={pack}
        results={{
          'item-1': resultOf('item-1', { result: 'wrong', scheduled: true }),
          'item-2': resultOf('item-2'),
        }}
        onFocusItem={vi.fn()}
      />,
    )
    expect(screen.getByTestId('practice-summary')).toHaveTextContent('已安排复查 1 道')
  })

  it('缺少有效提交时不视为完成，不渲染小结', () => {
    const pack = packOf([objectiveItem('item-1', 'true_false'), shortItem('item-2')])
    const { container } = render(
      <PracticePackSummary
        pack={pack}
        results={{ 'item-1': resultOf('item-1') }}
        onFocusItem={vi.fn()}
      />,
    )

    expect(container).toBeEmptyDOMElement()
  })
})

describe('PracticePackSummary 动作与文案（#948）', () => {
  it('有错误时主操作直达首道待复盘题', () => {
    const pack = packOf([
      objectiveItem('item-1', 'true_false'),
      objectiveItem('item-2', 'single_choice'),
    ])
    const onFocusItem = vi.fn()
    render(
      <PracticePackSummary
        pack={pack}
        results={{
          'item-1': resultOf('item-1'),
          'item-2': resultOf('item-2', { result: 'wrong' }),
        }}
        onFocusItem={onFocusItem}
      />,
    )

    const panel = screen.getByTestId('practice-summary')
    expect(panel).toHaveTextContent('共 2 道')
    expect(within(panel).queryByRole('button', { name: '查看笔记' })).toBeNull()
    fireEvent.click(within(panel).getByRole('button', { name: '复盘首道错题' }))
    expect(onFocusItem).toHaveBeenCalledWith('item-2')
  })

  it('无错误但有未判题时主操作核对参考要点', () => {
    const pack = packOf([objectiveItem('item-1', 'true_false'), shortItem('item-2')])
    const onFocusItem = vi.fn()
    render(
      <PracticePackSummary
        pack={pack}
        results={{
          'item-1': resultOf('item-1'),
          'item-2': resultOf('item-2', { result: 'unknown', judged: false }),
        }}
        onFocusItem={onFocusItem}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '核对参考要点' }))
    expect(onFocusItem).toHaveBeenCalledWith('item-2')
  })

  it('都完成时提供查看笔记与继续学习', () => {
    const pack = packOf([
      objectiveItem('item-1', 'true_false'),
      objectiveItem('item-2', 'single_choice'),
    ])
    const onOpenNote = vi.fn()
    const onContinueLearning = vi.fn()
    const onRegenerate = vi.fn()
    render(
      <PracticePackSummary
        pack={pack}
        results={{
          'item-1': resultOf('item-1', { scheduled: true }),
          'item-2': resultOf('item-2'),
        }}
        onFocusItem={vi.fn()}
        onOpenNote={onOpenNote}
        onContinueLearning={onContinueLearning}
        onRegenerate={onRegenerate}
      />,
    )

    const panel = screen.getByTestId('practice-summary')
    expect(panel).toHaveTextContent('已安排复查 1 道')
    expect(panel).toHaveTextContent('共 2 道')
    fireEvent.click(within(panel).getByRole('button', { name: '查看笔记' }))
    fireEvent.click(within(panel).getByRole('button', { name: '继续学习' }))
    fireEvent.click(within(panel).getByRole('button', { name: '换一组练习继续' }))
    expect(onOpenNote).toHaveBeenCalledTimes(1)
    expect(onContinueLearning).toHaveBeenCalledTimes(1)
    expect(onRegenerate).toHaveBeenCalledTimes(1)
  })

  it('模型阻塞时不提供必然失败的换组入口', () => {
    const pack = packOf([objectiveItem('item-1', 'true_false')])
    render(
      <PracticePackSummary
        pack={pack}
        results={{ 'item-1': resultOf('item-1') }}
        onFocusItem={vi.fn()}
        onRegenerate={vi.fn()}
        modelBlocked
      />,
    )

    expect(screen.queryByRole('button', { name: '换一组练习继续' })).toBeNull()
  })
})
