/**
 * 指定修订的只读作答历史解码器。
 *
 * 输入来自 `GET /api/artifacts/{artifactId}/submissions?revision=N` 的原始 JSON，
 * 属于不可信边界输入。这里只接受展示所需的稳定字段，丢掉畸形条目，不把历史
 * 作答变成当前修订的本地 submission，也不触发任何写入。
 *
 * 线上 `observedRevision` 来自 `learning_observations.observed_revision`（TEXT，
 * 形如 `"1"`）；解码器同时接受旧的整数值，统一规范化为正整数供展示/过滤。
 */
export type ArtifactHistorySubmission = {
  observationId: string
  componentId: string
  body: string
  occurredAt: string | null
  observedRevision: number
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseObservedRevision(value: unknown): number | null {
  if (typeof value === 'number') {
    return Number.isInteger(value) && value >= 1 ? value : null
  }
  if (typeof value === 'string') {
    if (!/^\d+$/.test(value)) return null
    const parsed = Number(value)
    return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : null
  }
  return null
}

export function decodeArtifactSubmissionHistory(
  raw: unknown,
): ArtifactHistorySubmission[] | null {
  if (!isRecord(raw) || !Array.isArray(raw.submissions)) return null
  const out: ArtifactHistorySubmission[] = []
  for (const entry of raw.submissions) {
    if (!isRecord(entry)) continue
    const observationId = entry.observationId
    const componentId = entry.componentId
    const body = entry.body
    const observedRevision = parseObservedRevision(entry.observedRevision)
    if (typeof observationId !== 'string' || observationId.length === 0) continue
    if (typeof componentId !== 'string' || componentId.length === 0) continue
    if (typeof body !== 'string') continue
    if (observedRevision === null) continue
    out.push({
      observationId,
      componentId,
      body,
      occurredAt: typeof entry.occurredAt === 'string' ? entry.occurredAt : null,
      observedRevision,
    })
  }
  return out
}
