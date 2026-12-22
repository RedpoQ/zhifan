/**
 * 释放状态只读投影的 client（B0 `backend/app/api/release.py`）。
 *
 * 本文件只做**协议适配**：后端用 dataclass 直接当 `response_model`，线上字段是
 * snake_case（`learning_unit_id` / `conditions.cross_day_independent_passes`），
 * 这里在边界上解析一次、转成前端的 camelCase 领域类型。解析失败不当成空数据：
 * 抛错由调用方显示「读取不到释放状态」，不伪造一个「已释放」或「0/0」。
 *
 * 数值全部来自后端（`release_projection_service` 是唯一所有者）：前端不重算
 * 连续独立通过、跨天次数或释放判定。
 */
import { createApiError } from '@/lib/api-errors'
import { getTransport, type TransportResponse } from '@/lib/transport'

export const MAX_RELEASE_BATCH = 50

export type ReleaseState = 'not_started' | 'learning' | 'consolidating' | 'released'

export type ReleaseConditions = {
  /** 当堂独立通过（未用提示、未失败后重做）。 */
  inSessionIndependentPass: boolean
  crossDayIndependentPasses: number
  requiredCrossDayIndependentPasses: number
}

export type UnitRelease = {
  learningUnitId: string
  state: ReleaseState
  consecutiveIndependentPasses: number
  isBlindSpot: boolean
  conditions: ReleaseConditions
}

export type ReleaseSummary = {
  released: number
  total: number
}

/** 复习目标的两形态：Objective 版本优先，没有时才回退到学习单元（#289）。 */
export type ReviewTargetKind = 'objective' | 'unit'

/**
 * #286 的能力覆盖结论，原样转发、不在前端重算。
 *
 * 前端只读 `coverageStatus` 与原因码，且**不**把它显示成“通过”：`observed` 只表示
 * 该维度已被有效观察，`unknown` 表示当前没有结论（例如多来源资料的 revision 变了）。
 */
export type ReviewCoverage = {
  status: 'observed' | 'unobserved' | 'unknown'
  reasonCodes: string[]
}

export type NeedsReviewItem = {
  threadId: string
  threadTitle: string
  itemId: string
  promptSummary: string
  needsReview: boolean
  lastRevealedAt: string | null
}

export type TodayReviews = {
  items: {
    cardId: string
    targetKind: ReviewTargetKind
    /** 无资料目标（#286）没有学习单元，此时为 null。 */
    learningUnitId: string | null
    objectiveVersionId: string | null
    unitTitle: string
    dueAt: string
    /** 只有 Objective 目标有覆盖结论；学习单元目标为 null。 */
    coverage: ReviewCoverage | null
    materialState: MaterialState
  }[]
  remainingToday: number
  deferredReason: 'daily_limit' | null
  recoverableItems: RecoverableReview[]
  needsReviewItems: NeedsReviewItem[]
}

/** 学习选择的活动类型闭集（`study_selection_service.ACTIVITY_KINDS`）。 */
export type StudyActivityKind = 'training' | 'retention' | 'application'

/** 选择模式闭集。`unknown` 表示没有依据——此时任何「谁优先」的说法都是编出来的。 */
export type StudySelectionMode =
  | 'exam_sprint'
  | 'backlog_recovery'
  | 'steady_state'
  | 'unknown'

export type StudySelectionStatus = 'known' | 'unknown'

/**
 * 选择投影里的一张卡：身份字段与 `TodayReviews.items` 同源，外加后端判定好的
 * `activityKind` 与该判定的 `reasonCodes`。前端只读这两项，不重新分类。
 */
export type StudySelectionItem = {
  cardId: string
  unitTitle: string
  dueAt: string
  activityKind: StudyActivityKind
  reasonCodes: string[]
}

/**
 * #1183 的只读学习选择（`study_selection_service.read_study_selection`）。
 *
 * 后端拥有全部判定：`mode` / `choice` / `reasonCodes` 是它给的解释，`items` 是它按
 * `choice` 重排过的既有每日队列。前端照抄顺序，不重算优先级，也不写任何学习记录。
 */
export type StudySelection = {
  selectionVersion: string
  readOnly: true
  status: StudySelectionStatus
  mode: StudySelectionMode
  /** 本次优先的活动类型；`null` 表示没有可排的候选。 */
  choice: StudyActivityKind | null
  reasonCodes: string[]
  items: StudySelectionItem[]
  limitations: string[]
}

export type MaterialState = 'current' | 'retained_same_content'

export type RecoveryReason = 'MATERIAL_CONTENT_CHANGED' | 'SOURCE_NOT_READABLE'

export type RecoverableReview = {
  cardId: string
  targetKind: ReviewTargetKind
  learningUnitId: string | null
  objectiveVersionId: string | null
  unitTitle: string
  dueAt: string
  documentId: string | null
  contentRevisionId: string | null
  canRead: boolean
  reason: RecoveryReason
  message: string
}

export type DueReviewRecovery = {
  reason: RecoveryReason
  message: string
  documentId: string | null
  learningUnitId: string | null
  contentRevisionId: string | null
  canRead: boolean
}

export type DueReviewSelectionReason = 'unseen' | 'retry' | 'redo' | 'transfer'

/** 一项依赖单元原文的准备能力：能不能用，不能用的原因是闭集，文案随状态一起来。 */
export type DueReviewPreparationItem = {
  available: boolean
  unavailableReason: 'NO_MATERIAL_SOURCE' | 'SOURCE_SUPERSEDED' | null
  message: string | null
}

/** 换境题与闭卷自查的**读时**状态位（#719）：读到卡就知道能不能点，不用先点再收 409。 */
export type DueReviewPreparation = {
  variant: DueReviewPreparationItem
  recall: DueReviewPreparationItem
}

export type DueReviewTarget = {
  cardId: string
  targetKind: ReviewTargetKind
  learningUnitId: string | null
  objectiveVersionId: string | null
  unitTitle: string
  dueAt: string
  question: {
    id: string
    learningUnitId: string | null
    type: string
    interactionMode: string
    stem: string
    options: { key: string; text: string }[]
    difficulty: string | null
  } | null
  selectionReason: DueReviewSelectionReason | null
  noQuestionReason: 'no_question' | null
  preparation: DueReviewPreparation
  materialState: MaterialState
  availability: 'answerable' | 'view_only'
  recovery: DueReviewRecovery | null
}

/** 释放投影不存在（单元已不在资料里）。 */
export class ReleaseNotFoundError extends Error {
  readonly code = 'LEARNING_UNIT_NOT_FOUND'

  constructor(message = '学习单元不存在，读不到释放状态。') {
    super(message)
    this.name = 'ReleaseNotFoundError'
  }
}

/** 404：单元/线程已不在（不是读失败）。 */
export function isReleaseUnavailable(error: unknown): boolean {
  return (
    error instanceof ReleaseNotFoundError ||
    (typeof error === 'object' &&
      error !== null &&
      'code' in error &&
      (error as { code?: unknown }).code === 'LEARNING_UNIT_NOT_FOUND')
  )
}

function parseFailure(path: string): Error {
  // 形状解析失败是契约漂移，不是「暂时没有数据」：说出来，别静默当 0。
  return new Error(`释放状态数据格式不符合契约（${path}）`)
}

function readObject(value: unknown, path: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw parseFailure(path)
  return value as Record<string, unknown>
}

function readString(source: Record<string, unknown>, key: string, path: string): string {
  const value = source[key]
  if (typeof value !== 'string') throw parseFailure(`${path}.${key}`)
  return value
}

function readFiniteNumber(source: Record<string, unknown>, key: string, path: string): number {
  const value = source[key]
  if (typeof value !== 'number' || !Number.isFinite(value)) throw parseFailure(`${path}.${key}`)
  return value
}

function readBoolean(source: Record<string, unknown>, key: string, path: string): boolean {
  const value = source[key]
  if (typeof value !== 'boolean') throw parseFailure(`${path}.${key}`)
  return value
}

function readReleaseState(source: Record<string, unknown>, path: string): ReleaseState {
  const value = readString(source, 'state', path)
  if (
    value === 'not_started' ||
    value === 'learning' ||
    value === 'consolidating' ||
    value === 'released'
  ) {
    return value
  }
  throw parseFailure(`${path}.state`)
}

export function decodeUnitRelease(input: unknown): UnitRelease {
  const root = readObject(input, 'release')
  const conditions = readObject(root.conditions, 'release.conditions')
  return {
    learningUnitId: readString(root, 'learning_unit_id', 'release'),
    state: readReleaseState(root, 'release'),
    consecutiveIndependentPasses: readFiniteNumber(
      root,
      'consecutive_independent_passes',
      'release',
    ),
    isBlindSpot: readBoolean(root, 'is_blind_spot', 'release'),
    conditions: {
      inSessionIndependentPass: readBoolean(
        conditions,
        'in_session_independent_pass',
        'release.conditions',
      ),
      crossDayIndependentPasses: readFiniteNumber(
        conditions,
        'cross_day_independent_passes',
        'release.conditions',
      ),
      requiredCrossDayIndependentPasses: readFiniteNumber(
        conditions,
        'required_cross_day_independent_passes',
        'release.conditions',
      ),
    },
  }
}

export function decodeReleaseSummary(input: unknown): ReleaseSummary {
  const root = readObject(input, 'summary')
  return {
    released: readFiniteNumber(root, 'released', 'summary'),
    total: readFiniteNumber(root, 'total', 'summary'),
  }
}

function readNullableString(
  source: Record<string, unknown>,
  key: string,
  path: string,
): string | null {
  const value = source[key]
  if (value === null) return null
  return readString(source, key, path)
}

function readNullableLiteral<const T extends string>(
  source: Record<string, unknown>,
  key: string,
  allowed: readonly T[],
  path: string,
): T | null {
  const value = source[key]
  if (value === null) return null
  if (typeof value !== 'string') throw parseFailure(`${path}.${key}`)
  const match = allowed.find((candidate) => candidate === value)
  if (match === undefined) throw parseFailure(`${path}.${key}`)
  return match
}

function readLiteral<const T extends string>(
  source: Record<string, unknown>,
  key: string,
  allowed: readonly T[],
  path: string,
): T {
  const match = readNullableLiteral(source, key, allowed, path)
  if (match === null) throw parseFailure(`${path}.${key}`)
  return match
}

function readStringList(
  source: Record<string, unknown>,
  key: string,
  path: string,
): string[] {
  const value = source[key]
  if (!Array.isArray(value)) throw parseFailure(`${path}.${key}`)
  return value.map((entry: unknown, index: number) => {
    if (typeof entry !== 'string') throw parseFailure(`${path}.${key}[${index}]`)
    return entry
  })
}

function decodePreparationItem(input: unknown, path: string): DueReviewPreparationItem {
  const row = readObject(input, path)
  return {
    available: readBoolean(row, 'available', path),
    unavailableReason: readNullableLiteral(
      row, 'unavailable_reason', ['NO_MATERIAL_SOURCE', 'SOURCE_SUPERSEDED'], path,
    ),
    message: readNullableString(row, 'message', path),
  }
}

function decodePreparation(input: unknown, path: string): DueReviewPreparation {
  const row = readObject(input, path)
  return {
    variant: decodePreparationItem(row.variant, `${path}.variant`),
    recall: decodePreparationItem(row.recall, `${path}.recall`),
  }
}

function readTargetKind(source: Record<string, unknown>, path: string): ReviewTargetKind {
  const kind = readNullableLiteral(source, 'target_kind', ['objective', 'unit'], path)
  if (kind === null) throw parseFailure(`${path}.target_kind`)
  return kind
}

function decodeCoverage(input: unknown, path: string): ReviewCoverage | null {
  if (input === null) return null
  const root = readObject(input, path)
  const status = readNullableLiteral(
    root, 'coverageStatus', ['observed', 'unobserved', 'unknown'], path,
  )
  if (status === null) throw parseFailure(`${path}.coverageStatus`)
  const reasonCodes = root.coverageReasonCodes
  if (!Array.isArray(reasonCodes)) throw parseFailure(`${path}.coverageReasonCodes`)
  return {
    status,
    reasonCodes: reasonCodes.map((code: unknown, index: number) => {
      if (typeof code !== 'string') throw parseFailure(`${path}.coverageReasonCodes[${index}]`)
      return code
    }),
  }
}

function decodeMaterialState(source: Record<string, unknown>, path: string): MaterialState {
  const value = readString(source, 'material_state', path)
  if (value === 'current' || value === 'retained_same_content') return value
  throw parseFailure(`${path}.material_state`)
}

function decodeRecoveryReason(source: Record<string, unknown>, path: string): RecoveryReason {
  const value = readNullableLiteral(
    source, 'reason', ['MATERIAL_CONTENT_CHANGED', 'SOURCE_NOT_READABLE'], path,
  )
  if (value === null) throw parseFailure(`${path}.reason`)
  return value
}

function decodeRecoverableReview(input: unknown, path: string): RecoverableReview {
  const row = readObject(input, path)
  return {
    cardId: readString(row, 'card_id', path),
    targetKind: readTargetKind(row, path),
    learningUnitId: readNullableString(row, 'learning_unit_id', path),
    objectiveVersionId: readNullableString(row, 'objective_version_id', path),
    unitTitle: readString(row, 'unit_title', path),
    dueAt: readString(row, 'due_at', path),
    documentId: readNullableString(row, 'document_id', path),
    contentRevisionId: readNullableString(row, 'content_revision_id', path),
    canRead: readBoolean(row, 'can_read', path),
    reason: decodeRecoveryReason(row, path),
    message: readString(row, 'message', path),
  }
}

function decodeDueReviewRecovery(input: unknown, path: string): DueReviewRecovery | null {
  if (input === null) return null
  const row = readObject(input, path)
  return {
    reason: decodeRecoveryReason(row, path),
    message: readString(row, 'message', path),
    documentId: readNullableString(row, 'document_id', path),
    learningUnitId: readNullableString(row, 'learning_unit_id', path),
    contentRevisionId: readNullableString(row, 'content_revision_id', path),
    canRead: readBoolean(row, 'can_read', path),
  }
}

function decodeNeedsReviewItem(input: unknown, path: string): NeedsReviewItem {
  const row = readObject(input, path)
  return {
    threadId: readString(row, 'thread_id', path),
    threadTitle: readString(row, 'thread_title', path),
    itemId: readString(row, 'item_id', path),
    promptSummary: readString(row, 'prompt_summary', path),
    needsReview: readBoolean(row, 'needs_review', path),
    lastRevealedAt: readNullableString(row, 'last_revealed_at', path),
  }
}

function decodeTodayReviews(input: unknown): TodayReviews {
  const path = '今日复查'
  const root = readObject(input, path)
  const items = root.items
  if (!Array.isArray(items)) throw parseFailure(`${path}.items`)
  const recoverable = root.recoverable
  if (!Array.isArray(recoverable)) throw parseFailure(`${path}.recoverable`)
  const needsReview = root.needs_review
  if (!Array.isArray(needsReview)) throw parseFailure(`${path}.needs_review`)
  const deferredReason = readNullableLiteral(
    root, 'deferred_reason', ['daily_limit'], path,
  )
  const remainingToday = readFiniteNumber(root, 'remaining_today', path)
  if (!Number.isInteger(remainingToday) || remainingToday < 0) {
    throw parseFailure(`${path}.remaining_today`)
  }
  return {
    items: items.map((item: unknown, index: number) => {
      const itemPath = `${path}.items[${index}]`
      const row = readObject(item, itemPath)
      return {
        cardId: readString(row, 'card_id', itemPath),
        targetKind: readTargetKind(row, itemPath),
        learningUnitId: readNullableString(row, 'learning_unit_id', itemPath),
        objectiveVersionId: readNullableString(row, 'objective_version_id', itemPath),
        unitTitle: readString(row, 'unit_title', itemPath),
        dueAt: readString(row, 'due_at', itemPath),
        coverage: decodeCoverage(row.coverage ?? null, `${itemPath}.coverage`),
        materialState: decodeMaterialState(row, itemPath),
      }
    }),
    remainingToday,
    deferredReason,
    recoverableItems: recoverable.map((item: unknown, index: number) =>
      decodeRecoverableReview(item, `${path}.recoverable[${index}]`),
    ),
    needsReviewItems: needsReview.map((item: unknown, index: number) =>
      decodeNeedsReviewItem(item, `${path}.needs_review[${index}]`),
    ),
  }
}

function decodeStudySelection(input: unknown): StudySelection {
  const path = '学习选择'
  const root = readObject(input, path)
  // 只读投影：`read_only` 一旦不是 true，前端就没有可安全消费的东西。
  if (root.read_only !== true) throw parseFailure(`${path}.read_only`)
  const items = root.items
  if (!Array.isArray(items)) throw parseFailure(`${path}.items`)
  return {
    selectionVersion: readString(root, 'selection_version', path),
    readOnly: true,
    status: readLiteral(root, 'status', ['known', 'unknown'], path),
    mode: readLiteral(
      root,
      'mode',
      ['exam_sprint', 'backlog_recovery', 'steady_state', 'unknown'],
      path,
    ),
    choice: readNullableLiteral(
      root, 'choice', ['training', 'retention', 'application'], path,
    ),
    reasonCodes: readStringList(root, 'reason_codes', path),
    items: items.map((item: unknown, index: number) => {
      const itemPath = `${path}.items[${index}]`
      const row = readObject(item, itemPath)
      return {
        cardId: readString(row, 'card_id', itemPath),
        unitTitle: readString(row, 'unit_title', itemPath),
        dueAt: readString(row, 'due_at', itemPath),
        activityKind: readLiteral(
          row, 'activity_kind', ['training', 'retention', 'application'], itemPath,
        ),
        reasonCodes: readStringList(row, 'reason_codes', itemPath),
      }
    }),
    limitations: readStringList(root, 'limitations', path),
  }
}

function decodeDueReviewTarget(input: unknown): DueReviewTarget {
  const path = '今日复查目标'
  const root = readObject(input, path)
  const rawQuestion = root.question
  let question: DueReviewTarget['question'] = null
  if (rawQuestion !== null) {
    const questionPath = `${path}.question`
    const row = readObject(rawQuestion, questionPath)
    const options = row.options
    if (!Array.isArray(options)) throw parseFailure(`${questionPath}.options`)
    question = {
      id: readString(row, 'id', questionPath),
      learningUnitId: readNullableString(row, 'learning_unit_id', questionPath),
      type: readString(row, 'type', questionPath),
      interactionMode: readString(row, 'interaction_mode', questionPath),
      stem: readString(row, 'stem', questionPath),
      options: options.map((option: unknown, index: number) => {
        const optionPath = `${questionPath}.options[${index}]`
        const value = readObject(option, optionPath)
        return {
          key: readString(value, 'key', optionPath),
          text: readString(value, 'text', optionPath),
        }
      }),
      difficulty: readNullableString(row, 'difficulty', questionPath),
    }
  }
  return {
    cardId: readString(root, 'card_id', path),
    targetKind: readTargetKind(root, path),
    learningUnitId: readNullableString(root, 'learning_unit_id', path),
    objectiveVersionId: readNullableString(root, 'objective_version_id', path),
    unitTitle: readString(root, 'unit_title', path),
    dueAt: readString(root, 'due_at', path),
    question,
    selectionReason: readNullableLiteral(
      root, 'selection_reason', ['unseen', 'retry', 'redo', 'transfer'], path,
    ),
    noQuestionReason: readNullableLiteral(
      root, 'no_question_reason', ['no_question'], path,
    ),
    preparation: decodePreparation(root.preparation, `${path}.preparation`),
    materialState: decodeMaterialState(root, path),
    availability: (() => {
      const value = readNullableLiteral(
        root, 'availability', ['answerable', 'view_only'], path,
      )
      if (value === null) throw parseFailure(`${path}.availability`)
      return value
    })(),
    recovery: decodeDueReviewRecovery(root.recovery ?? null, `${path}.recovery`),
  }
}

function readTodayJson(response: TransportResponse): unknown {
  if (response.status < 200 || response.status >= 300) {
    if (response.status === 404) {
      throw new Error('今日复查接口或到期卡不存在（HTTP 404）')
    }
    throw createApiError(undefined, `读取今日复查失败（HTTP ${response.status}）`)
  }
  try {
    return JSON.parse(response.text) as unknown
  } catch {
    throw parseFailure('今日复查.body')
  }
}

export async function getTodayReviews({
  limit,
  signal,
}: {
  limit: number
  signal?: AbortSignal
}): Promise<TodayReviews> {
  const response = await getTransport().send({
    method: 'GET',
    path: '/api/review/today',
    query: { limit: String(limit) },
    ...(signal ? { signal } : {}),
  })
  return decodeTodayReviews(readTodayJson(response))
}

/**
 * 读只读学习选择。失败是**这一个来源**失败：调用方按来源报错与重试，不当作
 * 「今天没有事项」，也不自己补一个优先级。
 */
export async function getStudySelection(signal?: AbortSignal): Promise<StudySelection> {
  const response = await getTransport().send({
    method: 'GET',
    path: '/api/review/selection',
    ...(signal ? { signal } : {}),
  })
  if (response.status < 200 || response.status >= 300) {
    // 选择投影用自己的失败文案：它不共享 `ReleaseNotFoundError` 的
    // 「学习单元不存在」（那个 404 属于释放投影的单单元读取）。
    throw createApiError(undefined, `读取学习选择失败（HTTP ${response.status}）`)
  }
  let body: unknown
  try {
    body = JSON.parse(response.text) as unknown
  } catch {
    throw parseFailure('学习选择.body')
  }
  return decodeStudySelection(body)
}

export async function getDueReviewTarget(
  cardId: string,
  signal?: AbortSignal,
): Promise<DueReviewTarget> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/review/today/${encodeURIComponent(cardId)}`,
    ...(signal ? { signal } : {}),
  })
  return decodeDueReviewTarget(readTodayJson(response))
}

export async function generateDueReviewVariant({
  cardId, dueAt,
}: Pick<DueReviewTarget, 'cardId' | 'dueAt'>): Promise<DueReviewTarget> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/review/today/${encodeURIComponent(cardId)}/variant`,
    json: { expectedReviewDueAt: dueAt },
  })
  if (response.status < 200 || response.status >= 300) throwForResponse(response, '生成换境题失败')
  return decodeDueReviewTarget(readTodayJson(response))
}

function throwForResponse(response: TransportResponse, fallback = '读取释放状态失败'): never {
  let code: string | undefined
  let message: string | undefined
  try {
    const body = JSON.parse(response.text) as { detail?: { code?: unknown; message?: unknown } }
    if (typeof body.detail?.code === 'string') code = body.detail.code
    if (typeof body.detail?.message === 'string') message = body.detail.message
  } catch {
    // 非 JSON 错误体：走下面的通用文案。
  }
  if (response.status === 404) {
    throw new ReleaseNotFoundError(message)
  }
  throw createApiError(code, message ?? `${fallback}（HTTP ${response.status}）`)
}

async function readJson(response: TransportResponse): Promise<unknown> {
  if (response.status < 200 || response.status >= 300) throwForResponse(response)
  try {
    return JSON.parse(response.text) as unknown
  } catch {
    throw parseFailure('body')
  }
}

export async function getLearningUnitRelease(
  learningUnitId: string,
  signal?: AbortSignal,
): Promise<UnitRelease> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/learning-units/${encodeURIComponent(learningUnitId)}/release`,
    ...(signal ? { signal } : {}),
  })
  return decodeUnitRelease(await readJson(response))
}

export async function getLearningUnitsRelease(
  learningUnitIds: readonly string[],
  signal?: AbortSignal,
): Promise<Map<string, UnitRelease>> {
  const response = await getTransport().send({
    method: 'GET',
    path: '/api/learning-units/release',
    query: { ids: learningUnitIds.join(',') },
    ...(signal ? { signal } : {}),
  })
  const releases = readObject(await readJson(response), 'releases')
  return new Map(Object.entries(releases).map(([unitId, value]) => {
    const release = decodeUnitRelease(value)
    if (release.learningUnitId !== unitId) throw parseFailure('releases.learning_unit_id')
    return [unitId, release]
  }))
}

export async function getThreadReleaseSummary(
  threadId: string,
  signal?: AbortSignal,
): Promise<ReleaseSummary> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/release-summary`,
    ...(signal ? { signal } : {}),
  })
  return decodeReleaseSummary(await readJson(response))
}
