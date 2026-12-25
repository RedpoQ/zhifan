/**
 * 教练追问协议解析与回复格式化（唯一所有者）。
 *
 * 优先解析闭合的 ```` ```zhifan-questions ```` JSON 代码块（支持 `single` / `multi` / `text`
 * 与一轮多题分步卡片）；无有效结构化块时回落至既有 Markdown A/B/C/D 正则单题。
 * 流式输出尚未闭合时自动剥离未完代码块，避免原始 JSON 闪烁。
 */
export type CoachQuestionKind = 'single' | 'multi' | 'text'

export type CoachFollowUpOption = {
  /** 选项键（默认 A / B / C / D …）。 */
  key: string
  /** 去除 Markdown 标记后的完整选项文本。 */
  text: string
  /** 用于芯片展示的简短预览文本。 */
  shortLabel: string
}

export type CoachFollowUpQuestion = {
  id: string
  prompt: string
  kind: CoachQuestionKind
  options: CoachFollowUpOption[]
  placeholder?: string
  allowReason?: boolean
}

export type CoachFollowUpAnswer = {
  selectedKeys: string[]
  text: string
  skipped?: boolean
}

export type ParsedCoachFollowUp = {
  /** 剔除结构化追问块后展示给学习者的正文 Markdown。 */
  displayContent: string
  /** 当前可用的追问列表（优先结构化，否则回落到旧正则单题）。 */
  questions: CoachFollowUpQuestion[]
  source: 'structured' | 'regex' | 'none'
  /** 是否检测到尚未闭合的 `zhifan-questions` 流式代码块。 */
  streamingBlock: boolean
}

const OPTION_LINE_RE =
  /^\s*(?:[-*+]\s+)?(?:[*_~`]{0,3})[(（]?([A-D])[)）]?[.:：、）)]\s*(?:[*_~`]{0,3})\s*(.+?)\s*$/

const CLOSED_BLOCK_RE = /```zhifan-questions[^\n]*\r?\n([\s\S]*?)```/gi
const UNCLOSED_BLOCK_RE = /```zhifan-questions[^\n]*(?:\r?\n[\s\S]*)?$/i

const MAX_SHORT_LABEL = 28
const MAX_QUESTIONS = 5
const MAX_OPTIONS = 6
const KEY_ALPHABET = 'ABCDEFGH'

function stripInlineMarkdown(raw: string): string {
  return raw
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/__(.+?)__/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim()
}

function toShortLabel(text: string): string {
  return text.length > MAX_SHORT_LABEL ? `${text.slice(0, MAX_SHORT_LABEL)}…` : text
}

function parseOption(raw: unknown, index: number): CoachFollowUpOption | null {
  if (typeof raw === 'string') {
    const cleaned = stripInlineMarkdown(raw)
    if (!cleaned) return null
    const key = KEY_ALPHABET[index] ?? String(index + 1)
    return { key, text: cleaned, shortLabel: toShortLabel(cleaned) }
  }
  if (typeof raw !== 'object' || raw === null) return null
  const record = raw as Record<string, unknown>
  const rawLabel =
    typeof record.label === 'string'
      ? record.label
      : typeof record.text === 'string'
        ? record.text
        : ''
  const cleaned = stripInlineMarkdown(rawLabel)
  if (!cleaned) return null
  const rawKey = typeof record.key === 'string' && record.key.trim() ? record.key.trim() : ''
  const key = rawKey ? rawKey.slice(0, 8) : (KEY_ALPHABET[index] ?? String(index + 1))
  return { key, text: cleaned, shortLabel: toShortLabel(cleaned) }
}

function parseQuestion(raw: unknown, index: number): CoachFollowUpQuestion | null {
  if (typeof raw !== 'object' || raw === null) return null
  const record = raw as Record<string, unknown>
  const prompt = typeof record.prompt === 'string' ? stripInlineMarkdown(record.prompt) : ''
  if (!prompt) return null
  const kindRaw = record.kind
  const kind: CoachQuestionKind =
    kindRaw === 'single' || kindRaw === 'multi' || kindRaw === 'text' ? kindRaw : 'single'
  const id =
    typeof record.id === 'string' && record.id.trim()
      ? record.id.trim().slice(0, 32)
      : `q${index + 1}`

  if (kind === 'text') {
    const placeholder =
      typeof record.placeholder === 'string' && record.placeholder.trim()
        ? record.placeholder.trim().slice(0, 120)
        : undefined
    return { id, prompt, kind, options: [], placeholder }
  }

  const rawOptions = Array.isArray(record.options) ? record.options : []
  const seenKeys = new Set<string>()
  const options: CoachFollowUpOption[] = []
  for (const item of rawOptions) {
    if (options.length >= MAX_OPTIONS) break
    const parsed = parseOption(item, options.length)
    if (!parsed || seenKeys.has(parsed.key)) continue
    seenKeys.add(parsed.key)
    options.push(parsed)
  }
  if (options.length < 2) return null

  return {
    id,
    prompt,
    kind,
    options,
    allowReason: record.allowReason !== false,
  }
}

function parseStructuredJson(rawJson: string): CoachFollowUpQuestion[] {
  let parsed: unknown
  try {
    parsed = JSON.parse(rawJson.trim())
  } catch {
    return []
  }
  const items = Array.isArray(parsed)
    ? parsed
    : typeof parsed === 'object' && parsed !== null && Array.isArray((parsed as { questions?: unknown }).questions)
      ? (parsed as { questions: unknown[] }).questions
      : []
  const questions: CoachFollowUpQuestion[] = []
  const seenIds = new Set<string>()
  for (const item of items) {
    if (questions.length >= MAX_QUESTIONS) break
    const question = parseQuestion(item, questions.length)
    if (!question || seenIds.has(question.id)) continue
    seenIds.add(question.id)
    questions.push(question)
  }
  return questions
}

export function extractCoachFollowUpOptions(content: string): CoachFollowUpOption[] {
  const lines = content.split(/\r?\n/)
  const byKey = new Map<string, CoachFollowUpOption>()
  let inCodeFence = false

  for (const line of lines) {
    if (/^\s*```/.test(line)) {
      inCodeFence = !inCodeFence
      continue
    }
    if (inCodeFence) continue

    const match = OPTION_LINE_RE.exec(line)
    if (!match) continue
    const key = match[1]!.toUpperCase()
    if (byKey.has(key)) continue
    const cleaned = stripInlineMarkdown(match[2] ?? '')
    if (!cleaned) continue
    byKey.set(key, { key, text: cleaned, shortLabel: toShortLabel(cleaned) })
  }

  // 必须至少包含连续的 A 与 B，才视为结构化选择题。
  const orderedKeys = ['A', 'B', 'C', 'D']
  const result: CoachFollowUpOption[] = []
  for (const key of orderedKeys) {
    const option = byKey.get(key)
    if (!option) break
    result.push(option)
  }

  return result.length >= 2 ? result : []
}

export function parseCoachFollowUp(content: string): ParsedCoachFollowUp {
  if (!content) {
    return { displayContent: '', questions: [], source: 'none', streamingBlock: false }
  }

  let structuredQuestions: CoachFollowUpQuestion[] = []
  let hadClosedBlock = false

  let displayContent = content.replace(CLOSED_BLOCK_RE, (_full, body: string) => {
    hadClosedBlock = true
    if (structuredQuestions.length === 0) {
      structuredQuestions = parseStructuredJson(body)
    }
    return ''
  })

  const streamingBlock = UNCLOSED_BLOCK_RE.test(displayContent)
  if (streamingBlock) {
    displayContent = displayContent.replace(UNCLOSED_BLOCK_RE, '')
  }

  displayContent = displayContent.replace(/\n{3,}/g, '\n\n').trim()

  if (structuredQuestions.length > 0) {
    return {
      displayContent,
      questions: structuredQuestions,
      source: 'structured',
      streamingBlock,
    }
  }

  if (!streamingBlock && !hadClosedBlock) {
    const legacyOptions = extractCoachFollowUpOptions(displayContent)
    if (legacyOptions.length >= 2) {
      return {
        displayContent,
        questions: [
          {
            id: 'legacy-1',
            prompt: '',
            kind: 'single',
            options: legacyOptions,
            allowReason: true,
          },
        ],
        source: 'regex',
        streamingBlock: false,
      }
    }
  }

  return { displayContent, questions: [], source: 'none', streamingBlock }
}

export function formatFollowUpReply(optionKey: string, reason: string): string {
  const trimmed = reason.trim()
  return trimmed ? `我选 ${optionKey}，理由：${trimmed}` : `我选 ${optionKey}`
}

function formatSingleAnswer(question: CoachFollowUpQuestion, answer?: CoachFollowUpAnswer): string {
  if (!answer || answer.skipped) return '（已跳过）'
  if (question.kind === 'text') {
    const text = answer.text.trim()
    return text || '（已跳过）'
  }
  const keys = answer.selectedKeys.filter(Boolean)
  if (keys.length === 0) return '（已跳过）'
  if (question.kind === 'single') {
    return formatFollowUpReply(keys[0]!, answer.text)
  }
  const trimmed = answer.text.trim()
  return trimmed ? `我选 ${keys.join('、')}，理由：${trimmed}` : `我选 ${keys.join('、')}`
}

export function formatFollowUpBatchReply(
  questions: readonly CoachFollowUpQuestion[],
  answers: Readonly<Record<string, CoachFollowUpAnswer>>,
): string {
  if (questions.length === 0) return ''
  if (questions.length === 1) {
    const single = questions[0]!
    return formatSingleAnswer(single, answers[single.id])
  }
  const lines = ['以下是我的回答：']
  questions.forEach((question, index) => {
    const formatted = formatSingleAnswer(question, answers[question.id])
    lines.push(`${index + 1}. ${question.prompt}\n   - ${formatted}`)
  })
  return lines.join('\n')
}
