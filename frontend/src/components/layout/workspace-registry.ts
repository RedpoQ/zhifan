/**
 * 应用壳使用的内容注册表（七类 `ContentRef` 全部登记）。
 *
 * 这是 `components/workspace-host/registry.ts` 的挂载方接线点：注册表本身归 W3，
 * 谁提供数据由宿主决定。壳只注入 OpenUI 的两个宿主回调，其它六类由各领域
 * Work 的注册项提供。
 */

import { createWorkspaceContentRegistry, type ViewRegistry } from '@/components/workspace-host/registry'
import type { OpenUIHostOptions } from '@/components/workspace-host/openui'

/**
 * TODO(W2/W1): 还没有 artifact 读取接口（后端只有 `artifact_ready` 事件与
 * `review_sessions` 的 artifact 引用，没有内容接口）。这里必须明确失败，
 * 不能返回示例 artifact 冒充真实内容——`OpenUIView` 会把错误显示为可读的失败态。
 */
const resolveArtifact: OpenUIHostOptions['resolveArtifact'] = async (artifactId) => {
  throw new Error(`交互内容接口尚未接入，暂时无法打开 ${artifactId}。`)
}

/**
 * TODO(W2/W1): OpenUI 提交需要走领域服务写 Attempt；对应 client 尚未提供，
 * 因此这里明确拒绝，避免把本地交互状态当成已保存的作答。
 */
const onSubmit: OpenUIHostOptions['onSubmit'] = async () => {
  throw new Error('交互内容提交接口尚未接入，本次作答没有保存。')
}

/** 壳的唯一注册表实例；`WorkspaceHost` 与 `ContextComposer` 共享同一份。 */
export const appViewRegistry: ViewRegistry = createWorkspaceContentRegistry({
  openui: { resolveArtifact, onSubmit },
})
