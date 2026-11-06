/**
 * 应用壳使用的内容注册表（七类 `ContentRef` 全部登记）。
 *
 * 这是 `components/workspace-host/registry.ts` 的挂载方接线点：注册表本身归 W3，
 * 谁提供数据由宿主决定。壳只注入 OpenUI 的两个宿主回调，其它六类由各领域
 * Work 的注册项提供。
 */

import { createWorkspaceContentRegistry, type ViewRegistry } from '@/components/workspace-host/registry'
import type { OpenUIHostOptions } from '@/components/workspace-host/openui'
import { getArtifact } from '@/lib/clients/artifacts'

/**
 * 交互内容的真实来源：`GET /api/artifacts/{artifactId}`（契约 §6.2）。
 *
 * 这里只把后端响应原样交给 `OpenUIView`——解码、白名单与降级都在
 * `decodeOpenUIArtifact` 里，注册表不重复判定。读取失败（例如 404
 * `RESOURCE_NOT_FOUND`）照原样抛出，`OpenUIView` 会显示可读的失败态，
 * 不返回示例 artifact 冒充真实内容。
 */
export const resolveArtifact: OpenUIHostOptions['resolveArtifact'] = async (artifactId) =>
  getArtifact(artifactId)

/**
 * Attempt 提交不在本切片：`onSubmit` 仍然明确拒绝，避免把本地交互状态当成已保存
 * 的作答。写 Attempt 的领域服务与 client 就绪后再改成真实调用。
 */
export const onSubmit: OpenUIHostOptions['onSubmit'] = async () => {
  throw new Error('交互内容提交接口尚未接入，本次作答没有保存。')
}

/** 壳的唯一注册表实例；`WorkspaceHost` 与 `ContextComposer` 共享同一份。 */
export const appViewRegistry: ViewRegistry = createWorkspaceContentRegistry({
  openui: { resolveArtifact, onSubmit },
})
