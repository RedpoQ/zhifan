import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'

import {
  getStudyThreadSourceRecovery,
  type SourceState,
  type StudyThreadSourceRecovery,
} from '@/lib/clients/study-threads'
import { ThreadSourcePane } from './ThreadSourcePane'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getStudyThreadSourceRecovery: vi.fn(),
  }
})

const recoveryMock = vi.mocked(getStudyThreadSourceRecovery)

const sourceState: SourceState = {
  status: 'unlocatable',
  source: {
    documentId: 'doc-1',
    learningUnitId: 'unit-1',
    chunkId: 'chunk-old',
    contentRevisionId: 'rev-1',
  },
  detail: 'chunk_not_in_document',
}

function recovery(overrides: Partial<StudyThreadSourceRecovery> = {}): StudyThreadSourceRecovery {
  return {
    threadId: 'thread-1',
    source: sourceState.source,
    oldReference: {
      status: 'readable',
      reason: null,
      documentId: 'doc-1',
      learningUnitId: 'unit-1',
      chunkId: 'chunk-old',
      contentRevisionId: 'rev-1',
      documentTitle: '实验报告',
      unitTitle: '第一节',
      section: '第一节',
      excerpt: '第一节\n\n旧段落说的内容。',
      canOpenOriginal: true,
    },
    currentVersion: {
      documentId: 'doc-1',
      contentRevisionId: 'rev-2',
      status: 'ready',
      detail: null,
    },
    candidates: [
      {
        documentId: 'doc-1',
        learningUnitId: 'unit-2',
        chunkId: 'chunk-new',
        contentRevisionId: 'rev-2',
        unitTitle: '第一节',
        section: '第一节',
        pageStart: 1,
        excerpt: '第一节\n新段落说的内容。',
      },
    ],
    ...overrides,
  }
}

function renderPane(onBindSource = vi.fn(async () => undefined)) {
  render(
    <MemoryRouter>
      <ThreadSourcePane
        threadId="thread-1"
        sourceState={sourceState}
        onBindSource={onBindSource}
        onQuoteEvidence={vi.fn()}
      />
    </MemoryRouter>,
  )
  return onBindSource
}

beforeEach(() => {
  vi.resetAllMocks()
})

it('shows the retained old reference and only rebinds after an explicit new-version choice', async () => {
  recoveryMock.mockResolvedValue(recovery())
  const onBindSource = renderPane()

  const oldReference = await screen.findByTestId('source-old-reference')
  expect(oldReference).toHaveTextContent('旧版出处（保留）')
  expect(oldReference).toHaveTextContent('旧段落说的内容')
  expect(oldReference).toHaveTextContent('修订 rev-1')
  expect(screen.getByRole('link', { name: '查看旧版原文' })).toHaveAttribute(
    'href',
    '/read/doc-1/unit-1?chunkId=chunk-old',
  )

  const select = await screen.findByLabelText('新版内容')
  fireEvent.change(select, { target: { value: 'unit-2:chunk-new' } })
  const selection = await screen.findByTestId('source-new-version-selection')
  expect(selection).toHaveTextContent('修订 rev-2')
  expect(selection).toHaveTextContent('新段落说的内容')

  fireEvent.click(screen.getByRole('button', { name: '取消' }))
  expect(screen.queryByTestId('source-new-version-selection')).not.toBeInTheDocument()
  expect(onBindSource).not.toHaveBeenCalled()

  fireEvent.change(select, { target: { value: 'unit-2:chunk-new' } })
  fireEvent.click(await screen.findByRole('button', { name: '确认选择新版内容' }))
  await waitFor(() =>
    expect(onBindSource).toHaveBeenCalledExactlyOnceWith({
      documentId: 'doc-1',
      learningUnitId: 'unit-2',
      chunkId: 'chunk-new',
      contentRevisionId: 'rev-2',
    }),
  )
})

it('states when the old reference cannot be read and names the unorganized new version', async () => {
  recoveryMock.mockResolvedValue(
    recovery({
      oldReference: {
        status: 'unavailable',
        reason: 'revision_unreadable',
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        chunkId: 'chunk-old',
        contentRevisionId: 'rev-1',
        documentTitle: null,
        unitTitle: '第一节',
        section: null,
        excerpt: null,
        canOpenOriginal: false,
      },
      currentVersion: {
        documentId: 'doc-1',
        contentRevisionId: 'rev-2',
        status: 'unorganized',
        detail: 'current_revision_unorganized',
      },
      candidates: [],
    }),
  )
  renderPane()

  expect(await screen.findByTestId('source-old-unavailable')).toHaveTextContent(
    '旧版出处无法可靠读取：旧版来源结构缺失或不匹配。',
  )
  const unorganized = screen.getByTestId('source-new-version-unorganized')
  expect(unorganized).toHaveTextContent('当前版本还没有组织学习单元')
  expect(screen.getByRole('link', { name: '前往学习地图' })).toHaveAttribute(
    'href',
    '/analysis/doc-1',
  )
})

it('reports cancel feedback cleanly when closing the inline source picker', async () => {
  const onBindCancel = vi.fn()
  const onBindSource = vi.fn(async () => undefined)
  render(
    <MemoryRouter>
      <ThreadSourcePane
        threadId="thread-1"
        sourceState={{ status: 'none', source: null, detail: null }}
        defaultEditingSource
        onBindSource={onBindSource}
        onBindCancel={onBindCancel}
        onQuoteEvidence={vi.fn()}
      />
    </MemoryRouter>,
  )

  fireEvent.click(await screen.findByRole('button', { name: '取消' }))
  expect(onBindCancel).toHaveBeenCalledOnce()
  expect(onBindSource).not.toHaveBeenCalled()
  expect(screen.getByTestId('source-bind-notice')).toHaveTextContent('已取消绑定')
})
