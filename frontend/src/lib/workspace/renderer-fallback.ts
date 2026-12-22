/**
 * 一个工件用哪个 renderer 显示、为什么降级、整条降级链是什么。
 *
 * 词表所有权在后端 `backend/app/services/learning_ui_renderer.py`：
 * `RENDERER_KINDS` 与 `RENDERER_FALLBACK_REASONS` 在这里逐项镜像，
 * `backend/tests/test_learning_ui_renderer.py` 机检两侧一致，任何一侧漂移都会红。
 *
 * 这里只做一件前端才有的事实判定：**这个客户端这次能不能挂上某个 renderer**，
 * 以及挂不上时下一条是什么。它不改身份（`artifactId` / `revision` 原样带出），
 * 不产生任何记录，不重算降级理由——服务端给出的 `degradationReason` 原样透出。
 *
 * 讲解工件（`interactive_html`）的候选顺序固定为受控 HTML → OpenUI 静态块 → 文字：
 * 工件自己带的是 HTML 与静态块，`static_svg` 属于 SVG 能力那一类工件（OpenUI
 * `diagram`、Mermaid 隔离渲染），不会出现在讲解的链上，所以这里不把它列进候选，
 * 也不假装它「尝试过但内容为空」。
 */

export const RENDERER_KINDS = [
  'openui',
  'controlled_html',
  'static_svg',
  'text',
] as const

export const RENDERER_FALLBACK_REASONS = [
  'renderer-unavailable',
  'renderer-failed',
  'no-renderable-content',
  'text-incomplete',
] as const

export type RendererKind = (typeof RENDERER_KINDS)[number]
export type RendererFallbackReason = (typeof RENDERER_FALLBACK_REASONS)[number]

/** 讲解工件按这个顺序找第一条能挂上的 renderer。 */
export const EXPLAINER_RENDERER_ORDER: readonly RendererKind[] = [
  'controlled_html',
  'openui',
  'text',
]

/** 链上的一级：试过哪条、选中还是跳过、跳过为什么。 */
export type RendererAttempt = {
  renderer: RendererKind
  status: 'selected' | 'skipped'
  reason: RendererFallbackReason | null
}

/** 判定只吃这些事实，它们都来自解码后的工件本身。 */
export type ArtifactRendererFacts = {
  artifactId: string
  revision: number
  html: string
  summaryMarkdown: string
  blocks: ReadonlyArray<{ kind: string; text: string }>
  /** 服务端是否说这份工件降级了（`degraded`）。 */
  degraded: boolean
  /** 服务端给出的降级原因，原样透出，不改写。 */
  degradationReason: string | null
  textAlternative: string | null
}

export type ArtifactRendererSelection = {
  /** `null` 表示这份工件没有任何可显示内容。 */
  renderer: RendererKind | null
  degraded: boolean
  reason: string | null
  chain: RendererAttempt[]
  /** 身份：切换 renderer 不会改这两个字段。 */
  identity: { artifactId: string; revision: number }
}

export type ArtifactRendererOptions = {
  /** 这个客户端能挂上的 renderer；默认四种都可尝试。 */
  available?: readonly RendererKind[]
}

function hasContent(renderer: RendererKind, facts: ArtifactRendererFacts): boolean {
  switch (renderer) {
    case 'controlled_html':
      return facts.html.trim().length > 0
    case 'openui':
      return facts.blocks.length > 0
    case 'text':
      return (
        facts.summaryMarkdown.trim().length > 0 ||
        (facts.textAlternative ?? '').trim().length > 0
      )
    case 'static_svg':
      return false
  }
}

/**
 * 选一条 renderer，并留下整条链。
 *
 * 跳过的每一级都记自己的原因：客户端挂不上是 `renderer-unavailable`，工件本身
 * 没有那类内容是 `no-renderable-content`。降级理由优先用服务端给的那句原文；
 * 服务端没说而降级了，才用链上第一级跳过原因。
 */
export function selectArtifactRenderer(
  facts: ArtifactRendererFacts,
  options: ArtifactRendererOptions = {},
): ArtifactRendererSelection {
  const available = new Set<RendererKind>(options.available ?? RENDERER_KINDS)
  const chain: RendererAttempt[] = []
  let selected: RendererKind | null = null
  for (const candidate of EXPLAINER_RENDERER_ORDER) {
    if (!available.has(candidate)) {
      chain.push({ renderer: candidate, status: 'skipped', reason: 'renderer-unavailable' })
      continue
    }
    if (!hasContent(candidate, facts)) {
      chain.push({ renderer: candidate, status: 'skipped', reason: 'no-renderable-content' })
      continue
    }
    chain.push({ renderer: candidate, status: 'selected', reason: null })
    selected = candidate
    break
  }

  const skipped = chain.find((attempt) => attempt.status === 'skipped') ?? null
  const reason =
    selected === null
      ? 'no-renderable-content'
      : facts.degraded && facts.degradationReason
        ? facts.degradationReason
        : (skipped?.reason ?? null)
  const degraded =
    facts.degraded || selected === null || selected !== EXPLAINER_RENDERER_ORDER[0]

  return {
    renderer: selected,
    degraded,
    reason,
    chain,
    identity: { artifactId: facts.artifactId, revision: facts.revision },
  }
}

/** 链的可断言写法：`controlled_html>openui>text`。 */
export function rendererChainLabel(selection: ArtifactRendererSelection): string {
  return selection.chain.map((attempt) => attempt.renderer).join('>')
}
