/**
 * 应用壳使用的内容注册表（`ContentRef` 的每个成员都登记）。
 *
 * 这是 `components/workspace-host/registry.ts` 的挂载方接线点：注册表本身由宿主持有，
 * 谁提供数据由宿主决定。壳只注入 OpenUI 的两个宿主回调，其它六类由各领域
 * Work 的注册项提供。
 *
 * OpenUI 的两个宿主回调不在本文件里：`./openui-host` 是它们的唯一定义，内联渲染
 * 一张卡片的 `ThreadOpenUICard` 只依赖那一份，不必引用整张注册表。
 */

import { createWorkspaceContentRegistry, type ViewRegistry } from '@/components/workspace-host/registry'

import { onSubmit, resolveArtifact, resolveSubmissions } from './openui-host'

/** 壳的唯一注册表实例；`WorkspaceHost` 与 `ContextComposer` 共享同一份。 */
export const appViewRegistry: ViewRegistry = createWorkspaceContentRegistry({
  openui: { resolveArtifact, onSubmit, resolveSubmissions },
})
