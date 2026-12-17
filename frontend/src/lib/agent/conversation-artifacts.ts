import { artifactIdFromRef, type AgentMessage } from '@/lib/agent/session-store'
import type { AgentEvent } from '@/lib/clients/agent'

/** 对话流里的一张教练卡：身份 + 消息/事件里能读到的信封标签。 */
export type AgentConversationArtifact = {
  artifactId: string
  title: string | null
  artifactKind: string | null
  rendererKind: string | null
  revision: number | null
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
 * 把会话已知的卡片 ID 与会话内消息 refs / run 事件里的标签合成一份有序列表。
 *
 * 列表成员只来自 `snapshot.artifactIds`（实时 `artifact_ready`、消息 refs 与
 * `list_artifact_refs` 窄投影合并后的唯一集合），所以刷新后旧库消息没有 refs
 * 也能照常找回；这里不另建列表入口。
 */
export function collectAgentArtifacts(
  artifactIds: readonly string[],
  messages: readonly AgentMessage[],
  events: readonly AgentEvent[],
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
