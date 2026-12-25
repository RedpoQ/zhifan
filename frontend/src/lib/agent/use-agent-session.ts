import { useEffect, useState } from 'react'

import { agentSession, type AgentSessionSnapshot } from './session-store'

/**
 * 订阅会话快照（`AgentSessionSnapshot`）。
 *
 * 用「订阅 → setState 镜像」而不是 `useSyncExternalStore`：后者在 jsdom + `act`
 * 下的首次通知偶尔赶不上同一次事件之后的那一帧（`AgentDock.learning-loop.test.tsx`
 * 的 stale 解除入口就是这种时序）。草稿有自己的订阅通道，所以这里
 * 只影响面板的展示；用 waitFor 的用例对此不敏感，但少一层坑更好。
 *
 * 这条通道有一个已知边界：写在 render 与订阅之间的 store 变更会丢（撕裂），面板
 * 会停在上一个快照。因此 store 侧保证「用户动作即使不改变值也 emit」
 * （`session-store::setTeachingMode`），下一次交互就能把订阅者拉回当前快照。
 *
 * 每个订阅者只调一次：store 仍是会话状态的唯一所有者，这里只是读取投影。
 */
export function useAgentSession(): AgentSessionSnapshot {
  const [snapshot, setSnapshot] = useState(() => agentSession.getSnapshot())
  useEffect(
    () => agentSession.subscribe(() => setSnapshot(agentSession.getSnapshot())),
    [],
  )
  return snapshot
}


/** 非线程路由沿用当前工作台；线程路由必须等自己的 bundle 完成绑定。 */
export function coachThreadReady(routeThreadId: string | undefined, boundThreadId: string | null | undefined): boolean {
  return routeThreadId === undefined || routeThreadId === boundThreadId
}
