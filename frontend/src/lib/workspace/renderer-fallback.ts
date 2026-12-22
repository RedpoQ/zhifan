/**
 * 一个工件用哪个挂载方式显示、为什么降级、整条降级链是什么。
 *
 * 词表所有权在后端 `backend/app/services/learning_ui_renderer.py`：
 * `RENDERER_KINDS`、`MOUNT_KINDS`、`RENDERER_MOUNTS` 与
 * `RENDERER_FALLBACK_REASONS` 在这里逐项镜像，
 * `backend/tests/test_learning_ui_renderer.py` 机检两侧一致，任何一侧漂移都会红。
 *
 * 两个名字、两件事（与后端同一套语义）：
 * - `renderer` 是**能力族**的渲染器（后端选出来的那一级，例如 `static_svg`）；
 * - `mount` 是**客户端挂载方式**（`controlled_html` 的冻结 iframe 外壳 / `openui`
 *   组件树 / `text` 纯文字）。静态 SVG 是嵌在受控 HTML 外壳里画出来的，所以它的
 *   renderer 是 `static_svg`、mount 是 `controlled_html`。
 * 讲解工件（`interactive_html`）在前端只决定 mount：工件自己带 HTML 与静态块，
 * 后端已经把能力族选好了；这里不做第二次能力协商，也不改身份。
 *
 * 理由字段也分两种：`reason` 只放闭集 `RENDERER_FALLBACK_REASONS`，服务端给的
 * 自由文本 `degradationReason` 原样放在 `degradationReason`，两者不混。
 */

export const RENDERER_KINDS = [
  'openui',
  'controlled_html',
  'static_svg',
  'text',
] as const

export const MOUNT_KINDS = ['openui', 'controlled_html', 'text'] as const

export const RENDERER_MOUNTS = {
  openui: 'openui',
  controlled_html: 'controlled_html',
  static_svg: 'controlled_html',
  text: 'text',
} as const

export const RENDERER_FALLBACK_REASONS = [
  'renderer-unavailable',
  'renderer-failed',
  'no-renderable-content',
  'text-incomplete',
] as const

export type RendererKind = (typeof RENDERER_KINDS)[number]
export type MountKind = (typeof MOUNT_KINDS)[number]
export type RendererFallbackReason = (typeof RENDERER_FALLBACK_REASONS)[number]

/** 讲解工件按这个顺序找第一条能挂上的挂载方式。 */
export const EXPLAINER_MOUNT_ORDER: readonly MountKind[] = [
  'controlled_html',
  'openui',
  'text',
]

/** 链上的一级：试过哪种挂载、选中还是跳过、跳过为什么。 */
export type RendererAttempt = {
  mount: MountKind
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
  /** 服务端给出的降级原因原文，只透传不改写，不进 `reason` 闭集。 */
  degradationReason: string | null
  textAlternative: string | null
}

export type ArtifactRendererSelection = {
  /** `null` 表示这份工件没有任何可显示内容。 */
  mount: MountKind | null
  degraded: boolean
  /** 闭集原因：为什么没挂在第一条能挂上的挂载方式上。 */
  reason: RendererFallbackReason | null
  /** 服务端降级原因原文（自由文本），服务端没说就是 `null`。 */
  degradationReason: string | null
  chain: RendererAttempt[]
  /** 身份：切换挂载方式不会改这两个字段。 */
  identity: { artifactId: string; revision: number }
}

export type ArtifactRendererOptions = {
  /** 这个客户端能挂上的挂载方式；默认三种都可尝试。 */
  available?: readonly MountKind[]
}

function hasContent(mount: MountKind, facts: ArtifactRendererFacts): boolean {
  switch (mount) {
    case 'controlled_html':
      return facts.html.trim().length > 0
    case 'openui':
      return facts.blocks.length > 0
    case 'text':
      return (
        facts.summaryMarkdown.trim().length > 0 ||
        (facts.textAlternative ?? '').trim().length > 0
      )
  }
}

/**
 * 选一条挂载方式，并留下整条链。
 *
 * 跳过的每一级都记自己的闭集原因：客户端挂不上是 `renderer-unavailable`，工件
 * 本身没有那类内容是 `no-renderable-content`。服务端降级原因原样放在
 * `degradationReason`，与闭集 `reason` 分开。
 */
export function selectArtifactRenderer(
  facts: ArtifactRendererFacts,
  options: ArtifactRendererOptions = {},
): ArtifactRendererSelection {
  const available = new Set<MountKind>(options.available ?? MOUNT_KINDS)
  const chain: RendererAttempt[] = []
  let selected: MountKind | null = null
  for (const candidate of EXPLAINER_MOUNT_ORDER) {
    if (!available.has(candidate)) {
      chain.push({ mount: candidate, status: 'skipped', reason: 'renderer-unavailable' })
      continue
    }
    if (!hasContent(candidate, facts)) {
      chain.push({ mount: candidate, status: 'skipped', reason: 'no-renderable-content' })
      continue
    }
    chain.push({ mount: candidate, status: 'selected', reason: null })
    selected = candidate
    break
  }

  const skipped = chain.find((attempt) => attempt.status === 'skipped') ?? null
  const reason: RendererFallbackReason | null =
    selected === null ? 'no-renderable-content' : (skipped?.reason ?? null)
  const degraded =
    facts.degraded || selected === null || selected !== EXPLAINER_MOUNT_ORDER[0]

  return {
    mount: selected,
    degraded,
    reason,
    degradationReason: facts.degradationReason,
    chain,
    identity: { artifactId: facts.artifactId, revision: facts.revision },
  }
}

/** 链的可断言写法：`controlled_html>openui>text`。 */
export function mountChainLabel(selection: ArtifactRendererSelection): string {
  return selection.chain.map((attempt) => attempt.mount).join('>')
}
