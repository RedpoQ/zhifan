/**
 * Learning UIContract 的前端消费者。
 *
 * 契约本身由后端唯一所有者 `backend/app/services/learning_ui_contract.py`
 * 产出（形状见 `contract_document`）。这里只做三件事，不新增第四件：
 *
 * - **边界解码**：`unknown` 进、类型化出；坏文档只报 `issue`，不抛错；
 * - **单一联动**：契约声明的 binding 用 `state.ts` 的 `boundSliderReading`
 *   读值，并核对「契约说的范围 = 那张卡片 slider 的实际范围」，对不上就不联动；
 * - **本地交互与恢复**：拖动走 `state.ts` 既有的 `applyOpenUIInteraction`
 *   （`set-slider`，零请求、不产生提交）；恢复走 `restoreOpenUIState`，
 *   revision 变化时的失效判定仍由那个所有者给出。
 *
 * 不在这里做的事：算术（所有者是后端 `explainer_param_demo`）、组件白名单
 * （`catalog.ts`）、状态协议（`state.ts`）、提交写入（宿主回调到领域入口）。
 * 契约里的 `computation` 只是引用，前端不据此自行重算。
 */

import type { OpenUIArtifact } from './artifact'
import { OPENUI_BIND_SLIDER_PROP } from './catalog'
import {
  applyOpenUIInteraction,
  boundSliderReading,
  isStateCurrent,
  restoreOpenUIState,
  type OpenUIBoundSlider,
  type OpenUIInteractiveState,
  type OpenUIInteractionResult,
  type OpenUIStateInvalidation,
} from './state'

/** 只接受这个版本；未知版本按 `unsupported-version` 拒绝，不猜测。 */
export const LEARNING_UI_CONTRACT_VERSION = 'learning_ui_contract_v1'

/** 与后端 `MAX_REFERENCE_LENGTH` / `MAX_COMPONENT_ID_LENGTH` 对齐。 */
const MAX_REFERENCE_LENGTH = 80
const MAX_COMPONENT_ID_LENGTH = 64

export type LearningUIContractActivity = {
  activityId: string
  activityKind: string
  objectiveId: string
}

/** 一个滑杆的本地数值状态：拖动只会改这里。 */
export type LearningUIContractLocalParameter = {
  componentId: string
  parameterId: string
  minimum: number
  maximum: number
  value: number
  step: number
}

/** 契约里只有一个 binding：字段是记录，不是数组。 */
export type LearningUIContractBinding = {
  sourceComponentId: string
  targetComponentId: string
  /** 属性名归 catalog v2 所有，这里直接用它的常量，不另起名字。 */
  bindProp: typeof OPENUI_BIND_SLIDER_PROP
}

export type LearningUIContractComputation = {
  family: string
  computeOwner: string
  entryPoint: string
}

export type LearningUIContractLearnerAction = {
  action: string
  componentId: string
  /** catalog v2 里 capability 为 submit 的组件（后端按 `OPENUI_CATALOG_V2_SPEC` 校验）。 */
  componentSchemaRef: string
  submissionOwner: string
  submissionEntry: string
}

export type LearningUIContractRevision = {
  artifactId: string
  revision: number
}

export type LearningUIContractFallback = {
  capabilityIds: string[]
  textCapabilityId: string
}

export type LearningUIContract = {
  contractVersion: string
  capabilityId: string
  activity: LearningUIContractActivity
  localState: LearningUIContractLocalParameter[]
  binding: LearningUIContractBinding
  computation: LearningUIContractComputation
  learnerAction: LearningUIContractLearnerAction
  revision: LearningUIContractRevision
  fallback: LearningUIContractFallback
}

export type LearningUIContractIssue =
  | 'not-an-object'
  | 'unsupported-version'
  | 'invalid-capability'
  | 'invalid-activity'
  | 'invalid-local-state'
  | 'invalid-binding'
  | 'invalid-computation'
  | 'invalid-learner-action'
  | 'invalid-revision'
  | 'invalid-fallback'

export type LearningUIContractDecode =
  | { status: 'ok'; contract: LearningUIContract }
  | { status: 'invalid'; issue: LearningUIContractIssue }

/** 契约文档 → 契约。任何输入都不抛错：不可用就说明是哪一段不可用。 */
export function decodeLearningUIContract(input: unknown): LearningUIContractDecode {
  if (!isRecord(input)) return invalid('not-an-object')
  if (input.contractVersion !== LEARNING_UI_CONTRACT_VERSION) {
    return invalid('unsupported-version')
  }

  const capabilityId = readReference(input.capabilityId, MAX_COMPONENT_ID_LENGTH)
  if (!capabilityId) return invalid('invalid-capability')

  const activity = readActivity(input.activity)
  if (!activity) return invalid('invalid-activity')

  const localState = readLocalState(input.localState)
  if (!localState) return invalid('invalid-local-state')

  const binding = readBinding(input.binding)
  if (!binding) return invalid('invalid-binding')

  const computation = readComputation(input.computation)
  if (!computation) return invalid('invalid-computation')

  const learnerAction = readLearnerAction(input.learnerAction)
  if (!learnerAction) return invalid('invalid-learner-action')

  const revision = readRevision(input.revision)
  if (!revision) return invalid('invalid-revision')

  const fallback = readFallback(input.fallback)
  if (!fallback) return invalid('invalid-fallback')

  return {
    status: 'ok',
    contract: {
      contractVersion: LEARNING_UI_CONTRACT_VERSION,
      capabilityId,
      activity,
      localState,
      binding,
      computation,
      learnerAction,
      revision,
      fallback,
    },
  }
}

// ---------------------------------------------------------------------------
// 联动读取
// ---------------------------------------------------------------------------

export type LearningUIContractReadingReason =
  | 'contract-revision-mismatch'
  | 'state-stale'
  | 'binding-target-missing'
  | 'binding-unresolved'
  | 'binding-mismatch'
  | 'parameter-missing'
  | 'parameter-range-mismatch'

export type LearningUIContractReading =
  | {
      status: 'ok'
      parameter: LearningUIContractLocalParameter
      slider: OpenUIBoundSlider
    }
  | { status: 'invalid'; reason: LearningUIContractReadingReason }

/**
 * 契约声明的那一条联动在当前卡片上的读数。
 *
 * 值由 `boundSliderReading` 给出（范围夹到 slider 的 min..max），这里只补两条
 * 契约特有的判定：联动目标就是契约声明的那个 slider，且契约里的范围与卡片里
 * 的 slider 一致。任何一条不成立都返回 `invalid`，渲染层据此退化为文字。
 */
export function readContractBinding(
  contract: LearningUIContract,
  artifact: OpenUIArtifact,
  state: OpenUIInteractiveState,
): LearningUIContractReading {
  if (!revisionMatchesContract(contract, artifact)) {
    return { status: 'invalid', reason: 'contract-revision-mismatch' }
  }
  if (!isStateCurrent(state, artifact)) {
    return { status: 'invalid', reason: 'state-stale' }
  }

  const target = artifact.document.nodes.find(
    (node) => node.id === contract.binding.targetComponentId,
  )
  if (!target) return { status: 'invalid', reason: 'binding-target-missing' }

  const slider = boundSliderReading(target, state, artifact.document.nodes)
  if (!slider) return { status: 'invalid', reason: 'binding-unresolved' }
  if (slider.sliderId !== contract.binding.sourceComponentId) {
    return { status: 'invalid', reason: 'binding-mismatch' }
  }

  const parameter = contract.localState.find((entry) => entry.componentId === slider.sliderId)
  if (!parameter) return { status: 'invalid', reason: 'parameter-missing' }
  if (parameter.minimum !== slider.min || parameter.maximum !== slider.max) {
    return { status: 'invalid', reason: 'parameter-range-mismatch' }
  }

  return { status: 'ok', parameter, slider }
}

// ---------------------------------------------------------------------------
// 本地交互与恢复
// ---------------------------------------------------------------------------

export type LearningUIContractAction =
  | { status: 'applied'; result: OpenUIInteractionResult }
  | { status: 'rejected'; reason: 'unknown-parameter' }

/**
 * 拖动一个契约参数。
 *
 * 动作词汇表、夹值、revision 校验都留在 `state.ts`：这里只把契约的
 * `parameterId` 翻成它声明过的 `componentId`，并带上契约自己的 revision。
 * 契约过期时结果是 `ignored: true`（`stale-artifact` / `stale-revision`），
 * 状态不变——不会把旧拖动的值写进新内容。
 */
export function applyContractParameter(
  contract: LearningUIContract,
  artifact: OpenUIArtifact,
  state: OpenUIInteractiveState,
  input: { parameterId: string; value: number },
): LearningUIContractAction {
  const parameter = contract.localState.find((entry) => entry.parameterId === input.parameterId)
  if (!parameter) return { status: 'rejected', reason: 'unknown-parameter' }
  return {
    status: 'applied',
    result: applyOpenUIInteraction(
      state,
      {
        type: 'set-slider',
        componentId: parameter.componentId,
        value: input.value,
        artifactId: contract.revision.artifactId,
        revision: contract.revision.revision,
      },
      artifact,
    ),
  }
}

export type LearningUIContractRestore = {
  state: OpenUIInteractiveState
  /** 快照被丢弃的原因；`null` 表示这次恢复用了快照。 */
  invalidation: OpenUIStateInvalidation | null
  /** 契约声明的 revision 是否仍是当前 artifact 的 revision。 */
  contractCurrent: boolean
}

/**
 * 恢复交互状态，并回答契约是否还成立。
 *
 * 状态清洗与失效原因由 `restoreOpenUIState` 给出；契约那一侧只多问一句
 * 「快照所属的 revision 还是契约的 revision 吗」，用同一个身份判定回答。
 */
export function restoreContractState(
  contract: LearningUIContract,
  artifact: OpenUIArtifact,
  raw: unknown,
): LearningUIContractRestore {
  const restored = restoreOpenUIState(raw, artifact)
  return {
    state: restored.state,
    invalidation: restored.reason,
    contractCurrent: isStateCurrent(restored.state, contract.revision),
  }
}

// ---------------------------------------------------------------------------
// 解码工具
// ---------------------------------------------------------------------------

function invalid(issue: LearningUIContractIssue): LearningUIContractDecode {
  return { status: 'invalid', issue }
}

function revisionMatchesContract(
  contract: LearningUIContract,
  artifact: Pick<OpenUIArtifact, 'artifactId' | 'revision'>,
): boolean {
  return (
    contract.revision.artifactId === artifact.artifactId &&
    contract.revision.revision === artifact.revision
  )
}

function readActivity(value: unknown): LearningUIContractActivity | null {
  if (!isRecord(value)) return null
  const activityId = readReference(value.activityId)
  const activityKind = readReference(value.activityKind)
  const objectiveId = readReference(value.objectiveId)
  if (!activityId || !activityKind || !objectiveId) return null
  return { activityId, activityKind, objectiveId }
}

function readLocalState(value: unknown): LearningUIContractLocalParameter[] | null {
  if (!Array.isArray(value) || value.length === 0) return null
  const parameters: LearningUIContractLocalParameter[] = []
  for (const entry of value) {
    if (!isRecord(entry)) return null
    const componentId = readReference(entry.componentId, MAX_COMPONENT_ID_LENGTH)
    const parameterId = readReference(entry.parameterId, MAX_COMPONENT_ID_LENGTH)
    const minimum = readNumber(entry.minimum)
    const maximum = readNumber(entry.maximum)
    const initial = readNumber(entry.value)
    const step = readNumber(entry.step)
    if (!componentId || !parameterId) return null
    if (minimum === null || maximum === null || initial === null || step === null) return null
    if (minimum >= maximum || step <= 0) return null
    if (initial < minimum || initial > maximum) return null
    parameters.push({
      componentId,
      parameterId,
      minimum,
      maximum,
      value: initial,
      step,
    })
  }
  const componentIds = parameters.map((parameter) => parameter.componentId)
  if (new Set(componentIds).size !== componentIds.length) return null
  return parameters
}

function readBinding(value: unknown): LearningUIContractBinding | null {
  if (!isRecord(value)) return null
  if (value.bindProp !== OPENUI_BIND_SLIDER_PROP) return null
  const sourceComponentId = readReference(value.sourceComponentId, MAX_COMPONENT_ID_LENGTH)
  const targetComponentId = readReference(value.targetComponentId, MAX_COMPONENT_ID_LENGTH)
  if (!sourceComponentId || !targetComponentId) return null
  if (sourceComponentId === targetComponentId) return null
  return {
    sourceComponentId,
    targetComponentId,
    bindProp: OPENUI_BIND_SLIDER_PROP,
  }
}

function readComputation(value: unknown): LearningUIContractComputation | null {
  if (!isRecord(value)) return null
  const family = readReference(value.family, MAX_COMPONENT_ID_LENGTH)
  const computeOwner = readReference(value.computeOwner)
  const entryPoint = readReference(value.entryPoint, MAX_COMPONENT_ID_LENGTH)
  if (!family || !computeOwner || !entryPoint) return null
  return { family, computeOwner, entryPoint }
}

function readLearnerAction(value: unknown): LearningUIContractLearnerAction | null {
  if (!isRecord(value)) return null
  const action = readReference(value.action, MAX_COMPONENT_ID_LENGTH)
  const componentId = readReference(value.componentId, MAX_COMPONENT_ID_LENGTH)
  const componentSchemaRef = readReference(value.componentSchemaRef, MAX_COMPONENT_ID_LENGTH)
  const submissionOwner = readReference(value.submissionOwner)
  const submissionEntry = readReference(value.submissionEntry, MAX_COMPONENT_ID_LENGTH)
  if (!action || !componentId || !componentSchemaRef) return null
  if (!submissionOwner || !submissionEntry) return null
  return { action, componentId, componentSchemaRef, submissionOwner, submissionEntry }
}

function readRevision(value: unknown): LearningUIContractRevision | null {
  if (!isRecord(value)) return null
  const artifactId = readReference(value.artifactId)
  const revision = value.revision
  if (!artifactId) return null
  if (typeof revision !== 'number' || !Number.isInteger(revision) || revision < 0) return null
  return { artifactId, revision }
}

function readFallback(value: unknown): LearningUIContractFallback | null {
  if (!isRecord(value)) return null
  const raw = value.capabilityIds
  if (!Array.isArray(raw) || raw.length === 0) return null
  const capabilityIds: string[] = []
  for (const entry of raw) {
    const capabilityId = readReference(entry, MAX_COMPONENT_ID_LENGTH)
    if (!capabilityId) return null
    capabilityIds.push(capabilityId)
  }
  if (new Set(capabilityIds).size !== capabilityIds.length) return null
  const textCapabilityId = readReference(value.textCapabilityId, MAX_COMPONENT_ID_LENGTH)
  if (!textCapabilityId) return null
  return { capabilityIds, textCapabilityId }
}

function readReference(value: unknown, limit = MAX_REFERENCE_LENGTH): string | null {
  if (typeof value !== 'string') return null
  if (value.trim().length === 0 || value.length > limit) return null
  if (/[\n\r\t]/.test(value)) return null
  return value
}

function readNumber(value: unknown): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  return value
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
