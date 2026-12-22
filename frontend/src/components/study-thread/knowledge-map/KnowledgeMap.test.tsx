import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getLearningUnits } from '@/lib/api'
import type { LearningUnitResponse } from '@/lib/api-types'
import { getLearningUnitRelease, type ReleaseState } from '@/lib/clients/release'
import { createStudyThread, listStudyThreads, openUnitThread } from '@/lib/clients/study-threads'
import { KnowledgeMapCanvas } from './KnowledgeMapCanvas'
import { KnowledgeMapDialog } from './KnowledgeMapDialog'
import { layoutKnowledgeMap, MAP_NODE_LIMIT } from './map-layout'

vi.mock('@/lib/api', () => ({ getLearningUnits: vi.fn() }))
vi.mock('@/lib/clients/release', () => ({ getLearningUnitRelease: vi.fn() }))
vi.mock('@/lib/clients/study-threads', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/lib/clients/study-threads')>(),
  createStudyThread: vi.fn(),
  listStudyThreads: vi.fn(),
  openUnitThread: vi.fn(),
}))

function unit(
  id: string,
  title: string,
  material: { keyPoints?: string[]; difficulties?: string[] } = {},
): LearningUnitResponse {
  return {
    id,
    documentId: 'project',
    title,
    summary: '',
    sourceRefs: [],
    keyPoints: material.keyPoints ?? [],
    difficulties: material.difficulties ?? [],
    status: 'active',
  }
}

function projected(learningUnitId: string, state: ReleaseState, isBlindSpot = false) {
  return {
    learningUnitId, state, isBlindSpot, consecutiveIndependentPasses: 0,
    conditions: { inSessionIndependentPass: false, crossDayIndependentPasses: 0, requiredCrossDayIndependentPasses: 1 },
  }
}

function renderDialog(
  documentId: string | null = 'project',
  onBindMaterial?: () => void,
) {
  const onOpenThread = vi.fn()
  const onClose = vi.fn()
  render(
    <KnowledgeMapDialog
      documentId={documentId}
      currentUnitId="current"
      onClose={onClose}
      onOpenThread={onOpenThread}
      onBindMaterial={onBindMaterial}
    />,
  )
  return { onClose, onOpenThread }
}

const dialogMethods = ['showModal', 'close'] as const
const dialogDescriptors = dialogMethods.map((method) => Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, method))

beforeEach(() => {
  vi.resetAllMocks()
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    disconnect() {}
  })
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value(this: HTMLDialogElement) { this.setAttribute('open', '') } },
    close: { configurable: true, value(this: HTMLDialogElement) { this.removeAttribute('open') } },
  })
})

afterEach(() => {
  dialogMethods.forEach((method, index) => {
    const original = dialogDescriptors[index]
    if (original) Object.defineProperty(HTMLDialogElement.prototype, method, original)
    else Reflect.deleteProperty(HTMLDialogElement.prototype, method)
  })
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('project knowledge map', () => {
  it('uses the unit projection, preserves verified blind spots, and keeps missing state explicit', async () => {
    const units = [unit('current', '基础', { keyPoints: ['概念甲'] }), unit('active', '练习'), unit('done', '复查'), unit('missing', '旧单元')]
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'project', units, total: units.length })
    vi.mocked(getLearningUnitRelease)
      .mockResolvedValueOnce(projected('current', 'not_started'))
      .mockResolvedValueOnce(projected('active', 'learning', true))
      .mockResolvedValueOnce(projected('done', 'released'))
      .mockRejectedValueOnce(new Error('missing'))
    renderDialog()

    await screen.findByRole('button', { name: '基础，○ 未开始' })
    expect(screen.getByRole('button', { name: '练习，◐ 学习中 · 盲区' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '复查，● 已释放' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '旧单元，释放状态不可用' })).toBeInTheDocument()
    // A unit's key points are reading support, not map nodes (#1191).
    expect(screen.queryByRole('button', { name: /概念甲/ })).not.toBeInTheDocument()
    expect(getLearningUnitRelease).toHaveBeenCalledTimes(4)
  })

  it('distinguishes unbound document, empty units and load failure instead of release unavailable', async () => {
    const onBindMaterial = vi.fn()
    const { onClose } = renderDialog(null, onBindMaterial)
    expect(screen.getByRole('dialog', { name: '资料范围导图' })).toBeInTheDocument()
    expect(screen.getByTestId('knowledge-map-no-document')).toHaveTextContent('自由课题（未绑定资料）')
    expect(screen.getByText(/自由课题没有资料范围导图/)).toBeInTheDocument()
    expect(screen.queryByText(/释放状态不可用/)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '去绑定资料' }))
    expect(onClose).toHaveBeenCalledOnce()
    expect(onBindMaterial).toHaveBeenCalledOnce()
  })

  it('explains an empty unit list without claiming release status is unavailable', async () => {
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'project', units: [], total: 0 })
    renderDialog()
    expect(await screen.findByTestId('knowledge-map-no-units')).toHaveTextContent(
      '这份资料还没有可显示的学习单元。',
    )
    expect(screen.queryByText(/释放状态不可用/)).not.toBeInTheDocument()
  })

  it('reports a read failure with retry guidance instead of release unavailable', async () => {
    vi.mocked(getLearningUnits).mockRejectedValue(new Error('network'))
    renderDialog()
    expect(await screen.findByTestId('knowledge-map-load-failed')).toHaveTextContent(
      '读取学习单元失败，请重试。',
    )
    expect(screen.queryByText(/释放状态不可用/)).not.toBeInTheDocument()
  })

  it('opens the matching workbench by Enter through the server-side unit open', async () => {
    const units = [unit('target', '目标单元', { keyPoints: ['目标概念'] })]
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'project', units, total: 1 })
    vi.mocked(getLearningUnitRelease).mockResolvedValue(projected('target', 'consolidating'))
    const sourceRef = { documentId: 'project', learningUnitId: 'target' }
    vi.mocked(openUnitThread).mockResolvedValue({
      status: 'reused',
      bundle: {
        thread: {
          id: 'existing',
          title: '目标单元',
          problemStatement: '目标单元',
          checkpointSummary: null,
          nextAction: null,
          revision: 1,
          sourceRef,
          noteId: null,
          conversationId: null,
          reviewSessionId: null,
          objectiveVersionId: null,
          createdAt: '2026-12-01T00:00:00Z',
          updatedAt: '2026-12-01T00:00:00Z',
        },
        artifactNoteState: { status: 'missing', note: null },
        sourceState: { status: 'ready', source: sourceRef, detail: null },
        checkpoints: [],
        activeChallenge: null,
        latestSubmission: null,
        schedule: null,
      },
    })
    const { onOpenThread, onClose } = renderDialog()
    const node = await screen.findByRole('button', { name: '目标单元，◐ 巩固中' })
    expect(node).toHaveAttribute('tabindex', '0')
    fireEvent.keyDown(node, { key: 'Enter' })
    await waitFor(() => expect(onOpenThread).toHaveBeenCalledWith('existing'))
    // One request decides the unit's thread, server-side: the client neither
    // lists threads first nor creates one itself (#389).
    expect(openUnitThread).toHaveBeenCalledTimes(1)
    expect(vi.mocked(openUnitThread).mock.calls[0][0].sourceRef).toEqual(sourceRef)
    expect(listStudyThreads).not.toHaveBeenCalled()
    expect(createStudyThread).not.toHaveBeenCalled()
    expect(onClose).toHaveBeenCalledOnce()
  })

  it('reads release states only for the current page and never drops a node', async () => {
    const units = Array.from({ length: MAP_NODE_LIMIT + 1 }, (_, index) => unit(String(index), '单元 ' + index))
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'project', units, total: units.length })
    vi.mocked(getLearningUnitRelease).mockImplementation(async (id) => projected(id, 'not_started'))
    renderDialog()
    const canvas = await screen.findByRole('group', { name: '知识导图画布' })
    expect(within(canvas).getAllByRole('button')).toHaveLength(MAP_NODE_LIMIT)
    expect(vi.mocked(getLearningUnitRelease).mock.calls.map(([id]) => id)).not.toContain(String(MAP_NODE_LIMIT))
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(await screen.findByRole('button', { name: '单元 ' + MAP_NODE_LIMIT + '，○ 未开始' })).toBeInTheDocument()
    expect(within(screen.getByRole('group', { name: '知识导图画布' })).getAllByRole('button')).toHaveLength(1)
  })

  it('never turns material key points or difficulties into map nodes', async () => {
    const units = [unit('only', '唯一单元', { keyPoints: ['要点甲', '要点乙'], difficulties: ['难点甲'] })]
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'project', units, total: 1 })
    vi.mocked(getLearningUnitRelease).mockResolvedValue(projected('only', 'learning', true))
    renderDialog()

    const canvas = await screen.findByRole('group', { name: '知识导图画布' })
    expect(within(canvas).getAllByRole('button')).toHaveLength(1)
    expect(await screen.findByRole('button', { name: '唯一单元，◐ 学习中 · 盲区' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /要点甲/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /难点甲/ })).not.toBeInTheDocument()
  })

  it('pages one unit node per unit and keeps every unit in order', () => {
    const units = Array.from({ length: MAP_NODE_LIMIT + 1 }, (_, index) => unit(String(index), '单元 ' + index, {
      keyPoints: ['要点 ' + index],
      difficulties: ['难点 ' + index],
    }))
    const pages = layoutKnowledgeMap(units)

    expect(pages).toHaveLength(2)
    expect(pages[0].branches.map(({ parent }) => parent.label)).toEqual(
      units.slice(0, MAP_NODE_LIMIT).map(({ title }) => title),
    )
    expect(pages[1].branches.map(({ parent }) => parent.label)).toEqual([
      '单元 ' + MAP_NODE_LIMIT,
    ])
    expect(pages.flatMap(({ branches }) => branches.map(({ parent }) => parent.unit.id))).toEqual(
      units.map(({ id }) => id),
    )
  })

  it('zooms with the wheel, pans the background, resets, and opens a clicked node', () => {
    const target = unit('target', '目标单元')
    const onOpen = vi.fn()
    render(<KnowledgeMapCanvas page={layoutKnowledgeMap([target])[0]} releases={new Map()} busy={false} onOpen={onOpen} />)
    const canvas = screen.getByRole('group', { name: '知识导图画布' })
    const transform = () => canvas.firstElementChild?.getAttribute('transform')
    const centered = transform()
    fireEvent.wheel(canvas, { deltaY: -100, clientX: 330, clientY: 220 })
    expect(transform()).not.toBe(centered)
    expect(transform()).toContain('scale(1.173')
    const zoomed = transform()
    Object.assign(canvas, { setPointerCapture: vi.fn() })
    fireEvent.pointerDown(canvas, { pointerId: 1, button: 0, clientX: 5, clientY: 5 })
    fireEvent.pointerMove(canvas, { pointerId: 1, clientX: 50, clientY: 50 })
    fireEvent.pointerUp(canvas, { pointerId: 1, clientX: 50, clientY: 50 })
    expect(transform()).not.toBe(zoomed)
    expect(transform()).toContain('scale(1.173')
    fireEvent.click(screen.getByRole('button', { name: '居中并重置' }))
    expect(transform()).toBe(centered)
    fireEvent.click(within(canvas).getByRole('button', { name: /目标单元/ }))
    expect(onOpen).toHaveBeenCalledWith(target)
  })

  it('marks the current unit, offers blind-spot filter toggle, and retries after load failure', async () => {
    const units = [unit('current', '当前单元', { keyPoints: ['核心概念'] }), unit('blind', '盲区单元')]
    vi.mocked(getLearningUnits)
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ documentId: 'project', units, total: units.length })
    vi.mocked(getLearningUnitRelease)
      .mockResolvedValueOnce(projected('current', 'learning'))
      .mockResolvedValueOnce(projected('blind', 'learning', true))

    renderDialog()
    expect(await screen.findByTestId('knowledge-map-load-failed')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))

    const currentBtn = await screen.findByRole('button', { name: '当前单元，◐ 学习中' })
    expect(currentBtn).toHaveAttribute('aria-current', 'location')
    expect(screen.getByRole('button', { name: '定位当前单元' })).toBeInTheDocument()

    const filterBtn = await screen.findByRole('button', { name: /仅看盲区（1）/ })
    const blindBtn = screen.getByRole('button', { name: '盲区单元，◐ 学习中 · 盲区' })
    const currentBranch = currentBtn.closest('.knowledge-map-branch')
    const blindBranch = blindBtn.closest('.knowledge-map-branch')
    expect(currentBranch).not.toHaveAttribute('data-dimmed')
    expect(blindBranch).not.toHaveAttribute('data-dimmed')
    expect(filterBtn).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(filterBtn)
    expect(filterBtn).toHaveAttribute('aria-pressed', 'true')
    expect(currentBranch).toHaveAttribute('data-dimmed', 'true')
    expect(blindBranch).not.toHaveAttribute('data-dimmed')
  })

  it('keeps the blind-spot filter visible and closable when a page has no blind spots', async () => {
    const units = [
      unit('p1', '第一页'),
      ...Array.from({ length: MAP_NODE_LIMIT - 1 }, (_, index) => unit('filler-' + index, '填充单元 ' + index)),
      unit('p2', '第二页'),
    ]
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'project', units, total: units.length })
    vi.mocked(getLearningUnitRelease).mockImplementation(async (id) => projected(id, 'learning', id === 'p1'))
    renderDialog()

    const filterBtn = await screen.findByRole('button', { name: /仅看盲区（1）/ })
    fireEvent.click(filterBtn)
    expect(filterBtn).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    const keptBtn = await screen.findByRole('button', { name: /仅看盲区（0）/ })
    expect(keptBtn).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: '第二页，◐ 学习中' }).closest('.knowledge-map-branch')).toHaveAttribute('data-dimmed', 'true')

    fireEvent.click(keptBtn)
    expect(screen.queryByRole('button', { name: /仅看盲区/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '第二页，◐ 学习中' }).closest('.knowledge-map-branch')).not.toHaveAttribute('data-dimmed')
  })

  it('recenters the canvas on the current unit when 定位当前单元 is clicked', () => {
    const units = [unit('first', '第一单元'), unit('current', '当前单元')]
    render(<KnowledgeMapCanvas page={layoutKnowledgeMap(units)[0]} releases={new Map()} currentUnitId="current" busy={false} onOpen={vi.fn()} />)
    const canvas = screen.getByRole('group', { name: '知识导图画布' })
    const transform = () => canvas.firstElementChild?.getAttribute('transform')
    Object.assign(canvas, { setPointerCapture: vi.fn() })
    fireEvent.pointerDown(canvas, { pointerId: 1, button: 0, clientX: 5, clientY: 5 })
    fireEvent.pointerMove(canvas, { pointerId: 1, clientX: 5, clientY: -800 })
    fireEvent.pointerUp(canvas, { pointerId: 1, clientX: 5, clientY: -800 })
    const panned = transform()
    expect(panned).not.toBe('translate(216 130) scale(1)')

    fireEvent.click(screen.getByRole('button', { name: '定位当前单元' }))
    expect(transform()).not.toBe(panned)
    expect(transform()).toBe('translate(216 130) scale(1)')
  })

  it('closes when clicking the viewport backdrop outside the centered modal card', () => {
    const { onClose } = renderDialog(null)
    const dialog = screen.getByRole('dialog', { name: '资料范围导图' })
    expect(dialog).toHaveClass('knowledge-map-dialog')

    fireEvent.click(screen.getByTestId('knowledge-map-no-document'))
    expect(onClose).not.toHaveBeenCalled()

    fireEvent.click(dialog)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('clearly states material scope when a bound document has units', async () => {
    const units = [unit('current', '基础')]
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'project', units, total: 1 })
    vi.mocked(getLearningUnitRelease).mockResolvedValue(projected('current', 'learning'))
    renderDialog()

    await screen.findByRole('button', { name: '基础，◐ 学习中' })
    expect(screen.getByTestId('knowledge-map-scope-hint')).toHaveTextContent('资料范围导图')
    expect(screen.getByTestId('knowledge-map-scope-hint')).toHaveTextContent('不是主题范围导图')
  })
})
