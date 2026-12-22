/**
 * 讲解 artifact（`interactive_html`）的唯一解码器。
 *
 * 输入是 `GET /api/artifacts/{id}` 的响应，不可信：字段缺失、类型不对、`kind`
 * 不是 `interactive_html` 都不能抛错，也不能“凑一个”能看的讲解。解码结果只有
 * 两种：可渲染的讲解，或带原因与可读说明的失败。
 *
 * 边界：
 * - 不重新校验后端的 HTML 白名单（`validate_interactive_html` 是服务端事实）；
 *   这里只保证“要不要把它放进 iframe 由字段类型决定”，不做第二套合法性判定；
 * - 不做 HTML 的二次解析：`summaryMarkdown` 与 fallback 文本交给只读 Markdown 渲染；
 * - 不推断学习结论。讲解是内容，不是掌握度判定。
 */

import type { ArtifactRendererFacts } from './renderer-fallback'

/** 可用于触发「重新生成讲解」的服务端身份来源（来自 `artifact.sources`）。 */
export type ExplainerRegenerateTarget =
  | { studyThreadId: string }
  | { learningUnitId: string }

/** 模型显性给出的可视化计划（服务端持久化在 document.visualization）。 */
export type ExplainerVisualizationPlan = {
  needed: boolean
  type: string
  medium: string
  genre: string
  rationale: string
  learningIntent: string
}

/** 服务端统一的降级字段：降级与否、原因码与可读文字替代。 */
export type ExplainerDegradation = {
  degraded: boolean
  reason: string | null
  textAlternative: string | null
}

/** 解码后可用于渲染的讲解。 */
export type ExplainerArtifact = {
  artifactId: string
  title: string
  /** 服务端版本：同一 id 重新生成会原地递增（两个版本可以并排打开）。 */
  revision: number
  complexity: 'interactive' | 'static_card'
  /** 可交互演示的完整 HTML；`static_card` 或字段缺失时为空串。 */
  html: string
  summaryMarkdown: string
  fallbackBlocks: { kind: string; text: string }[]
  provenance: string
  /** 请求的演示形态没能渲染时服务端记录的原因；没有降级则为 `null`。 */
  demoFallbackReason: string | null
  /** 结构化降级字段（#1144）：`degraded` / `reason` / `textAlternative`。 */
  degraded: boolean
  degradationReason: string | null
  textAlternative: string | null
  /** 模型显性给出的可视化计划；旧工件或字段不完整时为 `null`。 */
  visualization: ExplainerVisualizationPlan | null
  /** 服务端 `sources` 记录的线程或章节身份；存在时工作区标签也可直接重新生成。 */
  regenerateTarget: ExplainerRegenerateTarget | null
}

/**
 * 旧版本在没有可用模型时写入的占位来源（后端 `PROVENANCE_FALLBACK`）。
 *
 * 它是服务端事实，不是一个可以推断的标签：只做一字不差的比对，认不出的来源
 * 一律不当作占位（宁可不标，也不编造来源）。
 */
export const DETERMINISTIC_FALLBACK_PROVENANCE = 'deterministic_fallback'

/** 这份讲解是不是旧版本在无模型时写入的占位（来源未知时为 `false`）。 */
export function isDeterministicFallback(provenance: string): boolean {
  return provenance.trim() === DETERMINISTIC_FALLBACK_PROVENANCE
}

/** 从任意 document 形状里读出统一降级字段；缺字段或类型不对只当未降级/无值。 */
export function decodeExplainerDegradation(document: unknown): ExplainerDegradation {
  if (!isRecord(document)) {
    return { degraded: false, reason: null, textAlternative: null }
  }
  const demoFallbackReason = text(document.demoFallbackReason).trim() || null
  const explicitReason = text(document.reason).trim() || null
  const reason = explicitReason ?? demoFallbackReason
  const textAlternative = text(document.textAlternative).trim() || null
  return {
    degraded: document.degraded === true || reason !== null,
    reason,
    textAlternative,
  }
}

/** 判断文字替代是否已经出现在摘要或降级块里，避免同一段话显示两次。 */
export function isExplainerTextCovered(
  text: string | null,
  summaryMarkdown: string,
  blocks: ReadonlyArray<{ kind?: string; text: string }>,
): boolean {
  if (!text) return true
  const key = comparableBlockText(text)
  if (!key) return true
  if (comparableBlockText(summaryMarkdown) === key) return true
  return blocks.some((block) => comparableBlockText(block.text) === key)
}

/** 占位讲解的唯一提示文案：说清来源，并给出下一步。 */
export const LEGACY_FALLBACK_NOTICE =
  '这份讲解是旧版本在没有可用模型时写入的占位内容，没有调用 AI 模型；它仍然可以阅读，配置模型后重新生成即会替换为真实讲解。'

export type ExplainerDecodeFailure = {
  ok: false
  /** 诊断用原因，不直接当用户文案。 */
  reason: 'not-an-object' | 'wrong-kind' | 'missing-id' | 'malformed-document'
  detail: string
}

export type ExplainerDecodeResult = { ok: true; artifact: ExplainerArtifact } | ExplainerDecodeFailure

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function stepTexts(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  const texts: string[] = []
  for (const item of value) {
    const candidate = isRecord(item)
      ? text(item.text).trim() || text(item.label).trim()
      : text(item).trim()
    if (candidate) texts.push(candidate)
  }
  return texts
}

function decodeRegenerateTarget(sources: unknown): ExplainerRegenerateTarget | null {
  if (!Array.isArray(sources)) return null
  let learningUnitId: string | null = null
  for (const entry of sources) {
    if (!isRecord(entry)) continue
    const kind = text(entry.kind).trim()
    const id = text(entry.id).trim()
    if (!id) continue
    if (kind === 'study_thread') return { studyThreadId: id }
    if (kind === 'learning_unit' && learningUnitId === null) learningUnitId = id
  }
  return learningUnitId ? { learningUnitId } : null
}

function decodeVisualizationPlan(value: unknown): ExplainerVisualizationPlan | null {
  if (!isRecord(value)) return null
  if (typeof value.needed !== 'boolean') return null
  const type = text(value.type).trim() || text(value.medium).trim()
  const medium = text(value.medium).trim() || type
  const genre = text(value.genre).trim()
  const rationale = text(value.rationale).trim()
  const learningIntent = text(value.learningIntent).trim()
  if (!type || !medium || !genre || !rationale || !learningIntent) return null
  return { needed: value.needed, type, medium, genre, rationale, learningIntent }
}

function decodeFallbackBlocks(value: unknown): { kind: string; text: string }[] {
  if (!Array.isArray(value)) return []
  const blocks: { kind: string; text: string }[] = []
  for (const entry of value) {
    if (!isRecord(entry)) continue
    const props = isRecord(entry.props) ? entry.props : {}
    const kind = text(entry.kind).trim() || text(entry.component).trim() || 'text'
    const steps = kind === 'steps' ? stepTexts(props.steps ?? entry.steps) : []
    const blockText = (text(entry.text) || text(props.text) || steps.join('\n')).trim()
    if (!blockText) continue
    blocks.push({ kind, text: blockText })
  }
  return blocks
}

/**
 * 只用于判断两个块是不是同一段话：忽略行内 Markdown 标记、列表前缀与多余
 * 空白，避免同一段正文因为包装或缩进不同而在两个位置各显示一次。
 */
function comparableBlockText(value: string): string {
  return value
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\r\n/g, '\n')
    .split('\n')
    .map((line) => line.replace(/^\s*(?:[-*+]|\d+[.)])\s+/, '').replace(/[ \t]+/g, ' ').trim())
    .filter(Boolean)
    .join('\n')
    .trim()
}

/**
 * 去掉与 `summaryMarkdown` 同文的 fallback 块：后端把 summary 也写进第一个
 * fallback 块，旧缓存里还可能带不同的 Markdown 包装或缩进；两个视图都先显示
 * summary 再显示 blocks，不去重就会同一段话出现两次。
 */
export function dropSummaryDuplicates<T extends { kind: string; text: string }>(
  summaryMarkdown: string,
  blocks: T[],
): T[] {
  const summaryKey = comparableBlockText(summaryMarkdown)
  if (!summaryKey) return blocks
  return blocks.filter((block) => comparableBlockText(block.text) !== summaryKey)
}

/**
 * 嵌入展示的纯 CSS 调整：隐藏模板自带标题与摘要（唯一展示位是外层 MarkdownText），
 * 并去掉内层重复的卡片边框与大边距，让画布占满外层容器并在窄屏下紧凑自适应。
 * 控件、图示、数据节点、脚本与 CSP meta 均保持不变。
 */
const FRAME_HIDE_HEAD_STYLE =
  '<style data-zhifan-frame-hide-head>' +
  '.explainer > h1,.explainer > .summary{display:none}' +
  'button#snapshot{display:none}' +
  '.explainer > .actions > button{display:none}' +
  'body{background:transparent;padding:0}' +
  '.explainer{max-width:none;border:0;border-radius:0;padding:16px}' +
  '@media (max-width:520px){.explainer{padding:12px}}' +
  '</style>'

/**
 * 生成 iframe 嵌入用的 `srcDoc`。
 *
 * 交互讲解模板在 iframe 内渲染一份 `<h1 id="title">` + `<p class="summary" id="summary">`，
 * 外层同时用 `MarkdownText` 渲染同一份标题与 `summaryMarkdown`（模板里是纯文本，
 * 会露出字面 Markdown 且压平换行）。标题与摘要的唯一展示位是外层 `MarkdownText`，
 * 所以这里只对嵌入展示的 HTML 在 `</head>` 前注入一条内联样式隐藏 iframe 头部。
 *
 * 这是前端表现层的变换：服务器模板字节、CSP meta、脚本与审计哈希都不变，旧缓存
 * 与新生成的讲解都走同一条路径。空串或没有 `</head>` 的输入原样返回。
 */
export function interactiveFrameSrcDoc(html: string): string {
  if (!html.trim()) return html
  const headEnd = html.indexOf('</head>')
  if (headEnd === -1) return html
  return `${html.slice(0, headEnd)}${FRAME_HIDE_HEAD_STYLE}${html.slice(headEnd)}`
}

/**
 * 解码一次 artifact 读取。
 *
 * `static_card` 与 `interactive` 走同一条路径：区别只是有没有 `html`。缺少
 * `document` 时返回失败，而不是用标题顶替内容——那会让用户看到一个空白的
 * “讲解”标签，以为内容加载完了。
 */
export function decodeExplainerArtifact(raw: unknown): ExplainerDecodeResult {
  if (!isRecord(raw)) {
    return { ok: false, reason: 'not-an-object', detail: '响应不是对象' }
  }
  const kind = text(raw.kind)
  if (kind && kind !== 'interactive_html') {
    return {
      ok: false,
      reason: 'wrong-kind',
      detail: kind === 'openui' ? '这是一张交互卡，不是讲解' : `不支持的内容类型：${kind}`,
    }
  }
  const artifactId = text(raw.artifactId).trim()
  if (!artifactId) {
    return { ok: false, reason: 'missing-id', detail: '响应缺少 artifactId' }
  }
  const document = raw.document
  if (!isRecord(document)) {
    return { ok: false, reason: 'malformed-document', detail: '这次讲解没有可显示的内容' }
  }

  const html = text(document.html)
  const summaryMarkdown = text(document.summaryMarkdown)
  const demoFallbackReason = text(document.demoFallbackReason).trim() || null
  const degradation = decodeExplainerDegradation(document)
  // 服务端把 summary 也写进第一个 block，好让 fallbackBlocks 脱离 iframe 也能独立读；
  // 两个视图都先渲染 summary 再渲染 blocks，原样收下就会同一段话出现两次。
  const fallbackBlocks = dropSummaryDuplicates(
    summaryMarkdown,
    decodeFallbackBlocks(document.fallbackBlocks),
  )
  if (!html.trim() && !summaryMarkdown.trim() && fallbackBlocks.length === 0) {
    // 三者都没有 = 真的没有内容可显示；不要渲染一个空 iframe 冒充讲解。
    return { ok: false, reason: 'malformed-document', detail: '这次讲解没有可显示的内容' }
  }

  const revision = typeof raw.revision === 'number' && Number.isInteger(raw.revision) ? raw.revision : 1
  // 服务端声明为 interactive 但没有 HTML 时按静态卡显示：可信的是内容本身，
  // 不是 `complexity` 标签。
  const declared = text(document.complexity)
  const complexity: ExplainerArtifact['complexity'] =
    html.trim() && declared !== 'static_card' ? 'interactive' : 'static_card'

  return {
    ok: true,
    artifact: {
      artifactId,
      title: text(raw.title).trim() || '讲解',
      revision,
      complexity,
      html: complexity === 'interactive' ? html : '',
      summaryMarkdown,
      fallbackBlocks,
      provenance: text(document.provenance),
      demoFallbackReason,
      degraded: degradation.degraded,
      degradationReason: degradation.reason,
      textAlternative: degradation.textAlternative,
      visualization: decodeVisualizationPlan(document.visualization),
      regenerateTarget: decodeRegenerateTarget(raw.sources),
    },
  }
}

/**
 * 解码后的讲解投影成 renderer 选择要吃的事实。
 *
 * 只挑字段，不判定：选哪条 renderer、为什么降级、整条链归
 * `renderer-fallback.ts`，那里的词表由后端 `learning_ui_renderer.py` 机检对齐。
 */
export function artifactRendererFacts(artifact: ExplainerArtifact): ArtifactRendererFacts {
  return {
    artifactId: artifact.artifactId,
    revision: artifact.revision,
    html: artifact.html,
    summaryMarkdown: artifact.summaryMarkdown,
    blocks: artifact.fallbackBlocks,
    degraded: artifact.degraded,
    degradationReason: artifact.degradationReason,
    textAlternative: artifact.textAlternative,
  }
}
