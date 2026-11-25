/**
 * 笔记搜索（W4-03）：全文检索标题与正文。
 *
 * 边界：
 * - 数据只经 `lib/clients/notes.ts`（内部再经 `getTransport()`），组件不碰 `fetch`；
 * - 三种状态严格分开（计划 §10）：
 *   **未搜索**（idle）、**没有匹配**（ready + total 0，显示“没有匹配”）、
 *   **请求失败**（error，显示错误与重试）——空列表绝不用来掩盖失败；
 * - `mode === 'substring'` 时明确提示“短查询走子串匹配”：FTS5 trigram 需要至少三个
 *   字符，界面不能把“查不到”说成“没有这篇笔记”；
 * - 结果点击交给宿主回调 `onOpen`：本组件不挂路由，也不知道中央视图怎么打开。
 */

import { useCallback, useState } from 'react'

import { searchNotes, type NoteSearchHit, type NoteSearchMode } from '@/lib/clients/notes'

export type NoteSearchProps = {
  /** 点击一条结果：宿主负责在新标签/中央视图打开它。 */
  onOpen?: (hit: NoteSearchHit) => void
  pageSize?: number
  /** 测试或嵌入时可注入；默认用领域 client。 */
  search?: typeof searchNotes
}

type SearchState =
  | { status: 'idle' }
  | { status: 'loading' }
  | {
      status: 'ready'
      query: string
      hits: NoteSearchHit[]
      total: number
      offset: number
      limit: number
      mode: NoteSearchMode
    }
  | { status: 'error'; message: string }

const DEFAULT_PAGE_SIZE = 10

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return '搜索失败，请稍后重试。'
}

export function NoteSearch({ onOpen, pageSize = DEFAULT_PAGE_SIZE, search = searchNotes }: NoteSearchProps) {
  const [query, setQuery] = useState('')
  const [state, setState] = useState<SearchState>({ status: 'idle' })

  const run = useCallback(
    async (text: string, offset: number) => {
      setState({ status: 'loading' })
      try {
        const result = await search({ query: text, limit: pageSize, offset })
        setState({
          status: 'ready',
          query: text,
          hits: result.items,
          total: result.total,
          offset: result.offset,
          limit: result.limit,
          mode: result.mode,
        })
      } catch (error) {
        setState({ status: 'error', message: messageOf(error) })
      }
    },
    [pageSize, search],
  )

  const ready = state.status === 'ready' ? state : null
  const pageStart = ready ? ready.offset + 1 : 0
  const pageEnd = ready ? ready.offset + ready.hits.length : 0
  const hasPrev = Boolean(ready && ready.offset > 0)
  const hasNext = Boolean(ready && ready.offset + ready.hits.length < ready.total)

  return (
    <section data-testid="note-search" className="flex flex-col gap-3 px-4 py-3">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          const text = query.trim()
          if (!text) {
            setState({ status: 'idle' })
            return
          }
          void run(text, 0)
        }}
      >
        <label htmlFor="note-search-input" className="text-xs font-semibold text-[var(--ink)]">
          搜索笔记
        </label>
        <input
          id="note-search-input"
          data-testid="note-search-input"
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="输入标题或正文中的词"
          className="min-h-8 min-w-0 flex-1 rounded-lg border border-[var(--field-border)] px-2 text-xs text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        />
        <button
          type="submit"
          data-testid="note-search-submit"
          className="inline-flex min-h-8 items-center rounded-lg bg-[var(--primary)] px-3 text-xs font-semibold text-[var(--on-primary)]"
        >
          搜索
        </button>
      </form>

      {state.status === 'idle' ? (
        <p data-testid="note-search-idle" className="text-xs text-[var(--secondary)]">
          输入关键词后回车开始搜索。
        </p>
      ) : null}

      {state.status === 'loading' ? (
        <p role="status" data-testid="note-search-loading" className="text-xs text-[var(--secondary)]">
          正在搜索…
        </p>
      ) : null}

      {state.status === 'error' ? (
        <div
          role="alert"
          data-testid="note-search-error"
          className="flex flex-wrap items-center gap-3 rounded-xl bg-[var(--surface-soft)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          <span>{state.message}</span>
          <button
            type="button"
            data-testid="note-search-retry"
            onClick={() => {
              const text = query.trim()
              if (text) void run(text, 0)
            }}
            className="rounded-lg border border-[var(--border)] px-2 py-1 font-semibold"
          >
            重试
          </button>
        </div>
      ) : null}

      {ready && ready.total === 0 ? (
        <p role="status" data-testid="note-search-empty" className="text-xs text-[var(--secondary)]">
          没有匹配「{ready.query}」的笔记。
        </p>
      ) : null}

      {ready && ready.mode === 'substring' ? (
        <p data-testid="note-search-mode" className="text-xs text-[var(--secondary)]">
          短查询使用子串匹配（全文索引需要至少三个字符）。
        </p>
      ) : null}

      {ready && ready.hits.length > 0 ? (
        <>
          <ol data-testid="note-search-results" className="flex flex-col gap-2">
            {ready.hits.map((hit) => (
              <li key={hit.id}>
                <button
                  type="button"
                  data-testid={`note-search-hit-${hit.id}`}
                  onClick={() => onOpen?.(hit)}
                  className="w-full rounded-xl border border-[var(--border)] px-3 py-2 text-left hover:bg-[var(--state-hover)]"
                >
                  <span className="block text-sm font-semibold text-[var(--ink)]">{hit.title}</span>
                  <span className="mt-1 block text-xs text-[var(--secondary)]">
                    revision {hit.revision}
                    {hit.folderId ? '' : ' · 未整理'}
                  </span>
                  {hit.excerpt ? (
                    <span className="mt-1 block text-xs leading-5 text-[var(--secondary)]">
                      {hit.excerpt}
                    </span>
                  ) : null}
                </button>
              </li>
            ))}
          </ol>
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--secondary)]">
            <span data-testid="note-search-count">
              {pageStart}–{pageEnd} / {ready.total}
            </span>
            <button
              type="button"
              data-testid="note-search-prev"
              disabled={!hasPrev}
              onClick={() => void run(ready.query, Math.max(0, ready.offset - ready.limit))}
              className="inline-flex min-h-8 items-center rounded-lg border border-[var(--border)] px-2 disabled:opacity-40"
            >
              上一页
            </button>
            <button
              type="button"
              data-testid="note-search-next"
              disabled={!hasNext}
              onClick={() => void run(ready.query, ready.offset + ready.limit)}
              className="inline-flex min-h-8 items-center rounded-lg border border-[var(--border)] px-2 disabled:opacity-40"
            >
              下一页
            </button>
          </div>
        </>
      ) : null}
    </section>
  )
}
