/** 复查视图的注册表条目：由 W0/W3 在宿主注册，不在 lib 层自动注册。 */

import type { ViewAdapterInit } from '@/lib/workspace/view-adapter'

import type { ViewRegistryEntry } from '@/components/workspace-host/registry'

import { REVIEW_RENDERER_KEY, ReviewSessionAdapter } from './review-session-adapter'
import { ReviewTabRenderer } from './ReviewView'

/** 注册表条目：W0/W3 调用 `registry.register('review', reviewViewRegistryEntry)`。 */
export const reviewViewRegistryEntry: ViewRegistryEntry = {
  rendererKey: REVIEW_RENDERER_KEY,
  renderer: ReviewTabRenderer,
  createAdapter: (init: ViewAdapterInit) => new ReviewSessionAdapter(init),
}
