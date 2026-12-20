import { useEffect, useMemo, useState } from 'react'

import { listConversationArtifacts, type ConversationArtifactRef } from '@/lib/clients/agent'

const NO_REFS: readonly ConversationArtifactRef[] = []

export function useConversationArtifactRefs(conversationId: string | null): readonly ConversationArtifactRef[] {
  const [read, setRead] = useState<{ conversationId: string; refs: ConversationArtifactRef[] } | null>(
    null,
  )

  useEffect(() => {
    if (!conversationId) return
    const controller = new AbortController()
    listConversationArtifacts(conversationId, controller.signal)
      .then((refs) => {
        if (controller.signal.aborted) return
        setRead({ conversationId, refs })
      })
      .catch(() => {
        if (!controller.signal.aborted) setRead({ conversationId, refs: [] })
      })
    return () => {
      controller.abort()
    }
  }, [conversationId])

  return read && read.conversationId === conversationId ? read.refs : NO_REFS
}

export function useArtifactTitles(conversationId: string | null): Record<string, string> {
  const refs = useConversationArtifactRefs(conversationId)
  return useMemo(() => {
    const titles: Record<string, string> = {}
    for (const ref of refs) {
      const title = typeof ref.title === 'string' ? ref.title.trim() : ''
      if (ref.artifactId && title) titles[ref.artifactId] = title
    }
    return titles
  }, [refs])
}
