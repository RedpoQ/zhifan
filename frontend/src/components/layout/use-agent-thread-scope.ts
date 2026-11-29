import { useAgentSession } from '@/lib/agent/use-agent-session'
import { useThreadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

/**
 * 面板当前呈现的是不是「本线程、且中央就在这一处」。
 *
 * 这条对齐规则的唯一所有者：会话里选中的线程 = 桥接的当前中央线程，两者都齐
 * 才算数。线程提醒、产物跳转与「追加到草稿」都用它，避免各自判一遍。
 */
export function useAgentThreadScope() {
  const snapshot = useAgentSession()
  const bridge = useThreadWorkbenchBridge()
  const inThread = Boolean(snapshot.context.selection.studyThreadId)
  const threadId = snapshot.context.selection.studyThreadId ?? bridge.threadId
  const activeThreadMatches = Boolean(threadId && bridge.threadId === threadId)
  return { snapshot, bridge, inThread, threadId, activeThreadMatches }
}
