/**
 * 笔记来源条上的资料锚点（#1186）。
 *
 * 两件事必须同时成立：可定位时来源条给回跳（既有单元阅读路由的 `chunkId`），
 * 修订变化时不给回跳、说清原因，并且**不**把冻结的修订换成当前版本。历史笔记
 * （没有锚点）由 `NoteView.source-bar.test.tsx` 固定为「没有关联资料」。
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NoteView } from './NoteView'
import { createNoteViewAdapter, noteDraftStore } from '@/lib/notes/editor-adapter'
import type { NoteSourceAnchor } from '@/lib/clients/notes'
import type { ContentRef } from '@/lib/workspace/content-ref'

const ANCHOR: NoteSourceAnchor = {
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_a',
  blockId: 'block-2',
  charStart: 0,
  charEnd: 9,
  quote: '相关性不等于因果性',
  chunkIds: ['chunk-1'],
  pageNumber: 3,
  section: '第一节 相关性',
  documentTitle: '推理讲义',
  unitTitle: '第三节 相关性',
  createdAt: '2026-12-22T00:00:00+00:00',
  status: 'ready',
  reason: null,
}

const NOTE = {
  id: 'note-excerpt',
  title: '相关性不等于因果性',
  bodyMarkdown: '相关性不等于因果性',
  revision: 1,
  createdAt: '2026-12-22T00:00:00+00:00',
  updatedAt: '2026-12-22T00:05:00+00:00',
  deletedAt: null,
  folderId: null,
}

const REF: ContentRef = { kind: 'note', id: NOTE.id, revision: NOTE.revision }

function stubFetch(sourceAnchor: NoteSourceAnchor) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      const body = url.includes('/api/notes/folders')
        ? { items: [], unfiledCount: 0 }
        : url.includes('/api/notes/tags')
          ? { items: [] }
          : url.includes('/api/goals')
            ? { goals: [], total: 0 }
            : url.endsWith('/links')
              ? { items: [], total: 0, revision: NOTE.revision }
              : url.endsWith('/backlinks')
                ? { items: [], total: 0 }
                : { ...NOTE, externalSources: [], sourceAnchor }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }),
  )
}

async function renderNote() {
  const adapter = createNoteViewAdapter({ paneId: 'pane_1', tabId: 'tab_1' })
  await adapter.load(REF)
  render(
    <MemoryRouter>
      <NoteView content={REF} paneId="pane_1" tabId="tab_1" active adapter={adapter} />
    </MemoryRouter>,
  )
  return screen.findByTestId('source-bar')
}

beforeEach(() => {
  noteDraftStore.clear(REF)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('笔记来源条的资料来源锚点', () => {
  it('可定位时陈述资料、单元与页码，并链接到既有单元阅读路由', async () => {
    stubFetch(ANCHOR)

    const bar = await renderNote()

    expect(bar).toHaveTextContent('推理讲义')
    expect(bar).toHaveTextContent('第三节 相关性 · 修订 rev_a')
    expect(bar).toHaveTextContent('第 3 页')
    expect(screen.queryByTestId('source-bar-status')).toBeNull()
    const link = screen.getByTestId('source-bar-link')
    expect(link).toHaveAttribute('href', '/read/doc_1/unit_1?chunkId=chunk-1')
    expect(link).toHaveTextContent('回到原文')
    // 摘录笔记不再陈述“未关联资料”。
    expect(bar).not.toHaveTextContent('独立笔记（未关联资料）')
  })

  it('修订变化时显示失效与原因，不给回跳，也不换成当前版本', async () => {
    stubFetch({
      ...ANCHOR,
      status: 'stale-revision',
      reason: 'document_revision_changed',
    })

    const bar = await renderNote()

    expect(screen.getByTestId('source-bar-status')).toHaveTextContent(
      '来源已失效（修订已变化）',
    )
    expect(screen.queryByTestId('source-bar-link')).toBeNull()
    expect(screen.getByTestId('source-bar-static')).toHaveTextContent(
      '资料重新处理后，这份修订已不可读。来源已失效，不做跳转。',
    )
    // 冻结的修订与标签照旧显示，来源不被隐藏、不被改写。
    expect(bar).toHaveTextContent('第三节 相关性 · 修订 rev_a')
    expect(bar).toHaveTextContent('推理讲义')
  })
})
