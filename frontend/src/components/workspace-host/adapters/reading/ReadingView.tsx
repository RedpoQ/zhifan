/**
 * 阅读视图渲染器（注册为 `reading` 内容类型）。
 *
 * 复用既有 `ReadingBlocks` / `ReadingSourcePanel` / `ReadingSkeleton`，不复制正文
 * 渲染逻辑；数据与可恢复状态都来自 {@link ReadingAdapter}。
 *
 * 不使用 `ReadingErrorAlert` / `ReadingUnlocatableAlert`：那两个组件内含
 * `react-router` 的 `<Link>`，而工作区视图可能在没有路由的宿主里渲染。
 */

import { useEffect, useRef, useSyncExternalStore } from 'react'

import { ReadingBlocks, ReadingSkeleton, ReadingSourcePanel } from '@/components/reading'
import { MissingResourceView } from '../../MissingResourceView'
import type { TabRendererProps } from '../../registry'
import { isReadingAdapter, type ReadingAdapter } from './reading-adapter'
import type { ReadingResponse } from '@/lib/api-types'

export function ReadingView(props: TabRendererProps) {
  if (!isReadingAdapter(props.adapter)) {
    return <MissingResourceView reason="load-failed" detail="阅读视图缺少适配器" />
  }
  return <ReadingContent adapter={props.adapter} />
}

function ReadingContent({ adapter }: { adapter: ReadingAdapter }) {
  const model = adapter.readingModel
  const snapshot = useSyncExternalStore(model.subscribe, model.getSnapshot, model.getSnapshot)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const restoredRef = useRef(false)

  // 滚动恢复：正文真正渲染之后再设一次（否则容器高度为 0，位置会被清掉）。
  useEffect(() => {
    if (snapshot.status !== 'ready' || restoredRef.current) return
    const element = scrollRef.current
    if (!element) return
    element.scrollTop = model.getScrollTop()
    restoredRef.current = true
  }, [model, snapshot.status])

  // 引用跳转：定位到块的 chunk 锚点（jsdom 没有 scrollIntoView 时静默跳过）。
  useEffect(() => {
    const chunkId = snapshot.chunkId
    if (!chunkId || snapshot.status !== 'ready') return
    const scroller = scrollRef.current
    if (!scroller) return
    const anchor = queryById(scroller, `chunk-${chunkId}`)
    anchor?.scrollIntoView?.({ block: 'start' })
  }, [snapshot.chunkId, snapshot.status])

  const reading = snapshot.reading
  const targets = reading ? chunkTargets(reading) : []

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="reading-view">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-3 py-2">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-[var(--ink)]">
            {reading ? reading.documentTitle : '阅读'}
          </p>
          <p className="truncate text-xs text-[var(--secondary)]" data-testid="reading-meta">
            {reading
              ? `${reading.unitTitle} · 修订 ${reading.contentRevisionId ?? '未知'}`
              : '提取正文（不是原件）'}
          </p>
        </div>
        {targets.length > 0 ? (
          <nav aria-label="引用跳转" className="flex max-w-full flex-wrap gap-1">
            {targets.map((target) => (
              <button
                key={target.chunkId}
                type="button"
                aria-label={`定位引用 ${target.chunkId}`}
                aria-pressed={snapshot.chunkId === target.chunkId}
                onClick={() => model.setChunkId(target.chunkId)}
                className={
                  snapshot.chunkId === target.chunkId
                    ? 'rounded-lg bg-[var(--accent)] px-2 py-1 text-xs font-semibold text-[var(--primary)]'
                    : 'rounded-lg px-2 py-1 text-xs text-[var(--secondary)] hover:bg-[var(--state-hover)]'
                }
              >
                {target.label}
              </button>
            ))}
          </nav>
        ) : null}
      </header>

      <div
        ref={scrollRef}
        data-testid="reading-scroll"
        className="min-h-0 flex-1 overflow-auto p-3"
        onScroll={(event) => model.setScrollTop(event.currentTarget.scrollTop)}
      >
        {body(snapshot, model.setChunkId)}
      </div>
    </div>
  )
}

function body(
  snapshot: ReturnType<ReadingAdapter['readingModel']['getSnapshot']>,
  retryChunk: (chunkId: string | null) => void,
) {
  if (snapshot.status === 'idle' || snapshot.status === 'loading') return <ReadingSkeleton />

  if (snapshot.status === 'error' || !snapshot.reading) {
    return (
      <div role="alert" className="space-y-2 p-3 text-sm text-[var(--secondary)]">
        <p className="font-semibold text-[var(--ink)]">读取正文失败</p>
        <p>{snapshot.error ?? '未知错误'}</p>
      </div>
    )
  }

  if (snapshot.reading.status === 'UNLOCATABLE') {
    return (
      <div role="status" className="space-y-2 p-3 text-sm text-[var(--secondary)]">
        <p className="font-semibold text-[var(--ink)]">无法定位原文</p>
        <p>该单元修订缺少可靠的正文锚点，这里不显示未验证的引用。</p>
      </div>
    )
  }

  return (
    <div className="grid min-w-0 grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_18rem]">
      <div className="min-w-0">
        <ReadingBlocks reading={snapshot.reading} chunkId={snapshot.chunkId} />
        {snapshot.chunkId ? (
          <button
            type="button"
            onClick={() => retryChunk(null)}
            className="mt-2 rounded-lg px-2 py-1 text-xs text-[var(--secondary)] hover:bg-[var(--state-hover)]"
          >
            取消定位
          </button>
        ) : null}
      </div>
      <ReadingSourcePanel reading={snapshot.reading} />
    </div>
  )
}

/** 跳转按钮：每个块的第一批 chunk，标签取页号/幻灯片号或小节名。 */
function chunkTargets(reading: ReadingResponse): { chunkId: string; label: string }[] {
  const seen = new Set<string>()
  const targets: { chunkId: string; label: string }[] = []

  for (const block of reading.blocks) {
    for (const chunkId of block.chunkIds) {
      if (seen.has(chunkId)) continue
      seen.add(chunkId)
      targets.push({
        chunkId,
        label: block.number !== null && block.number !== undefined
          ? `${block.locationType === 'slide' ? '幻灯片' : '第'} ${block.number}${block.locationType === 'slide' ? '' : ' 页'}`
          : (block.section ?? block.id),
      })
    }
  }

  return targets
}

/**
 * 按 id 在容器内查找锚点。
 *
 * 多个 pane 可能同时显示同一 unit，`ReadingBlocks` 的 `id="chunk-…"` 会重复，所以
 * 不能直接用 `document.getElementById`；这里把查找限定在当前滚动容器内。
 */
function queryById(container: HTMLElement, id: string): HTMLElement | null {
  try {
    return container.querySelector<HTMLElement>(`[id="${id}"]`)
  } catch {
    return null
  }
}
