/**
 * 应用壳使用的内容注册表（`ContentRef` 的每个成员都登记）。
 *
 * 这是 `components/workspace-host/registry.ts` 的挂载方接线点：注册表本身归 W3，
 * 谁提供数据由宿主决定。壳只注入 OpenUI 的两个宿主回调，其它六类由各领域
 * Work 的注册项提供。
 */

import { createWorkspaceContentRegistry, type ViewRegistry } from '@/components/workspace-host/registry'
import type { OpenUIHostOptions } from '@/components/workspace-host/openui'
import { agentSession } from '@/lib/agent/session-store'
import { getArtifact, submitArtifactAnswer } from '@/lib/clients/artifacts'
import { decodePracticeFeedback, type OpenUIPracticeFeedback } from '@/lib/workspace/openui/feedback'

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
 * 提交作答：写入 `POST /api/artifacts/{artifactId}/submissions`（`app_observed`），
 * 把后端返回的本次反馈（判定 / 盲区 / 复习跟进）交给视图展示，随后通知
 * `agentSession` 触发诊断反馈。
 *
 * 反馈是不可信输入：解码失败就不展示，不让一个畸形回执弄崩视图；提交本身
 * 已经落盘，所以这里也不把解码失败当提交失败。
 */
export const onSubmit: OpenUIHostOptions['onSubmit'] = async (submission) => {
  const result = await submitArtifactAnswer(submission)
  void agentSession.notifyPracticeSubmission(submission)
  const feedback: OpenUIPracticeFeedback | null = decodePracticeFeedback(result.feedback)
  return feedback ?? undefined
}

/** 壳的唯一注册表实例；`WorkspaceHost` 与 `ContextComposer` 共享同一份。 */
export const appViewRegistry: ViewRegistry = createWorkspaceContentRegistry({
  openui: { resolveArtifact, onSubmit },
})
