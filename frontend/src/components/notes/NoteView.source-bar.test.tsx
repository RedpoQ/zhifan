/**
 * 笔记视图的来源条（PR1）：固定陈述「没有关联资料」，不暗示、不省略。
 *
 * 领域事实：笔记没有资料外键（`OBJECT_MODEL.md §8`），所以这里既不能给来源，
 * 也不能给「关联资料」按钮；只陈述，并保留 `note-meta` 的 revision 事实。
 */

import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NoteView } from './NoteView'
import { createNoteViewAdapter, noteDraftStore } from '@/lib/notes/editor-adapter'
import type { ContentRef } from '@/lib/workspace/content-ref'

const NOTE = {
  id: 'note-1',
  title: '二分查找笔记',
  bodyMarkdown: '# 二分查找',
  revision: 3,
  createdAt: '2026-11-05T08:00:00+00:00',
  updatedAt: '2026-11-05T08:10:00+00:00',
  deletedAt: null,
}

const REF: ContentRef = { kind: 'note', id: NOTE.id, revision: NOTE.revision }

/**
 * 笔记读接口固定返回 NOTE；组织面板挂载后会读文件夹/标签/目标，给空集合。
 * 全是替身 `fetch`，不放真实 client 与 transport。
 */
function stubFetch() {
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
                : NOTE
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }),
  )
}

beforeEach(() => {
  noteDraftStore.clear(REF)
  stubFetch()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

/** 保留的文案：来源条给出的真实原因（note 视图当前不带关联资料）。 */
const COPY = { noRelatedMaterial: '独立笔记（未关联资料）' }

describe('笔记来源条', () => {
  it('固定陈述没有关联资料，且不向学习者暴露内部 revision 与原始 ISO 时间', async () => {
    const adapter = createNoteViewAdapter({ paneId: 'pane_1', tabId: 'tab_1' })
    await adapter.load(REF)

    render(
      <NoteView
        content={REF}
        paneId="pane_1"
        tabId="tab_1"
        active
        adapter={adapter}
      />,
    )

    const bar = await screen.findByTestId('source-bar')
    expect(bar).toHaveTextContent(COPY.noRelatedMaterial)
    expect(bar.textContent).not.toContain('。。')
    expect(bar).not.toHaveTextContent('领域模型')
    expect(bar).not.toHaveTextContent('外键')
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '3')
    expect(screen.getByTestId('note-meta')).not.toHaveTextContent('revision')
    expect(screen.getByTestId('note-meta')).not.toHaveTextContent('T08:10:00')
    expect(screen.getByTestId('note-meta')).toHaveTextContent('保存')
    // 不提供「关联资料」这类不存在的动作。
    // 来源条自己不提供任何动作（页面上其他按钮不属于它）。
    expect(bar.querySelectorAll('a, button')).toHaveLength(0)
    expect(bar.querySelectorAll('a, button')).toHaveLength(0)
  })
})
