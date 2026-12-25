import { artifactIdFromRef, type AgentMessage } from '@/lib/agent/session-store'
import type { AgentEvent, ConversationArtifactRef } from '@/lib/clients/agent'

/** 对话流里的一张教练卡：身份 + 消息/事件里能读到的信封标签。 */
export type AgentConversationArtifact = {
  artifactId: string
  title: string | null
  artifactKind: string | null
  rendererKind: string | null
  revision: number | null
}

export function artifactKindLabel(artifact: Pick<AgentConversationArtifact, 'artifactKind' | 'rendererKind'>): string {
  const kind = artifact.rendererKind ?? artifact.artifactKind
  if (kind === 'openui') return '交互卡'
  if (kind === 'interactive_html') return '讲解图解'
  if (kind === 'lesson') return '讲解'
  return '图解'
}

export function formatArtifactMeta(
  artifact: Pick<AgentConversationArtifact, 'artifactKind' | 'rendererKind' | 'revision'>,
): string | null {
  const parts: string[] = []
  if (artifact.rendererKind || artifact.artifactKind) {
    parts.push(artifactKindLabel(artifact))
  }
  if (typeof artifact.revision === 'number' && artifact.revision > 0) {
    parts.push(`v${artifact.revision}`)
  }
  return parts.length > 0 ? parts.join(' · ') : null
}

export function formatArtifactTitle(index: number, title?: string | null): string {
  const trimmed = title?.trim()
  return trimmed ? `图解 ${index}：${trimmed}` : `图解 ${index}`
}

function textField(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

function revisionField(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null
}

function metadataFromRef(ref: Record<string, unknown>): AgentConversationArtifact | null {
  const artifactId = artifactIdFromRef(ref)
  if (!artifactId) return null
  const legacyKind = ref.kind === 'openui' ? 'openui' : null
  return {
    artifactId,
    title: textField(ref.title),
    artifactKind: textField(ref.artifactKind) ?? legacyKind,
    rendererKind: textField(ref.rendererKind) ?? legacyKind,
    revision: revisionField(ref.revision),
  }
}

/**
 * 把会话已知的卡片 ID 与会话内消息 refs / run 事件 / 服务端窄投影合成一份有序列表。
 */
export function collectAgentArtifacts(
  artifactIds: readonly string[],
  messages: readonly AgentMessage[],
  events: readonly AgentEvent[],
  serverRefs: readonly ConversationArtifactRef[] = [],
): AgentConversationArtifact[] {
  const metadata = new Map<string, AgentConversationArtifact>()
  const remember = (entry: AgentConversationArtifact | null) => {
    if (!entry) return
    const previous = metadata.get(entry.artifactId)
    metadata.set(entry.artifactId, {
      artifactId: entry.artifactId,
      title: entry.title ?? previous?.title ?? null,
      artifactKind: entry.artifactKind ?? previous?.artifactKind ?? null,
      rendererKind: entry.rendererKind ?? previous?.rendererKind ?? null,
      revision: entry.revision ?? previous?.revision ?? null,
    })
  }
  for (const ref of serverRefs) {
    const artifactId = textField(ref.artifactId)
    if (!artifactId) continue
    remember({
      artifactId,
      title: textField(ref.title),
      artifactKind: textField(ref.artifactKind),
      rendererKind: textField(ref.rendererKind),
      revision: revisionField(ref.revision),
    })
  }
  for (const message of messages) {
    for (const ref of message.refs) {
      if (!ref || typeof ref !== 'object') continue
      remember(metadataFromRef(ref))
    }
  }
  for (const event of events) {
    if (event.type !== 'artifact_ready' || !event.payload) continue
    const payload = event.payload
    const artifactId = textField(payload.artifactId)
    if (!artifactId) continue
    remember({
      artifactId,
      title: textField(payload.title),
      artifactKind: textField(payload.kind),
      rendererKind: textField(payload.rendererKind),
      revision: revisionField(payload.revision),
    })
  }
  return artifactIds.map((artifactId) => {
    const known = metadata.get(artifactId)
    return {
      artifactId,
      title: known?.title ?? null,
      artifactKind: known?.artifactKind ?? null,
      rendererKind: known?.rendererKind ?? null,
      revision: known?.revision ?? null,
    }
  })
}
