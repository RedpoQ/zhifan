/**
 * 单个分区的渲染与 ViewAdapter 生命周期。
 *
 * 生命周期契约（W0 `DESKTOP_V1_CONTRACTS.md` §1.6）：tab 关闭或内容变化时，
 * `release()` 必须确定性调用；切回来时用同一 view state 恢复滚动/选区。
 *
 * 结构：PaneView 只做“分区外壳 + 标签条”，活动标签交给**按 viewKey keyed 的**
 * `TabContentView`。标签切换等于旧视图卸载、新视图挂载，因此 adapter 的创建/
 * 恢复/保存/释放全部跟着一次挂载走，不会跨标签复用实例。
 *
 * effect 的声明顺序有意义：索引登记 → 恢复+加载（cleanup 保存）→ release
 * （cleanup 最后执行），保证“先保存、后释放”。
 */

import { useCallback, useEffect, useState } from 'react'

import { MissingResourceView } from './MissingResourceView'
import { TabStrip } from './TabStrip'
import { defaultViewRegistry, type ViewRegistry } from './registry'
import { reportTabTitle } from './tab-titles'
import { contentKindLabel, isUnresolvedContent } from '@/lib/workspace/content-ref'
import type { Tab } from '@/lib/workspace/layout'
import {
  useWorkspaceState,
  viewStateKey,
  workspaceStore,
  type WorkspaceStore,
} from '@/lib/workspace/workspace-store'
import {
  workspaceAdapterIndex,
  type AdapterIndex,
  type ViewAdapter,
} from '@/lib/workspace/view-adapter'

export interface PaneViewProps {
  paneId: string
  store?: WorkspaceStore
  registry?: ViewRegistry
  focused?: boolean
  adapterIndex?: AdapterIndex
  /**
   * 标签条已经上移到外壳顶栏（`lib/chrome/topbar-tabs.ts` 的唯一判定，由挂载方
   * 算一次传下来）。为真时分区里**不再画第二条标签条**，但面板、`aria-controls`
   * 目标与视图生命周期都不变。独立挂载的宿主（没有顶栏）保持默认 false。
   */
  hoistTabs?: boolean
}

export function PaneView({
  paneId,
  store = workspaceStore,
  registry = defaultViewRegistry,
  focused = false,
  adapterIndex = workspaceAdapterIndex,
  hoistTabs = false,
}: PaneViewProps) {
  const state = useWorkspaceState(store)
  const pane = state.layout.panes[paneId] ?? null
  const activeTab = pane?.tabs.find((tab) => tab.tabId === pane.activeTabId) ?? null
  const viewKey = activeTab ? viewStateKey(paneId, activeTab.tabId) : null

  return (
    <section
      role="group"
      aria-label="分区"
      data-testid={`workspace-pane-${paneId}`}
      data-focused={focused ? 'true' : 'false'}
      className={
        focused
          ? 'flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-[var(--primary)]/40 bg-[var(--panel-bg)]'
          : 'flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--panel-bg)]'
      }
      onPointerDown={() => store.focusPane(paneId)}
    >
      {pane && !hoistTabs ? (
        <TabStrip paneId={paneId} pane={pane} store={store} focused={focused} />
      ) : null}
      <div
        id={`${paneId}-panel`}
        role="tabpanel"
        aria-label="分区内容"
        data-testid={`workspace-panel-${paneId}`}
        className="min-h-0 flex-1 overflow-auto"
        onDragOver={(event) => event.preventDefault()}
        onDrop={(event) => {
          const tabId = event.dataTransfer.getData('text/plain')
          if (!tabId) return
          event.preventDefault()
          store.moveTab(tabId, paneId)
        }}
      >
        {activeTab && viewKey ? (
          <TabContentView
            key={viewKey}
            viewKey={viewKey}
            paneId={paneId}
            tab={activeTab}
            store={store}
            registry={registry}
            adapterIndex={adapterIndex}
          />
        ) : (
          <div className="flex h-full items-center justify-center px-4 py-10 text-center">
            <p className="text-sm leading-6 text-[var(--secondary)]">
              空分区。拖入标签，或从导航打开内容。
            </p>
          </div>
        )}
      </div>
    </section>
  )
}

type TabContentViewProps = {
  viewKey: string
  paneId: string
  tab: Tab
  store: WorkspaceStore
  registry: ViewRegistry
  adapterIndex: AdapterIndex
}

function TabContentView({ viewKey, paneId, tab, store, registry, adapterIndex }: TabContentViewProps) {
  const content = tab.content
  const entry = isUnresolvedContent(content) ? null : registry.get(content.kind)
  const [adapter] = useState<ViewAdapter | null>(() =>
    entry?.createAdapter ? entry.createAdapter({ paneId, tabId: tab.tabId }) : null,
  )
  const [failure, setFailure] = useState<string | null>(null)
  // 标题缓存按资源身份共享：同一笔记在两个 pane 打开时只有一个标题，
  // 也不会因为保存后 revision 前进而丢掉。
  const reportTitle = useCallback(
    (title: string | null) => {
      if (!isUnresolvedContent(content)) reportTabTitle(content, title)
    },
    [content],
  )

  // 1. 让宿主能按 viewKey 找到当前 adapter（ContextEnvelope 的目标来源）。
  useEffect(() => {
    if (!adapter) return
    adapterIndex.set(viewKey, adapter)
    return () => {
      adapterIndex.delete(viewKey)
    }
  }, [adapter, adapterIndex, viewKey])

  // 2. 恢复视图状态 → 加载内容；卸载时把状态写回（只限标签仍存在）。
  useEffect(() => {
    if (!adapter || isUnresolvedContent(content)) return

    const saved = store.getViewState(viewKey)
    if (saved !== undefined) adapter.restoreState(saved)

    let cancelled = false
    void adapter.load(content).catch((reason: unknown) => {
      if (cancelled) return
      setFailure(reason instanceof Error && reason.message ? reason.message : '内容加载失败')
    })

    return () => {
      cancelled = true
      const pane = store.getSnapshot().layout.panes[paneId]
      const stillOpen = pane?.tabs.some((candidate) => candidate.tabId === tab.tabId) ?? false
      if (stillOpen) store.setViewState(viewKey, adapter.serializeState())
    }
  }, [adapter, content, paneId, store, tab.tabId, viewKey])

  // 3. 释放放在最后声明：cleanup 顺序与声明一致，先保存再释放。
  useEffect(() => {
    if (!adapter) return
    return () => {
      adapter.release()
    }
  }, [adapter])

  if (isUnresolvedContent(content)) {
    return (
      <MissingResourceView
        reason="unresolved-ref"
        detail={`${content.reason}${content.rawKind ? ` · ${content.rawKind}` : ''}`}
      />
    )
  }

  if (!entry) {
    return <MissingResourceView reason="renderer-unregistered" detail={contentKindLabel(content.kind)} />
  }

  if (failure) return <MissingResourceView reason="load-failed" detail={failure} />

  const Renderer = entry.renderer
  return (
    <Renderer
      content={content}
      paneId={paneId}
      tabId={tab.tabId}
      active
      adapter={adapter}
      reportTitle={reportTitle}
    />
  )
}
