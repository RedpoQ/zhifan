import { useCallback, useEffect, useRef, useState } from 'react'

import { Search } from 'lucide-react'

import { Icon } from '@/components/ui/icon'
import { Button } from '@/components/ui/button'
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
const SEARCH_DEBOUNCE_MS = 200

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return '搜索失败，请稍后重试。'
}

export function NoteSearch({ onOpen, pageSize = DEFAULT_PAGE_SIZE, search = searchNotes }: NoteSearchProps) {
  const [query, setQuery] = useState('')
  const [state, setState] = useState<SearchState>({ status: 'idle' })
  const debounceTimerRef = useRef<number | null>(null)
  const requestSeqRef = useRef(0)

  const clearDebounce = useCallback(() => {
    if (debounceTimerRef.current !== null) {
      window.clearTimeout(debounceTimerRef.current)
      debounceTimerRef.current = null
    }
  }, [])

  const run = useCallback(
    async (text: string, offset: number) => {
      clearDebounce()
      const seq = ++requestSeqRef.current
      setState({ status: 'loading' })
      try {
        const result = await search({ query: text, limit: pageSize, offset })
        if (requestSeqRef.current !== seq) return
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
        if (requestSeqRef.current !== seq) return
        setState({ status: 'error', message: messageOf(error) })
      }
    },
    [clearDebounce, pageSize, search],
  )

  useEffect(() => clearDebounce, [clearDebounce])

  function handleQueryChange(nextValue: string) {
    setQuery(nextValue)
    clearDebounce()
    const trimmed = nextValue.trim()
    if (!trimmed) {
      requestSeqRef.current += 1
      setState((current) => (current.status === 'idle' ? current : { status: 'idle' }))
      return
    }
    debounceTimerRef.current = window.setTimeout(() => {
      debounceTimerRef.current = null
      void run(trimmed, 0)
    }, SEARCH_DEBOUNCE_MS)
  }

  const ready = state.status === 'ready' ? state : null
  const pageStart = ready ? ready.offset + 1 : 0
  const pageEnd = ready ? ready.offset + ready.hits.length : 0
  const hasPrev = Boolean(ready && ready.offset > 0)
  const hasNext = Boolean(ready && ready.offset + ready.hits.length < ready.total)

  return (
    <section data-testid="note-search" className="flex flex-col gap-3">
      <form
        className="flex min-h-12 items-center gap-2 rounded-control bg-[var(--surface-soft)] px-4 text-[var(--muted)] focus-within:ring-1 focus-within:ring-[var(--ring)]"
        onSubmit={(event) => {
          event.preventDefault()
          clearDebounce()
          const text = query.trim()
          if (!text) {
            requestSeqRef.current += 1
            setState({ status: 'idle' })
            return
          }
          void run(text, 0)
        }}
      >
        <label htmlFor="note-search-input" className="sr-only">
          搜索笔记
        </label>
        <Icon icon={Search} className="size-4" iconClassName="size-4" />
        <input
          id="note-search-input"
          data-testid="note-search-input"
          type="search"
          value={query}
          onChange={(event) => handleQueryChange(event.target.value)}
          placeholder="搜索笔记标题或正文…"
          className="h-10 min-w-0 flex-1 bg-transparent text-sm text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-none"
        />
        <Button
          type="submit"
          variant="secondary"
          data-testid="note-search-submit"
          className={query || state.status !== 'idle' ? 'min-h-8 px-3 text-xs' : 'sr-only focus:not-sr-only'}
        >
          搜索
        </Button>
      </form>

      {state.status === 'idle' ? (
        <p data-testid="note-search-idle" className="sr-only">
          输入关键词即可实时搜索笔记。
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
          className="flex flex-wrap items-center gap-3 rounded-card bg-[var(--surface-soft)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          <span>{state.message}</span>
          <Button
            type="button"
            variant="secondary"
            data-testid="note-search-retry"
            onClick={() => {
              const text = query.trim()
              if (text) void run(text, 0)
            }}
            className="min-h-8 px-3 py-1 text-xs"
          >
            重试
          </Button>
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
          <ol data-testid="note-search-results" className="flex flex-col divide-y divide-[var(--border-soft)] rounded-card border border-[var(--border)] bg-[var(--panel-bg)]">
            {ready.hits.map((hit) => (
              <li key={hit.id}>
                <button
                  type="button"
                  data-testid={`note-search-hit-${hit.id}`}
                  onClick={() => onOpen?.(hit)}
                  className="w-full px-4 py-3 text-left transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                >
                  <span className="block text-sm font-semibold text-[var(--ink)]">{hit.title}</span>
                  {hit.folderId ? null : (
                    <span className="mt-1 block text-xs text-[var(--secondary)]">未整理</span>
                  )}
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
            <Button
              type="button"
              variant="secondary"
              data-testid="note-search-prev"
              disabled={!hasPrev}
              onClick={() => void run(ready.query, Math.max(0, ready.offset - ready.limit))}
              className="min-h-8 px-3 py-1 text-xs"
            >
              上一页
            </Button>
            <Button
              type="button"
              variant="secondary"
              data-testid="note-search-next"
              disabled={!hasNext}
              onClick={() => void run(ready.query, ready.offset + ready.limit)}
              className="min-h-8 px-3 py-1 text-xs"
            >
              下一页
            </Button>
          </div>
        </>
      ) : null}
    </section>
  )
}
