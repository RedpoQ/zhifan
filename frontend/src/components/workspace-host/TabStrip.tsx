/**
 * 单个分区（pane）的标签条。
 *
 * 键盘替代拖拽：`←/→` 切换、`Home/End` 首尾、`Delete/Backspace` 关闭。
 * 拖拽移动标签引用（不复制内容）：`dragstart` 只写 `tabId`，落到哪个 pane 由
 * 目标分区决定，store 负责解析源分区。
 */

import type { DragEvent, KeyboardEvent } from 'react'

import { contentKindLabel, isUnresolvedContent } from '@/lib/workspace/content-ref'
import type { Pane, Tab } from '@/lib/workspace/layout'
import type { WorkspaceStore } from '@/lib/workspace/workspace-store'
import { tabTitleFor, useTabTitlesVersion } from './tab-titles'

/** 笔记标题还没加载时的真实状态：不回退成 kind 名，更不用内部 id 顶替。 */
export const NOTE_TITLE_PENDING = '标题尚未加载的笔记'

export interface TabStripProps {
  paneId: string
  pane: Pane
  store: WorkspaceStore
  focused: boolean
}

export function TabStrip({ paneId, pane, store, focused }: TabStripProps) {
  // 订阅标题缓存：视图加载完成后报告标题，这里只负责重渲染。
  useTabTitlesVersion()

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
    const buttons = Array.from(
      event.currentTarget.parentElement?.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]') ?? [],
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
      role="tablist"
      aria-label={focused ? '分区标签（当前分区）' : '分区标签'}
      aria-orientation="horizontal"
      data-testid={`workspace-tabstrip-${paneId}`}
      className="flex min-h-10 flex-wrap items-center gap-1 border-b border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1"
      onDragOver={(event) => event.preventDefault()}
      onDrop={onDrop}
    >
      {pane.tabs.length === 0 ? (
        <span className="px-2 text-xs text-[var(--secondary)]">空分区</span>
      ) : null}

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
          <div key={tab.tabId} className="flex items-center gap-0.5">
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
                  ? 'rounded-lg bg-[var(--accent)] px-3 py-1.5 text-sm font-semibold text-[var(--primary)]'
                  : 'rounded-lg px-3 py-1.5 text-sm text-[var(--secondary)] hover:bg-[var(--state-hover)]'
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
              className="h-6 w-6 shrink-0 rounded-md text-sm leading-none text-[var(--secondary)] hover:bg-[var(--state-hover)]"
            >
              ×
            </button>
          </div>
        )
      })}
    </div>
  )
}
