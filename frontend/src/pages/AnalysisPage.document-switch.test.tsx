import { render, screen, waitFor } from '@testing-library/react'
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
