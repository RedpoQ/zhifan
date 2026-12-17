import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { WorkspaceHost } from './WorkspaceHost'
import { createWorkspaceContentRegistry } from './registry'
import type { ReadingResponse } from '@/lib/api-types'
import type { NoteRecord } from '@/lib/clients/notes'
import type { ReviewSession } from '@/lib/clients/review'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { deserializeWorkspace, serializeWorkspace } from '@/lib/workspace/workspace-snapshot'
import {
  createWorkspaceStore,
  viewStateKey,
  type WorkspaceStore,
} from '@/lib/workspace/workspace-store'
import { createAdapterIndex, type AdapterIndex } from '@/lib/workspace/view-adapter'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, getLearningUnitReading: vi.fn() }
})

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  return { ...actual, getNote: vi.fn() }
})

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getArtifact: vi.fn() }
})

vi.mock('@/lib/clients/review', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/review')>()
  return {
    ...actual,
    getReviewSession: vi.fn(),
    getReviewNextSuggestion: vi.fn(),
  }
})

import { getArtifact } from '@/lib/clients/artifacts'
import { getLearningUnitReading } from '@/lib/api'
import { getNote } from '@/lib/clients/notes'
import { getReviewNextSuggestion, getReviewSession } from '@/lib/clients/review'
import { noteDraftStore } from '@/lib/notes/editor-adapter'

const READING: ReadingResponse = {
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_a',
  documentTitle: '测试资料',
  unitTitle: '第一单元',
  status: 'RESOLVED',
  limitations: [],
  blocks: [
    {
      id: 'block_1',
      text: '阅读正文段落',
      section: '第一节',
      chunkIds: ['chunk_1'],
      locationType: 'page',
      number: 2,
      sources: [],
    },
  ],
}

const NOTE: NoteRecord = {
  id: 'note_1',
  title: '笔记标题',
  bodyMarkdown: '笔记正文',
  revision: 2,
  folderId: null,
  createdAt: '2026-11-05T10:00:00+00:00',
  updatedAt: '2026-11-05T10:00:00+00:00',
  deletedAt: null,
}

const REVIEW: ReviewSession = {
  id: 'review-session-1',
  scopeKind: 'note',
  scope: { noteId: 'note_1', noteRevision: 2 },
  state: 'active',
  revision: 3,
  activityId: null,
  title: '复习笔记',
  createdAt: '2026-11-05T10:00:00+00:00',
  updatedAt: '2026-11-05T10:05:00+00:00',
  startedAt: '2026-11-05T10:01:00+00:00',
  endedAt: null,
  mastery: null,
  capabilityConclusion: null,
  records: {
    prompts: [
      {
        id: 'prompt-1',
        sessionId: 'review-session-1',
        sequence: 1,
        interaction: 'recall',
        body: '复述要点。',
        origin: 'user',
        originRef: null,
        createdAt: '2026-11-05T10:02:00+00:00',
      },
    ],
    hints: [],
    responses: [],
    teachingSegments: [],
  },
}

const OPENUI_ARTIFACT = {
  artifactId: 'art_1',
  schemaVersion: 1,
  catalogVersion: 1,
  revision: 1,
  document: {
    components: [{ id: 'a1', component: 'markdown', props: { text: '生成的说明' } }],
  },
}

const EXPLAINER_ARTIFACT = {
  artifactId: 'art_explain_1',
  kind: 'interactive_html',
  title: '二分查找的收敛过程',
  revision: 2,
  schemaVersion: 2,
  catalogVersion: 1,
  raw: '',
  document: {
    complexity: 'interactive',
    summaryMarkdown: '每次把区间折半。',
    html: '<html><body><p>折半演示</p></body></html>',
    fallbackBlocks: [],
    provenance: 'generated',
  },
  sources: [],
  ephemeral: true,
  runId: null,
  createdAt: '2026-11-24T00:00:00Z',
  updatedAt: '2026-11-24T00:00:00Z',
}

const READING_REF: ContentRef = { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }
const NOTE_REF: ContentRef = { kind: 'note', id: 'note_1', revision: 2 }
const REVIEW_REF: ContentRef = { kind: 'review', id: 'review-session-1' }
const OPENUI_REF: ContentRef = { kind: 'openui', id: 'art_1' }

beforeEach(() => {
  vi.mocked(getLearningUnitReading).mockReset()
  vi.mocked(getLearningUnitReading).mockResolvedValue(READING)
  vi.mocked(getNote).mockReset()
  vi.mocked(getNote).mockResolvedValue(NOTE)
  vi.mocked(getReviewSession).mockReset()
  vi.mocked(getReviewSession).mockResolvedValue(REVIEW)
  vi.mocked(getReviewNextSuggestion).mockReset()
  vi.mocked(getReviewNextSuggestion).mockRejectedValue(new Error('no suggestion'))
  vi.mocked(getArtifact).mockReset()
  vi.mocked(getArtifact).mockResolvedValue(EXPLAINER_ARTIFACT as never)
})

afterEach(() => {
  // `noteDraftStore` 是跨视图共享的模块单例：测试之间必须清掉，否则上一个用例
  // 的草稿会让下一个用例看不到服务端正文。
  noteDraftStore.clear(NOTE_REF)
  noteDraftStore.clear({ kind: 'note', id: 'note_2', revision: 1 })
})

/**
 * 四块内容与笔记草稿都来自 fixture 数据（`READING` / `NOTE` / `REVIEW` / `OPENUI_ARTIFACT`），
 * 断言直接引用同一份数据，不再复制字符串。
 */
const BLOCK_TEXT = READING.blocks[0]!.text
const NOTE_BODY = NOTE.bodyMarkdown
const REVIEW_PROMPT = REVIEW.records!.prompts[0]!.body
const OPENUI_TEXT = OPENUI_ARTIFACT.document.components[0]!.props.text
const SHARED_DRAFT = '共享的草稿'

function mountHost(store: WorkspaceStore, adapterIndex: AdapterIndex = createAdapterIndex()) {
  const registry = createWorkspaceContentRegistry({
    openui: { resolveArtifact: async () => OPENUI_ARTIFACT },
  })
  return {
    ...render(<WorkspaceHost store={store} registry={registry} adapterIndex={adapterIndex} />),
    store,
    adapterIndex,
    registry,
  }
}

/** 四个 pane，每个打开一种内容。 */
function fourContentWorkspace() {
  const store = createWorkspaceStore({ workspaceId: 'ws_1' })
  store.openTab(READING_REF)
  const pane2 = store.split('pane_1', 'horizontal')
  if (!pane2) throw new Error('split failed')
  store.openTab(NOTE_REF, { paneId: pane2 })
  const pane3 = store.split(pane2, 'vertical')
  if (!pane3) throw new Error('split failed')
  store.openTab(REVIEW_REF, { paneId: pane3 })
  const pane4 = store.split(pane3, 'horizontal')
  if (!pane4) throw new Error('split failed')
  store.openTab(OPENUI_REF, { paneId: pane4 })

  return { store, paneIds: { reading: 'pane_1', note: pane2, review: pane3, openui: pane4 } }
}

async function expectFourContentsRendered() {
  // 四块内容各自用自己的视图根（`reading-view` / 编辑器 / `review-view` / `openui-block-*`）定位。
  await waitFor(() => expect(screen.getByTestId('reading-view')).toHaveTextContent(BLOCK_TEXT))
  expect(await screen.findByDisplayValue(NOTE_BODY)).toBeInTheDocument()
  await waitFor(() => expect(screen.getByTestId('review-view')).toHaveTextContent(REVIEW_PROMPT))
  await waitFor(() => expect(screen.getByTestId('openui-block-a1')).toHaveTextContent(OPENUI_TEXT))
}

/**
 * 等笔记编辑器真正可以输入（两个 pane 版本）。
 *
 * `findByDisplayValue` / `getAllByDisplayValue` 只保证 DOM 已提交：编辑器实例与
 * 共享草稿的监听是在 `NoteView` 的 `useEffect` 里挂上的，effect 可能还没跑。这时
 * `fireEvent.input` 打进去的字不会被写进草稿，而同一批 effect 稍后又会用服务端正文
 * 把 DOM 值覆盖回去——于是「两个 pane 共享草稿」永远等不到（实测轮次里两个 pane
 * 同时缺监听，最后一次等待看到的是 0 个「共享的草稿」）。
 *
 * 就绪标记由 `NoteView` 在订阅成功后写入、卸载时删除（见 `NoteView.tsx`），
 * 标记存在 ⟺ 监听在场，所以这里等的是事实，不是时间。
 */
async function liveNoteEditors(): Promise<HTMLTextAreaElement[]> {
  await waitFor(() => {
    const editors = screen.getAllByTestId('note-editor')
    expect(editors).toHaveLength(2)
    for (const editor of editors) expect(editor).toHaveAttribute('data-editor-ready', 'true')
  })
  return screen.getAllByTestId('note-editor') as HTMLTextAreaElement[]
}

/** 只开了一个笔记 pane 时（四种内容同开、快照往返）等这一个编辑器就绪。 */
async function liveNoteEditor(): Promise<HTMLTextAreaElement> {
  const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
  await waitFor(() => expect(editor).toHaveAttribute('data-editor-ready', 'true'))
  return editor
}

describe('讲解作为独立内容接入工作区', () => {
  it('explainer 标签渲染讲解视图（版本与摘要来自服务端），而不是占位', async () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab({ kind: 'explainer', id: 'art_explain_1', revision: 2 })
    const { adapterIndex } = mountHost(store)

    const view = await screen.findByTestId('explainer-view')
    expect(view).toHaveAttribute('data-artifact-id', 'art_explain_1')
    expect(view).toHaveAttribute('data-revision', '2')
    expect(screen.getByTestId('explainer-view-summary')).toHaveTextContent('每次把区间折半。')
    // 只读内容不需要 adapter：索引保持为空，也不写 view state。
    expect(adapterIndex.size()).toBe(0)
  })
})


describe('同类内容多实例（讲解）', () => {
  const SECOND_ARTIFACT = {
    ...EXPLAINER_ARTIFACT,
    artifactId: 'art_explain_2',
    revision: 7,
    title: '边界条件对照',
    document: {
      ...EXPLAINER_ARTIFACT.document,
      summaryMarkdown: '开闭区间决定边界是否收敛。',
    },
  }

  function threeExplainerPanes() {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab({ kind: 'explainer', id: 'art_explain_1', revision: 1 })
    const pane2 = store.split('pane_1', 'horizontal')
    if (!pane2) throw new Error('split failed')
    // 同一 artifact 的新版本：另一份讲解，不是替换第一个标签。
    store.openTab({ kind: 'explainer', id: 'art_explain_1', revision: 2 }, { paneId: pane2 })
    const pane3 = store.split(pane2, 'vertical')
    if (!pane3) throw new Error('split failed')
    store.openTab({ kind: 'explainer', id: 'art_explain_2', revision: 7 }, { paneId: pane3 })
    return { store, paneIds: ['pane_1', pane2, pane3] }
  }

  it('三份同类内容并存时各自渲染自己的版本，不互相覆盖', async () => {
    vi.mocked(getArtifact).mockImplementation(async (artifactId: string) => {
      if (artifactId === 'art_explain_2') return SECOND_ARTIFACT as never
      // 同一个 artifact id 在服务端已经刷新到版本 2。
      return { ...EXPLAINER_ARTIFACT, revision: 2 } as never
    })

    const { store } = threeExplainerPanes()
    mountHost(store)

    await waitFor(() => expect(screen.getAllByTestId('explainer-view')).toHaveLength(3))
    expect(
      screen.getAllByTestId('explainer-view').map((node) => node.getAttribute('data-artifact-id')),
    ).toEqual(['art_explain_1', 'art_explain_1', 'art_explain_2'])
    expect(
      screen.getAllByTestId('explainer-view').map((node) => node.getAttribute('data-revision')),
    ).toEqual(['2', '2', '7'])
    // 打开时是版本 1 的那个标签会说明服务端已经更新，不冒充自己是最新版。
    expect(screen.getAllByTestId('explainer-view-revision-notice')).toHaveLength(1)
    // 互不覆盖：三个标签各自还在标签条上，也没有占位替身。
    expect(screen.queryByTestId('workspace-missing-resource')).toBeNull()
    expect(
      Object.values(store.getSnapshot().layout.panes).flatMap((pane) => pane.tabs.map((tab) => tab.content)),
    ).toEqual([
      { kind: 'explainer', id: 'art_explain_1', revision: 1 },
      { kind: 'explainer', id: 'art_explain_1', revision: 2 },
      { kind: 'explainer', id: 'art_explain_2', revision: 7 },
    ])
  })
})


describe('讲解标签的快照恢复', () => {
  it('关闭应用后重新打开：讲解标签按原 artifact/版本恢复并重新渲染', async () => {
    vi.mocked(getArtifact).mockImplementation(async (artifactId: string) =>
      artifactId === 'art_explain_2'
        ? ({ ...EXPLAINER_ARTIFACT, artifactId: 'art_explain_2', revision: 5 } as never)
        : (EXPLAINER_ARTIFACT as never),
    )

    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab({ kind: 'explainer', id: 'art_explain_1', revision: 2 })
    const secondPane = store.split('pane_1', 'vertical')
    if (!secondPane) throw new Error('split failed')
    store.openTab({ kind: 'explainer', id: 'art_explain_2', revision: 5 }, { paneId: secondPane })

    const serialized = serializeWorkspace(store.getSnapshot())
    store.reset()

    const decoded = deserializeWorkspace(serialized)
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.reason)
    const restored = createWorkspaceStore()
    restored.restoreState(decoded.state)
    mountHost(restored)

    await waitFor(() => expect(screen.getAllByTestId('explainer-view')).toHaveLength(2))
    expect(
      screen.getAllByTestId('explainer-view').map((node) => node.getAttribute('data-artifact-id')),
    ).toEqual(['art_explain_1', 'art_explain_2'])
    // 恢复的是两个不同的标签，不是同一个内容被覆盖成最后一个。
    expect(
      Object.values(restored.getSnapshot().layout.panes).flatMap((pane) =>
        pane.tabs.map((tab) => tab.tabId),
      ),
    ).toHaveLength(2)
  })
})

describe('内容注册', () => {
  it('note/reading/review/openui 用真实视图，document/lesson/practice 用可读占位', async () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab({ kind: 'document', id: 'doc_1' })
    const { adapterIndex } = mountHost(store)

    expect(await screen.findByTestId('workspace-missing-resource')).toHaveAttribute(
      'data-reason',
      'renderer-unregistered',
    )
    // 占位类型不创建 adapter，索引保持为空。
    expect(adapterIndex.size()).toBe(0)
  })
})

describe('四种内容同时打开', () => {
  it('每个 pane 渲染各自的真实视图', async () => {
    const { store } = fourContentWorkspace()
    const { adapterIndex } = mountHost(store)

    await expectFourContentsRendered()

    // 四个视图各自登记在宿主索引里。
    expect(adapterIndex.size()).toBe(4)
    expect(adapterIndex.get(viewStateKey('pane_1', 'tab_1'))?.rendererKey).toBe('reading')
    expect(adapterIndex.get(viewStateKey('pane_2', 'tab_2'))?.rendererKey).toBe('note:textarea')
    expect(adapterIndex.get(viewStateKey('pane_3', 'tab_3'))?.rendererKey).toBe('review')
    expect(adapterIndex.get(viewStateKey('pane_4', 'tab_4'))?.rendererKey).toBe('openui')
  })

  it('切 pane / 切标签后索引与焦点跟着变，旧视图被释放', async () => {
    const { store, paneIds } = fourContentWorkspace()
    const { adapterIndex } = mountHost(store)
    await expectFourContentsRendered()

    // 在同一个 pane 里加第二个标签并切换。
    store.openTab({ kind: 'note', id: 'note_2', revision: 1 }, { paneId: paneIds.note })
    const secondTabId = store.getSnapshot().layout.panes[paneIds.note].activeTabId
    if (!secondTabId) throw new Error('expected active tab')

    await waitFor(() =>
      expect(adapterIndex.get(viewStateKey(paneIds.note, secondTabId))).not.toBeNull(),
    )

    fireEvent.click(screen.getByTestId('workspace-tab-tab_2'))

    expect(adapterIndex.get(viewStateKey(paneIds.note, 'tab_2'))).not.toBeNull()
    expect(adapterIndex.get(viewStateKey(paneIds.note, secondTabId))).toBeNull()

    // 焦点跟随点击的分区。
    fireEvent.pointerDown(screen.getByTestId(`workspace-pane-${paneIds.review}`))
    expect(store.getSnapshot().focusedPaneId).toBe(paneIds.review)
  })
})

describe('同一笔记的两个 pane', () => {
  function twoPaneNoteWorkspace() {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab(NOTE_REF)
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    store.openTab(NOTE_REF, { paneId: secondPane })
    return { store, secondPane }
  }

  it('共享同一份草稿，但两个视图各有独立 adapter', async () => {
    const { store, secondPane } = twoPaneNoteWorkspace()
    const { adapterIndex } = mountHost(store)

    // 两个编辑器都挂上草稿监听之后才能输入（否则字会打在还没有监听的 textarea 上）。
    const textareas = await liveNoteEditors()
    expect(screen.getAllByDisplayValue<HTMLTextAreaElement>(NOTE_BODY)).toHaveLength(2)

    // 编辑器监听的是原生 input 事件（正文所有权在编辑器，不在 React 受控值）。
    fireEvent.input(textareas[0], { target: { value: SHARED_DRAFT } })

    // 另一个 pane 不重新加载也能看到同一份草稿（A06）。
    await waitFor(() =>
      expect(screen.getAllByDisplayValue<HTMLTextAreaElement>(SHARED_DRAFT)).toHaveLength(2),
    )

    expect(adapterIndex.get(viewStateKey('pane_1', 'tab_1'))).not.toBe(
      adapterIndex.get(viewStateKey(secondPane, 'tab_2')),
    )
  })

  it('选区/滚动按视图保存：卸载后只写回仍打开的标签', async () => {
    const { store, secondPane } = twoPaneNoteWorkspace()
    const { adapterIndex, unmount } = mountHost(store)

    // 选区/滚动是在编辑器实例里读的：实例还没挂上时 unmount 只会写回 null。
    const textareas = await liveNoteEditors()
    expect(screen.getAllByDisplayValue<HTMLTextAreaElement>(NOTE_BODY)).toHaveLength(2)
    textareas[0].setSelectionRange(1, 3)
    textareas[0].scrollTop = 24

    // 卸载（切页/关窗）触发 serializeState；标签仍然存在，所以写回 view state。
    unmount()

    expect(store.getViewState(viewStateKey('pane_1', 'tab_1'))).toEqual({
      selectionStart: 1,
      selectionEnd: 3,
      scrollTop: 24,
    })
    // 第二个视图没有被第一个视图的状态污染。
    const secondState = store.getViewState(viewStateKey(secondPane, 'tab_2'))
    expect(secondState === undefined || (secondState as { scrollTop?: number }).scrollTop !== 24).toBe(
      true,
    )
    expect(adapterIndex.size()).toBe(0)
  })
})

describe('快照往返恢复', () => {
  it('四种内容 + 视图状态序列化后能在新 store 上恢复', async () => {
    const { store, paneIds } = fourContentWorkspace()
    const first = mountHost(store)
    await expectFourContentsRendered()

    // 笔记视图的选区/滚动属于可恢复状态：卸载时写回（标签仍然存在）。
    const textarea = await liveNoteEditor()
    expect(textarea).toHaveValue(NOTE_BODY)
    textarea.setSelectionRange(2, 4)
    textarea.scrollTop = 40

    const serializedBefore = serializeWorkspace(store.getSnapshot())
    expect(serializedBefore.length).toBeGreaterThan(0)
    first.unmount()

    expect(store.getViewState(viewStateKey(paneIds.note, 'tab_2'))).toEqual({
      selectionStart: 2,
      selectionEnd: 4,
      scrollTop: 40,
    })

    const serialized = serializeWorkspace(store.getSnapshot())

    const decoded = deserializeWorkspace(serialized)
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.reason)

    const restoredStore = createWorkspaceStore()
    restoredStore.restoreState(decoded.state)
    expect(restoredStore.getSnapshot().layout).toEqual(store.getSnapshot().layout)

    mountHost(restoredStore)
    await expectFourContentsRendered()

    const restoredTextarea = await liveNoteEditor()
    expect(restoredTextarea).toHaveValue(NOTE_BODY)
    await waitFor(() => expect(restoredTextarea.selectionStart).toBe(2))
    expect(restoredTextarea.selectionEnd).toBe(4)
    expect(restoredTextarea.scrollTop).toBe(40)
  })
})

describe('生命周期', () => {
  it('反复挂载/卸载不累积订阅，也不留 adapter 索引', async () => {
    const { store } = fourContentWorkspace()
    const adapterIndex = createAdapterIndex()

    for (let round = 0; round < 3; round += 1) {
      const { unmount } = mountHost(store, adapterIndex)
      await expectFourContentsRendered()
      expect(adapterIndex.size()).toBe(4)
      expect(store.subscriberCount()).toBeGreaterThan(0)

      unmount()

      expect(adapterIndex.size()).toBe(0)
      expect(store.subscriberCount()).toBe(0)
    }
  })

  it('已关闭标签的 adapter 不会被写回视图状态', async () => {
    const { store } = fourContentWorkspace()
    mountHost(store)
    await expectFourContentsRendered()

    store.closeTab('tab_3')

    expect(store.getViewState(viewStateKey('pane_3', 'tab_3'))).toBeUndefined()
  })
})

describe('笔记在宿主滚动容器里的可用高度', () => {
  it('笔记落在 PaneView 的 overflow 滚动容器里，并保留编辑器最小高度', async () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab(NOTE_REF)
    mountHost(store)

    const editor = await liveNoteEditor()
    const scrollContainer = screen.getByTestId('workspace-panel-pane_1')
    expect(scrollContainer.className.split(/\s+/)).toEqual(
      expect.arrayContaining(['min-h-0', 'flex-1', 'overflow-auto']),
    )
    const surface = screen.getByTestId('note-view')
    expect(scrollContainer.contains(surface)).toBe(true)
    expect(surface.className.split(/\s+/)).toContain('min-h-full')
    expect(surface.className.split(/\s+/)).not.toContain('h-full')
    expect(editor.className.split(/\s+/)).toContain('min-h-64')
    expect(editor.className.split(/\s+/)).not.toContain('min-h-0')
  })
})
