import { useEffect, useState } from 'react'

import { listConversationArtifacts } from '@/lib/clients/agent'

/** 没有标题时的稳定空表：不给渲染一个每次新建的对象。 */
const NO_TITLES: Record<string, string> = {}

/**
 * 图解入口的标签来源：会话 artifact 窄投影里的标题。
 *
 * 只是装饰：读不到就不显示标题，入口本身（artifact ID）照常可用，不弹错。
 * 结果连同它属于哪个会话一起存，换对话后旧标题不会冒充成这一份工件的名字。
 *
 * 放在组件层而不是 `lib/`：它是一次业务读取（`listConversationArtifacts`），
 * 组件 ✗→ lib 业务读取 hook（`ARCHITECTURE_CONTRACT.md` §3）；右栏的两处入口
 * （`AgentArtifactAnchors`、`ThreadCoachPane`）共用这一份，避免各读一次、各写一套标签规则。
 */
export function useArtifactTitles(conversationId: string | null): Record<string, string> {
  const [read, setRead] = useState<{ conversationId: string; titles: Record<string, string> } | null>(
    null,
  )

  useEffect(() => {
    if (!conversationId) return
    const controller = new AbortController()
    listConversationArtifacts(conversationId, controller.signal)
      .then((refs) => {
        if (controller.signal.aborted) return
        const titles: Record<string, string> = {}
        for (const ref of refs) {
          const title = typeof ref.title === 'string' ? ref.title.trim() : ''
          if (ref.artifactId && title) titles[ref.artifactId] = title
        }
        setRead({ conversationId, titles })
      })
      .catch(() => {
        if (!controller.signal.aborted) setRead({ conversationId, titles: {} })
      })
    return () => {
      controller.abort()
    }
  }, [conversationId])

  return read && read.conversationId === conversationId ? read.titles : NO_TITLES
}
