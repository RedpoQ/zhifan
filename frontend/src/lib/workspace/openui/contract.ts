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
  sliderReading,
  type OpenUIBoundSlider,
  type OpenUIInteractiveState,
  type OpenUIInteractionResult,
  type OpenUIStateInvalidation,
} from './state'

/** 只接受这个版本；未知版本按 `unsupported-version` 拒绝，不猜测。 */
export const LEARNING_UI_CONTRACT_VERSION = 'learning_ui_contract_v1'
/** 与后端 `RUNTIME_VERSION` 对齐：trace 自报的版本。 */
export const LEARNING_UI_RUNTIME_VERSION = 'learning_ui_runtime_v1'

/** 与后端 `MAX_REFERENCE_LENGTH` / `MAX_COMPONENT_ID_LENGTH` 对齐。 */
const MAX_REFERENCE_LENGTH = 80
const MAX_COMPONENT_ID_LENGTH = 64

/** 与后端 `MAX_*` 盖子逐项对齐；超界即拒绝，不裁剪。 */
export const MAX_CONTRACT_LOCAL_PARAMETERS = 8
export const MAX_CONTRACT_BINDINGS = 4
export const MAX_CONTRACT_DERIVATIONS = 4
export const MAX_CONTRACT_CONDITIONS = 6

/** 条件效果与比较词表：与后端 `CONDITION_EFFECTS` / `CONDITION_COMPARISONS` 一致。 */
export const LEARNING_UI_CONDITION_EFFECTS = ['reveal', 'disable'] as const
export const LEARNING_UI_CONDITION_COMPARISONS = ['eq', 'ne', 'lt', 'lte', 'gt', 'gte'] as const

/** 与后端 `RUNTIME_FAULT_REASONS` 逐项对齐；两侧任一漂移，后端契约测试会红。 */
export const LEARNING_UI_RUNTIME_FAULTS = [
  'contract-revision-mismatch',
  'state-stale',
  'binding-target-missing',
  'binding-unresolved',
  'binding-mismatch',
  'parameter-missing',
  'parameter-range-mismatch',
  'condition-target-missing',
  'condition-parameter-missing',
  'unsupported-version',
  'invalid-document',
] as const

export type LearningUIContractFault = (typeof LEARNING_UI_RUNTIME_FAULTS)[number]
export type LearningUIContractConditionEffect = (typeof LEARNING_UI_CONDITION_EFFECTS)[number]
export type LearningUIContractComparison = (typeof LEARNING_UI_CONDITION_COMPARISONS)[number]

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

/** 一条联动是这样一条记录：一个 slider、一个展示组件、一个 catalog 角色。 */
export type LearningUIContractBinding = {
  sourceComponentId: string
  targetComponentId: string
  /** 目标组件在 catalog v2 里的角色；必须属于 display 那一类。 */
  targetSchemaRef: string
  /** 属性名归 catalog v2 所有，这里直接用它的常量，不另起名字。 */
  bindProp: typeof OPENUI_BIND_SLIDER_PROP
}

/** 一条已登记的确定性派生：只存 id 与被喂给的组件，不携带算术。 */
export type LearningUIContractDerivation = {
  derivationId: string
  componentId: string
}

/** 一条条件声明：谁、什么效果、看哪个参数、哪种比较、跟什么比。 */
export type LearningUIContractCondition = {
  componentId: string
  effect: LearningUIContractConditionEffect
  parameterId: string
  comparison: LearningUIContractComparison
  operand: number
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
  bindings: LearningUIContractBinding[]
  derivations: LearningUIContractDerivation[]
  conditions: LearningUIContractCondition[]
  computation: LearningUIContractComputation
  learnerAction: LearningUIContractLearnerAction
  revision: LearningUIContractRevision
  fallback: LearningUIContractFallback
}

/** 一次运行时读数的追踪形状；错误原因只能取已登记词表。 */
export type LearningUIContractTrace = {
  traceVersion: string
  activityId: string
  artifactId: string
  contractRevision: number
  stateRevision: number | null
  fault: LearningUIContractFault | null
}

export type LearningUIContractIssue =
  | 'not-an-object'
  | 'unsupported-version'
  | 'invalid-capability'
  | 'invalid-activity'
  | 'invalid-local-state'
  | 'invalid-bindings'
  | 'invalid-derivations'
  | 'invalid-conditions'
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

  const bindings = readBindings(input.bindings)
  if (!bindings) return invalid('invalid-bindings')

  const derivations = readDerivations(input.derivations)
  if (!derivations) return invalid('invalid-derivations')

  const computation = readComputation(input.computation)
  if (!computation) return invalid('invalid-computation')

  const learnerAction = readLearnerAction(input.learnerAction)
  if (!learnerAction) return invalid('invalid-learner-action')

  // 条件的两个作用面规则要读 bindings 与答案组件，所以放在它们之后解码。
  const conditions = readConditions(input.conditions, bindings, learnerAction.componentId)
  if (!conditions) return invalid('invalid-conditions')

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
      bindings,
      derivations,
      conditions,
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
 * 契约声明的一条联动在当前卡片上的读数。
 *
 * 值由 `boundSliderReading` 给出（范围夹到 slider 的 min..max），这里只补两条
 * 契约特有的判定：联动目标就是契约声明的那个 slider，且契约里的范围与卡片里
 * 的 slider 一致。任何一条不成立都返回 `invalid`，渲染层据此退化为文字。
 */
export function readContractBinding(
  contract: LearningUIContract,
  artifact: OpenUIArtifact,
  state: OpenUIInteractiveState,
  binding: LearningUIContractBinding = contract.bindings[0],
): LearningUIContractReading {
  if (!revisionMatchesContract(contract, artifact)) {
    return { status: 'invalid', reason: 'contract-revision-mismatch' }
  }
  if (!isStateCurrent(state, artifact)) {
    return { status: 'invalid', reason: 'state-stale' }
  }

  const target = artifact.document.nodes.find(
    (node) => node.id === binding.targetComponentId,
  )
  if (!target) return { status: 'invalid', reason: 'binding-target-missing' }

  const slider = boundSliderReading(target, state, artifact.document.nodes)
  if (!slider) return { status: 'invalid', reason: 'binding-unresolved' }
  if (slider.sliderId !== binding.sourceComponentId) {
    return { status: 'invalid', reason: 'binding-mismatch' }
  }

  const parameter = contract.localState.find((entry) => entry.componentId === slider.sliderId)
  if (!parameter) return { status: 'invalid', reason: 'parameter-missing' }
  if (parameter.minimum !== slider.min || parameter.maximum !== slider.max) {
    return { status: 'invalid', reason: 'parameter-range-mismatch' }
  }

  return { status: 'ok', parameter, slider }
}

/** 每一条声明的联动各自的读数，按契约顺序；任一失败只影响自己那一条。 */
export function readContractBindings(
  contract: LearningUIContract,
  artifact: OpenUIArtifact,
  state: OpenUIInteractiveState,
): { binding: LearningUIContractBinding; reading: LearningUIContractReading }[] {
  return contract.bindings.map((binding) => ({
    binding,
    reading: readContractBinding(contract, artifact, state, binding),
  }))
}

// ---------------------------------------------------------------------------
// 有界本地值与条件反馈
// ---------------------------------------------------------------------------

/**
 * 契约声明的每个参数的当前值，与渲染同源：都走 `sliderReading`。
 *
 * 顺序是「本地状态 → 卡片上的 value → min」，所以旋钮显示什么，条件就按什么判定。
 * 卡片里根本没有这个滑杆时**不给值**：判定留在 `undetermined`，不拿契约初值替它
 * 猜一个数。
 */
export function contractParameterValues(
  contract: LearningUIContract,
  artifact: OpenUIArtifact,
  state: OpenUIInteractiveState,
): Record<string, number> {
  const values: Record<string, number> = {}
  for (const parameter of contract.localState) {
    const node = artifact.document.nodes.find(
      (candidate) => candidate.id === parameter.componentId,
    )
    const reading = node ? sliderReading(node, state) : null
    // 卡片里没有这个滑杆就不给值：判定留在 `undetermined`，不拿契约初值替它猜。
    if (reading) values[parameter.parameterId] = reading.value
  }
  return values
}

export type LearningUIContractFeedback = {
  /** 条件显示判定为「不该出现」的组件。 */
  hidden: string[]
  /** 条件禁用判定为「现在不能用」的组件。 */
  disabled: string[]
  /** 参数还没值、判定暂未作出的组件；渲染层保持默认。 */
  undetermined: string[]
}

/**
 * 执行契约声明的谓词：只看 local state，不执行文本。
 *
 * 比较词表是闭集常量（`LEARNING_UI_CONDITION_COMPARISONS`），所以模型写进来的
 * 只能是“哪个参数 + 哪种比较 + 跟什么比”；这里没有 `eval`、`new Function`、
 * 正则或字符串拼装，与该模型生成了什么文本无关。
 */
export function evaluateContractConditions(
  contract: LearningUIContract,
  artifact: OpenUIArtifact,
  state: OpenUIInteractiveState,
): LearningUIContractFeedback {
  const values = contractParameterValues(contract, artifact, state)
  const hidden: string[] = []
  const disabled: string[] = []
  const undetermined: string[] = []
  for (const condition of contract.conditions) {
    const value = values[condition.parameterId]
    if (value === undefined) {
      pushUnique(undetermined, condition.componentId)
      continue
    }
    const held = compareCondition(value, condition.comparison, condition.operand)
    if (condition.effect === 'reveal' && !held) pushUnique(hidden, condition.componentId)
    if (condition.effect === 'disable' && held) pushUnique(disabled, condition.componentId)
  }
  return { hidden, disabled, undetermined }
}

/**
 * 一次运行时读数，可以进 trace：两个 revision、当前是否对得上、以及失败原因。
 *
 * `fault` 只能取 `LEARNING_UI_RUNTIME_FAULTS`；调用方把本地交互的拒绝原因或
 * 契约失效原因传进来，得到与后端同形状的一条记录。它不是学习事实。
 */
export function contractTrace(
  contract: LearningUIContract,
  artifact: Pick<OpenUIArtifact, 'artifactId' | 'revision'>,
  state: OpenUIInteractiveState,
  fault: LearningUIContractFault | null = null,
): LearningUIContractTrace {
  return {
    traceVersion: LEARNING_UI_RUNTIME_VERSION,
    activityId: contract.activity.activityId,
    artifactId: artifact.artifactId,
    contractRevision: contract.revision.revision,
    stateRevision: isStateCurrent(state, artifact) ? state.revision : null,
    fault,
  }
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
  /** 恢复后契约参数的实际值：不在契约里的组件不会出现在这里。 */
  parameters: Record<string, number>
}

/**
 * 恢复交互状态，并回答契约是否还成立。
 *
 * 状态清洗与失效原因由 `restoreOpenUIState` 给出；契约那一侧只多问两句
 * 「快照所属的 revision 还是契约的 revision 吗」与「恢复出来的参数里，契约声明
 * 的那几个现在是多少」。快照里多出来的组件不会凭空变成契约参数。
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
    parameters: contractParameterValues(contract, artifact, restored.state),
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
  if (value.length > MAX_CONTRACT_LOCAL_PARAMETERS) return null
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

function readBindings(value: unknown): LearningUIContractBinding[] | null {
  if (!Array.isArray(value) || value.length === 0) return null
  if (value.length > MAX_CONTRACT_BINDINGS) return null
  const bindings: LearningUIContractBinding[] = []
  for (const entry of value) {
    if (!isRecord(entry)) return null
    if (entry.bindProp !== OPENUI_BIND_SLIDER_PROP) return null
    const sourceComponentId = readReference(entry.sourceComponentId, MAX_COMPONENT_ID_LENGTH)
    const targetComponentId = readReference(entry.targetComponentId, MAX_COMPONENT_ID_LENGTH)
    const targetSchemaRef = readReference(entry.targetSchemaRef, MAX_COMPONENT_ID_LENGTH)
    if (!sourceComponentId || !targetComponentId || !targetSchemaRef) return null
    if (sourceComponentId === targetComponentId) return null
    bindings.push({
      sourceComponentId,
      targetComponentId,
      targetSchemaRef,
      bindProp: OPENUI_BIND_SLIDER_PROP,
    })
  }
  const targets = bindings.map((binding) => binding.targetComponentId)
  if (new Set(targets).size !== targets.length) return null
  return bindings
}

function readDerivations(value: unknown): LearningUIContractDerivation[] | null {
  if (!Array.isArray(value)) return null
  if (value.length > MAX_CONTRACT_DERIVATIONS) return null
  const derivations: LearningUIContractDerivation[] = []
  for (const entry of value) {
    if (!isRecord(entry)) return null
    const derivationId = readReference(entry.derivationId, MAX_COMPONENT_ID_LENGTH)
    const componentId = readReference(entry.componentId, MAX_COMPONENT_ID_LENGTH)
    if (!derivationId || !componentId) return null
    derivations.push({ derivationId, componentId })
  }
  const ids = derivations.map((derivation) => derivation.derivationId)
  if (new Set(ids).size !== ids.length) return null
  return derivations
}

function readConditions(
  value: unknown,
  bindings: LearningUIContractBinding[],
  answerComponentId: string,
): LearningUIContractCondition[] | null {
  if (!Array.isArray(value)) return null
  if (value.length > MAX_CONTRACT_CONDITIONS) return null
  // 与后端 `validate_condition_targets` 同两条作用面规则：disable 只能落在接收
  // 作答的组件上，reveal 只能指向被绑定的展示组件。答案组件两样都不算：它不能被
  // 整体隐藏（否则学习者无法提交），也只在需要时被禁用。
  const declaredComponents = new Set(
    bindings.map((binding) => binding.targetComponentId),
  )
  const conditions: LearningUIContractCondition[] = []
  const seen = new Set<string>()
  for (const entry of value) {
    if (!isRecord(entry)) return null
    const componentId = readReference(entry.componentId, MAX_COMPONENT_ID_LENGTH)
    const parameterId = readReference(entry.parameterId, MAX_COMPONENT_ID_LENGTH)
    const operand = readNumber(entry.operand)
    if (!componentId || !parameterId) return null
    if (operand === null) return null
    const effect = readWord(entry.effect, LEARNING_UI_CONDITION_EFFECTS)
    const comparison = readWord(entry.comparison, LEARNING_UI_CONDITION_COMPARISONS)
    if (!effect || !comparison) return null
    if (effect === 'disable' && componentId !== answerComponentId) return null
    if (effect === 'reveal' && !declaredComponents.has(componentId)) return null
    const key = `${componentId}\u0000${effect}`
    if (seen.has(key)) return null
    seen.add(key)
    conditions.push({ componentId, effect, parameterId, comparison, operand })
  }
  return conditions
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

function readWord<T extends string>(value: unknown, vocabulary: readonly T[]): T | null {
  return vocabulary.find((word) => word === value) ?? null
}

function pushUnique(list: string[], value: string): void {
  if (!list.includes(value)) list.push(value)
}

/** 闭集比较：词表已在解码时校验过，这里不拼字符串、不解析表达式。 */
function compareCondition(
  value: number,
  comparison: LearningUIContractComparison,
  operand: number,
): boolean {
  switch (comparison) {
    case 'eq':
      return value === operand
    case 'ne':
      return value !== operand
    case 'lt':
      return value < operand
    case 'lte':
      return value <= operand
    case 'gt':
      return value > operand
    case 'gte':
      return value >= operand
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
