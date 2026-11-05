/**
 * UI 层的内容注册表（React 注册表属于 `components`，不属于 `lib`）。
 *
 * `lib/workspace/**` 只能有纯接口；这里把 `ContentKind` 映射到 React 渲染器与
 * ViewAdapter 工厂。W4（笔记）、W6（复习）、W3（阅读/OpenUI）在挂载前各自
 * `register`，未注册的类型渲染 {@link MissingResourceView} 占位而不是空白或崩溃。
 *
 * 已提供的注册入口：
 * - `adapters/reading/index.ts::createReadingViewEntry()`
 * - `openui/index.ts::createOpenUIViewEntry({ resolveArtifact, onSubmit })`
 *
 * 本模块**不**预注册任何内容类型：注册是挂载方的显式决定（谁提供数据、谁接收
 * 提交由宿主负责），这样未接入的内容会稳定显示占位，而不是悄悄渲染半成品。
 */

import type { ComponentType } from 'react'

import type { ContentKind, ContentRef } from '@/lib/workspace/content-ref'
import type { ViewAdapter, ViewAdapterInit } from '@/lib/workspace/view-adapter'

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
}

export type ViewRegistryEntry = {
  /** 诊断与测试用的稳定标识。 */
  rendererKey: string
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
