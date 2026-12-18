import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type {
  DocumentDetailResponse,
  LearningUnitListResponse,
  LearningUnitResponse,
} from '@/lib/api-types'
import { AnalysisPage } from '@/pages/AnalysisPage'

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getTeachingOutline: vi.fn(async () => ({ documentId: 'doc-1', organizedRanges: [], unorganizedRanges: [], organizedChunkCount: 0, totalChunkCount: 0, sections: [] })),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: false })),
  getWeaknessItems: vi.fn(),
  reprocessDocument: vi.fn(),
}))

function documentFixture(id: string): DocumentDetailResponse {
  return {
    id,
    title: `资料 ${id}`,
    fileName: `${id}.pdf`,
    pageCount: 1,
    chunkCount: 1,
    status: 'ready',
    createdAt: '2026-10-01T00:00:00Z',
  }
}

function unit(documentId: string, id: string, title: string): LearningUnitResponse {
  return {
    id,
    documentId,
    title,
    summary: `${title}的摘要`,
    keyPoints: [`${title}要点`],
    difficulties: [],
    sourceRefs: [{ page: 1, excerpt: `${title}原文`, chunkId: `${id}-chunk` }],
    status: 'active',
  }
}

function unitList(documentId: string, units: LearningUnitResponse[]): LearningUnitListResponse {
  return { documentId, units, total: units.length }
}

function SwitchTo({ to }: { to: string }) {
  const navigate = useNavigate()
  return <button type="button" onClick={() => navigate(to)}>切换到 {to}</button>
}

function renderLearningMap(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <SwitchTo to="/analysis/doc-b" />
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

const documentA = documentFixture('doc-a')
const documentB = documentFixture('doc-b')
/** 学习单元行与它的选择按钮：`data-unit-id` / `aria-pressed` 由页面状态派生。 */
function unitRows(): Element[] {
  return Array.from(globalThis.document.querySelectorAll('article[data-unit-id]'))
}
function unitSelectButtons(): HTMLElement[] {
  return Array.from(
    globalThis.document.querySelectorAll<HTMLElement>('[data-unit-select-status]'),
  )
}

const unitA = unit('doc-a', 'unit-a-1', '细胞膜')
const unitB1 = unit('doc-b', 'unit-b-1', '分子结构')
const unitB2 = unit('doc-b', 'unit-b-2', '化学键')

beforeEach(() => {
  vi.mocked(api.generateLearningUnits).mockReset()
  vi.mocked(api.getDocumentById).mockReset()
  vi.mocked(api.getLearningUnits).mockReset()
  vi.mocked(api.getWeaknessItems).mockReset()
  window.localStorage.clear()

  vi.mocked(api.getDocumentById).mockImplementation(async (id: string) =>
    id === 'doc-b' ? documentB : documentA,
  )
  vi.mocked(api.getWeaknessItems).mockResolvedValue({ documentId: 'doc-a', items: [], total: 0 })
})

describe('switching the document identity', () => {
  it('drops the previous document units instead of pairing them with the new title', async () => {
    // The stale pairing lives for one commit: the document changes, and the
    // units effect has not reset `loading` yet. Observing the DOM from inside
    // the new document's units request is the deterministic way to see it.
    const domWhenLoadingB: string[] = []
    vi.mocked(api.getLearningUnits).mockImplementation(async (id: string) => {
      if (id === 'doc-b') {
        domWhenLoadingB.push(document.body.textContent ?? '')
        return unitList('doc-b', [unitB1])
      }
      return unitList('doc-a', [unitA])
    })

    renderLearningMap('/analysis/doc-a')
    await waitFor(() => expect(unitRows()).toHaveLength(1))
    expect(unitRows()[0]).toHaveAttribute('data-unit-id', unitA.id)
    expect(unitSelectButtons()[0]).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(screen.getByRole('button', { name: '切换到 /analysis/doc-b' }))

    await waitFor(() => expect(domWhenLoadingB).toHaveLength(1))
    expect(domWhenLoadingB[0]).toContain('资料 doc-b')
    expect(domWhenLoadingB[0]).not.toContain(unitA.title)

    await waitFor(() => expect(unitRows()[0]).toHaveAttribute('data-unit-id', unitB1.id))
    expect(unitRows()).toHaveLength(1)
    expect(unitRows().map((row) => row.getAttribute('data-unit-id'))).not.toContain(unitA.id)
  })

  it('only ever selects a unit that belongs to the new document', async () => {
    vi.mocked(api.getLearningUnits).mockImplementation((id: string) =>
      Promise.resolve(
        id === 'doc-b'
          ? unitList('doc-b', [unitB1, unitB2])
          : unitList('doc-a', [unitA]),
      ),
    )

    renderLearningMap('/analysis/doc-a')
    await waitFor(() => expect(unitRows()).toHaveLength(1))

    await userEvent.click(screen.getByRole('button', { name: '切换到 /analysis/doc-b' }))

    await waitFor(() => expect(unitRows()).toHaveLength(2))
    expect(unitRows().map((row) => row.getAttribute('data-unit-id'))).toEqual([
      unitB1.id,
      unitB2.id,
    ])
    // The new document's own first unit is selected, never the stale A unit.
    expect(unitSelectButtons()[0]).toHaveAttribute('aria-pressed', 'true')
    expect(unitSelectButtons()[1]).toHaveAttribute('aria-pressed', 'false')

    await userEvent.click(unitSelectButtons()[1])
    expect(unitSelectButtons()[1]).toHaveAttribute('aria-pressed', 'true')
    expect(unitSelectButtons()[0]).toHaveAttribute('aria-pressed', 'false')
  })
})


describe('chapter action menu', () => {
  const unitA2 = unit('doc-a', 'unit-a-2', '线粒体')
  const unitA3 = unit('doc-a', 'unit-a-3', '叶绿体')

  function moreTriggers(): HTMLElement[] {
    return Array.from(
      globalThis.document.querySelectorAll<HTMLElement>('article[data-unit-id] details > summary'),
    )
  }

  function detailPanel(): HTMLElement {
    return globalThis.document.querySelector<HTMLElement>('[data-unit-detail-status="ready"]')!
  }

  it('selects the chapter whose menu opens and keeps actions on that chapter', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue(
      unitList('doc-a', [unitA, unitA2, unitA3]),
    )
    renderLearningMap('/analysis/doc-a')

    await waitFor(() => expect(unitRows()).toHaveLength(3))
    expect(detailPanel()).toHaveAttribute('data-unit-id', unitA.id)
    expect(unitSelectButtons()[0]).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(moreTriggers()[1])

    expect(unitSelectButtons()[1]).toHaveAttribute('aria-pressed', 'true')
    expect(unitSelectButtons()[0]).toHaveAttribute('aria-pressed', 'false')
    expect(detailPanel()).toHaveAttribute('data-unit-id', unitA2.id)
    expect(detailPanel()).toHaveTextContent(unitA2.title)

    const rowMenu = unitRows()[1].querySelector('details')!
    expect(rowMenu).toHaveAttribute('open')
    expect(rowMenu).toHaveTextContent('在工作区阅读')
    expect(rowMenu).toHaveTextContent('为这个单元开始复习')
    expect(rowMenu).toHaveTextContent('直接主动回忆')
    expect(rowMenu).toHaveTextContent('AI 学习任务（可选）')
    expect(within(rowMenu as HTMLElement).getByRole('link', { name: '直接主动回忆' })).toHaveAttribute(
      'href',
      `/recall/doc-a/${unitA2.id}`,
    )
    expect(within(rowMenu as HTMLElement).getByRole('link', { name: 'AI 学习任务（可选）' })).toHaveAttribute(
      'href',
      `/recall/doc-a/${unitA2.id}?mode=ai`,
    )

    const panelActions = detailPanel().querySelector('nav[aria-label="单元学习方式"]') as HTMLElement
    expect(panelActions).toHaveAttribute('data-unit-id', unitA2.id)
    expect(within(panelActions).getByRole('link', { name: '阅读完整正文' })).toHaveAttribute(
      'href',
      `/read/doc-a/${unitA2.id}`,
    )
    expect(within(panelActions).getByRole('button', { name: '开始学习' })).toBeEnabled()
  })

  it('keeps only one chapter menu open at a time', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue(
      unitList('doc-a', [unitA, unitA2, unitA3]),
    )
    renderLearningMap('/analysis/doc-a')

    await waitFor(() => expect(unitRows()).toHaveLength(3))
    await userEvent.click(moreTriggers()[0])
    expect(unitRows()[0].querySelector('details')).toHaveAttribute('open')

    await userEvent.click(moreTriggers()[2])

    const openMenus = unitRows()
      .map((row) => row.querySelector('details'))
      .filter((details) => details?.hasAttribute('open'))
    expect(openMenus).toHaveLength(1)
    expect(unitRows()[2].querySelector('details')).toHaveAttribute('open')
    expect(detailPanel()).toHaveAttribute('data-unit-id', unitA3.id)
  })

  it('drops an open menu when switching documents', async () => {
    vi.mocked(api.getLearningUnits).mockImplementation((id: string) =>
      Promise.resolve(
        id === 'doc-b'
          ? unitList('doc-b', [unitB1, unitB2])
          : unitList('doc-a', [unitA, unitA2]),
      ),
    )
    renderLearningMap('/analysis/doc-a')

    await waitFor(() => expect(unitRows()).toHaveLength(2))
    await userEvent.click(moreTriggers()[1])
    expect(unitRows()[1].querySelector('details')).toHaveAttribute('open')

    await userEvent.click(screen.getByRole('button', { name: '切换到 /analysis/doc-b' }))

    await waitFor(() => expect(unitRows()).toHaveLength(2))
    expect(globalThis.document.querySelectorAll('details[open]')).toHaveLength(0)
    expect(globalThis.document.body).not.toHaveTextContent(unitA2.title)
  })

  it('flips the last chapter menu above the trigger inside a 1280x800 viewport', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue(
      unitList('doc-a', [unitA, unitA2, unitA3]),
    )
    Object.defineProperty(window, 'innerWidth', { value: 1280, configurable: true })
    Object.defineProperty(window, 'innerHeight', { value: 800, configurable: true })
    const rectSpy = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: HTMLElement,
    ) {
      if (this.matches('details > summary')) {
        return {
          x: 760,
          y: 730,
          top: 730,
          bottom: 766,
          left: 760,
          right: 856,
          width: 96,
          height: 36,
          toJSON: () => ({}),
        } as DOMRect
      }
      if (this.matches('[data-unit-more-menu]')) {
        return {
          x: 760,
          y: 0,
          top: 0,
          bottom: 168,
          left: 0,
          right: 208,
          width: 208,
          height: 168,
          toJSON: () => ({}),
        } as DOMRect
      }
      return {
        x: 0,
        y: 0,
        top: 0,
        bottom: 0,
        left: 0,
        right: 0,
        width: 0,
        height: 0,
        toJSON: () => ({}),
      } as DOMRect
    })

    try {
      const view = renderLearningMap('/analysis/doc-a')
      await waitFor(() => expect(unitRows()).toHaveLength(3))
      await userEvent.click(moreTriggers()[2])

      const menu = unitRows()[2].querySelector<HTMLElement>('[data-unit-more-menu]')!
      expect(menu).not.toBeNull()
      expect(menu.style.position).toBe('fixed')
      expect(menu).toHaveAttribute('data-placement', 'top')
      const top = Number.parseFloat(menu.style.top)
      const left = Number.parseFloat(menu.style.left)
      expect(top).toBeGreaterThanOrEqual(8)
      expect(top + 168).toBeLessThanOrEqual(800)
      expect(left).toBeGreaterThanOrEqual(8)
      expect(left + 208).toBeLessThanOrEqual(1280)

      for (const name of ['在工作区阅读', '为这个单元开始复习', '直接主动回忆', 'AI 学习任务（可选）']) {
        expect(within(menu).getByText(name)).toBeVisible()
      }
      view.unmount()
    } finally {
      rectSpy.mockRestore()
    }
  })
})
