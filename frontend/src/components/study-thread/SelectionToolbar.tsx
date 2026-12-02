/**
 * 划词微浮条（#216 S3）：选中正文后出现两个按钮——`问教练` / `记进坑点`。
 *
 * 边界：
 * - 选区读取、锚点推导、引文规整归 `lib/study-thread/selection.ts`；
 * - 本组件只管「什么时候出现、出现在哪、点了回调什么」，不发请求、不写笔记；
 * - 没有选中内容时不渲染任何东西；按钮是 `mousedown` 不抢焦点的那种操作吗——不是，
 *   所以按钮上 `onMouseDown` 阻止默认行为，避免点按钮时选区先被清掉。
 * - 位置是 `fixed` + 选区矩形：滚动、窗口尺寸变化、Retina 都不需要第二次计算，
 *   只在出现时算一次；滚动时收起（会话里选区已经跑掉了）。
 */

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { MessageSquare, StickyNote } from 'lucide-react'

import { Icon } from '@/components/ui/icon'
import {
  computeFloatingToolbarPosition,
  type SelectionAnchorRect,
} from '@/lib/motion'
import {
  anchorLabel,
  readQuoteWithin,
  type QuoteSelection,
} from '@/lib/study-thread/selection'

type ToolbarPosition = { top: number; left: number }

const DEFAULT_TOOLBAR_SIZE = { width: 240, height: 40 }

export type SelectionToolbarProps = {
  /** 引文所属资料/单元名，写进教练 prompt 的出处。 */
  sourceTitle: string | null
  onAskCoach: (selection: QuoteSelection) => void
  onSavePitfall: (selection: QuoteSelection) => void
  children: ReactNode
}

function selectionAnchorRect(): SelectionAnchorRect | null {
  const selection = window.getSelection()
  if (!selection || selection.rangeCount === 0) return null
  const range = selection.getRangeAt(0)
  // 有的环境（旧引擎、部分内嵌 WebView）不给 Range 矩形；那时退回左上角，
  // 而不是抛错让浮条整个不出现。
  const rect = typeof range.getBoundingClientRect === 'function' ? range.getBoundingClientRect() : null
  if (!rect) return null
  return {
    top: rect.top,
    bottom: rect.bottom,
    left: rect.left,
    width: rect.width,
  }
}

function initialToolbarPosition(anchor: SelectionAnchorRect | null): ToolbarPosition {
  if (!anchor) return { top: 8, left: 8 }
  const { top, left } = computeFloatingToolbarPosition(
    anchor,
    { width: window.innerWidth, height: window.innerHeight },
    DEFAULT_TOOLBAR_SIZE,
  )
  return { top, left }
}

export function SelectionToolbar({
  sourceTitle,
  onAskCoach,
  onSavePitfall,
  children,
}: SelectionToolbarProps) {
  const rootRef = useRef<HTMLDivElement | null>(null)
  const toolbarRef = useRef<HTMLDivElement | null>(null)
  const [selection, setSelection] = useState<{
    read: QuoteSelection
    anchor: SelectionAnchorRect | null
    at: ToolbarPosition
  } | null>(null)

  const hide = useCallback(() => setSelection(null), [])

  useEffect(() => {
    function readSelection() {
      const read = readQuoteWithin(rootRef.current)
      if (!read) {
        hide()
        return
      }
      const anchor = selectionAnchorRect()
      setSelection({ read, anchor, at: initialToolbarPosition(anchor) })
    }

    function onPointerUp(event: MouseEvent) {
      // 点在浮条自己身上时不要重算（按钮的点击不能被选区刷新吞掉）。
      // 事件目标可能不是元素（document / 文本节点），所以先确认它有 closest。
      const target = event.target
      const element = target instanceof Element ? target : null
      if (element?.closest('[data-selection-toolbar]')) return
      // 等浏览器把新选区落到 DOM 上再读。
      window.setTimeout(readSelection, 0)
    }

    function onKeyUp(event: KeyboardEvent) {
      if (event.key === 'Shift' || event.key.startsWith('Arrow')) {
        window.setTimeout(readSelection, 0)
      }
      if (event.key === 'Escape') hide()
    }

    document.addEventListener('mouseup', onPointerUp)
    document.addEventListener('keyup', onKeyUp)
    window.addEventListener('scroll', hide, true)
    return () => {
      document.removeEventListener('mouseup', onPointerUp)
      document.removeEventListener('keyup', onKeyUp)
      window.removeEventListener('scroll', hide, true)
    }
  }, [hide])

  useLayoutEffect(() => {
    const anchor = selection?.anchor
    const toolbar = toolbarRef.current
    if (!anchor || !toolbar) return
    const rect = toolbar.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return
    const next = computeFloatingToolbarPosition(
      anchor,
      { width: window.innerWidth, height: window.innerHeight },
      { width: rect.width, height: rect.height },
    )
    setSelection((current) => {
      if (!current || (current.at.top === next.top && current.at.left === next.left)) {
        return current
      }
      return { ...current, at: { top: next.top, left: next.left } }
    })
  }, [selection?.read.quote, selection?.anchor])

  function act(callback: (selection: QuoteSelection) => void) {
    if (!selection) return
    callback(selection.read)
    hide()
  }

  const location = selection ? anchorLabel(selection.read.anchor) : null

  return (
    <div ref={rootRef} className="contents">
      {children}
      {selection && (
        <div
          ref={toolbarRef}
          data-selection-toolbar=""
          data-testid="selection-toolbar"
          role="toolbar"
          aria-label="划词操作"
          style={{ position: 'fixed', top: selection.at.top, left: selection.at.left }}
          className="motion-popover-enter z-30 flex items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--panel-bg)] p-1 shadow-lg"
        >
          <button
            type="button"
            data-testid="selection-ask-coach"
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => act(onAskCoach)}
            className="inline-flex min-h-8 items-center gap-1 whitespace-nowrap rounded-full px-3 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          >
            <Icon icon={MessageSquare} className="h-4 w-4" />
            问教练
          </button>
          <button
            type="button"
            data-testid="selection-save-pitfall"
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => act(onSavePitfall)}
            className="inline-flex min-h-8 items-center gap-1 whitespace-nowrap rounded-full px-3 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          >
            <Icon icon={StickyNote} className="h-4 w-4" />
            记进坑点
          </button>
          {location && (
            <span className="px-2 text-xs tabular-nums text-[var(--muted)]">{location}</span>
          )}
          {!location && sourceTitle && (
            <span className="px-2 text-xs text-[var(--muted)]">{sourceTitle}</span>
          )}
        </div>
      )}
    </div>
  )
}
