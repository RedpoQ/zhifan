/**
 * 壳注入给 OpenUI 的两个宿主回调：读 artifact 与提交作答。
 *
 * 为什么单独一个模块：`workspace-registry.ts` 会构造整张内容注册表
 * （`createWorkspaceContentRegistry`），而注册表本身又要引用工作区渲染器，其中
 * `LessonTabContent` 复用 `ThreadExplainPane`。内联渲染一张 OpenUI 卡
 * （`ThreadOpenUICard`）只需要这两个回调，不需要整张注册表；放在这里，卡片就不必
 * 反向依赖注册表，也就不会形成「注册表 → 线程讲解窗格 → 卡片 → 注册表」的初始化环。
 *
 * 边界不变：两个回调仍由壳提供唯一一份（`appViewRegistry` 也读这一份），页面和
 * 组件不各自 new 一套。
 */

import { getArtifact, listArtifactSubmissions, submitArtifactAnswer } from '@/lib/clients/artifacts'
import type { OpenUIHostOptions } from '@/components/workspace-host/openui'
import { decodePracticeFeedback, type OpenUIPracticeFeedback } from '@/lib/workspace/openui/feedback'

/**
 * 交互内容的真实来源：`GET /api/artifacts/{artifactId}`（契约 §6.2）。
 *
 * 这里只把后端响应原样交给 `OpenUIView`——解码、白名单与降级都在
 * `decodeOpenUIArtifact` 里，注册表不重复判定。读取失败（例如 404
 * `RESOURCE_NOT_FOUND`）照原样抛出，`OpenUIView` 会显示可读的失败态，
 * 不返回示例 artifact 冒充真实内容。
 */
export const resolveArtifact: OpenUIHostOptions['resolveArtifact'] = async (
  artifactId,
  revision,
) =>
  revision === undefined
    ? getArtifact(artifactId)
    : getArtifact(artifactId, undefined, revision)

export const resolveSubmissions: NonNullable<OpenUIHostOptions['resolveSubmissions']> = async (
  artifactId,
  revision,
) => listArtifactSubmissions(artifactId, revision)

/**
 * 提交作答：写入 `POST /api/artifacts/{artifactId}/submissions`（`app_observed`），
 * 把后端返回的本次反馈（判定 / 盲区 / 复习跟进）与已保存的 `observationId`
 * 交给视图展示，由用户在需要时手动触发教练点评（#351）。
 *
 * 反馈是不可信输入：解码失败就不展示，不让一个畸形回执弄崩视图；提交本身
 * 已经落盘，所以这里也不把解码失败当提交失败。
 */
export const onSubmit: OpenUIHostOptions['onSubmit'] = async (submission) => {
  const result = await submitArtifactAnswer(submission)
  const rawObservationId =
    result.observation && typeof result.observation === 'object'
      ? (result.observation as { id?: unknown }).id
      : null
  const observationId =
    typeof rawObservationId === 'string' && rawObservationId.trim()
      ? rawObservationId.trim()
      : null
  const feedback: OpenUIPracticeFeedback | null = decodePracticeFeedback(result.feedback)
  if (!feedback) return undefined
  return {
    ...feedback,
    observationId: observationId ?? feedback.observationId ?? null,
  }
}
