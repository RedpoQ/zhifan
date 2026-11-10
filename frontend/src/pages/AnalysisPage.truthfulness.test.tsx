import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { buttonVariants } from '@/components/ui/button-variants'
import * as api from '@/lib/api'
import type { DocumentDetailResponse, LearningUnitResponse } from '@/lib/api-types'
import { AnalysisPage } from '@/pages/AnalysisPage'

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getWeaknessItems: vi.fn(),
  reprocessDocument: vi.fn(),
}))

const documentFixture: DocumentDetailResponse = {
  id: 'doc-1',
  title: '测试资料',
  fileName: 'test.pdf',
  pageCount: 1,
  chunkCount: 1,
  status: 'ready',
  createdAt: '2026-09-04T00:00:00Z',
}

function learningUnit(overrides: Partial<LearningUnitResponse> = {}): LearningUnitResponse {
  return {
    id: 'lu-1',
    documentId: documentFixture.id,
    title: '主题一',
    summary: '这是当前学习单元的摘要。',
    keyPoints: ['要点一', '要点二'],
    difficulties: ['规则生成的补充句子'],
    sourceRefs: [{ page: 1, excerpt: '原文依据内容', chunkId: 'chunk-1' }],
    status: 'active',
    ...overrides,
  }
}

function NavigationTarget() {
  const location = useLocation()
  return <p data-testid="navigation-target">{JSON.stringify(location)}</p>
}

function renderLearningMap(unit: LearningUnitResponse, weaknessUnavailable = false, status = 'ready') {
  vi.mocked(api.getDocumentById).mockResolvedValue({ ...documentFixture, status })
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: documentFixture.id,
    units: [unit],
    total: 1,
  })

  if (weaknessUnavailable) {
    vi.mocked(api.getWeaknessItems).mockRejectedValue(new Error('weakness data unavailable'))
  } else {
    vi.mocked(api.getWeaknessItems).mockResolvedValue({
      documentId: documentFixture.id,
      items: [],
      total: 0,
    })
  }

  return render(
    <MemoryRouter initialEntries={['/analysis/doc-1']}>
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        <Route path="/read/:documentId/:unitId" element={<NavigationTarget />} />
        <Route path="/recall/:documentId/:unitId" element={<NavigationTarget />} />
        <Route path="/study/:documentId" element={<NavigationTarget />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
})

describe('Learning Map content truthfulness', () => {
  it('explains that reprocess rebuilds current content while retaining learning history', async () => {
    const user = userEvent.setup()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    vi.mocked(api.reprocessDocument).mockResolvedValue({
      documentId: documentFixture.id,
      chunksCount: 2,
      learningUnitsCount: 1,
      learningUnitTitles: ['新主题'],
      deletedCounts: { pages: 1, chunks: 1 },
      retainedCounts: { questions: 1, answerAttempts: 2 },
      contentRevisionId: 'revision-2',
      warning: null,
    })
    window.localStorage.setItem(
      'zhifan.current-learning-unit',
      JSON.stringify({ documentId: documentFixture.id, unitId: 'lu-old' }),
    )
    renderLearningMap(learningUnit())

    await user.click(await screen.findByRole('button', { name: '重新解析资料' }))

    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('保留为历史记录'))
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('旧版训练入口不能继续执行'))
    expect(api.reprocessDocument).toHaveBeenCalledWith(documentFixture.id)
    expect(await screen.findByText(/当前内容已重新解析并重建/)).toBeInTheDocument()
    expect(screen.getByText(/历史作答和复习记录已保留/)).toBeInTheDocument()
    expect(window.localStorage.getItem('zhifan.current-learning-unit')).toBeNull()
    confirm.mockRestore()
  })

  it('uses the same reading-first hierarchy in rows and responsive detail, with wrapping actions', async () => {
    renderLearningMap(learningUnit())
    const groups = await screen.findAllByRole('navigation', { name: '单元学习方式' })
    expect(groups).toHaveLength(2)
    for (const actions of groups) {
      const reading = within(actions).getByRole('link', { name: '阅读完整正文' })
      const recall = within(actions).getByRole('link', { name: '直接主动回忆' })
      const ai = within(actions).getByRole('link', { name: 'AI 学习任务（可选）' })
      const legacy = within(actions).getByRole('button', { name: '旧版训练' })
      // 真实复习入口：创建 review_session 并写入第一道回忆题（不是路由假链接）。
      const startReview = within(actions).getByRole('button', { name: '为这个单元开始复习' })
      expect(reading).toHaveAttribute('href', '/read/doc-1/lu-1')
      expect(reading).toHaveClass(buttonVariants({ variant: 'default' }))
      expect(reading).toHaveClass('bg-[var(--primary)]')
      expect(recall).toHaveAttribute('href', '/recall/doc-1/lu-1')
      expect(recall).toHaveClass(buttonVariants({ variant: 'secondary' }))
      expect(ai).toHaveAttribute('href', '/recall/doc-1/lu-1?mode=ai')
      expect(ai).toHaveClass('hover:underline')
      expect(legacy).toHaveClass('text-xs', 'text-[var(--secondary)]', 'hover:underline')
      expect(legacy).toBeEnabled()
      expect(startReview).toBeEnabled()
      expect(startReview).not.toHaveClass('bg-[var(--primary)]')
      for (const secondary of [recall, ai, legacy]) {
        expect(secondary).not.toHaveClass('bg-[var(--primary)]')
      }
      for (const textAction of [ai, legacy]) {
        expect(textAction.className).not.toMatch(/(^|\s)(\S+:)?bg-\S+/)
      }
      expect(Array.from(actions.children)).toEqual([
        reading,
        recall,
        startReview.parentElement,
        ai,
        legacy,
      ])
      expect(actions).toHaveClass('flex-wrap')
    }
    const rowActions = groups.find((nav) => nav.closest('article'))!
    expect(rowActions.closest('aside')).toBeNull()
    for (let node: HTMLElement | null = rowActions; node; node = node.parentElement) {
      expect(node.className).not.toMatch(/(^|\s)(hidden|\S+:hidden)(\s|$)/)
    }
    const panel = groups.find((nav) => nav.closest('aside'))!.closest('aside')!
    expect(panel).toHaveAccessibleName('所选学习单元详情')
    expect(panel).not.toHaveClass('hidden')
    expect(panel.className).not.toMatch(/(^|\s)\S*:hidden(\s|$)/)
    expect(screen.getAllByText(/规则整理/).length).toBeGreaterThan(0)
    expect(screen.getByRole('link', { name: '资料学习历史' })).toHaveAttribute('href', '/history/doc-1')
  })

  describe.each(['row', 'detail'])('%s learning actions', (surface) => {
    it.each([
      ['阅读完整正文', '/read/doc-1/lu-1', ''],
      ['直接主动回忆', '/recall/doc-1/lu-1', ''],
      ['AI 学习任务（可选）', '/recall/doc-1/lu-1', '?mode=ai'],
      ['旧版训练', '/study/doc-1', ''],
    ])('navigates %s directly with the correct unit identity', async (name, pathname, search) => {
      const user = userEvent.setup()
      renderLearningMap(learningUnit())
      const groups = await screen.findAllByRole('navigation', { name: '单元学习方式' })
      const actions = groups.find((nav) => nav.closest(surface === 'row' ? 'article' : 'aside'))!
      await user.click(within(actions).getByRole(name === '旧版训练' ? 'button' : 'link', { name }))
      const location = JSON.parse((await screen.findByTestId('navigation-target')).textContent!)
      expect(location.pathname).toBe(pathname)
      expect(location.search).toBe(search)
      if (name === '旧版训练') {
        expect(location.state).toEqual({ unitId: 'lu-1' })
        expect(JSON.parse(window.localStorage.getItem('zhifan.current-learning-unit')!))
          .toEqual({ documentId: 'doc-1', unitId: 'lu-1' })
      }
      expect(api.generateLearningUnits).not.toHaveBeenCalled()
    })
  })

  it.each(['processing', 'failed', 'unexpected'])('shows actual document status %s rather than parsed success', async (status) => {
    renderLearningMap(learningUnit(), false, status)
    expect(await screen.findByText(status === 'processing' ? '解析中' : status === 'failed' ? '解析失败' : '状态未知（unexpected）')).toBeInTheDocument()
    expect(screen.queryByText('已解析')).not.toBeInTheDocument()
    expect(api.getLearningUnits).not.toHaveBeenCalled()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(screen.queryByRole('link', { name: '阅读完整正文' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '资料学习历史' })).toHaveAttribute('href', '/history/doc-1')
  })

  it('keeps unavailable weakness data unknown instead of showing zero or an empty state', async () => {
    renderLearningMap(learningUnit(), true)

    expect(await screen.findAllByText('待复习数据暂不可用')).not.toHaveLength(0)
    const weaknessMetric = screen.getByText('待复习点').parentElement
    expect(weaknessMetric).not.toBeNull()
    expect(within(weaknessMetric as HTMLElement).getByText('—')).toBeInTheDocument()
    expect(screen.queryByText('0 个待复习点')).not.toBeInTheDocument()
    expect(screen.queryByText('暂无易错点记录')).not.toBeInTheDocument()
  })

  it('shows explicit empty states for successful empty persisted content', async () => {
    renderLearningMap(learningUnit({
      title: '只用于标题的内容',
      summary: '只用于摘要的内容',
      keyPoints: [],
      difficulties: [],
    }))

    expect(await screen.findByText('1 个学习单元 · 0 个核心要点')).toBeInTheDocument()
    expect(screen.getByText('0 个要点')).toBeInTheDocument()
    expect(screen.getByText('暂无补充提示')).toBeInTheDocument()
    expect(screen.getByText('暂无易错点记录')).toBeInTheDocument()

    const weaknessMetric = screen.getByText('待复习点').parentElement
    expect(weaknessMetric).not.toBeNull()
    expect(within(weaknessMetric as HTMLElement).getByText('0')).toBeInTheDocument()

    const keyPointSection = screen.getByRole('heading', { name: '核心要点' }).closest('section')
    expect(keyPointSection).not.toBeNull()
    expect(within(keyPointSection as HTMLElement).getByText('暂无核心要点')).toBeInTheDocument()
    expect(within(keyPointSection as HTMLElement).queryByText('只用于标题的内容')).not.toBeInTheDocument()
    expect(within(keyPointSection as HTMLElement).queryByText('只用于摘要的内容')).not.toBeInTheDocument()
  })

  it('treats the persisted empty key-point sentinel as no key-point data', async () => {
    const sourceFallback = '哨兵场景使用可追溯原文内容'

    renderLearningMap(learningUnit({
      title: '学习单元 1 · ',
      summary: '',
      keyPoints: ['暂无核心要点'],
      difficulties: ['仅来自 difficulties 的启发式句子'],
      sourceRefs: [{ page: 1, excerpt: sourceFallback, chunkId: 'chunk-1' }],
    }))

    expect(await screen.findByText('1 个学习单元 · 0 个核心要点')).toBeInTheDocument()
    expect(screen.getByText('0 个要点')).toBeInTheDocument()
    expect(screen.queryByTitle('暂无核心要点')).not.toBeInTheDocument()

    const rowHeading = (await screen.findAllByRole('heading', { name: sourceFallback }))
      .find((heading) => heading.closest('article'))
    expect(rowHeading).toBeDefined()
    const row = rowHeading?.closest('article')
    expect(row).not.toBeNull()
    expect(within(row as HTMLElement).getAllByText(sourceFallback).length).toBeGreaterThan(0)
    expect(within(row as HTMLElement).queryByText('暂无核心要点')).not.toBeInTheDocument()

    const keyPointSection = screen.getByRole('heading', { name: '核心要点' }).closest('section')
    expect(keyPointSection).not.toBeNull()
    expect(within(keyPointSection as HTMLElement).getByText('暂无核心要点')).toBeInTheDocument()
    expect(
      within(keyPointSection as HTMLElement).queryByText('仅来自 difficulties 的启发式句子'),
    ).not.toBeInTheDocument()

    expect(screen.getByText('补充提示')).toBeInTheDocument()
    expect(screen.getByText(/仅来自 difficulties 的启发式句子/)).toBeInTheDocument()
    expect(screen.queryByText('核心概念')).not.toBeInTheDocument()
    expect(screen.queryByText('重难点摘要')).not.toBeInTheDocument()
    expect(screen.queryByText('暂无重难点记录')).not.toBeInTheDocument()
  })

  it('renders persisted key points and heuristic difficulties under truthful labels', async () => {
    const longKeyPoint = '这是一个超过展示长度的持久化要点文本'

    renderLearningMap(learningUnit({
      title: '真实主题',
      summary: '真实摘要',
      keyPoints: ['  保留   的短要点  ', '第二个持久化要点', longKeyPoint],
      difficulties: ['仅显示在补充提示中的启发式句子'],
    }))

    expect(await screen.findByText('1 个学习单元 · 3 个核心要点')).toBeInTheDocument()
    expect(screen.getByText('3 个要点')).toBeInTheDocument()
    expect(screen.getAllByText('保留 的短要点').length).toBeGreaterThan(0)
    expect(screen.getAllByText('第二个持久化要点').length).toBeGreaterThan(0)
    expect(screen.getByTitle(longKeyPoint)).toBeInTheDocument()
    expect(screen.getByText(longKeyPoint)).toBeInTheDocument()

    const keyPointSection = screen.getByRole('heading', { name: '核心要点' }).closest('section')
    expect(keyPointSection).not.toBeNull()
    expect(
      within(keyPointSection as HTMLElement).queryByText('仅显示在补充提示中的启发式句子'),
    ).not.toBeInTheDocument()

    const supplementDetails = screen.getByText('补充提示').closest('details')
    expect(supplementDetails).not.toBeNull()
    expect(
      within(supplementDetails as HTMLElement).getByText('· 仅显示在补充提示中的启发式句子'),
    ).toBeInTheDocument()

    expect(screen.queryByText('核心概念')).not.toBeInTheDocument()
    expect(screen.queryByText(/个核心概念/)).not.toBeInTheDocument()
    expect(screen.queryByText(/个概念$/)).not.toBeInTheDocument()
    expect(screen.queryByText('重难点摘要')).not.toBeInTheDocument()
  })

  it('does not promote a heuristic difficulty to the learning-unit summary', async () => {
    renderLearningMap(learningUnit({
      title: '数据结构基础',
      summary: '',
      keyPoints: [],
      difficulties: ['启发式困难候选句子足够长但不是正式摘要'],
      sourceRefs: [{
        page: 1,
        excerpt: '来自原文且可追溯的摘要回退内容',
        chunkId: 'chunk-1',
      }],
    }))

    const rowHeading = (await screen.findAllByRole('heading', { name: '数据结构基础' }))
      .find((heading) => heading.closest('article'))
    expect(rowHeading).toBeDefined()
    const row = rowHeading?.closest('article')
    expect(row).not.toBeNull()
    expect(
      within(row as HTMLElement).getByText('来自原文且可追溯的摘要回退内容'),
    ).toBeInTheDocument()
    expect(
      within(row as HTMLElement).queryByText('启发式困难候选句子足够长但不是正式摘要'),
    ).not.toBeInTheDocument()
  })

  it('does not turn pending unit counts into zero or display actionable stale details', async () => {
    renderLearningMap(learningUnit())
    vi.mocked(api.getLearningUnits).mockReturnValue(new Promise(() => {}))
    expect(await screen.findByText('正在加载学习单元...')).toBeInTheDocument()
    expect(screen.getByText('单元与要点数量尚未确认')).toBeInTheDocument()
    expect(screen.queryByText('0 个学习单元 · 0 个核心要点')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: '单元学习方式' })).not.toBeInTheDocument()
  })

  it('does not generate when unit loading fails and recovers on explicit retry', async () => {
    renderLearningMap(learningUnit())
    vi.mocked(api.getLearningUnits).mockRejectedValueOnce(new Error('单元网络失败')).mockResolvedValueOnce({ documentId: 'doc-1', units: [learningUnit()], total: 1 })
    expect(await screen.findByText('单元网络失败')).toBeInTheDocument()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(screen.queryByRole('navigation', { name: '单元学习方式' })).not.toBeInTheDocument()
    expect(screen.getByText('单元与要点数量尚未确认')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '重试' }))
    expect(await screen.findAllByRole('navigation', { name: '单元学习方式' })).toHaveLength(2)
  })

  it('distinguishes creating rules from loading and acknowledges a confirmed empty result', async () => {
    let finish!: (value: { documentId: string; units: LearningUnitResponse[]; generated: number }) => void
    renderLearningMap(learningUnit())
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    vi.mocked(api.generateLearningUnits).mockReturnValue(new Promise((done) => { finish = done }))
    expect(await screen.findByText('正在创建并保存规则学习单元…')).toBeInTheDocument()
    expect(screen.queryByText('暂无学习单元')).not.toBeInTheDocument()
    expect(screen.queryByText('0 个学习单元 · 0 个核心要点')).not.toBeInTheDocument()
    await act(async () => { finish({ documentId: 'doc-1', units: [], generated: 0 }) })
    expect(screen.getByText('暂无学习单元')).toBeInTheDocument()
    expect(screen.getByText('0 个学习单元 · 0 个核心要点')).toBeInTheDocument()
    expect(api.generateLearningUnits).toHaveBeenCalledExactlyOnceWith('doc-1')
  })

  it('keeps generation failure distinct from empty success', async () => {
    renderLearningMap(learningUnit())
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    vi.mocked(api.generateLearningUnits).mockRejectedValue(new Error('无法创建单元'))
    expect(await screen.findByText('无法创建单元')).toBeInTheDocument()
    expect(screen.queryByText('暂无学习单元')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: '单元学习方式' })).not.toBeInTheDocument()
  })

  it('retains unit identity when a reprocess request fails and does not report history saved anew', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    vi.mocked(api.reprocessDocument).mockRejectedValue(new Error('重建失败'))
    localStorage.setItem('zhifan.current-learning-unit', JSON.stringify({ documentId: 'doc-1', unitId: 'lu-1' }))
    renderLearningMap(learningUnit())
    await screen.findAllByRole('navigation', { name: '单元学习方式' })
    await userEvent.click(screen.getByRole('button', { name: '重新解析资料' }))
    expect(await screen.findByText('重建失败')).toBeInTheDocument()
    expect(screen.queryByText(/当前内容已重新解析并重建/)).not.toBeInTheDocument()
    expect(JSON.parse(localStorage.getItem('zhifan.current-learning-unit')!).unitId).toBe('lu-1')
    expect(screen.getAllByRole('link', { name: '阅读完整正文' })[0]).toHaveAttribute('href', '/read/doc-1/lu-1')
    confirm.mockRestore()
  })

  it('requires confirmation before rebuilding a revision', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderLearningMap(learningUnit())
    await screen.findAllByRole('navigation', { name: '单元学习方式' })
    await userEvent.click(screen.getByRole('button', { name: '重新解析资料' }))
    expect(api.reprocessDocument).not.toHaveBeenCalled()
    confirm.mockRestore()
  })

  it('offers document fetch retry without loading or creating units on failure', async () => {
    vi.mocked(api.getDocumentById).mockRejectedValueOnce(new Error('资料网络失败'))
    renderLearningMap(learningUnit())
    expect(await screen.findByText('资料网络失败')).toBeInTheDocument()
    expect(api.getLearningUnits).not.toHaveBeenCalled()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: '重试资料加载' }))
    await waitFor(() => expect(screen.getAllByRole('link', { name: '阅读完整正文' })).toHaveLength(2))
  })
})
