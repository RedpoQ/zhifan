/**
 * 单个分区（pane）的标签条。
 *
 * 同一个组件有两种外壳（`variant`），标签语义完全一致：
 * - `'pane'`（默认）：画在分区卡片顶部，40px 行 + 底边；分屏 ≥2 个分区时每个分区
 *   各一条；
 * - `'topbar'`：单分区时由 `AppShell` 画进中央顶栏的那一行（36px 外壳里不额外撑高、
 *   不加第二条分隔线），参考图上「内容标签」就在这一行。
 *
 * 标签多时不换行（`flex-wrap` 会把顶栏撑高、把内容挤下去），改为横向滚动；＋ 永远
 * 固定在标签之后，标签再多也不会被滚走。
 *
 * 滚轮：顶栏变体把**纵向**滚轮映射成横向滚动（机制取自 Obsidian `WorkspaceTabs` 的
 * `HD`：`scrollLeft += delta` + `passive:false` 的 `preventDefault`）。适配边界见
 * 下方 `onWheel`：只在这个方向的滚动空间还有效时接管，缩放/横向手势/不溢出都不劫持。
 *
 * 键盘替代拖拽：`←/→` 切换、`Home/End` 首尾、`Delete/Backspace` 关闭。
 * 拖拽移动标签引用（不复制内容）：`dragstart` 只写 `tabId`，落到哪个 pane 由
 * 目标分区决定，store 负责解析源分区。
 */

import { useEffect, useLayoutEffect, useRef, type DragEvent, type KeyboardEvent } from 'react'
import { Columns2, X } from 'lucide-react'

import { OpenContentButton } from './OpenContentButton'
import { MOTION_DURATION_MICRO, animateTransform } from '@/lib/motion'
import { contentKindLabel, isUnresolvedContent } from '@/lib/workspace/content-ref'
import type { Pane, Tab } from '@/lib/workspace/layout'
import type { WorkspaceStore } from '@/lib/workspace/workspace-store'
import { tabTitleFor, useTabTitlesVersion } from './tab-titles'

/** 笔记标题还没加载时的真实状态：不回退成 kind 名，更不用内部 id 顶替。 */
export const NOTE_TITLE_PENDING = '标题尚未加载的笔记'

export type TabStripVariant = 'pane' | 'topbar'

export interface TabStripProps {
  paneId: string
  pane: Pane
  store: WorkspaceStore
  focused: boolean
  variant?: TabStripVariant
}

export function TabStrip({ paneId, pane, store, focused, variant = 'pane' }: TabStripProps) {
  // 订阅标题缓存：视图加载完成后报告标题，这里只负责重渲染。
  useTabTitlesVersion()
  const topbar = variant === 'topbar'
  const listRef = useRef<HTMLDivElement>(null)
  const prevTabLeftRef = useRef<Map<string, number>>(new Map())
  const hasTabs = pane.tabs.length > 0
  const tabOrderKey = pane.tabs.map((tab) => tab.tabId).join('|')

  useLayoutEffect(() => {
    const list = listRef.current
    if (!list) {
      prevTabLeftRef.current.clear()
      return
    }
    const nextLeft = new Map<string, number>()
    const items = list.querySelectorAll<HTMLElement>('[data-tab-item]')
    items.forEach((item) => {
      const tabId = item.getAttribute('data-tab-item')
      if (!tabId) return
      const currentLeft = item.offsetLeft
      nextLeft.set(tabId, currentLeft)
      const previousLeft = prevTabLeftRef.current.get(tabId)
      if (previousLeft !== undefined) {
        const dx = previousLeft - currentLeft
        if (Math.abs(dx) > 1) {
          animateTransform(
            item,
            [{ transform: `translateX(${dx}px)` }, { transform: 'translateX(0)' }],
            { duration: MOTION_DURATION_MICRO },
          )
        }
      }
    })
    prevTabLeftRef.current = nextLeft
  }, [paneId, tabOrderKey])

  /**
   * 纵向滚轮 → 横向滚动（只限顶栏变体）。
   *
   * 用局部原生监听而不是 React 的 `onWheel`：后者是 passive 监听，`preventDefault()`
   * 不生效。与 Obsidian `HD` 的差异（有意保留的适配边界）：
   * - Ctrl/⌘ + 滚轮是浏览器缩放，不接管；
   * - 没有溢出（`scrollWidth <= clientWidth`）时不接管，页面照常滚动；
   * - 横向 delta 占主导（触控板横扫）时交给浏览器原生横向滚动，避免二次位移；
   * - 已经滚到这一方向的边界时把滚动交回外层，不把页面滚动吞掉。
   */
  useEffect(() => {
    if (!topbar) return
    const element = listRef.current
    if (!element) return

    function onWheel(event: WheelEvent) {
      const scroller = listRef.current
      if (!scroller) return
      if (event.ctrlKey || event.metaKey) return
      if (!event.deltaY) return
      if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) return
      const max = scroller.scrollWidth - scroller.clientWidth
      if (max <= 0) return
      if (event.deltaY < 0 ? scroller.scrollLeft <= 0 : scroller.scrollLeft >= max) return
      event.preventDefault()
      scroller.scrollLeft = Math.max(0, Math.min(max, scroller.scrollLeft + event.deltaY))
    }

    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [topbar, hasTabs])

  function onKeyDown(event: KeyboardEvent<HTMLElement>, index: number) {
    const tabs = pane.tabs
    const last = tabs.length - 1
    let targetIndex: number

    if (event.key === 'ArrowRight') targetIndex = (index + 1) % tabs.length
    else if (event.key === 'ArrowLeft') targetIndex = (index - 1 + tabs.length) % tabs.length
    else if (event.key === 'Home') targetIndex = 0
    else if (event.key === 'End') targetIndex = last
    else if (event.key === 'Delete' || event.key === 'Backspace') {
      const current = tabs[index]
      if (current) {
        event.preventDefault()
        store.closeTab(current.tabId)
      }
      return
    } else return

    const target = tabs[targetIndex]
    if (!target) return
    event.preventDefault()
    store.focusTab(paneId, target.tabId)
    // 键盘是拖拽的等价替代：激活同时把 DOM 焦点移到新标签。
    // 按键处理函数按索引算目标，所以这里必须从**同一个** tablist 里按顺序取按钮。
    const buttons = Array.from(
      listRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]') ?? [],
    )
    buttons[targetIndex]?.focus()
  }

  function onDragStart(event: DragEvent<HTMLButtonElement>, tab: Tab) {
    event.dataTransfer.setData('text/plain', tab.tabId)
    event.dataTransfer.effectAllowed = 'move'
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    const tabId = event.dataTransfer.getData('text/plain')
    if (!tabId) return
    event.preventDefault()
    store.moveTab(tabId, paneId)
  }

  return (
    <div
      data-testid={`workspace-tabstrip-${paneId}`}
      data-variant={variant}
      className={
        topbar
          ? // 高度钉死 28px（`h-7`）：顶栏本身只有 36px，标签条不能因为原生横滚条
            // 多出 15px 而把 9 个标签顶出可视区（ego 实测 y=-4 / h=43）。
            'flex h-7 min-w-0 max-w-full items-center gap-1 px-1'
          : 'flex min-h-10 items-center gap-1 border-b border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1'
      }
      onDragOver={(event) => event.preventDefault()}
      onDrop={onDrop}
    >
      {pane.tabs.length === 0 ? (
        // 顶栏里不放「空分区」：空工作区的说明归 `WorkspaceArea` 的入口卡，
        // 顶栏这一行只留 ＋，避免同一件事在两处说两遍。
        topbar ? null : <span className="px-2 text-xs text-[var(--secondary)]">空分区</span>
      ) : (
        <div
          ref={listRef}
          role="tablist"
          aria-label={focused ? '分区标签（当前分区）' : '分区标签'}
          aria-orientation="horizontal"
          className={
            topbar
              ? // 仍然真的可以横向滚动（键盘 `←/→` 聚焦时浏览器自动滚入、触屏照旧可
                // 拖），只是不再占一条 15px 的原生滚动条：`scrollbar-width:none`
                // 同时把滚动条从布局里去掉，所以 28px 的标签行不会被撑到 43px。
                'flex h-7 min-w-0 items-center gap-1 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden'
              : 'flex min-w-0 items-center gap-1 overflow-x-auto'
          }
        >
          {pane.tabs.map((tab, index) => {
            const active = tab.tabId === pane.activeTabId
            const kindLabel = contentKindLabel(tab.content.kind)
            const knownTitle = tabTitleFor(tab.content)
            // 标题优先；笔记在尚未加载时写占位，其它 kind 尚未接标题前保持 kind 名。
            const label = knownTitle ?? (tab.content.kind === 'note' ? NOTE_TITLE_PENDING : kindLabel)
            // 内部 id 只进 title / data-*，不进可见文本与可读名字。
            const resourceId = isUnresolvedContent(tab.content)
              ? null
              : tab.content.kind === 'reading'
                ? tab.content.unitId
                : tab.content.id
            const detail = isUnresolvedContent(tab.content)
              ? `${tab.content.reason}${tab.content.rawKind ? ` · ${tab.content.rawKind}` : ''}`
              : `${kindLabel} · ${resourceId}`

            return (
              <div key={tab.tabId} data-tab-item={tab.tabId} className="flex shrink-0 items-center gap-0.5">
                <button
                  type="button"
                  role="tab"
                  aria-selected={active}
                  aria-controls={`${paneId}-panel`}
                  tabIndex={active ? 0 : -1}
                  data-testid={`workspace-tab-${tab.tabId}`}
                  data-content-kind={tab.content.kind}
                  data-content-id={resourceId ?? undefined}
                  data-title-state={knownTitle ? 'loaded' : 'pending'}
                  title={`${label} · ${detail}`}
                  draggable
                  onDragStart={(event) => onDragStart(event, tab)}
                  onClick={() => store.focusTab(paneId, tab.tabId)}
                  onKeyDown={(event) => onKeyDown(event, index)}
                  className={
                    active
                      ? 'max-w-44 truncate rounded-control border border-[var(--brand-border)] bg-[var(--accent)] px-3 py-1 text-sm font-semibold text-[var(--primary)] transition-colors'
                      : 'max-w-44 truncate rounded-control border border-transparent px-3 py-1 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)]'
                  }
                >
                  {label}
                </button>
                <button
                  type="button"
                  aria-label={`关闭 ${label}`}
                  data-testid={`workspace-tab-close-${tab.tabId}`}
                  onClick={(event) => {
                    event.stopPropagation()
                    store.closeTab(tab.tabId)
                  }}
                  className="h-6 w-6 shrink-0 rounded-control text-sm leading-none text-[var(--outline)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
                >
                  ×
                </button>
              </div>
            )
          })}
        </div>
      )}
      <OpenContentButton paneId={paneId} store={store} />
      <button
        type="button"
        aria-label="向右分屏"
        title="向右分屏"
        data-testid={`workspace-split-${paneId}`}
        onClick={() => store.split(paneId, 'horizontal')}
        className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-control text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
      >
        <Columns2 className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      {Object.keys(store.getSnapshot().layout.panes).length > 1 ? (
        <button
          type="button"
          aria-label="关闭分区"
          title="关闭分区"
          data-testid={`workspace-close-pane-${paneId}`}
          onClick={() => store.closePane(paneId)}
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-control text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      ) : null}
      {/* ＋ 紧跟在标签之后（参考图），后面的空白留给顶栏本身。 */}
      <div className="min-w-0 flex-1" />
    </div>
  )
}
