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
  selections: Record<string, number>
  submissions: Record<string, OpenUIAnswer>
}

export type OpenUIStateInvalidation = 'artifact-mismatch' | 'revision-mismatch' | 'invalid'

export type OpenUIStateRestore = {
  state: OpenUIInteractiveState
  invalidated: boolean
  reason: OpenUIStateInvalidation | null
}

export type OpenUIInteractionResult = {
  state: OpenUIInteractiveState
  /** 只有首次成功提交才非空；宿主据此决定是否写 Attempt。 */
  submitted: OpenUISubmission | null
  /** 动作被拒绝或重复：状态未变。 */
  ignored: boolean
}

type ArtifactIdentity = Pick<OpenUIArtifact, 'artifactId' | 'revision'>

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
  if (!isStateCurrent(state, artifact)) {
    return { state: createOpenUIState(artifact), submitted: null, ignored: true }
  }

  const node = findDocumentNode(artifact.document, interaction.componentId)
  if (!node || node.component === 'unsupported') {
    return { state, submitted: null, ignored: true }
  }

  if (interaction.type === 'submit-answer') {
    return submitAnswer(state, interaction.componentId, interaction.answer, node, artifact, now)
  }

  const next = applyLocalAction(state, interaction, node)
  if (!next) return { state, submitted: null, ignored: true }
  return { state: next, submitted: null, ignored: false }
}

// ---------------------------------------------------------------------------
// 本地动作
// ---------------------------------------------------------------------------

function applyLocalAction(
  state: OpenUIInteractiveState,
  action: OpenUILocalAction,
  node: OpenUIDocumentNode,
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
      const options = textListProp(node, 'options')
      if (action.optionIndex < 0 || action.optionIndex >= options.length) return null
      return { ...state, selections: { ...state.selections, [id]: action.optionIndex } }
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
    return { state, submitted: null, ignored: true }
  }

  const normalized = normalizeAnswer(answer, node)
  if (!normalized) return { state, submitted: null, ignored: true }

  return {
    state: { ...state, submissions: { ...state.submissions, [componentId]: normalized } },
    submitted: {
      artifactId: artifact.artifactId,
      revision: artifact.revision,
      componentId,
      answer: normalized,
      submittedAt: now(),
    },
    ignored: false,
  }
}

function normalizeAnswer(answer: OpenUIAnswer, node: OpenUIDocumentNode): OpenUIAnswer | null {
  if (node.component === 'choice') {
    if (answer.kind !== 'choice') return null
    const options = textListProp(node, 'options')
    if (answer.optionIndex < 0 || answer.optionIndex >= options.length) return null
    return { kind: 'choice', optionIndex: answer.optionIndex }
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

function readSelections(value: unknown, artifact: OpenUIArtifact): Record<string, number> {
  const out: Record<string, number> = {}
  if (!isRecord(value)) return out
  for (const node of artifact.document.nodes) {
    if (node.component !== 'choice') continue
    const entry = value[node.id]
    const options = textListProp(node, 'options')
    if (typeof entry !== 'number' || !Number.isInteger(entry)) continue
    if (entry < 0 || entry >= options.length) continue
    out[node.id] = entry
  }
  return out
}

function readSubmissions(value: unknown, artifact: OpenUIArtifact): Record<string, OpenUIAnswer> {
  const out: Record<string, OpenUIAnswer> = {}
  if (!isRecord(value)) return out
  for (const node of artifact.document.nodes) {
    if (node.component !== 'shortAnswer' && node.component !== 'choice') continue
    const normalized = decodeAnswer(value[node.id], node)
    if (normalized) out[node.id] = normalized
  }
  return out
}

function decodeAnswer(value: unknown, node: OpenUIDocumentNode): OpenUIAnswer | null {
  if (!isRecord(value)) return null
  if (value.kind === 'choice') {
    const optionIndex = value.optionIndex
    if (typeof optionIndex !== 'number') return null
    return normalizeAnswer({ kind: 'choice', optionIndex }, node)
  }
  if (value.kind === 'short-answer') {
    const text = value.text
    if (typeof text !== 'string') return null
    return normalizeAnswer({ kind: 'short-answer', text }, node)
  }
  return null
}

// ---------------------------------------------------------------------------
// 组件属性读取（已由校验层规范化，这里只做防御式读取）
// ---------------------------------------------------------------------------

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
