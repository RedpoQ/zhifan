import { act, fireEvent, render, screen } from '@testing-library/react'
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { WorkspaceHost } from './WorkspaceHost'
import { createOpenUIViewEntry } from './openui'
import { createViewRegistry, type TabRendererProps, type ViewRegistry } from './registry'
import { reportTabTitle, resetTabTitles } from './tab-titles'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { createWorkspaceStore, viewStateKey } from '@/lib/workspace/workspace-store'
import {
  createAdapterIndex,
  type AdapterIndex,
  type ViewAdapter,
  type ViewAdapterInit,
} from '@/lib/workspace/view-adapter'

const NOTE: ContentRef = { kind: 'note', id: 'note_1', revision: 1 }
const DOC: ContentRef = { kind: 'document', id: 'doc_1' }

beforeEach(() => {
  resetTabTitles()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

type AdapterLog = {
  loads: ContentRef[]
  restores: unknown[]
  releases: number
}

function NoteRenderer({ content }: TabRendererProps) {
  return <p data-testid="note-renderer">{content.kind === 'note' ? content.id : content.kind}</p>
}

/** 验证宿主把标题报告回调交给渲染器：渲染器报告后标签条要显示标题。 */
function TitleReportingRenderer({ reportTitle }: TabRendererProps) {
  useEffect(() => {
    reportTitle?.('二分查找笔记')
  }, [reportTitle])
  return <p data-testid="title-reporting-renderer">正文</p>
}

function DocumentRenderer({ content }: TabRendererProps) {
  return <p data-testid="document-renderer">{content.kind === 'document' ? content.id : content.kind}</p>
}

function createAdapter(init: ViewAdapterInit, log: AdapterLog, state: { value: unknown }): ViewAdapter {
  return {
    rendererKey: `test:${init.paneId}:${init.tabId}`,
    async load(ref) {
      log.loads.push(ref)
    },
    readContext() {
      return null
    },
    serializeState() {
      return state.value
    },
    restoreState(value) {
      log.restores.push(value)
    },
    isDirty() {
      return false
    },
    release() {
      log.releases += 1
    },
  }
}

function createRegistry(log: AdapterLog, state: { value: unknown } = { value: undefined }): ViewRegistry {
  const registry = createViewRegistry()
  registry.register('note', {
    rendererKey: 'test:note',
    renderer: NoteRenderer,
    createAdapter: (init) => createAdapter(init, log, state),
  })
  registry.register('document', {
    rendererKey: 'test:document',
    renderer: DocumentRenderer,
  })
  return registry
}

function emptyLog(): AdapterLog {
  return { loads: [], restores: [], releases: 0 }
}

function renderHost(
  store: ReturnType<typeof createWorkspaceStore>,
  registry: ViewRegistry,
  adapterIndex: AdapterIndex = createAdapterIndex(),
) {
  return render(<WorkspaceHost store={store} registry={registry} adapterIndex={adapterIndex} />)
}

function dataTransfer() {
  const data = new Map<string, string>()
  return {
    setData(type: string, value: string) {
      data.set(type, value)
    },
    getData(type: string) {
      return data.get(type) ?? ''
    },
    effectAllowed: 'uninitialized',
  }
}

/** 保留的文案：空分区提示（空态关键句）。其余是标题/内容等数据。 */
const COPY = { emptyPane: '空分区。拖入标签，或从导航打开内容。' }
const PENDING_TITLE = '标题尚未加载的笔记'
const LOADED_TITLE = '二分查找笔记'
const OPENUI_TEXT = '生成的说明'
/** 关闭按钮的可读名字前缀（无障碍名由标题拼出）。 */
const CLOSE_PREFIX = '关闭'

describe('分区渲染', () => {
  it('未注册的内容类型显示占位而不是空白', () => {
    const store = createWorkspaceStore()
    store.openTab({ kind: 'review', id: 'review_1' })

    renderHost(store, createViewRegistry())

    expect(screen.getByTestId('workspace-missing-resource')).toHaveAttribute(
      'data-reason',
      'renderer-unregistered',
    )
  })

  it('不可恢复的引用渲染恢复占位，布局保留', () => {
    const store = createWorkspaceStore()
    store.openTab({ kind: 'unresolved', reason: 'unknown-kind', rawKind: 'plan', raw: '{"kind":"plan"}' })

    renderHost(store, createViewRegistry())

    expect(screen.getByTestId('workspace-missing-resource')).toHaveAttribute(
      'data-reason',
      'unresolved-ref',
    )
    expect(screen.getByTestId('workspace-pane-pane_1')).toBeInTheDocument()
  })

  it('空分区给出提示而不是崩溃', () => {
    const store = createWorkspaceStore()

    renderHost(store, createViewRegistry())

    // 空态关键句挂在分区锚点上，而不是一个文本节点。
    expect(screen.getByTestId('workspace-pane-pane_1')).toHaveTextContent(COPY.emptyPane)
  })

  it('点击标签切换活动内容', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.openTab(DOC)
    const log = emptyLog()

    renderHost(store, createRegistry(log))
    expect(screen.getByTestId('document-renderer')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('workspace-tab-tab_1'))

    expect(screen.getByTestId('note-renderer')).toBeInTheDocument()
    expect(screen.queryByTestId('document-renderer')).not.toBeInTheDocument()
  })
})

describe('同一资源的两个视图', () => {
  it('两个 pane 各自加载，滚动状态分别保存', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    store.openTab(NOTE, { paneId: secondPane })

    const log = emptyLog()
    const drafts = { value: { scrollTop: 12 } }
    const { unmount } = renderHost(store, createRegistry(log, drafts))

    expect(screen.getAllByTestId('note-renderer')).toHaveLength(2)
    expect(log.loads).toHaveLength(2)

    unmount()

    expect(store.getViewState(viewStateKey('pane_1', 'tab_1'))).toEqual({ scrollTop: 12 })
    expect(store.getViewState(viewStateKey(secondPane, 'tab_2'))).toEqual({ scrollTop: 12 })
  })

  it('已保存的视图状态在挂载时恢复', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.setViewState(viewStateKey('pane_1', 'tab_1'), { scrollTop: 480 })
    const log = emptyLog()

    renderHost(store, createRegistry(log))

    expect(log.restores).toEqual([{ scrollTop: 480 }])
  })
})

describe('生命周期', () => {
  it('关闭标签释放 adapter，且不把已关闭视图的状态写回', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    const log = emptyLog()
    const view = { value: { scrollTop: 77 } }

    renderHost(store, createRegistry(log, view))
    fireEvent.click(screen.getByTestId('workspace-tab-close-tab_1'))

    expect(log.releases).toBe(1)
    expect(store.getViewState(viewStateKey('pane_1', 'tab_1'))).toBeUndefined()
  })

  it('反复挂载/卸载不累积订阅，release 次数与视图数一致', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    const log = emptyLog()

    for (let round = 0; round < 3; round += 1) {
      const { unmount } = renderHost(store, createRegistry(log))
      expect(store.subscriberCount()).toBeGreaterThan(0)
      unmount()
      expect(store.subscriberCount()).toBe(0)
    }

    expect(log.releases).toBe(3)
  })

  it('切换标签时释放旧 adapter 并加载新内容', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.openTab({ kind: 'note', id: 'note_2' })
    const log = emptyLog()

    renderHost(store, createRegistry(log))
    expect(log.releases).toBe(0)
    expect(log.loads).toHaveLength(1)

    fireEvent.click(screen.getByTestId('workspace-tab-tab_1'))

    expect(log.releases).toBe(1)
    expect(log.loads).toHaveLength(2)
    expect(log.loads.at(-1)).toEqual(NOTE)
  })
})

describe('可测试交互', () => {
  it('分隔条键盘调整比例', () => {
    const store = createWorkspaceStore()
    store.split('pane_1', 'horizontal')

    renderHost(store, createViewRegistry())
    const handle = screen.getByRole('separator')

    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    const afterStep = store.getSnapshot().layout.root
    expect(afterStep.kind === 'split' && afterStep.ratio).toBeCloseTo(0.55)

    fireEvent.keyDown(handle, { key: 'End' })
    const afterEnd = store.getSnapshot().layout.root
    expect(afterEnd.kind === 'split' && afterEnd.ratio).toBe(0.9)
  })

  it('分隔条指针拖动改比例，按下即聚焦，双击与 Enter 回中线', () => {
    // jsdom 没有 PointerEvent：用 MouseEvent 承载 clientX，并保留 pointerId。
    class TestPointerEvent extends MouseEvent {
      pointerId: number
      constructor(type: string, init: PointerEventInit = {}) {
        super(type, init)
        this.pointerId = init.pointerId ?? 1
      }
    }
    vi.stubGlobal('PointerEvent', TestPointerEvent)

    const store = createWorkspaceStore()
    store.split('pane_1', 'horizontal')

    renderHost(store, createViewRegistry())
    const handle = screen.getByRole('separator')
    // jsdom 没有布局：给分屏容器一个测量宽度。拖动跨度 = 父容器宽（不是整窗宽）。
    Object.defineProperty(handle.parentElement as HTMLElement, 'clientWidth', {
      configurable: true,
      value: 400,
    })

    fireEvent.pointerDown(handle, { clientX: 100, button: 0, pointerId: 1 })
    // 与外壳分隔线同一条路径：按下即聚焦，接着就能按方向键/End。
    expect(document.activeElement).toBe(handle)

    fireEvent.pointerMove(handle, { clientX: 200, pointerId: 1 })
    const afterDrag = store.getSnapshot().layout.root
    expect(afterDrag.kind === 'split' && afterDrag.ratio).toBeCloseTo(0.75, 6)

    // 拖动中越界仍被夹到 [0.1, 0.9]，松手不再改比例。
    fireEvent.pointerMove(handle, { clientX: 5000, pointerId: 1 })
    const clamped = store.getSnapshot().layout.root
    expect(clamped.kind === 'split' && clamped.ratio).toBe(0.9)
    fireEvent.pointerUp(handle, { clientX: 5000, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 300, pointerId: 1 })
    const afterRelease = store.getSnapshot().layout.root
    expect(afterRelease.kind === 'split' && afterRelease.ratio).toBe(0.9)

    fireEvent.doubleClick(handle)
    const afterDoubleClick = store.getSnapshot().layout.root
    expect(afterDoubleClick.kind === 'split' && afterDoubleClick.ratio).toBe(0.5)

    // Enter / Space 也回中线：先把比例推离中线，再按 Enter。
    fireEvent.keyDown(handle, { key: 'End' })
    fireEvent.keyDown(handle, { key: 'Enter' })
    const afterEnter = store.getSnapshot().layout.root
    expect(afterEnter.kind === 'split' && afterEnter.ratio).toBe(0.5)
  })

  it('拖动标签把引用移到另一个分区（不复制内容）', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')

    renderHost(store, createRegistry(emptyLog()))
    const transfer = dataTransfer()

    fireEvent.dragStart(screen.getByTestId('workspace-tab-tab_1'), { dataTransfer: transfer })
    fireEvent.drop(screen.getByTestId(`workspace-panel-${secondPane}`), { dataTransfer: transfer })

    const state = store.getSnapshot()
    expect(state.layout.panes.pane_1.tabs).toEqual([])
    expect(state.layout.panes[secondPane].tabs.map((tab) => tab.tabId)).toEqual(['tab_1'])
    expect(screen.getAllByTestId('note-renderer')).toHaveLength(1)
  })
})

describe('订阅与通知', () => {
  it('store 变化驱动重新渲染', () => {
    const store = createWorkspaceStore()
    renderHost(store, createRegistry(emptyLog()))

    act(() => {
      store.openTab(NOTE)
    })

    expect(screen.getByTestId('note-renderer')).toBeInTheDocument()
  })
})

describe('adapter 暴露给宿主', () => {
  it('挂载时按 viewKey 登记 adapter，卸载后清空索引', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    const adapterIndex = createAdapterIndex()

    const { unmount } = renderHost(store, createRegistry(emptyLog()), adapterIndex)

    expect(adapterIndex.get(viewStateKey('pane_1', 'tab_1'))?.rendererKey).toBe(
      'test:pane_1:tab_1',
    )
    expect(adapterIndex.size()).toBe(1)

    unmount()

    expect(adapterIndex.size()).toBe(0)
  })

  it('切换标签后索引指向新视图的 adapter', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.openTab({ kind: 'note', id: 'note_2' })
    const adapterIndex = createAdapterIndex()

    renderHost(store, createRegistry(emptyLog()), adapterIndex)
    expect(adapterIndex.get(viewStateKey('pane_1', 'tab_2'))?.rendererKey).toBe(
      'test:pane_1:tab_2',
    )

    fireEvent.click(screen.getByTestId('workspace-tab-tab_1'))

    expect(adapterIndex.get(viewStateKey('pane_1', 'tab_1'))?.rendererKey).toBe(
      'test:pane_1:tab_1',
    )
    expect(adapterIndex.size()).toBe(1)
  })
})

describe('openui 内容类型', () => {
  it('按注册的入口渲染交互内容，卸载时清理 adapter 索引', async () => {
    const store = createWorkspaceStore()
    store.openTab({ kind: 'openui', id: 'art_1' })
    const adapterIndex = createAdapterIndex()
    const registry = createViewRegistry()
    registry.register(
      'openui',
      createOpenUIViewEntry({
        resolveArtifact: async () => ({
          artifactId: 'art_1',
          schemaVersion: 1,
          catalogVersion: 1,
          revision: 1,
          document: {
            components: [{ id: 'a1', component: 'markdown', props: { text: '生成的说明' } }],
          },
        }),
      }),
    )

    const { unmount } = renderHost(store, registry, adapterIndex)

    expect(await screen.findByTestId('openui-block-a1')).toHaveTextContent(OPENUI_TEXT)
    expect(adapterIndex.get(viewStateKey('pane_1', 'tab_1'))?.rendererKey).toBe('openui')

    unmount()

    expect(adapterIndex.size()).toBe(0)
  })
})

describe('标签条显示标题而不是 kind 名', () => {
  it('标题未加载时显示占位，内部 id 只放在 title/data-* 上', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    renderHost(store, createRegistry(emptyLog()))

    const tab = screen.getByTestId('workspace-tab-tab_1')
    expect(tab).toHaveTextContent(PENDING_TITLE)
    expect(tab.textContent).not.toContain('note_1')
    expect(tab).toHaveAttribute('data-content-id', 'note_1')
    expect(tab).toHaveAttribute('data-title-state', 'pending')
    // id 允许出现在调试属性里，但不能进屏幕可读名字。
    expect(tab.getAttribute('title')).toContain('note_1')
    // 关闭按钮的可读名字由标签标题拼出（无障碍名），测试同样拼。
    expect(screen.getByTestId('workspace-tab-close-tab_1').getAttribute('aria-label')).toBe(
      `${CLOSE_PREFIX} ${PENDING_TITLE}`,
    )
  })

  it('标题已加载时直接显示标题（并同步到关闭按钮的可读名字）', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    reportTabTitle(NOTE, LOADED_TITLE)
    renderHost(store, createRegistry(emptyLog()))

    const tab = screen.getByTestId('workspace-tab-tab_1')
    expect(tab).toHaveTextContent(LOADED_TITLE)
    expect(tab).toHaveAttribute('data-title-state', 'loaded')
    expect(screen.getByTestId('workspace-tab-close-tab_1').getAttribute('aria-label')).toBe(
      `${CLOSE_PREFIX} ${LOADED_TITLE}`,
    )
  })

  it('渲染器报告标题后标签条跟着更新，不需要重新挂载内容', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    const registry = createViewRegistry()
    registry.register('note', {
      rendererKey: 'test:title-reporting',
      renderer: TitleReportingRenderer,
    })

    renderHost(store, registry)

    expect(screen.getByTestId('title-reporting-renderer')).toBeInTheDocument()
    expect(screen.getByTestId('workspace-tab-tab_1')).toHaveTextContent(LOADED_TITLE)
  })
})
