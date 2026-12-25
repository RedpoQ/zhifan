/**
 * OpenUIState：按 artifact **revision** 保存的可恢复交互状态。
 *
 * 规则（计划 §6.4 / §8.1）：
 * - 状态永远绑定 `artifactId + revision`；revision 变化时旧状态整体失效，
 *   不会把旧草稿/旧提交带进新内容；
 * - 提交记录也在这里：同一组件在同一 revision 内只提交一次；
 * - 恢复时按当前 document 清洗（丢弃未知组件 ID、越界的选项/示例），
 *   坏数据只丢字段，不抛错。
 *
 * 序列化格式（由 adapter 写进 workspace view state / 快照）：
 * `{ artifactRevision: number, interactive: OpenUIInteractiveState }`
 */

import type { OpenUIArtifact } from './artifact'
import { practiceChoiceForNode, type OpenUIPracticeChoice } from './practice'
import { findDocumentNode, type OpenUIDocumentNode } from './validate'
import type {
  OpenUIAnswer,
  OpenUIInteraction,
  OpenUILocalAction,
  OpenUISubmission,
} from './actions'

export type OpenUIInteractiveState = {
  artifactId: string
  revision: number
  hintsOpen: Record<string, boolean>
  sliderValues: Record<string, number>
  selectedExamples: Record<string, number>
  drafts: Record<string, string>
  /** 选项选择：渲染下标数组（单选也只有一个元素）。 */
  selections: Record<string, number[]>
  submissions: Record<string, OpenUIAnswer>
}

export type OpenUIStateInvalidation = 'artifact-mismatch' | 'revision-mismatch' | 'invalid'

export type OpenUIStateRestore = {
  state: OpenUIInteractiveState
  invalidated: boolean
  reason: OpenUIStateInvalidation | null
}

export type OpenUIIgnoredReason =
  | 'stale-artifact'
  | 'stale-revision'
  | 'state-stale'
  | 'unknown-component'
  | 'duplicate-submission'
  | 'invalid-answer'
  | 'invalid-local-action'

export type OpenUIInteractionResult = {
  state: OpenUIInteractiveState
  /** 只有首次成功提交才非空；宿主据此决定是否写 Attempt。 */
  submitted: OpenUISubmission | null
  /** 动作被拒绝或重复：状态未变。 */
  ignored: boolean
  ignoredReason: OpenUIIgnoredReason | null
}

type ArtifactIdentity = Pick<OpenUIArtifact, 'artifactId' | 'revision'>

export function openUIHistoryStateKey(
  paneId: string,
  artifactId: string,
  revision: number,
): string {
  return `openui-history:${paneId}:${artifactId}:r${revision}`
}

export function createOpenUIState(artifact: ArtifactIdentity): OpenUIInteractiveState {
  return {
    artifactId: artifact.artifactId,
    revision: artifact.revision,
    hintsOpen: {},
    sliderValues: {},
    selectedExamples: {},
    drafts: {},
    selections: {},
    submissions: {},
  }
}

export function isStateCurrent(
  state: OpenUIInteractiveState,
  artifact: ArtifactIdentity,
): boolean {
  return state.artifactId === artifact.artifactId && state.revision === artifact.revision
}

/**
 * 恢复交互状态。任何输入都不抛错；不可用时返回全新状态并说明原因。
 */
export function restoreOpenUIState(raw: unknown, artifact: OpenUIArtifact): OpenUIStateRestore {
  const fresh = createOpenUIState(artifact)
  if (!isRecord(raw)) return { state: fresh, invalidated: true, reason: 'invalid' }

  const candidate = isRecord(raw.interactive) ? raw.interactive : raw
  const artifactId = candidate.artifactId
  const revision = candidate.revision

  if (typeof artifactId !== 'string' || typeof revision !== 'number') {
    return { state: fresh, invalidated: true, reason: 'invalid' }
  }
  if (artifactId !== artifact.artifactId) {
    return { state: fresh, invalidated: true, reason: 'artifact-mismatch' }
  }
  if (revision !== artifact.revision) {
    return { state: fresh, invalidated: true, reason: 'revision-mismatch' }
  }

  return {
    state: {
      artifactId,
      revision,
      hintsOpen: readBooleanMap(candidate.hintsOpen, artifact.document.nodes, (node) => node.component === 'hint'),
      sliderValues: readSliderValues(candidate.sliderValues, artifact),
      selectedExamples: readExampleSelection(candidate.selectedExamples, artifact),
      drafts: readDrafts(candidate.drafts, artifact),
      selections: readSelections(candidate.selections, artifact),
      submissions: readSubmissions(candidate.submissions, artifact),
    },
    invalidated: false,
    reason: null,
  }
}

/**
 * 应用一次交互。
 *
 * 纯函数：不读写外部状态，不触发请求。只有 `submit-answer` 可能返回 `submitted`，
 * 且同一 revision 内每组件最多一次。
 */
export function applyOpenUIInteraction(
  state: OpenUIInteractiveState,
  interaction: OpenUIInteraction,
  artifact: OpenUIArtifact,
  now: () => string = () => new Date().toISOString(),
): OpenUIInteractionResult {
  if (interaction.artifactId !== undefined && interaction.artifactId !== artifact.artifactId) {
    return { state, submitted: null, ignored: true, ignoredReason: 'stale-artifact' }
  }
  if (interaction.revision !== undefined && interaction.revision !== artifact.revision) {
    return { state, submitted: null, ignored: true, ignoredReason: 'stale-revision' }
  }
  if (!isStateCurrent(state, artifact)) {
    return {
      state: createOpenUIState(artifact),
      submitted: null,
      ignored: true,
      ignoredReason: 'state-stale',
    }
  }

  const node = findDocumentNode(artifact.document, interaction.componentId)
  if (!node || node.component === 'unsupported') {
    return { state, submitted: null, ignored: true, ignoredReason: 'unknown-component' }
  }

  if (interaction.type === 'submit-answer') {
    return submitAnswer(state, interaction.componentId, interaction.answer, node, artifact, now)
  }

  const next = applyLocalAction(state, interaction, node, artifact)
  if (!next) {
    return { state, submitted: null, ignored: true, ignoredReason: 'invalid-local-action' }
  }
  return { state: next, submitted: null, ignored: false, ignoredReason: null }
}

// ---------------------------------------------------------------------------
// 本地动作
// ---------------------------------------------------------------------------

function applyLocalAction(
  state: OpenUIInteractiveState,
  action: OpenUILocalAction,
  node: OpenUIDocumentNode,
  artifact: OpenUIArtifact,
): OpenUIInteractiveState | null {
  const id = action.componentId

  switch (action.type) {
    case 'toggle-hint': {
      if (node.component !== 'hint') return null
      return { ...state, hintsOpen: { ...state.hintsOpen, [id]: !state.hintsOpen[id] } }
    }

    case 'set-slider': {
      if (node.component !== 'slider') return null
      const range = sliderRange(node)
      if (!range) return null
      if (!Number.isFinite(action.value)) return null
      const value = clamp(action.value, range.min, range.max)
      return { ...state, sliderValues: { ...state.sliderValues, [id]: value } }
    }

    case 'select-example': {
      if (node.component !== 'slider') return null
      const examples = exampleValues(node)
      const example = examples[action.index]
      if (!example) return null
      return {
        ...state,
        sliderValues: { ...state.sliderValues, [id]: example.value },
        selectedExamples: { ...state.selectedExamples, [id]: action.index },
      }
    }

    case 'set-draft': {
      if (node.component !== 'shortAnswer') return null
      const maxLength = shortAnswerMaxLength(node)
      if (action.text.length > maxLength) return null
      return { ...state, drafts: { ...state.drafts, [id]: action.text } }
    }

    case 'select-option': {
      if (node.component !== 'choice') return null
      const practice = practiceChoiceForNode(artifact.document.nodes, artifact.practiceChoice, node)
      const count = choiceOptionCount(node, practice)
      if (action.optionIndex < 0 || action.optionIndex >= count) return null
      const current = state.selections[id] ?? []
      // 多选两端切换、单选覆盖：都由题目题型（绑定）决定，不能由客户端选。
      const next = practice?.multiple
        ? current.includes(action.optionIndex)
          ? current.filter((index) => index !== action.optionIndex)
          : [...current, action.optionIndex].sort((left, right) => left - right)
        : [action.optionIndex]
      return { ...state, selections: { ...state.selections, [id]: next } }
    }
  }
}

// ---------------------------------------------------------------------------
// 提交
// ---------------------------------------------------------------------------

function submitAnswer(
  state: OpenUIInteractiveState,
  componentId: string,
  answer: OpenUIAnswer,
  node: OpenUIDocumentNode,
  artifact: OpenUIArtifact,
  now: () => string,
): OpenUIInteractionResult {
  // 同一 revision 内每组件只提交一次：重复点击不会产生第二次领域写入。
  if (state.submissions[componentId]) {
    return { state, submitted: null, ignored: true, ignoredReason: 'duplicate-submission' }
  }

  const normalized = normalizeAnswer(answer, node, artifact)
  if (!normalized) return { state, submitted: null, ignored: true, ignoredReason: 'invalid-answer' }

  const hintUsed = Object.keys(state.hintsOpen).length > 0

  return {
    state: { ...state, submissions: { ...state.submissions, [componentId]: normalized } },
    submitted: {
      artifactId: artifact.artifactId,
      revision: artifact.revision,
      componentId,
      answer: normalized,
      submittedAt: now(),
      ...(hintUsed ? { hintUsed: true } : {}),
    },
    ignored: false,
    ignoredReason: null,
  }
}

function normalizeAnswer(
  answer: OpenUIAnswer,
  node: OpenUIDocumentNode,
  artifact: OpenUIArtifact,
): OpenUIAnswer | null {
  if (node.component === 'choice') {
    if (answer.kind !== 'choice') return null
    const practice = practiceChoiceForNode(artifact.document.nodes, artifact.practiceChoice, node)
    const count = choiceOptionCount(node, practice)
    const raw = answer.optionIndices
    if (!Array.isArray(raw) || raw.length === 0) return null
    if (raw.some((index) => !Number.isInteger(index) || index < 0 || index >= count)) return null
    const indices = [...new Set(raw)].sort((left, right) => left - right)
    if (indices.length !== raw.length) return null
    if (practice && !practice.multiple && indices.length !== 1) return null
    // key 只从**当前 artifact 的绑定**里取，不从调用方传入，也不从文本推导。
    // 下标与 key 的对应靠渲染顺序：渲染的就是绑定的 options。
    const keys = practice ? indices.map((index) => practice.options[index].key) : []
    if (practice && keys.length === 0) return null
    return {
      kind: 'choice',
      optionIndices: indices,
      ...(practice ? { selectedOptionKeys: keys } : {}),
    }
  }

  if (node.component === 'shortAnswer') {
    if (answer.kind !== 'short-answer') return null
    const text = answer.text
    if (text.trim().length === 0) return null
    if (text.length > shortAnswerMaxLength(node)) return null
    return { kind: 'short-answer', text }
  }

  return null
}

// ---------------------------------------------------------------------------
// 恢复时清洗
// ---------------------------------------------------------------------------

function readBooleanMap(
  value: unknown,
  nodes: OpenUIDocumentNode[],
  accept: (node: OpenUIDocumentNode) => boolean,
): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  if (!isRecord(value)) return out
  for (const node of nodes) {
    if (!accept(node)) continue
    const entry = value[node.id]
    if (typeof entry === 'boolean') out[node.id] = entry
  }
  return out
}

function readSliderValues(value: unknown, artifact: OpenUIArtifact): Record<string, number> {
  const out: Record<string, number> = {}
  if (!isRecord(value)) return out
  for (const node of artifact.document.nodes) {
    if (node.component !== 'slider') continue
    const entry = value[node.id]
    const range = sliderRange(node)
    if (typeof entry !== 'number' || !Number.isFinite(entry) || !range) continue
    out[node.id] = clamp(entry, range.min, range.max)
  }
  return out
}

function readExampleSelection(value: unknown, artifact: OpenUIArtifact): Record<string, number> {
  const out: Record<string, number> = {}
  if (!isRecord(value)) return out
  for (const node of artifact.document.nodes) {
    if (node.component !== 'slider') continue
    const entry = value[node.id]
    if (typeof entry !== 'number' || !Number.isInteger(entry) || entry < 0) continue
    if (entry >= exampleValues(node).length) continue
    out[node.id] = entry
  }
  return out
}

function readDrafts(value: unknown, artifact: OpenUIArtifact): Record<string, string> {
  const out: Record<string, string> = {}
  if (!isRecord(value)) return out
  for (const node of artifact.document.nodes) {
    if (node.component !== 'shortAnswer') continue
    const entry = value[node.id]
    if (typeof entry !== 'string') continue
    if (entry.length > shortAnswerMaxLength(node)) continue
    out[node.id] = entry
  }
  return out
}

function readSelections(value: unknown, artifact: OpenUIArtifact): Record<string, number[]> {
  const out: Record<string, number[]> = {}
  if (!isRecord(value)) return out
  for (const node of artifact.document.nodes) {
    if (node.component !== 'choice') continue
    const practice = practiceChoiceForNode(artifact.document.nodes, artifact.practiceChoice, node)
    const count = choiceOptionCount(node, practice)
    const entry = value[node.id]
    // 旧快照只存一个数字；读到数组和读到数字都要能恢复。
    const raw = typeof entry === 'number' ? [entry] : entry
    if (!Array.isArray(raw) || raw.length === 0) continue
    if (raw.some((index) => typeof index !== 'number' || !Number.isInteger(index))) continue
    if (raw.some((index) => index < 0 || index >= count)) continue
    const indices = [...new Set(raw)].sort((left, right) => left - right)
    if (!practice?.multiple && indices.length !== 1) continue
    out[node.id] = indices
  }
  return out
}

function readSubmissions(value: unknown, artifact: OpenUIArtifact): Record<string, OpenUIAnswer> {
  const out: Record<string, OpenUIAnswer> = {}
  if (!isRecord(value)) return out
  for (const node of artifact.document.nodes) {
    if (node.component !== 'shortAnswer' && node.component !== 'choice') continue
    const normalized = decodeAnswer(value[node.id], node, artifact)
    if (normalized) out[node.id] = normalized
  }
  return out
}

function decodeAnswer(
  value: unknown,
  node: OpenUIDocumentNode,
  artifact: OpenUIArtifact,
): OpenUIAnswer | null {
  if (!isRecord(value)) return null
  if (value.kind === 'choice') {
    // `optionIndex` 是旧快照/旧客户端形状，读成一个元素的选择。
    const optionIndices = value.optionIndices ?? value.optionIndex
    const list = typeof optionIndices === 'number' ? [optionIndices] : optionIndices
    if (!Array.isArray(list)) return null
    return normalizeAnswer({ kind: 'choice', optionIndices: list as number[] }, node, artifact)
  }
  if (value.kind === 'short-answer') {
    const text = value.text
    if (typeof text !== 'string') return null
    return normalizeAnswer({ kind: 'short-answer', text }, node, artifact)
  }
  return null
}

/** 选项数量：有绑定时以绑定为准（文档里的 options 不参与）。 */
function choiceOptionCount(node: OpenUIDocumentNode, practice: OpenUIPracticeChoice | null): number {
  if (practice) return practice.options.length
  return textListProp(node, 'options').length
}

// ---------------------------------------------------------------------------
// 联动值（bindSliderId）
// ---------------------------------------------------------------------------

/** 一张卡片里某个 `slider` 的当前值：状态里没有时回落到 `value`，再回落到 `min`。 */
export type OpenUIBoundSlider = {
  sliderId: string
  label: string | null
  /** 已夹到 slider 的 [min, max] 内；渲染层不再自己猜范围。 */
  value: number
  min: number
  max: number
}

/**
 * 读取 `bindSliderId` 指向的 slider 当前值。
 *
 * 纯函数，零请求：遍历、拖动、切示例都只改本地状态。引用无效、目标不是 slider、
 * 或目标没有数值范围时返回 `null`——渲染层据此退化为“未联动”，不抛错。
 */
export function boundSliderReading(
  node: OpenUIDocumentNode,
  state: OpenUIInteractiveState,
  nodes: OpenUIDocumentNode[],
): OpenUIBoundSlider | null {
  if (node.component === 'unsupported') return null
  const bind = node.props.bindSliderId
  if (typeof bind !== 'string') return null

  const target = nodes.find((candidate) => candidate.id === bind)
  if (!target || target.component !== 'slider') return null

  return sliderReading(target, state)
}

/**
 * 一个 slider 自己的当前读数：本地状态 → 卡片上的 `value` → `min`，夹到范围里。
 *
 * 这是「滑杆现在是多少」的**唯一**实现：渲染（`boundSliderReading`）与契约的条件
 * 判定（`contractParameterValues`）都读它，所以不会出现旋钮在 0、条件却按 1 判定
 * 的两份兜底。
 */
export function sliderReading(
  node: OpenUIDocumentNode,
  state: OpenUIInteractiveState,
): OpenUIBoundSlider | null {
  if (node.component !== 'slider') return null
  const range = sliderRange(node)
  if (!range) return null

  const stored = state.sliderValues[node.id]
  const fallback = numberProp(node, 'value') ?? range.min
  const raw = typeof stored === 'number' && Number.isFinite(stored) ? stored : fallback
  const value = clamp(raw, range.min, range.max)
  const label = typeof node.props.label === 'string' ? node.props.label : null

  return { sliderId: node.id, label, value, min: range.min, max: range.max }
}

// ---------------------------------------------------------------------------
// 组件属性读取（已由校验层规范化，这里只做防御式读取）
// ---------------------------------------------------------------------------

function numberProp(node: OpenUIDocumentNode, key: string): number | null {
  if (node.component === 'unsupported') return null
  const value = node.props[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function sliderRange(node: OpenUIDocumentNode): { min: number; max: number } | null {
  if (node.component !== 'slider') return null
  const min = node.props.min
  const max = node.props.max
  if (typeof min !== 'number' || typeof max !== 'number') return null
  return { min, max }
}

function exampleValues(node: OpenUIDocumentNode): { label: string; value: number }[] {
  if (node.component !== 'slider') return []
  const examples = node.props.examples
  if (!Array.isArray(examples)) return []
  return examples.flatMap((example) => {
    if (typeof example !== 'object' || example === null) return []
    if (!('value' in example) || !('label' in example)) return []
    const candidate = example as { label: string; value: number }
    return typeof candidate.value === 'number' && Number.isFinite(candidate.value) ? [candidate] : []
  })
}

function textListProp(node: OpenUIDocumentNode, key: string): string[] {
  if (node.component === 'unsupported') return []
  const value = node.props[key]
  if (!Array.isArray(value)) return []
  return value.filter((item): item is string => typeof item === 'string')
}

function shortAnswerMaxLength(node: OpenUIDocumentNode): number {
  if (node.component !== 'shortAnswer') return 0
  const value = node.props.maxLength
  return typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : 1000
}

function clamp(value: number, min: number, max: number): number {
  if (value < min) return min
  if (value > max) return max
  return value
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
