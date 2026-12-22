/**
 * UI 层的内容注册表（React 注册表属于 `components`，不属于 `lib`）。
 *
 * `lib/workspace/**` 只能有纯接口；这里把 `ContentKind` 映射到 React 渲染器与
 * ViewAdapter 工厂。W4（笔记）、W6（复习）、W3（阅读/OpenUI）在挂载前各自
 * `register`，未注册的类型渲染 {@link MissingResourceView} 占位而不是空白或崩溃。
 *
 * 八种内容类型（`ContentRef` 的成员）的唯一注册表：
 *
 * | kind | 渲染器 | 适配器 | owner |
 * | --- | --- | --- | --- |
 * | `note` | W4 `NoteView` | `createNoteViewAdapter`（共享 `noteDraftStore`） | W4 |
 * | `reading` | W3 阅读视图（复用 `ReadingBlocks`） | `createReadingAdapter` | W3 |
 * | `review` | W6 `ReviewView` | `ReviewSessionAdapter` | W6 |
 * | `openui` | W3 自研 catalog | `createOpenUIAdapter` | W3 |
 * | `explainer` | `ExplainerView`（`interactive_html` 讲解，沙箱 iframe） | — | W2 |
 * | `document` / `lesson` / `practice` | 占位（或线程级讲解/练习窗格） | — | W4/W2/W6 |
 *
 * `defaultViewRegistry` 仍然是空表：注册是挂载方的显式决定（谁提供数据、谁接收
 * 提交由宿主负责）。需要“所有类型都可用”的宿主直接调用
 * {@link createWorkspaceContentRegistry}，它只要求注入 OpenUI 的 artifact 解析
 * 与提交回调——那是唯一无法由 W3 单方面决定的数据来源。
 */

import type { ComponentType } from 'react'

import { createNoteViewEntry } from '@/components/notes'
import { REVIEW_RENDERER_KEY, ReviewSessionAdapter } from '@/components/review/review-session-adapter'
import type { ContentKind, ContentRef } from '@/lib/workspace/content-ref'
import type { RendererKind } from '@/lib/workspace/renderer-fallback'
import type { ViewAdapter, ViewAdapterInit } from '@/lib/workspace/view-adapter'

import { createReadingViewEntry } from './adapters/reading'
import { ExternalSourceTabContent } from './ExternalSourceTabContent'
import { ExplainerView } from './ExplainerView'
import { LessonTabContent } from './LessonTabContent'
import { createOpenUIViewEntry, type OpenUIHostOptions } from './openui'
import { PendingContentView } from './PendingContentView'
import { PracticeTabContent } from './PracticeTabContent'
import { ReviewTabContent } from './ReviewTabContent'

export type TabRendererProps = {
  content: ContentRef
  paneId: string
  tabId: string
  active: boolean
  /**
   * 该视图的 ViewAdapter。内容类型注册了 `createAdapter` 时由 PaneView 创建并传入；
   * 纯展示型 renderer 可以忽略它。
   */
  adapter: ViewAdapter | null
  /**
   * 标题就绪时报告给标签条（宿主写入 {@link reportTabTitle}）；`null` 表示已知没有
   * 标题。不调用 = 还在加载，标签条显示「标题尚未加载的…」而不是 kind 名或内部 id。
   */
  reportTitle?: (title: string | null) => void
}

export type ViewRegistryEntry = {
  /** 诊断与测试用的稳定标识。 */
  rendererKey: string
  /**
   * 这类内容登记的能力族 renderer（词表在 `lib/workspace/renderer-fallback.ts`）。
   * 它是登记值，不是每次挂载的结论：`explainer` 登记为 `controlled_html`，而一张
   * static_card 讲解实际由 `selectArtifactRenderer` 挂成 `openui` 或 `text`。
   */
  rendererKind?: RendererKind
  renderer: ComponentType<TabRendererProps>
  /** 可选：需要 ContentEnvelope / 恢复状态的内容提供 adapter。 */
  createAdapter?: (init: ViewAdapterInit) => ViewAdapter
}

export type ViewRegistry = {
  register(kind: ContentKind, entry: ViewRegistryEntry): void
  get(kind: ContentKind): ViewRegistryEntry | null
  kinds(): ContentKind[]
}

export function createViewRegistry(
  initial: Partial<Record<ContentKind, ViewRegistryEntry>> = {},
): ViewRegistry {
  const entries = new Map<ContentKind, ViewRegistryEntry>()
  for (const [kind, entry] of Object.entries(initial)) {
    if (entry) entries.set(kind as ContentKind, entry)
  }

  return {
    register(kind, entry) {
      entries.set(kind, entry)
    },
    get(kind) {
      return entries.get(kind) ?? null
    },
    kinds() {
      return [...entries.keys()]
    },
  }
}

/**
 * 默认空注册表：任何内容类型在注册前都显示占位。挂载方（W0 的 Shell 或测试）
 * 可以传入自己的注册表，不需要修改本模块。
 */
export const defaultViewRegistry: ViewRegistry = createViewRegistry()

/** 尚未接入的内容类型：显式占位，而不是空白或“加载失败”。 */
export const PENDING_CONTENT_KINDS: readonly ContentKind[] = ['document']

export type WorkspaceContentRegistryOptions = {
  /**
   * OpenUI 的数据来源与提交出口：artifact 解析（W2/W1 接后端）与
   * `onSubmit`（写 Attempt 归领域服务）。其余内容类型不需要宿主注入。
   */
  openui: {
    resolveArtifact: OpenUIHostOptions['resolveArtifact']
    onSubmit?: OpenUIHostOptions['onSubmit']
    resolveSubmissions?: OpenUIHostOptions['resolveSubmissions']
  }
}

/**
 * 八类内容全部可用的注册表。
 *
 * 每一类都显式登记：真实的渲染器 + adapter，或可读占位。这样 `PaneView`
 * 永远拿到一个条目，不会出现“未注册 → 空白”的歧义；缺失的是**视图**，
 * 不是注册本身。
 */
export function createWorkspaceContentRegistry(
  options: WorkspaceContentRegistryOptions,
): ViewRegistry {
  const registry = createViewRegistry()

  registry.register('note', createNoteViewEntry())
  registry.register('reading', createReadingViewEntry())
  registry.register('review', {
    rendererKey: REVIEW_RENDERER_KEY,
    renderer: ReviewTabContent,
    createAdapter: (init) => new ReviewSessionAdapter(init),
  })
  registry.register('openui', {
    ...createOpenUIViewEntry(options.openui),
    rendererKind: 'openui',
  })
  registry.register('lesson', {
    rendererKey: 'study-thread:lesson',
    renderer: LessonTabContent,
  })
  registry.register('practice', {
    rendererKey: 'study-thread:practice',
    renderer: PracticeTabContent,
  })
  registry.register('external', {
    rendererKey: 'external-learning:source',
    renderer: ExternalSourceTabContent,
  })
  registry.register('explainer', {
    rendererKey: 'explainer:interactive_html',
    renderer: ExplainerView,
    rendererKind: 'controlled_html',
  })

  for (const kind of PENDING_CONTENT_KINDS) {
    registry.register(kind, {
      rendererKey: `pending:${kind}`,
      renderer: PendingContentView,
    })
  }

  return registry
}
