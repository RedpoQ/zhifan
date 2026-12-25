/**
 * 笔记内容类型的注册入口（与 `workspace-host/adapters/reading/index.ts` 同一形状）。
 *
 * 挂载方（W0 的 Shell 或测试）把它注册到自己的 ViewRegistry：
 *
 * ```ts
 * const registry = createViewRegistry()
 * registry.register('note', createNoteViewEntry())
 * ```
 *
 * 本文件不改 `registry.ts`（W3 的文件）：注册项由领域 Work 提供，宿主只负责登记。
 * `createAdapter` 必须在注册项里给出——宿主只在有 `createAdapter` 时才创建
 * `ViewAdapter` 并通过 `TabRendererProps.adapter` 传给渲染器。
 */

import { NoteView } from './NoteView'
import { createNoteViewAdapter } from '@/lib/notes/editor-adapter'
import type { ViewRegistryEntry } from '@/components/workspace-host/registry'

export function createNoteViewEntry(): ViewRegistryEntry {
  return {
    rendererKey: 'note:textarea',
    renderer: NoteView,
    createAdapter: (init) => createNoteViewAdapter(init),
  }
}

export { NoteView } from './NoteView'
export { NoteOrganizer } from './NoteOrganizer'
export type { NoteOrganizerGoal, NoteOrganizerProps } from './NoteOrganizer'
export { NoteSearch } from './NoteSearch'
export type { NoteSearchProps } from './NoteSearch'
export { NoteLinks } from './NoteLinks'
export type { NoteLinksProps } from './NoteLinks'
export {
  createNoteViewAdapter,
  isNoteViewAdapter,
  noteDraftStore,
} from '@/lib/notes/editor-adapter'
export type {
  EditorAdapter,
  EditorSelection,
  NoteViewAdapter,
  NoteViewState,
} from '@/lib/notes/editor-adapter'
