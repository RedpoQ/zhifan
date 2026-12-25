import { useEffect, useState } from 'react'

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
