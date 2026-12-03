/**
 * OpenUI 内容类型的注册入口。
 *
 * 挂载方（W0 的 Shell / W2 的 Agent 集成）注入 artifact 解析与提交回调：
 *
 * ```ts
 * registry.register('openui', createOpenUIViewEntry({
 *   resolveArtifact: (artifactId) => client.getArtifact(artifactId),
 *   onSubmit: (submission) => recordAttempt(submission),
 * }))
 * ```
 *
 * 两个注入点都是**宿主职责**：本模块不 import 任何 API 客户端，也不发请求。
 */

import { OpenUIView } from './OpenUIView'
import { createOpenUIAdapter, type OpenUIHostOptions } from './openui-adapter'
import type { ViewRegistryEntry } from '../registry'

export function createOpenUIViewEntry(options: OpenUIHostOptions): ViewRegistryEntry {
  return {
    rendererKey: 'openui',
    renderer: OpenUIView,
    createAdapter: (init) => createOpenUIAdapter(init, options),
  }
}

export { createOpenUIAdapter, isOpenUIAdapter } from './openui-adapter'
export type { OpenUIAdapter, OpenUIHostOptions, OpenUIRuntime, OpenUISnapshot } from './openui-adapter'
export { OpenUIView } from './OpenUIView'
export type { OpenUIPracticeFeedbackActionContext, OpenUIViewProps } from './OpenUIView'
export { OpenUIBlock } from './renderers'
