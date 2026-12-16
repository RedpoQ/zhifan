/**
 * 两种诚实声明：跳过与「暂时不会」。它们是记录，不是失败，也不是掌握。
 *
 * 只有这两种动作不带回答，所以「没有回答」这件事只有它们有文案；普通作答
 * 走原来的回答显示。两者必须分开：跳过说的是此刻不答，暂时不会说的是还不
 * 会，把它们读成同一句话就是在替学习者改写他声明的事实。
 */
export type DeclinedActivity = 'skip' | 'unknown_declared'

export type DeclinedActivityCopy = {
  /** 提交后状态行里的补充，明说不表示错误。 */
  status: string
  /** 没有回答时，原始回答区显示的那一行。 */
  raw: string
  /** 学习历史列表里的一句话。 */
  history: string
}

const DECLINED_ACTIVITY_COPY: Record<DeclinedActivity, DeclinedActivityCopy> = {
  skip: { status: '已跳过（不表示错误）', raw: '已明确跳过，无回答', history: '已跳过' },
  unknown_declared: {
    status: '已声明暂时不会（不表示错误）',
    raw: '已声明暂时不会，无回答',
    history: '已声明不会',
  },
}

function isDeclinedActivity(activity: string): activity is DeclinedActivity {
  return activity === 'skip' || activity === 'unknown_declared'
}

export function declinedActivityCopy(activity: string): DeclinedActivityCopy | null {
  return isDeclinedActivity(activity) ? DECLINED_ACTIVITY_COPY[activity] : null
}
