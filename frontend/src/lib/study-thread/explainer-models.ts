/**
 * 建模理解视图里「本节模型」候选的**唯一派生规则**（#216 S2）。
 *
 * 输入是两个真实来源，不发明第三份：
 * - 会话自己的 artifact 引用（`GET /api/conversations/{id}/artifacts`，后端从
 *   `artifact_ready` 事件投影出来的只读列表）；
 * - 本节当前的讲解（`GET/POST /api/artifacts/explainers`，缓存里的那一份）。
 *
 * 只选 `interactive_html`（讲解 / 交互模型）。同 id 只保留一行：后端原地刷新同一
 * 个 artifact（`interactive_explainer_service` 按单元 + 内容修订定 id），重复引用
 * 不是一个新模型。
 *
 * 顺序规则：本节当前讲解排第一（秒开已缓存的那份），其它按会话顺序追加。只有
 * 一份时不显示胶囊条 —— 一个选项的「切换器」是噪音。
 */
import type { ConversationArtifactRef } from '@/lib/clients/agent'

export type ExplainerModelRef = {
  artifactId: string
  title: string
}

const EXPLAINER_ARTIFACT_KIND = 'interactive_html'

/** 胶囊条上的名字（例如 `模型 2` 或 `模型 2 · 树结构`）。文案只在这里一份。 */
export function modelCapsuleLabel(position: number, title?: string): string {
  const trimmed = title?.trim()
  return trimmed ? `模型 ${position} · ${trimmed}` : `模型 ${position}`
}

function isExplainerArtifact(ref: ConversationArtifactRef): boolean {
  return ref.artifactKind === EXPLAINER_ARTIFACT_KIND && Boolean(ref.artifactId.trim())
}

/**
 * 组装候选列表。`current` 是本节缓存里的讲解；它不在会话列表里也照样进候选，
 * 因为它确实已经能看。
 */
export function explainerModels(
  refs: readonly ConversationArtifactRef[],
  current: ExplainerModelRef | null,
): ExplainerModelRef[] {
  const models: ExplainerModelRef[] = []
  const seen = new Set<string>()
  const push = (model: ExplainerModelRef) => {
    if (seen.has(model.artifactId)) return
    seen.add(model.artifactId)
    models.push(model)
  }

  if (current) push(current)
  for (const ref of refs) {
    if (!isExplainerArtifact(ref)) continue
    push({
      artifactId: ref.artifactId,
      // 标题只是标签：缺标题时用序号名，不猜内容。
      title: ref.title?.trim() || '',
    })
  }
  return models
}
