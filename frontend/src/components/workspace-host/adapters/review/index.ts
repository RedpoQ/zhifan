/**
 * 复习视图适配器契约 —— **只有接口，没有实现**。
 *
 * 复习会话（ReviewScope/ReviewSession）由 W6 落地；W6 决定“旧 weakness/recall
 * 任务如何映射到新视图”。W3 只冻结 adapter 需要向宿主暴露的最小信息：
 * 会话身份、当前任务身份，以及提示是否使用过（用于观察记录，不是权限判断）。
 *
 * 约束：
 * - 不在这里推导 ReviewTask 状态（唯一决策点在领域服务/`review-task-status.ts`）；
 * - `readContext()` 返回带真实 revision 的目标，便于信封在响应返回时校验；
 * - `release()` 必须能丢弃在途请求，避免切走后把结果写入新焦点。
 */

import type { ViewAdapter } from '@/lib/workspace/view-adapter'

export type ReviewViewState = {
  sessionId: string | null
  taskId: string | null
  hintUsed: boolean
}

export interface ReviewViewAdapter extends ViewAdapter {
  readSessionId(): string | null
  readTaskId(): string | null
  /** 本次会话是否使用过提示（写入观察时如实记录）。 */
  hasUsedHint(): boolean
}
