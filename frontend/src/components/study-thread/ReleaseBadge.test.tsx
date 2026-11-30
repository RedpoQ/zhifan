import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ReleaseBadge } from '@/components/study-thread/ReleaseBadge'
import { getLearningUnitRelease, type ReleaseState } from '@/lib/clients/release'
import { notifyUnitReleaseChanged, releaseStatePresentation } from '@/lib/study-thread/release-badge'

vi.mock('@/lib/clients/release', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/release')>()
  return { ...actual, getLearningUnitRelease: vi.fn() }
})

const getReleaseMock = vi.mocked(getLearningUnitRelease)

function releaseFixture(overrides: Partial<Awaited<ReturnType<typeof getLearningUnitRelease>>> = {}) {
  return {
    learningUnitId: 'u1',
    state: 'consolidating' as const,
    consecutiveIndependentPasses: 1,
    isBlindSpot: false,
    conditions: {
      inSessionIndependentPass: true,
      crossDayIndependentPasses: 0,
      requiredCrossDayIndependentPasses: 1,
    },
    ...overrides,
  }
}

beforeEach(() => {
  getReleaseMock.mockReset()
})

describe('ReleaseBadge（#216 S4：释放状态徽标）', () => {
  it.each<[ReleaseState, string, string]>([
    ['not_started', '○', '未开始'],
    ['learning', '◐', '学习中'],
    ['consolidating', '◐', '巩固中'],
    ['released', '●', '已释放'],
  ])('%s 的符号与文案来自共享映射', (state, symbol, label) => {
    expect(releaseStatePresentation(state)).toEqual({ symbol, label })
  })

  it('未绑定学习单元时不显示徽标：没有单元就没有释放条件', () => {
    render(<ReleaseBadge learningUnitId={null} />)
    expect(screen.queryByTestId('release-badge')).not.toBeInTheDocument()
    expect(getReleaseMock).not.toHaveBeenCalled()
  })

  it('显示后端给的状态词，点击展开当堂与跨天条件明细', async () => {
    getReleaseMock.mockResolvedValue(releaseFixture())
    render(<ReleaseBadge learningUnitId="u1" />)

    const badge = await screen.findByTestId('release-badge')
    await waitFor(() => expect(badge).toHaveTextContent('巩固中'))
    expect(badge).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByTestId('release-badge-detail')).not.toBeInTheDocument()

    fireEvent.click(badge)

    expect(badge).toHaveAttribute('aria-expanded', 'true')
    const detail = screen.getByTestId('release-badge-detail')
    expect(detail).toHaveAttribute('aria-label', '释放进度明细')

    const inSession = within(detail).getByText('当堂独立通过').closest('li')!
    expect(inSession).toHaveAttribute('data-met', 'true')
    expect(inSession).toHaveTextContent('已通过')

    // 跨天读数是后端的原始数字（0 / 1），前端不换算也不补齐
    const crossDay = within(detail).getByText('跨天独立通过').closest('li')!
    expect(crossDay).toHaveAttribute('data-met', 'false')
    expect(crossDay).toHaveTextContent('0 / 1')

    // 没有盲区时不补一行「无盲区」出来
    expect(within(detail).queryByText('盲区标记')).not.toBeInTheDocument()
  })

  it('作答保存后重新读取同一单元的释放状态', async () => {
    getReleaseMock
      .mockResolvedValueOnce(releaseFixture())
      .mockResolvedValueOnce(releaseFixture({ state: 'released' }))
    render(<ReleaseBadge learningUnitId="u1" />)
    await screen.findByText('巩固中')
    notifyUnitReleaseChanged('another-unit')
    expect(getReleaseMock).toHaveBeenCalledTimes(1)
    notifyUnitReleaseChanged('u1')
    await screen.findByText('已释放')
    expect(getReleaseMock).toHaveBeenCalledTimes(2)
  })

  it('盲区命中时额外给出事实行，Esc 关闭明细', async () => {
    getReleaseMock.mockResolvedValue(releaseFixture({ isBlindSpot: true, state: 'learning' }))
    render(<ReleaseBadge learningUnitId="u1" />)

    const badge = await screen.findByTestId('release-badge')
    await waitFor(() => expect(badge).toHaveTextContent('学习中'))
    fireEvent.click(badge)
    expect(within(screen.getByTestId('release-badge-detail')).getByText('盲区标记')).toBeInTheDocument()

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByTestId('release-badge-detail')).not.toBeInTheDocument()
  })

  it('读取失败时诚实显示不可用与原因，不假装是「未开始」', async () => {
    getReleaseMock.mockRejectedValue(new Error('无法连接本地后端服务'))
    render(<ReleaseBadge learningUnitId="u1" />)

    const badge = await screen.findByTestId('release-badge')
    await waitFor(() => expect(badge).toHaveTextContent('释放状态不可用'))
    expect(badge).toHaveAttribute('data-release-status', 'error')

    fireEvent.click(badge)
    expect(screen.getByTestId('release-badge-detail')).toHaveTextContent('无法连接本地后端服务')
  })
})
