/**
 * 阅读内容类型的注册入口。
 *
 * 挂载方（W0 的 Shell 或测试）把它注册到自己的 ViewRegistry：
 *
 * ```ts
 * const registry = createViewRegistry()
 * registry.register('reading', createReadingViewEntry())
 * ```
 */

import { ReadingView } from './ReadingView'
import { createReadingAdapter } from './reading-adapter'
import type { ViewRegistryEntry } from '../../registry'

export function createReadingViewEntry(): ViewRegistryEntry {
  return {
    rendererKey: 'reading',
    renderer: ReadingView,
    createAdapter: (init) => createReadingAdapter(init),
  }
}

export { createReadingAdapter, isReadingAdapter } from './reading-adapter'
export type {
  ReadingAdapter,
  ReadingSnapshot,
  ReadingViewModel,
  ReadingViewState,
} from './reading-adapter'
export { ReadingView } from './ReadingView'
