/**
 * 复习题目的**形状判定与作答拼接**（纯函数，唯一所有者）。
 *
 * 后端把题目存成一条自由文本（`review_prompts.body`）加一个作答方式
 * （`interaction`：recall / explain / apply / code / text）。后端没有题型枚举，
 * 也没有选项表——所以「题型」只能由这两个已记录字段推导，不能另造一套数据：
 *
 * | `interaction` | 题型 | 作答区 |
 * | --- | --- | --- |
 * | `recall` | 填空与多选 | 空位输入 + 勾选项 |
 * | `apply` | 单选题 | 选项单选 |
 * | `explain` / `text` | 概念自述 | 文本区 |
 * | `code` | 代码实践 | 代码文本区（后端**不执行**代码） |
 *
 * 空位与选项从题目正文里按约定标记解析：
 * - 空位：`___`（3 个以上下划线）或 `{{任意说明}}`；
 * - 选项：独占一行的 `A. …` / `A、…` / `A) …`。
 *
 * 正文里没有这些标记时**不伪造**空位或选项：作答区退回成简答文本，并在界面上
 * 说明原因（`freeText`）。这样「按题型渲染」不会变成「编造选项」。
 */

import type { ReviewInteraction, ReviewPrompt, ReviewResponse } from '@/lib/clients/review'

export type ReviewQuestionKind = 'fill' | 'single' | 'explain' | 'code'

export const REVIEW_QUESTION_KIND_LABELS: Record<ReviewQuestionKind, string> = {
  fill: '填空与多选',
  single: '单选题',
  explain: '概念自述',
  code: '代码实践',
}

const KIND_BY_INTERACTION: Record<ReviewInteraction, ReviewQuestionKind> = {
  recall: 'fill',
  explain: 'explain',
  apply: 'single',
  code: 'code',
  text: 'explain',
}

/** 未知作答方式按「概念自述」处理：任何题目都能用文字回答。 */
export function questionKindFor(interaction: string | undefined): ReviewQuestionKind {
  const known = (KIND_BY_INTERACTION as Record<string, ReviewQuestionKind | undefined>)[
    interaction ?? ''
  ]
  return known ?? 'explain'
}

export type ReviewChoice = { key: string; text: string }

export type QuestionShape =
  | { kind: 'fill'; blanks: number; choices: ReviewChoice[]; freeText: boolean }
  | { kind: 'single'; choices: ReviewChoice[]; freeText: boolean }
  | { kind: 'explain' }
  | { kind: 'code' }

const BLANK_PATTERN = /_{3,}|\{\{[^}]*\}\}/g
const CHOICE_PATTERN = /^\s*([A-Za-z])[.、)．]\s*(\S.*)$/

export function countBlanks(body: string): number {
  return body.match(BLANK_PATTERN)?.length ?? 0
}

export function parseChoices(body: string): ReviewChoice[] {
  const choices: ReviewChoice[] = []
  const seen = new Set<string>()
  for (const line of body.split(/\r?\n/)) {
    const match = CHOICE_PATTERN.exec(line)
    if (!match) continue
    const key = match[1].toUpperCase()
    if (seen.has(key)) continue
    seen.add(key)
    choices.push({ key, text: match[2].trim() })
  }
  return choices
}

export function questionShapeFor(
  interaction: string | undefined,
  body: string,
): QuestionShape {
  const kind = questionKindFor(interaction)
  if (kind === 'explain') return { kind: 'explain' }
  if (kind === 'code') return { kind: 'code' }
  const choices = parseChoices(body)
  const blanks = countBlanks(body)
  if (kind === 'fill') {
    return { kind: 'fill', blanks, choices, freeText: blanks === 0 && choices.length === 0 }
  }
  return { kind: 'single', choices, freeText: choices.length < 2 }
}

/** 作答草稿：四种题型共用一个对象，`composeAnswer` 只读取当前题型用得到的字段。 */
export type ReviewAnswerDraft = {
  blanks: string[]
  checked: string[]
  choice: string | null
  text: string
}

export function emptyAnswerDraft(): ReviewAnswerDraft {
  return { blanks: [], checked: [], choice: null, text: '' }
}

export function answerDraftFor(shape: QuestionShape): ReviewAnswerDraft {
  const draft = emptyAnswerDraft()
  if (shape.kind === 'fill' && !shape.freeText) {
    draft.blanks = Array.from({ length: shape.blanks }, () => '')
  }
  return draft
}

export type ComposedAnswer = { ok: true; body: string } | { ok: false; reason: string }

function composedText(value: string, reason: string): ComposedAnswer {
  const body = value.trim()
  if (!body) return { ok: false, reason }
  return { ok: true, body }
}

/**
 * 把作答草稿拼成交给 `recordReviewResponse` 的 `body`。
 *
 * 拼接只做**标注**（哪个空、勾了哪几项、选了哪一项），不改写用户写下的文字：
 * 后端不解析答案，也不判分，拼接后的字符串就是这条证据的原文。
 */
export function composeAnswer(
  shape: QuestionShape,
  draft: ReviewAnswerDraft,
): ComposedAnswer {
  if (shape.kind === 'explain') {
    return composedText(draft.text, '先写下你的自述，再提交。')
  }
  if (shape.kind === 'code') {
    return composedText(draft.text, '先把代码或运行结论写进作答框，再提交。')
  }
  if (shape.freeText) {
    return composedText(draft.text, '先写下你的答案，再提交。')
  }
  if (shape.kind === 'single') {
    const choice = shape.choices.find((option) => option.key === draft.choice)
    if (!choice) return { ok: false, reason: '先选一项，再提交。' }
    return { ok: true, body: `选择 ${choice.key}. ${choice.text}` }
  }
  const parts: string[] = []
  for (let index = 0; index < shape.blanks; index += 1) {
    const value = (draft.blanks[index] ?? '').trim()
    if (value) parts.push(`填空${index + 1}：${value}`)
  }
  if (draft.checked.length > 0) {
    parts.push(`勾选：${[...draft.checked].sort().join('、')}`)
  }
  if (parts.length === 0) return { ok: false, reason: '先填空或勾选至少一项，再提交。' }
  return { ok: true, body: parts.join('；') }
}

/** 题目首行；正文为空时退回序号，不编造标题。 */
export function promptHeadline(prompt: ReviewPrompt): string {
  const firstLine = prompt.body.split(/\r?\n/)[0]?.trim()
  return firstLine && firstLine.length > 0 ? firstLine : `题目 ${prompt.sequence}`
}

/**
 * 题干第一行之后的内容。第一行已经是标题，再整段渲染会重复同一句话；
 * 没有后续行时返回空串，调用方不画空的第二段。
 */
export function promptRest(prompt: ReviewPrompt): string {
  return prompt.body.split(/\r?\n/).slice(1).join('\n').trim()
}

export function shortPromptTitle(prompt: ReviewPrompt, maxLength = 16): string {
  const headline = promptHeadline(prompt)
  return headline.length > maxLength ? `${headline.slice(0, maxLength)}…` : headline
}

export function answeredPromptIds(responses: ReviewResponse[]): Set<string> {
  const ids = new Set<string>()
  for (const response of responses) {
    if (response.promptId) ids.add(response.promptId)
  }
  return ids
}

/** 下一条还没作答、也没被本页跳过的题目；没有就返回 null（不循环造题）。 */
export function firstOpenPrompt(
  prompts: ReviewPrompt[],
  responses: ReviewResponse[],
  skipped: ReadonlySet<string>,
): ReviewPrompt | null {
  const answered = answeredPromptIds(responses)
  return prompts.find((prompt) => !answered.has(prompt.id) && !skipped.has(prompt.id)) ?? null
}

/** 从当前题目往后找下一条待答题目（环形一轮），找不到时返回 null。 */
export function nextOpenPrompt(
  prompts: ReviewPrompt[],
  responses: ReviewResponse[],
  skipped: ReadonlySet<string>,
  fromPromptId: string,
): ReviewPrompt | null {
  const index = prompts.findIndex((prompt) => prompt.id === fromPromptId)
  const ordered =
    index >= 0 ? [...prompts.slice(index + 1), ...prompts.slice(0, index)] : prompts
  return firstOpenPrompt(ordered, responses, skipped)
}

/** 当前题目的回答（后端按 `createdAt` 升序返回，取最后一条作为最近一次）。 */
export function responsesForPrompt(
  responses: ReviewResponse[],
  promptId: string,
): ReviewResponse[] {
  return responses.filter((response) => response.promptId === promptId)
}
