/**
 * 笔记视图的下一步条：只从真实数据派生这条笔记的复习状态。
 *
 * 事实来源是既有读接口 `GET /api/review-sessions?scopeKind=note`（真实 transport 之外
 * 只替身 `fetch`，不 mock `lib/clients/review.ts`），所以断言的是真实请求路径与响应形状。
 *
 * 三种情况（`TASK_NOTENS.md`）：
 * - 没有会话 → 「这条笔记还没有复习任务」链接到 `/review`；
 * - 有进行中 → 「有 1 个进行中的复习」可打开到工作区；
 * - 其它 → 整条不渲染。
 * 加载失败一律不渲染：不显示 0、不给假按钮。
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NoteView } from './NoteView'
import type { ReviewSession, ReviewSessionState } from '@/lib/clients/review'
import { createNoteViewAdapter, noteDraftStore } from '@/lib/notes/editor-adapter'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { workspaceStore } from '@/lib/workspace/workspace-store'

const NOTE = {
  id: 'note-1',
  title: '二分查找笔记',
  bodyMarkdown: '# 二分查找',
  revision: 2,
  createdAt: '2026-11-13T08:00:00+00:00',
  updatedAt: '2026-11-13T08:10:00+00:00',
  deletedAt: null,
}

const REF: ContentRef = { kind: 'note', id: NOTE.id, revision: NOTE.revision }

type Reply = { status?: number; body: unknown }

/** 只替身 `fetch`：笔记读接口固定返回 NOTE，复习会话由参数决定；
 * 组织面板（`NoteOrganizer`）读的文件夹/标签/目标给空集合。 */
function stubApi(review: Reply | ((url: string) => Reply)): string[] {
  const urls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      urls.push(url)
      const reply: Reply = url.includes('/api/review-sessions')
        ? typeof review === 'function'
          ? review(url)
          : review
        : url.includes('/api/notes/folders')
          ? { body: { items: [], unfiledCount: 0 } }
          : url.includes('/api/notes/tags')
            ? { body: { items: [] } }
            : url.includes('/api/goals')
              ? { body: { goals: [], total: 0 } }
              : { body: NOTE }
      return new Response(JSON.stringify(reply.body), {
        status: reply.status ?? 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }),
  )
  return urls
}

function session(id: string, noteId: string, state: ReviewSessionState): ReviewSession {
  return {
    id,
    scopeKind: 'note',
    scope: { noteId },
    state,
    revision: 1,
    activityId: null,
    title: null,
    createdAt: '2026-11-13T08:00:00+00:00',
    updatedAt: '2026-11-13T08:00:00+00:00',
    startedAt: null,
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
  }
}

async function renderNote() {
  const adapter = createNoteViewAdapter({ paneId: 'pane_1', tabId: 'tab_1' })
  await adapter.load(REF)
  render(
    <NoteView content={REF} paneId="pane_1" tabId="tab_1" active adapter={adapter} />,
  )
  await screen.findByTestId('note-editor')
}

/**
 * 等复习会话请求真的回来，并把它的结果 flush 进渲染。
 *
 * 「不渲染」是阴性断言：只等请求发出不够（setState 可能晚一拍），所以再走一个
 * 宏任务，确保 fetch 的 promise 链与 React 更新都已落地，断言才有意义。
 */
async function flushReviewLoad(urls: string[]): Promise<void> {
  await waitFor(() => expect(urls.some((url) => url.includes('/api/review-sessions'))).toBe(true))
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

function nextStepBar(): HTMLElement | null {
  return screen.queryByTestId('next-step-bar')
}

beforeEach(() => {
  noteDraftStore.clear(REF)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

/**
 * `nextStepBar()` 已在上方定义（按 `next-step-bar` 定位）。
 * 这里只保留“不得出现的空态句”一份；其余断言改结构（整条不渲染）。
 */
const NO_TASK_COPY = '这条笔记还没有复习任务'

describe('笔记的下一步条', () => {
  it('没有指向本笔记的会话时，给出去复习页的链接', async () => {
    stubApi({
      // 别条笔记、以及同名但不同 scope 的会话都不算。
      body: { sessions: [session('session-2', 'note-2', 'active')] },
    })
    await renderNote()

    const link = await screen.findByRole('link', { name: '这条笔记还没有复习任务' })
    expect(link).toHaveAttribute('href', '/review')
    expect(nextStepBar()?.querySelectorAll('button')).toHaveLength(0)
  })

  it('有进行中的会话时，是一个能打开该会话的按钮', async () => {
    stubApi({ body: { sessions: [session('session-1', NOTE.id, 'prepared')] } })
    await renderNote()

    const button = await screen.findByRole('button', { name: '有 1 个进行中的复习' })
    const tabsBefore = Object.values(workspaceStore.getSnapshot().layout.panes).flatMap(
      (pane) => pane.tabs,
    )

    fireEvent.click(button)

    const tabsAfter = Object.values(workspaceStore.getSnapshot().layout.panes).flatMap(
      (pane) => pane.tabs,
    )
    expect(tabsAfter).toHaveLength(tabsBefore.length + 1)
    expect(tabsAfter.at(-1)?.content).toEqual({ kind: 'review', id: 'session-1' })
  })

  it('响应条数达到 limit（窗口可能被截断）时不断言「还没有复习任务」', async () => {
    // 接口上限 200：窗口满员就看不到全部笔记会话，本笔记的会话可能被截掉。
    const sessions = Array.from({ length: 200 }, (_, index) =>
      session(`session-${index}`, 'note-2', 'active'),
    )
    stubApi({ body: { sessions } })
    await renderNote()

    const link = await screen.findByRole('link', {
      name: '复习记录较多，无法确认这条笔记是否已有任务',
    })
    expect(link).toHaveAttribute('href', '/review')
    // 窗口满员时不得断言“还没有复习任务”：整条只给出可点开的复习入口。
    expect(nextStepBar()).not.toHaveTextContent(NO_TASK_COPY)
  })

  it('200 条自述尝试占满窗口时，落在窗口外的进行中复习不会被读成「没有任务」', async () => {
    // 真实待复习会话更早（后端新会话在前），被 200 条已收尾的自述尝试挤到窗口外。
    const requested = [session('session-real', NOTE.id, 'prepared')]
    const attempts = Array.from({ length: 200 }, (_, index) =>
      session(`attempt-${index}`, NOTE.id, 'completed'),
    )
    const newestFirst = [...attempts].reverse().concat(requested)
    stubApi((url) => {
      const parsed = new URL(url, 'http://localhost')
      const limit = Number(parsed.searchParams.get('limit') ?? '50')
      return { body: { sessions: newestFirst.slice(0, Math.min(limit, 200)) } }
    })
    await renderNote()

    const link = await screen.findByRole('link', {
      name: '复习记录较多，无法确认这条笔记是否已有任务',
    })
    expect(link).toHaveAttribute('href', '/review')
    expect(nextStepBar()).not.toHaveTextContent(NO_TASK_COPY)
  })

  it('只有已结束的会话时整条不渲染', async () => {
    const urls = stubApi({
      body: { sessions: [session('session-1', NOTE.id, 'completed')] },
    })
    await renderNote()
    await flushReviewLoad(urls)

    expect(nextStepBar()).toBeNull()
    expect(nextStepBar()).toBeNull()
  })

  it('会话加载失败时整条不渲染，不显示 0', async () => {
    const urls = stubApi({ status: 500, body: { detail: { code: 'INTERNAL', message: '炸了' } } })
    await renderNote()
    await flushReviewLoad(urls)

    expect(nextStepBar()).toBeNull()
    // 不把失败画成「没有复习任务」，也不出现任何数字占位。
    // 失败不画成“没有复习任务”，也不画成“正在复习”。
    expect(nextStepBar()).toBeNull()
  })
})
