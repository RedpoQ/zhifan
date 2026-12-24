/**
 * Objective / Instrument / Evidence client (`/api/objectives`, #285/#286).
 *
 * All calls go through `getTransport()` (architecture gate G9), so pages and
 * components never touch `fetch` or `invoke`. Wire shapes match
 * `backend/app/api/objectives.py`; the version, ledger and claim-profile bodies
 * are passed through unchanged because `goal_objective_service`,
 * `evidence_interpretation_service` and `evidence_aggregation_service` own them.
 * This module only normalizes the frozen JSON columns into parsed values and
 * maps a refusal onto a typed error — it decides no evidence semantics.
 *
 * Two shapes deserve a note:
 *
 * - `objective_versions` stores `condition_json` / `criterion_json` as TEXT, and
 *   `GET /api/objectives/{id}` returns the row plus derived `grounding` and
 *   `freshness`. The client parses the two JSON columns so callers never do.
 * - A material-free Objective's Instrument is generated only when the frozen
 *   contract is executable. #286 owns that judgement; a refusal therefore keeps
 *   its `reason` here instead of being folded into a generic message.
 */
import { getTransport, type TransportRequest, type TransportResponse } from '@/lib/transport'

/** One required element of the frozen retrieval criterion (#286). */
export type RetrievalCriterionElement = {
  id: string
  acceptedTexts: string[]
}

/** `retrieval_text_set_v1`: the only criterion family this client creates. */
export type RetrievalCriterion = {
  type: string
  responseMode: string
  requiredElements: RetrievalCriterionElement[]
  completion: string
}

export type ObjectiveCondition = Record<string, string>

export type ObjectiveGroundingSource = {
  documentId: string
  contentRevisionId: string
  learningUnitId: string
  chunkId: string
  text: string
  pageStart: number | null
  pageEnd: number | null
  section: string | null
}

export type ObjectiveGrounding = {
  formatVersion: number | null
  capturedAt: string | null
  sourceMode: string | null
  limitations: string[]
  sources: ObjectiveGroundingSource[]
}

export type ObjectiveFreshness = {
  overall: string | null
  sources: { documentId: string; contentRevisionId: string; freshness: string }[]
}

export type ObjectiveVersion = {
  id: string
  objectiveId: string
  versionNo: number
  actionText: string
  contentText: string
  condition: ObjectiveCondition | null
  criterion: RetrievalCriterion | null
  constructFamily: string
  grounding: ObjectiveGrounding | null
  freshness: ObjectiveFreshness | null
  sealedAt: string | null
  createdAt: string
}

export type CreateObjectiveInput = {
  actionText: string
  contentText: string
  /**
   * Absent seals the app delivery condition, which
   * `retrieval_contract.APP_CONDITION` owns. Pass a value only to reuse a frozen
   * one; the backend refuses anything else by name. Do not mirror the constant
   * here: a local copy drifts silently when the owner changes.
   */
  condition?: ObjectiveCondition
  criterion: RetrievalCriterion
  /** Zero material is a definition, not a degraded scope (#285). */
  sources?: []
}

export type ObjectiveInstrumentOption = { key: string; text: string }

export type ObjectiveInstrumentQuestion = {
  id: string
  objectiveVersionId: string
  learningUnitId: string | null
  type: string
  interactionMode: string
  stem: string
  options: ObjectiveInstrumentOption[]
  difficulty: string | null
}

export type ObjectiveInstrument = {
  objectiveVersionId: string
  generated: number
  questions: ObjectiveInstrumentQuestion[]
}

export type EvidenceContribution = 'supporting' | 'counter' | 'unjudgeable' | 'excluded' | string

/** One derived per-Attempt ledger record (`evidence_interpretation_service`). */
export type ObjectiveEvidenceRecord = {
  attemptId: string
  objectiveVersionId: string | null
  contribution: EvidenceContribution
  mappingStatus: string
  observationStatus: string
  adapterStatus: string
  conditionStatus: string
  criterionResult: string
  reasonCodes: string[]
  limitations: string[]
}

export type ObjectiveEvidenceLedger = {
  objectiveVersionId: string
  records: ObjectiveEvidenceRecord[]
}

/** Exact-version Warranted Claim Profile (`evidence_aggregation_service`). */
export type ObjectiveClaimProfile = {
  objectiveVersionId: string
  profileVersion: string
  interpretationVersion: string
  supported: boolean
  contested: boolean
  coverageStatus: 'observed' | 'unobserved' | 'unknown' | string
  coverageReasonCodes: string[]
  requiredDimensions: string[] | null
  unobservedDimensions: string[] | null
  relevantUnobserved: boolean | null
  supportingAttemptIds: string[]
  counterAttemptIds: string[]
  unjudgeableRecords: ObjectiveEvidenceRecord[]
  excludedRecords: ObjectiveEvidenceRecord[]
  limitations: string[]
}

/** `no_executable_instrument` is the coverage reason #286 owns for this case. */
export const NO_EXECUTABLE_INSTRUMENT = 'no_executable_instrument'
export const INVALID_OBJECTIVE = 'INVALID_OBJECTIVE'
/** A material-bound thread does not take the free-exploration seal (#153). */
export const THREAD_HAS_SOURCE = 'THREAD_HAS_SOURCE'
export const OBJECTIVE_VERSION_NOT_FOUND = 'OBJECTIVE_VERSION_NOT_FOUND'
export const INSTRUMENT_ADMISSION_FAILED = 'instrument_admission_failed'

const KNOWN_CODES = new Set([
  OBJECTIVE_VERSION_NOT_FOUND,
  INVALID_OBJECTIVE,
  NO_EXECUTABLE_INSTRUMENT,
  INSTRUMENT_ADMISSION_FAILED,
  THREAD_HAS_SOURCE,
])

export class ObjectiveApiError extends Error {
  readonly code: string | null
  readonly status: number
  /** #286's own refusal reason, carried verbatim (e.g. for `no_executable_instrument`). */
  readonly reason: string | null

  constructor(message: string, code: string | null, status: number, reason: string | null = null) {
    super(message)
    this.name = 'ObjectiveApiError'
    this.code = code
    this.status = status
    this.reason = reason
  }
}

function parseError(response: TransportResponse): ObjectiveApiError {
  let code: string | null = null
  let message = '能力目标请求失败，请稍后重试'
  let reason: string | null = null

  try {
    const parsed = JSON.parse(response.text) as { detail?: unknown } | null
    const detail = parsed?.detail
    if (detail && typeof detail === 'object') {
      const record = detail as Record<string, unknown>
      if (typeof record.code === 'string') code = record.code
      if (typeof record.message === 'string' && record.message) message = record.message
      if (typeof record.reason === 'string' && record.reason) reason = record.reason
    } else if (typeof detail === 'string' && detail) {
      message = detail
    }
  } catch {
    // Keep the fallback message on non-JSON responses.
  }

  return new ObjectiveApiError(
    message,
    code !== null && KNOWN_CODES.has(code) ? code : null,
    response.status,
    reason,
  )
}

async function request<T>(req: TransportRequest): Promise<T> {
  const response = await getTransport().send(req)
  if (response.status < 200 || response.status >= 300) {
    throw parseError(response)
  }
  if (!response.text) {
    return undefined as T
  }
  return JSON.parse(response.text) as T
}

/** A JSON object crossing in; `null` when the field is absent or not an object. */
function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

/** One frozen TEXT column holding JSON, parsed once at the boundary. */
function parseJsonColumn(value: unknown): Record<string, unknown> | null {
  if (typeof value !== 'string' || !value) return null
  try {
    return asRecord(JSON.parse(value))
  } catch {
    return null
  }
}

function asText(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function asTextList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

function toCondition(value: unknown): ObjectiveCondition | null {
  const record = parseJsonColumn(value)
  if (!record) return null
  const condition: ObjectiveCondition = {}
  for (const [key, expected] of Object.entries(record)) {
    condition[key] = asText(expected, String(expected))
  }
  return condition
}

function toCriterion(value: unknown): RetrievalCriterion | null {
  const record = parseJsonColumn(value)
  if (!record) return null
  const elements = Array.isArray(record.requiredElements) ? record.requiredElements : []
  return {
    type: asText(record.type),
    responseMode: asText(record.responseMode),
    completion: asText(record.completion),
    requiredElements: elements.flatMap((element) => {
      const entry = asRecord(element)
      if (!entry) return []
      return [{ id: asText(entry.id), acceptedTexts: asTextList(entry.acceptedTexts) }]
    }),
  }
}

function toGrounding(value: unknown): ObjectiveGrounding | null {
  const record = asRecord(value)
  if (!record) return null
  const sources = Array.isArray(record.sources) ? record.sources : []
  return {
    formatVersion: typeof record.formatVersion === 'number' ? record.formatVersion : null,
    capturedAt: typeof record.capturedAt === 'string' ? record.capturedAt : null,
    sourceMode: typeof record.sourceMode === 'string' ? record.sourceMode : null,
    limitations: asTextList(record.limitations),
    sources: sources.flatMap((source) => {
      const entry = asRecord(source)
      if (!entry) return []
      return [{
        documentId: asText(entry.documentId),
        contentRevisionId: asText(entry.contentRevisionId),
        learningUnitId: asText(entry.learningUnitId),
        chunkId: asText(entry.chunkId),
        text: asText(entry.text),
        pageStart: typeof entry.pageStart === 'number' ? entry.pageStart : null,
        pageEnd: typeof entry.pageEnd === 'number' ? entry.pageEnd : null,
        section: typeof entry.section === 'string' ? entry.section : null,
      }]
    }),
  }
}

function toFreshness(value: unknown): ObjectiveFreshness | null {
  const record = asRecord(value)
  if (!record) return null
  const sources = Array.isArray(record.sources) ? record.sources : []
  return {
    overall: typeof record.overall === 'string' ? record.overall : null,
    sources: sources.flatMap((source) => {
      const entry = asRecord(source)
      if (!entry) return []
      return [{
        documentId: asText(entry.documentId),
        contentRevisionId: asText(entry.contentRevisionId),
        freshness: asText(entry.freshness),
      }]
    }),
  }
}

function toVersion(body: Record<string, unknown>): ObjectiveVersion {
  return {
    id: asText(body.id),
    objectiveId: asText(body.objective_id),
    versionNo: typeof body.version_no === 'number' ? body.version_no : 0,
    actionText: asText(body.action_text),
    contentText: asText(body.content_text),
    condition: toCondition(body.condition_json),
    criterion: toCriterion(body.criterion_json),
    constructFamily: asText(body.construct_family),
    grounding: toGrounding(body.grounding),
    freshness: toFreshness(body.freshness),
    sealedAt: typeof body.sealed_at === 'string' ? body.sealed_at : null,
    createdAt: asText(body.created_at),
  }
}

export function decodeObjectiveVersion(input: unknown): ObjectiveVersion {
  const record = asRecord(input)
  if (!record) throw new Error('目标版本数据格式不符合契约')
  return toVersion(record)
}

function objectivePath(objectiveVersionId: string): string {
  return `/api/objectives/${encodeURIComponent(objectiveVersionId)}`
}

/** The body both seal entries send; the backend owns what each field means. */
function sealBody(input: CreateObjectiveInput): Record<string, unknown> {
  return {
    actionText: input.actionText,
    contentText: input.contentText,
    // Omitted unless the caller reuses a frozen condition: the owner lives in
    // the backend, so there is no local constant to drift from it.
    ...(input.condition ? { condition: input.condition } : {}),
    criterion: input.criterion,
    sources: input.sources ?? [],
  }
}

/** Standalone seal of one Objective version (`POST /api/objectives`). */
export async function createObjective(
  input: CreateObjectiveInput,
  signal?: AbortSignal,
): Promise<ObjectiveVersion> {
  const body = await request<Record<string, unknown>>({
    method: 'POST',
    path: '/api/objectives',
    json: sealBody(input),
    signal,
  })
  return toVersion(body)
}

export type SealThreadObjectiveResult = {
  /**
   * `already_applied` means the server replayed the committed answer for this
   * idempotency key: the same version, not a second one.
   */
  status: 'applied' | 'already_applied'
  objectiveVersion: ObjectiveVersion
}

/**
 * Seal one zero-material Objective *for this thread* and remember it (#153).
 *
 * The command belongs to the thread (`/api/study-threads/{id}/objectives`), so
 * the version and the thread's pointer commit together: a learner who loses the
 * connection never ends up with a sealed definition nothing points at. Reusing
 * `idempotencyKey` for the same definition returns the committed version instead
 * of sealing another one. A thread bound to material is refused by the backend
 * with `THREAD_HAS_SOURCE`; this client only carries the reason.
 */
export async function sealThreadObjective(
  threadId: string,
  input: CreateObjectiveInput,
  options: { idempotencyKey: string; signal?: AbortSignal },
): Promise<SealThreadObjectiveResult> {
  const body = await request<Record<string, unknown>>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/objectives`,
    json: { idempotencyKey: options.idempotencyKey, ...sealBody(input) },
    signal: options.signal,
  })
  const version = asRecord(body.objectiveVersion)
  if (!version) {
    throw new ObjectiveApiError('密封能力目标失败：后端没有返回目标版本', null, 200)
  }
  return {
    status: body.status === 'already_applied' ? 'already_applied' : 'applied',
    objectiveVersion: toVersion(version),
  }
}

export async function getObjectiveVersion(
  objectiveVersionId: string,
  signal?: AbortSignal,
): Promise<ObjectiveVersion> {
  const body = await request<Record<string, unknown>>({
    method: 'GET',
    path: objectivePath(objectiveVersionId),
    signal,
  })
  return decodeObjectiveVersion(body)
}

/**
 * Generate and save one Instrument for this exact sealed version.
 *
 * A refused contract answers 422 with `no_executable_instrument` and a `reason`;
 * nothing is saved. The caller shows that reason instead of a generic failure.
 */
export function createObjectiveInstrument(
  objectiveVersionId: string,
  options: { learningUnitId?: string | null; maxQuestions?: number; signal?: AbortSignal } = {},
): Promise<ObjectiveInstrument> {
  return request<ObjectiveInstrument>({
    method: 'POST',
    path: `${objectivePath(objectiveVersionId)}/instruments`,
    json: {
      ...(options.learningUnitId ? { learningUnitId: options.learningUnitId } : {}),
      ...(options.maxQuestions !== undefined ? { maxQuestions: options.maxQuestions } : {}),
    },
    signal: options.signal,
  })
}

export function getObjectiveEvidence(
  objectiveVersionId: string,
  signal?: AbortSignal,
): Promise<ObjectiveEvidenceLedger> {
  return request<ObjectiveEvidenceLedger>({
    method: 'GET',
    path: `${objectivePath(objectiveVersionId)}/evidence`,
    signal,
  })
}

export function getObjectiveClaimProfile(
  objectiveVersionId: string,
  signal?: AbortSignal,
): Promise<ObjectiveClaimProfile> {
  return request<ObjectiveClaimProfile>({
    method: 'GET',
    path: `${objectivePath(objectiveVersionId)}/claim-profile`,
    signal,
  })
}
