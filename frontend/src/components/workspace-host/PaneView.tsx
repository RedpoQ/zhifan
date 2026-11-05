/**
 * 单个分区的渲染与 ViewAdapter 生命周期。
 *
 * 生命周期契约（W0 `DESKTOP_V1_CONTRACTS.md` §1.6）：tab 关闭或内容变化时，
 * `release()` 必须确定性调用；切回来时用同一 view state 恢复滚动/选区。
 * 这里每个 effect 实例对应一个 adapter，cleanup 同步写回状态并释放，因此
 * 快速切换不会累积订阅（计划 §13.3）。
 */

import { useEffect, useState } from 'react'

import { MissingResourceView } from './MissingResourceView'
import { TabStrip } from './TabStrip'
import { defaultViewRegistry, type ViewRegistry } from './registry'
import {
  contentKindLabel,
  contentRefIdentity,
  isUnresolvedContent,
  type TabContent,
} from '@/lib/workspace/content-ref'
import type { Tab } from '@/lib/workspace/layout'
import {
  useWorkspaceState,
  viewStateKey,
  workspaceStore,
  type WorkspaceStore,
} from '@/lib/workspace/workspace-store'

export interface PaneViewProps {
  paneId: string
  store?: WorkspaceStore
  registry?: ViewRegistry
  focused?: boolean
}

type TabFailure = { key: string; message: string }

export function PaneView({
  paneId,
  store = workspaceStore,
  registry = defaultViewRegistry,
  focused = false,
}: PaneViewProps) {
  const state = useWorkspaceState(store)
  const pane = state.layout.panes[paneId] ?? null
  const activeTab = pane?.tabs.find((tab) => tab.tabId === pane.activeTabId) ?? null
  const failure = useTabView({ store, registry, paneId, tab: activeTab })

  function body(tab: Tab | null) {
    if (!tab) {
      return (
        <div className="flex h-full items-center justify-center px-4 py-10 text-center">
          <p className="text-sm leading-6 text-[var(--secondary)]">
            空分区。拖入标签，或从导航打开内容。
          </p>
        </div>
      )
    }

    if (isUnresolvedContent(tab.content)) {
      return (
        <MissingResourceView
          reason="unresolved-ref"
          detail={`${tab.content.reason}${tab.content.rawKind ? ` · ${tab.content.rawKind}` : ''}`}
        />
      )
    }

    const entry = registry.get(tab.content.kind)
    if (!entry) {
      return <MissingResourceView reason="renderer-unregistered" detail={contentKindLabel(tab.content.kind)} />
    }
    if (failure) return <MissingResourceView reason="load-failed" detail={failure.message} />

    const Renderer = entry.renderer
    return <Renderer content={tab.content} paneId={paneId} tabId={tab.tabId} active />
  }

  return (
    <section
      role="group"
      aria-label="分区"
      data-testid={`workspace-pane-${paneId}`}
      data-focused={focused ? 'true' : 'false'}
      className={
        focused
          ? 'flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-[var(--primary)]/40 bg-white'
          : 'flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-[var(--border)] bg-white'
      }
      onPointerDown={() => store.focusPane(paneId)}
    >
      {pane ? <TabStrip paneId={paneId} pane={pane} store={store} focused={focused} /> : null}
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
        {body(activeTab)}
      </div>
    </section>
  )
}

type UseTabViewArgs = {
  store: WorkspaceStore
  registry: ViewRegistry
  paneId: string
  tab: Tab | null
}

/**
 * 创建/恢复/释放 adapter。失败用“key 快照”表达（与 `useDocument` 同一惯例），
 * 不在 effect 里同步写 state。
 */
function useTabView({ store, registry, paneId, tab }: UseTabViewArgs): TabFailure | null {
  const [failure, setFailure] = useState<TabFailure | null>(null)

  const content: TabContent | null = tab?.content ?? null
  const tabId = tab?.tabId ?? null
  const key = content && tabId ? `${tabId}|${contentRefIdentity(content)}` : null
  const entry = content && !isUnresolvedContent(content) ? registry.get(content.kind) : null
  const rendererKey = entry?.rendererKey ?? null
  const createAdapter = entry?.createAdapter ?? null

  useEffect(() => {
    if (!content || !tabId || !key || !rendererKey || !createAdapter) return
    if (isUnresolvedContent(content)) return

    const viewKey = viewStateKey(paneId, tabId)
    const adapter = createAdapter({ paneId, tabId })
    const saved = store.getViewState(viewKey)
    if (saved !== undefined) adapter.restoreState(saved)

    let cancelled = false
    void adapter.load(content).catch((reason: unknown) => {
      if (cancelled) return
      setFailure({
        key,
        message: reason instanceof Error && reason.message ? reason.message : '内容加载失败',
      })
    })

    return () => {
      cancelled = true
      // 只为“仍然存在的标签”写回视图状态：关闭标签时 store 已删除该 key，
      // 从 cleanup 写回会把它重新插回来（泄漏）。
      const pane = store.getSnapshot().layout.panes[paneId]
      const stillOpen = pane?.tabs.some((candidate) => candidate.tabId === tabId) ?? false
      if (stillOpen) store.setViewState(viewKey, adapter.serializeState())
      adapter.release()
    }
  }, [content, createAdapter, key, paneId, rendererKey, store, tabId])

  return failure && failure.key === key ? failure : null
}
