/**
 * 阅读视图渲染器（注册为 `reading` 内容类型）。
 *
 * 复用既有 `ReadingBlocks` / `ReadingSourcePanel` / `ReadingSkeleton`，不复制正文
 * 渲染逻辑；数据与可恢复状态都来自 {@link ReadingAdapter}。
 *
 * 不使用 `ReadingErrorAlert` / `ReadingUnlocatableAlert`：那两个组件内含
 * `react-router` 的 `<Link>`，而工作区视图可能在没有路由的宿主里渲染。
 *
 * 同理，来源条在这里**不给 router 链接**（`SourceBar` 的 `to`）：阅读标签已经在
 * 这次的阅读位置上，指向自身的「回到原文」是冗余动作，而且会让工作区出现第一个
 * 把 App 从 `/learning` 导到独立页的出口（`lib/workspace/open-content.ts`：对象一律
 * 以标签打开）。要切对象用上下文行右侧的步骤，它开 / 切标签，不改路由。
 *
 * 横条精简（方案 A）：正文之上只有**一行 32px 的上下文**（资料名 › 单元 · 修订 +
 * 可选下一步），长句子折进默认折叠的 `ⓘ`；底部满宽条与阅读视图自己的标题行都不
 * 再渲染。所以这里的 DOM 顺序是：上下文行 →（可选的引用跳转行）→ 资料问答区 → 正文。
 *
 * 资料问答（`ReadingQaPanel`）只是**一次一问**的入口：它不新建路由、不改
 * `registry`，也不是原文渲染器；回答的来源引用点回这里既有的引用跳转锚点。
 */

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type RefObject,
} from 'react'

import { ReadingBlocks, ReadingSkeleton, ReadingSourcePanel } from '@/components/reading'
import { ReadingContextRow } from './ReadingContextRow'
import { ReadingQaPanel } from './ReadingQaPanel'
import { ReadingSelectionPreview } from './ReadingSelectionPreview'
import type { SourceSegment } from '../../SourceBar'
import { MissingResourceView } from '../../MissingResourceView'
import type { TabRendererProps } from '../../registry'
import { isReadingAdapter, type ReadingAdapter } from './reading-adapter'
import { getLearningUnits } from '@/lib/api'
import type { LearningUnitResponse, ReadingResponse } from '@/lib/api-types'
import {
  agentSession,
  normalizedSelectionScopeKey,
  type AgentContextSelection,
} from '@/lib/agent/session-store'
import { useAgentSession } from '@/lib/agent/use-agent-session'
import {
  isSelectionCurrent,
  readReadingSelection,
  READING_SELECTION_MAX_CHARS,
  type ReadingSelectionOutcome,
  type ReadingSelectionPreview as ReadingSelectionPayload,
} from '@/lib/workspace/reading-selection'
import { openContent } from '@/lib/workspace/open-content'
import { readingSiblingSteps } from '@/lib/workspace/next-step'
import { createIdempotencyKey, createNoteExcerpt } from '@/lib/clients/notes'
import { excerptRequest } from '@/lib/workspace/note-excerpt'

export function ReadingView(props: TabRendererProps) {
  if (!isReadingAdapter(props.adapter)) {
    return <MissingResourceView reason="load-failed" detail="阅读视图缺少适配器" />
  }
  return <ReadingContent adapter={props.adapter} />
}

type SelectionPanelOutcome =
  | Exclude<ReadingSelectionOutcome, { status: 'selected' }>
  | {
      status: 'selected'
      selection: ReadingSelectionPayload
      scopeKey: string
      previewId: number
    }

type PendingConfirm = {
  scopeKey: string
  selectionKey: string
  previewId: number
}

function selectionDescriptorKey(selection: ReadingSelectionPayload): string {
  return JSON.stringify([
    selection.documentId,
    selection.learningUnitId,
    selection.contentRevisionId,
    selection.blockId,
    selection.charStart,
    selection.charEnd,
    selection.quote,
  ])
}

type ReadingSelectionPanelProps = {
  scrollRef: RefObject<HTMLDivElement | null>
  ready: boolean
  activeReading: ReadingResponse | null
  agentContext: AgentContextSelection
  question: string
  onQuestionChange: (value: string) => void
  staleFromHistory: boolean
  onSelectionHistoryChange: (active: boolean) => void
}

function ReadingSelectionPanel({
  scrollRef,
  ready,
  activeReading,
  agentContext,
  question,
  onQuestionChange,
  staleFromHistory,
  onSelectionHistoryChange,
}: ReadingSelectionPanelProps) {
  const scopeKey = normalizedSelectionScopeKey(agentContext)
  const confirmTicketRef = useRef(0)
  const previewSeqRef = useRef(0)
  const selectionSendingRef = useRef(false)
  const pendingSelectionRef = useRef<ReadingSelectionPayload | null>(null)
  const activeSelectionRef = useRef<ReadingSelectionPayload | null>(null)
  const mountedRef = useRef(true)
  const [selectionOutcome, setSelectionOutcome] = useState<SelectionPanelOutcome>({
    status: 'none',
  })
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirm | null>(null)
  const [selectionError, setSelectionError] = useState<string | null>(null)
  const [excerpt, setExcerpt] = useState<{
    status: 'idle' | 'saving' | 'saved' | 'failed'
    message: string | null
  }>({ status: 'idle', message: null })
  const excerptingRef = useRef(false)
  const currentSelection =
    selectionOutcome.status === 'selected' &&
    selectionOutcome.scopeKey === scopeKey &&
    isSelectionCurrent(selectionOutcome.selection, activeReading)
      ? selectionOutcome
      : null
  const activeSelection = currentSelection?.selection ?? null
  const localStale = selectionOutcome.status === 'selected' && currentSelection === null
  const staleSelection =
    localStale || (selectionOutcome.status === 'none' && staleFromHistory)
  const selectionSending =
    pendingConfirm !== null &&
    currentSelection !== null &&
    pendingConfirm.scopeKey === currentSelection.scopeKey &&
    pendingConfirm.previewId === currentSelection.previewId &&
    pendingConfirm.selectionKey === selectionDescriptorKey(currentSelection.selection)
  const excerpting = excerpt.status === 'saving'

  useEffect(() => {
    selectionSendingRef.current = selectionSending
  }, [selectionSending])

  const cancelSelection = useCallback(() => {
    confirmTicketRef.current += 1
    pendingSelectionRef.current = null
    activeSelectionRef.current = null
    selectionSendingRef.current = false
    setPendingConfirm(null)
    setSelectionOutcome({ status: 'none' })
    setSelectionError(null)
    window.getSelection()?.removeAllRanges()
    agentSession.invalidateSelectionPreview()
    onSelectionHistoryChange(false)
  }, [onSelectionHistoryChange])

  // 选区读取：只认正文块内部的选区，滑出或跨段只给提示，不生成可发送选段。
  useEffect(() => {
    if (!ready || !activeReading) return
    function readSelection() {
      const outcome = readReadingSelection(scrollRef.current, activeReading)
      if (outcome.status === 'selected') {
        previewSeqRef.current += 1
        confirmTicketRef.current += 1
        pendingSelectionRef.current = null
        activeSelectionRef.current = outcome.selection
        selectionSendingRef.current = false
        setPendingConfirm(null)
        setSelectionError(null)
        setExcerpt({ status: 'idle', message: null })
        setSelectionOutcome({
          status: 'selected',
          selection: outcome.selection,
          scopeKey,
          previewId: previewSeqRef.current,
        })
        onSelectionHistoryChange(true)
        return
      }
      activeSelectionRef.current = null
      setSelectionOutcome(outcome)
      onSelectionHistoryChange(false)
    }
    function onPointerUp(event: MouseEvent) {
      const target = event.target
      const element = target instanceof Element ? target : null
      if (element?.closest('[data-reading-selection-preview]')) return
      window.setTimeout(readSelection, 0)
    }
    function onKeyUp(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        if (selectionSendingRef.current) return
        cancelSelection()
        return
      }
      if (event.key === 'Shift' || event.key.startsWith('Arrow')) {
        window.setTimeout(readSelection, 0)
      }
    }
    document.addEventListener('mouseup', onPointerUp)
    document.addEventListener('keyup', onKeyUp)
    return () => {
      document.removeEventListener('mouseup', onPointerUp)
      document.removeEventListener('keyup', onKeyUp)
    }
  }, [
    ready,
    activeReading,
    scopeKey,
    scrollRef,
    cancelSelection,
    onSelectionHistoryChange,
  ])

  // 资料、修订、线程或范围变化会换掉本面板（由父层 key 触发）：
  // 旧预览连同在途确认一起作废，切回原作用域也不会复活。
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      const pending = pendingSelectionRef.current
      const active = activeSelectionRef.current
      pendingSelectionRef.current = null
      activeSelectionRef.current = null
      if (!pending && !active) return
      confirmTicketRef.current += 1
      window.getSelection()?.removeAllRanges()
      agentSession.invalidateSelectionPreview(pending ?? active ?? undefined)
    }
  }, [])

  async function confirmSelection() {
    const current = currentSelection
    if (!current || selectionSending) return
    const ticket = ++confirmTicketRef.current
    const pending: PendingConfirm = {
      scopeKey: current.scopeKey,
      previewId: current.previewId,
      selectionKey: selectionDescriptorKey(current.selection),
    }
    pendingSelectionRef.current = current.selection
    selectionSendingRef.current = true
    setPendingConfirm(pending)
    setSelectionError(null)
    const result = await agentSession.askSelection(current.selection, question)
    if (!mountedRef.current) return
    if (confirmTicketRef.current !== ticket) {
      if (pendingSelectionRef.current === current.selection) {
        pendingSelectionRef.current = null
      }
      setPendingConfirm((previous) =>
        previous &&
        previous.scopeKey === pending.scopeKey &&
        previous.previewId === pending.previewId &&
        previous.selectionKey === pending.selectionKey
          ? null
          : previous,
      )
      return
    }
    pendingSelectionRef.current = null
    selectionSendingRef.current = false
    setPendingConfirm(null)
    if (!result.ok) {
      setSelectionError(result.message)
      return
    }
    activeSelectionRef.current = null
    window.getSelection()?.removeAllRanges()
    setSelectionOutcome({ status: 'none' })
    onSelectionHistoryChange(false)
  }

  /**
   * 「摘录到笔记」：唯一一个把选段写成笔记的动作，且只在一个显式点击上发生。
   *
   * 请求里只带定位字段（{@link excerptRequest}）：服务端用既有的选段核对重验文本
   * 与修订，不通过就不写库。成功后打开那条笔记（同类内容只切焦点），选段随之作废；
   * 失败时保留选区与可以重试的提示，不假装已经摘录。
   */
  async function excerptSelection() {
    const current = currentSelection
    if (!current || excerptingRef.current || selectionSending) return
    excerptingRef.current = true
    setExcerpt({ status: 'saving', message: null })
    try {
      const result = await createNoteExcerpt({
        idempotencyKey: createIdempotencyKey(),
        selection: excerptRequest(current.selection),
      })
      if (!mountedRef.current) return
      setExcerpt({
        status: 'saved',
        message: `已摘录为笔记「${result.note.title}」，可在笔记里继续编辑。`,
      })
      activeSelectionRef.current = null
      window.getSelection()?.removeAllRanges()
      setSelectionOutcome({ status: 'none' })
      onSelectionHistoryChange(false)
      openContent({ kind: 'note', id: result.note.id })
    } catch (error) {
      if (!mountedRef.current) return
      setExcerpt({
        status: 'failed',
        message:
          error instanceof Error && error.message
            ? error.message
            : '摘录失败，请稍后重试。',
      })
    } finally {
      excerptingRef.current = false
    }
  }

  return (
    <>
      {activeSelection ? (
        <ReadingSelectionPreview
          selection={activeSelection}
          question={question}
          onQuestionChange={onQuestionChange}
          sending={selectionSending}
          error={selectionError}
          onConfirm={() => void confirmSelection()}
          onCancel={cancelSelection}
          onExcerpt={() => void excerptSelection()}
          excerpting={excerpting}
          excerptError={excerpt.status === 'failed' ? excerpt.message : null}
        />
      ) : null}
      {excerpt.status === 'saved' && excerpt.message ? (
        <p
          role="status"
          data-testid="reading-excerpt-notice"
          className="shrink-0 border-t border-[var(--border)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          {excerpt.message}
        </p>
      ) : null}
      {selectionOutcome.status === 'too-long' ? (
        <p
          role="status"
          data-testid="reading-selection-notice"
          className="shrink-0 border-t border-[var(--border)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          选段 {selectionOutcome.length} 字，超过 {READING_SELECTION_MAX_CHARS} 字上限；请缩小选区后再问教练。
        </p>
      ) : null}
      {selectionOutcome.status === 'cross-block' ? (
        <p
          role="status"
          data-testid="reading-selection-notice"
          className="shrink-0 border-t border-[var(--border)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          请在同一段落内选择原文；跨段落的选区不会发送。
        </p>
      ) : null}
      {selectionOutcome.status === 'unavailable' ? (
        <p
          role="status"
          data-testid="reading-selection-notice"
          className="shrink-0 border-t border-[var(--border)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          该单元缺少可核对的修订号，无法发送选段。
        </p>
      ) : null}
      {staleSelection ? (
        <p
          role="status"
          data-testid="reading-selection-notice"
          className="shrink-0 border-t border-[var(--border)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          资料、修订或学习上下文已经切换，旧选区预览已失效；请重新选择原文后再问教练。
        </p>
      ) : null}
    </>
  )
}

function ReadingContent({ adapter }: { adapter: ReadingAdapter }) {
  const model = adapter.readingModel
  const snapshot = useSyncExternalStore(model.subscribe, model.getSnapshot, model.getSnapshot)
  const agentContext = useAgentSession().context.selection
  const activeReading = snapshot.status === 'ready' ? snapshot.reading : null
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const restoredRef = useRef(false)
  const [selectionQuestion, setSelectionQuestion] = useState('这里什么意思？')
  const [hasSelectionHistory, setHasSelectionHistory] = useState(false)
  const selectionPanelKey = JSON.stringify([
    normalizedSelectionScopeKey(agentContext),
    activeReading
      ? [
          activeReading.documentId,
          activeReading.learningUnitId,
          activeReading.contentRevisionId,
          activeReading.blocks.map((block) => [block.id, block.text]),
        ]
      : null,
  ])
  /**
   * 兄弟单元只用于「上一个 / 下一个单元」。
   *
   * 事实来源是既有读接口 `GET /api/documents/{id}/learning-units`（学习地图用的同一个），
   * 不新增后端、不排序：直接沿用响应顺序。读取失败或还没回来就是 `null`，
   * 上下文行右侧据此**整块不渲染**。
   */
  const [siblingLoad, setSiblingLoad] = useState<{
    documentId: string
    units: LearningUnitResponse[] | null
  } | null>(null)
  const documentId = snapshot.reading?.documentId ?? null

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

  // 兄弟单元按资料 ID 读取一次；失败记 null（不派生、不占位）。
  // 不在 effect 里同步 setState：先靠 `documentId` 对齐，避免切资料时用到上一份的单元。
  useEffect(() => {
    if (!documentId) return
    let cancelled = false
    void (async () => {
      try {
        const response = await getLearningUnits(documentId)
        if (!cancelled) setSiblingLoad({ documentId, units: response.units })
      } catch {
        if (!cancelled) setSiblingLoad({ documentId, units: null })
      }
    })()
    return () => {
      cancelled = true
    }
  }, [documentId])

  const reading = snapshot.reading
  const targets = reading ? chunkTargets(reading) : []
  // 问答引用只能点到正文里真实存在的锚点：能定位的集合与正文来自同一份数据。
  const locatableChunkIds = reading ? chunkIdSet(reading) : EMPTY_CHUNK_IDS
  const nextSteps = readingSiblingSteps({
    learningUnitId: reading?.learningUnitId ?? null,
    units: siblingLoad && siblingLoad.documentId === documentId ? siblingLoad.units : null,
  })

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="reading-view">
      {reading ? (
        <ReadingContextRow
          segments={sourceSegments(reading)}
          status={sourceStatus(reading)}
          label="阅读来源"
          notLinkableReason="已经在这次的阅读位置（右侧就是正文与来源面板），来源条不承担导航"
          steps={nextSteps}
          onOpen={(step) => openContent(step.content)}
        />
      ) : null}
      {targets.length > 0 ? (
        <nav aria-label="引用跳转" className="flex max-w-full flex-wrap gap-1 border-b border-[var(--border)] px-3 py-1">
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

      {/* 资料问答：入口在这里（阅读视图），一次一问；`documentId` 变了就整体重置。 */}
      {reading ? (
        <ReadingQaPanel
          key={reading.documentId}
          documentId={reading.documentId}
          onLocate={(chunkId) => model.setChunkId(chunkId)}
          locatableChunkIds={locatableChunkIds}
        />
      ) : null}

      <div
        ref={scrollRef}
        data-testid="reading-scroll"
        className="min-h-0 flex-1 overflow-auto p-3"
        onScroll={(event) => model.setScrollTop(event.currentTarget.scrollTop)}
      >
        {body(snapshot, model.setChunkId)}
      </div>
      <ReadingSelectionPanel
        key={selectionPanelKey}
        scrollRef={scrollRef}
        ready={snapshot.status === 'ready'}
        activeReading={activeReading}
        agentContext={agentContext}
        question={selectionQuestion}
        onQuestionChange={setSelectionQuestion}
        staleFromHistory={hasSelectionHistory}
        onSelectionHistoryChange={setHasSelectionHistory}
      />
    </div>
  )
}

/** 来源条只放真实字段：资料标题、单元 + 修订（`reading-meta` 钩子保持原样）。 */
function sourceSegments(reading: ReadingResponse): SourceSegment[] {
  return [
    { key: 'document', text: reading.documentTitle },
    {
      key: 'unit',
      text: `${reading.unitTitle} · 修订 ${reading.contentRevisionId ?? '未知'}`,
      testId: 'reading-meta',
    },
  ]
}

/** 状态位只陈述 `ReadingResponse` 里已有的状态字段，不推断定位质量。 */
function sourceStatus(reading: ReadingResponse): string | null {
  const parts: string[] = []
  if (reading.status === 'UNLOCATABLE') parts.push('无法定位原文')
  else if (reading.status === 'PAGE_SCOPE') parts.push('按页定位')
  if (reading.limitations.length > 0) parts.push(`有 ${reading.limitations.length} 条限制说明`)
  return parts.length > 0 ? parts.join(' · ') : null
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

const EMPTY_CHUNK_IDS: ReadonlySet<string> = new Set<string>()

/** 当前正文里存在锚点的全部 chunk（引用列表据此决定能不能点）。 */
function chunkIdSet(reading: ReadingResponse): ReadonlySet<string> {
  const ids = new Set<string>()
  for (const block of reading.blocks) {
    for (const chunkId of block.chunkIds) ids.add(chunkId)
  }
  return ids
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
