/**
 * 沙箱讲解 iframe 与宿主之间的 `postMessage` 协议与高度边界。
 *
 * 安全边界：
 * - 讲解 iframe 固定为 `sandbox="allow-scripts"`（无 `allow-same-origin`），
 *   因此在浏览器里它的 `event.origin` 是不透明来源 `'null'`。
 * - 宿主既不能用“仅允许同源”把合法沙箱消息误拒，也不能放任任意来源消息进入；
 *   唯一可信的来源校验是 `event.source === iframe.contentWindow`（精确绑定到当前
 *   挂载的 iframe 实例）。
 */

export const EXPLAINER_HEIGHT_MESSAGE_TYPE = 'zhifan:explainer-height'
export const EXPLAINER_SNAPSHOT_MESSAGE_TYPE = 'zhifan:explainer:snapshot'
export const EXPLAINER_SNAPSHOT_REQUEST_TYPE = 'zhifan:explainer:request-snapshot'
export const EXPLAINER_STATE_MESSAGE_TYPE = 'zhifan:explainer:state'

/** 高度上下限（px）：短卡不留大空白，#10 十步流程卡首屏可达且无双滚动，超长内容仅超上限内滚。 */
export const EXPLAINER_FRAME_MIN_HEIGHT = 220
export const EXPLAINER_FRAME_DEFAULT_HEIGHT = 360
export const EXPLAINER_FRAME_MAX_HEIGHT = 1200

/** 顶栏请求实时演示状态快照的等待上限（ms）：超时不伪造状态。 */
export const EXPLAINER_SNAPSHOT_TIMEOUT_MS = 800

export type ClampedFrameHeight = {
  height: number
  clamped: boolean
}

export type ParsedExplainerSnapshot = {
  summary: string
  requestId: string | null
}

export type ParsedExplainerState = {
  title: string
  step: number
  total: number
  label: string
  text: string
  page: number | null
}

/** 校验消息是否来自当前挂载的这个沙箱 iframe（兼容不透明 `'null'` origin）。 */
export function isMessageFromFrame(
  event: Pick<MessageEvent, 'source'>,
  iframe: HTMLIFrameElement | null,
): boolean {
  const frameWindow = iframe?.contentWindow ?? null
  return frameWindow !== null && event.source === frameWindow
}

/** 将内容汇报的高度钳制到合理区间；仅超上限时 `clamped` 为真（允许内滚）。 */
export function clampExplainerFrameHeight(rawHeight: number): ClampedFrameHeight {
  const rounded = Math.ceil(rawHeight)
  if (rounded > EXPLAINER_FRAME_MAX_HEIGHT) {
    return { height: EXPLAINER_FRAME_MAX_HEIGHT, clamped: true }
  }
  if (rounded < EXPLAINER_FRAME_MIN_HEIGHT) {
    return { height: EXPLAINER_FRAME_MIN_HEIGHT, clamped: false }
  }
  return { height: rounded, clamped: false }
}

/** 解析并校验 `zhifan:explainer-height` 消息；畸形或非正有限数返回 `null`。 */
export function parseExplainerHeightMessage(data: unknown): number | null {
  if (typeof data !== 'object' || data === null || Array.isArray(data)) return null
  const record = data as Record<string, unknown>
  if (record.type !== EXPLAINER_HEIGHT_MESSAGE_TYPE) return null
  const raw = record.height
  if (typeof raw !== 'number' || !Number.isFinite(raw) || raw <= 0) return null
  return Math.ceil(raw)
}

/** 解析并校验 `zhifan:explainer:snapshot` 消息；无有效正文时返回 `null`。 */
export function parseExplainerSnapshotMessage(data: unknown): ParsedExplainerSnapshot | null {
  if (typeof data !== 'object' || data === null || Array.isArray(data)) return null
  const record = data as Record<string, unknown>
  if (record.type !== EXPLAINER_SNAPSHOT_MESSAGE_TYPE) return null

  const directSummary = typeof record.summary === 'string' ? record.summary.trim() : ''
  const snapshotObj =
    typeof record.snapshot === 'object' &&
    record.snapshot !== null &&
    !Array.isArray(record.snapshot)
      ? (record.snapshot as Record<string, unknown>)
      : null
  const nestedMarkdown =
    snapshotObj && typeof snapshotObj.markdown === 'string' ? snapshotObj.markdown.trim() : ''
  const summary = directSummary || nestedMarkdown
  if (!summary) return null

  const requestId =
    typeof record.requestId === 'string' && record.requestId.trim()
      ? record.requestId.trim()
      : null
  return { summary, requestId }
}

const MAX_CENTRAL_TITLE_CHARS = 200
const MAX_CENTRAL_LABEL_CHARS = 200
const MAX_CENTRAL_STEP_TEXT_CHARS = 2000

export function clampCentralText(value: string, limit: number): string {
  return value.length > limit ? value.slice(0, limit).trimEnd() : value
}

export function parseExplainerStateMessage(data: unknown): ParsedExplainerState | null {
  if (typeof data !== 'object' || data === null || Array.isArray(data)) return null
  const record = data as Record<string, unknown>
  if (record.type !== EXPLAINER_STATE_MESSAGE_TYPE) return null
  const raw =
    typeof record.snapshot === 'object' &&
    record.snapshot !== null &&
    !Array.isArray(record.snapshot)
      ? (record.snapshot as Record<string, unknown>)
      : record
  const title = typeof raw.title === 'string' ? raw.title.trim() : ''
  const label = typeof raw.label === 'string' ? raw.label.trim() : ''
  const text = typeof raw.text === 'string' ? raw.text.trim() : ''
  const step = raw.step
  const total = raw.total
  if (
    !title ||
    !label ||
    !text ||
    typeof step !== 'number' ||
    !Number.isInteger(step) ||
    step < 0 ||
    typeof total !== 'number' ||
    !Number.isInteger(total) ||
    total < 1 ||
    step > total
  ) {
    return null
  }
  const page = raw.page
  if (page !== null && page !== undefined && (typeof page !== 'number' || !Number.isInteger(page) || page < 0)) {
    return null
  }
  return {
    title: clampCentralText(title, MAX_CENTRAL_TITLE_CHARS),
    step,
    total,
    label: clampCentralText(label, MAX_CENTRAL_LABEL_CHARS),
    text: clampCentralText(text, MAX_CENTRAL_STEP_TEXT_CHARS),
    page: page ?? null,
  }
}

export type DegradedReasonCopy = {
  headline: string
  detail: string
}

/** 将服务端 `demoFallbackReason` 码转成用户可理解的说明（均保留「已降级为可读内容」核心语义）。 */
export function describeExplainerDegradedReason(reason: string): DegradedReasonCopy {
  const normalized = reason.trim().toLowerCase()
  if (normalized === 'scene:relation:plot') {
    return {
      headline: '二维图示未生成，已降级为可读内容（分步文字）。',
      detail: '当前不包含二维坐标图或参数滑块；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('scene:relation:')) {
    return {
      headline: '参数关系图示未通过校验，已降级为可读内容（分步文字）。',
      detail: '当前不包含可调参数滑块或函数图像；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('scene:process:')) {
    return {
      headline: '流程时序图示未通过校验，已降级为可读内容（分步文字）。',
      detail: '当前不包含多角色时序图示；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('scene:trace:')) {
    return {
      headline: '步骤追踪图示未通过校验，已降级为可读内容（分步文字）。',
      detail: '当前不包含数组或指针追踪图示；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('scene:vector:')) {
    return {
      headline: '二维向量图示未通过校验，已降级为可读内容（分步文字）。',
      detail: '当前不包含平面向量箭头、分量辅助线或参数滑块；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('scene:')) {
    return {
      headline: '交互图示未通过校验，已降级为可读内容（分步文字）。',
      detail: '当前以分步文字展示；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('param:')) {
    return {
      headline: '参数交互演示未能完整生成，已降级为可读内容。',
      detail: '当前不包含参数滑块演示；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('mechanism:')) {
    return {
      headline: '机制交互图示未能完整生成，已降级为可读内容。',
      detail: '当前不包含机制演进图示；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('capability:')) {
    return {
      headline: '当前渲染能力不支持这次图解，已降级为可读内容（分步文字）。',
      detail: '该能力不在当前可用渲染器内；已保留步骤与文字讲解，可以重新生成再试。',
    }
  }
  if (normalized === 'html:untrusted') {
    return {
      headline: '演示内容未通过安全校验，已降级为可读内容。',
      detail: '已保留安全可读文本；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('openui:')) {
    return {
      headline: 'OpenUI 卡片未通过校验，已降级为可读文字。',
      detail:
        normalized === 'openui:unknown_component'
          ? '模型给出的组件不在登记目录内；已保留可读文字，可以重新生成再试。'
          : '组件或属性不符合登记契约；已保留可读文字，可以重新生成再试。',
    }
  }
  if (normalized.startsWith('steps:')) {
    return {
      headline: '分步讲解未通过校验，已降级为可读文字。',
      detail: '当前不包含分步演示；已保留文字讲解，可以重新生成再试。',
    }
  }
  if (
    normalized.startsWith('selection:') ||
    normalized.startsWith('payload:') ||
    normalized.startsWith('visualization:')
  ) {
    return {
      headline: '模型没有给出可用的呈现选择，已回退为文字讲解。',
      detail: '已保留可读文字内容；可以重新生成再试。',
    }
  }
  if (normalized === 'svg:rejected' || normalized.startsWith('svg:')) {
    return {
      headline: 'SVG 图示未通过校验，已降级为可读内容。',
      detail: '当前不包含矢量图示；已保留文字讲解，可以重新生成再试。',
    }
  }
  if (
    normalized === 'fallback:incomplete' ||
    normalized.startsWith('text_alternative:') ||
    normalized === 'fallback:text_missing'
  ) {
    return {
      headline: '文字替代覆盖不完整，已降级为可读讲解。',
      detail: '已保留现有文字内容作为学习依据；可以重新生成再试。',
    }
  }
  if (normalized.startsWith('retry:')) {
    return {
      headline: '交互演示重试生成未成功，已降级为可读内容。',
      detail: '当前保留可读讲解；可以稍后重新生成再试。',
    }
  }
  if (normalized.startsWith('circuit:')) {
    return {
      headline: '电路状态不支持读数，已降级为文字与静态状态卡。',
      detail:
        '非法、断开或奇异的网络不给出节点电势、电流或功率；请按处理步骤修正电路后重试。',
    }
  }
  return {
    headline: '这次演示形态没能完整渲染，已降级为可读内容。',
    detail: '可以重新生成再试。',
  }
}
