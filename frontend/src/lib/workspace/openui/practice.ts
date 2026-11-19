/**
 * 练习卡的**已验证选项绑定**（后端 `artifacts.practice_choice_json`，迁移 0019）。
 *
 * 为什么需要它：一张绑定到已存题目的卡片，其选项必须来自**题目本身**。判定的
 * 唯一可信来源是题目声明的 option key；客户端提交时只能提交 key，不能提交自由
 * 文本，也不能只靠“第几项”下标（服务端没有渲染那份列表，下标 → key 只能靠猜）。
 *
 * 边界：
 * - 绑定由后端在创建 artifact 时从 Question 行推导并校验，**不含任何答案信息**
 *   （没有 correctKeys / isCorrect 之类字段）。前端只按它渲染选项文本；
 * - 这里的解码面对不可信输入：形状不对就返回 `null`（当作“没有绑定”），不抛错、
 *   不猜测；
 * - 绑定只在文档里恰好有一个 `choice` 组件时生效，否则无法确定“学习者选的是哪
 *   张卡片的选项”，降级为不判定（`practiceBindingIssue`）。
 */

import type { OpenUIDocumentNode } from './validate'

export const OPENUI_PRACTICE_MODES = [
  'single_choice',
  'multiple_choice',
  'judgment',
  'evidence_tracing',
] as const

export type OpenUIPracticeMode = (typeof OPENUI_PRACTICE_MODES)[number]

export type OpenUIPracticeOption = { key: string; text: string }

export type OpenUIPracticeChoice = {
  interactionMode: OpenUIPracticeMode
  /** 题目声明的选项顺序；渲染与 key 的对应关系都以它为准。 */
  options: OpenUIPracticeOption[]
  /** 多选由题型决定（`multiple_choice`），不来自文档属性。 */
  multiple: boolean
}

const MIN_OPTIONS = 2
const MAX_OPTIONS = 8
const MAX_KEY_LENGTH = 64
const MAX_TEXT_LENGTH = 200

export function decodePracticeChoice(input: unknown): OpenUIPracticeChoice | null {
  if (!isRecord(input)) return null
  const interactionMode = OPENUI_PRACTICE_MODES.find((mode) => mode === input.interactionMode)
  if (!interactionMode) return null

  const rawOptions = input.options
  if (!Array.isArray(rawOptions)) return null
  if (rawOptions.length < MIN_OPTIONS || rawOptions.length > MAX_OPTIONS) return null

  const options: OpenUIPracticeOption[] = []
  for (const raw of rawOptions) {
    if (!isRecord(raw)) return null
    const key = typeof raw.key === 'string' ? raw.key.trim() : ''
    const text = typeof raw.text === 'string' ? raw.text.trim() : ''
    if (!key || !text) return null
    if (key.length > MAX_KEY_LENGTH || text.length > MAX_TEXT_LENGTH) return null
    options.push({ key, text })
  }
  if (new Set(options.map((option) => option.key)).size !== options.length) return null
  if (new Set(options.map((option) => option.text)).size !== options.length) return null

  return {
    interactionMode,
    options,
    multiple: interactionMode === 'multiple_choice',
  }
}

/**
 * 这份绑定适用于哪个组件：只有“文档里恰好一个 choice 组件”时才能确定。
 *
 * 多于一个 choice 组件时，“学习者选的那组选项属于哪张练习卡”本身有歧义，此时
 * 宁可让提交不带 key（服务端返回未判定），也不能把 key 绑到错组件上。
 */
export function practiceChoiceForNode(
  nodes: OpenUIDocumentNode[],
  practice: OpenUIPracticeChoice | null | undefined,
  node: OpenUIDocumentNode,
): OpenUIPracticeChoice | null {
  if (!practice) return null
  if (node.component !== 'choice') return null
  const choiceNodes = nodes.filter((candidate) => candidate.component === 'choice')
  if (choiceNodes.length !== 1 || choiceNodes[0].id !== node.id) return null
  return practice
}

/** 绑定存在却无法应用时的可读说明；能应用或无绑定时返回 `null`。 */
export function practiceBindingIssue(
  nodes: OpenUIDocumentNode[],
  practice: OpenUIPracticeChoice | null | undefined,
): string | null {
  if (!practice) return null
  const choiceNodes = nodes.filter((candidate) => candidate.component === 'choice')
  if (choiceNodes.length === 1) return null
  if (choiceNodes.length === 0) {
    return '这张练习卡没有选项组件，题目选项不会显示，本次作答也无法自动判定。'
  }
  return '这张练习卡有多个选项组件，无法确定作答属于哪一组题目选项，本次不自动判定。'
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
