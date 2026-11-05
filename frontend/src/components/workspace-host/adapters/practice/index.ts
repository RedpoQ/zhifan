/**
 * 练习视图适配器契约 —— **只有接口，没有实现**。
 *
 * 现有练习 UI 内联在 `pages/StudyWorkbenchPage.tsx`（1275 行）并通过
 * `useStudySession` 与 document/unit/reviewTask 强耦合；把它搬进分区视图属于
 * W6 的复习/练习域改造，不由 W3 在本轮做局部重构。这里只冻结将来 adapter 需要
 * 报告给宿主的信息，避免 W6 实现时再造第二套上下文格式。
 *
 * 约束（W0 契约 §1.6 + §1.2）：
 * - 不复制 ReviewTask 状态机；状态与判分仍由后端/领域服务决定；
 * - 草稿属于 `lib/workspace/resource-draft-store.ts`，adapter 只报告“是否有未提交文本”；
 * - `readContext()` 必须返回真实题目/单元 revision，供信封冻结。
 */

import type { ViewAdapter } from '@/lib/workspace/view-adapter'

export type PracticeViewState = {
  questionId: string | null
  /** 已提交的 attempt identity；未提交为 null。 */
  attemptId: string | null
}

export interface PracticeViewAdapter extends ViewAdapter {
  /** 当前题目的稳定 ID；没有加载题目时为 null。 */
  readQuestionId(): string | null
  /** 最近一次成功提交的 attempt；未提交为 null。 */
  readAttemptId(): string | null
  /** 是否存在未提交输入（正文本身由共享草稿缓冲拥有）。 */
  hasUnsubmittedAnswer(): boolean
}
