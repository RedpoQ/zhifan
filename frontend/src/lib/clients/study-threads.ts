/**
 * Study Threads HTTP/IPC client (`/api/study-threads`).
 *
 * All calls go through `getTransport()` (architecture gate G9).
 * Wire shapes match `backend/app/api/study_threads.py`,
 * `backend/app/services/study_thread_service.py`, and the IPC fixture
 * `docs/architecture/study-thread-bundle.example.json`.
 */
import type { ReadingResponse } from '@/lib/api-types'
import type {
  ConversationArtifactRef,
  LearningContextPreview,
  MessageView,
} from '@/lib/clients/agent'
import type { WorkspaceSnapshotResponse } from '@/lib/clients/workspaces'
import type { NoteRecord } from '@/lib/clients/notes'
import { decodeObjectiveVersion, type ObjectiveClaimProfile, type ObjectiveEvidenceLedger, type ObjectiveVersion } from '@/lib/clients/objectives'
import { decodeUnitRelease, type UnitRelease } from '@/lib/clients/release'
import type { ReviewFeedback, ReviewResponse, ReviewSelfAssessment } from '@/lib/clients/review'
import type { HintStateView } from '@/lib/hint-state'
import { requestCancelledError } from '@/lib/cancellation'
import { dropThreadReadSeeds, seedExplainerMiss, takeThreadListSeed } from '@/lib/clients/thread-read-seed'
import type { CentralWorkbenchState } from '@/lib/study-thread/thread-workbench-bridge'
import { PRACTICE_PACK_TIMEOUT_MS } from '@/lib/request-timeouts'
import { getTransport, type TransportRequest, type TransportResponse } from '@/lib/transport'

export type StudyThreadSourceRef = {
  documentId: string
  learningUnitId: string
  chunkId?: string | null
  contentRevisionId?: string | null
}

export type StudyThreadScheduleProjection = {
  scheduleId: string
  dueAt: string | null
  state: string
}

export type StudyThread = {
  id: string
  title: string | null
  problemStatement: string
  checkpointSummary: string | null
  nextAction: string | null
  revision: number
  sourceRef: StudyThreadSourceRef | null
  noteId: string | null
  conversationId: string | null
  reviewSessionId: string | null
  /**
   * The Objective version this thread last sealed in its 能力目标 section (#153),
   * or `null` when it never sealed one. A pointer only: the definition, its
   * Attempts and its Evidence stay with `/api/objectives`. The URL's
   * `objective` parameter still wins when present.
   */
  objectiveVersionId: string | null
  createdAt: string
  updatedAt: string
}

export type ThreadRecordCategory = 'independent' | 'assisted' | 'self_reported' | 'unknown'

export type ThreadRecordBucket = 'progress' | 'needs_help' | 'to_verify'

export type ThreadRecordRef = {
  kind: 'challenge' | 'practice_pack' | 'checkpoint' | string
  id: string | null
  threadId: string
  attemptId?: string | null
  promptId?: string | null
  responseId?: string | null
  questionId?: string | null
  checkpointId?: string | null
  documentId?: string | null
  learningUnitId?: string | null
  observationId?: string | null
}

export type ThreadRecordSummaryItem = {
  threadId: string
  taskKey: string
  taskLabel: string
  category: ThreadRecordCategory
  categoryLabel: string
  bucket: ThreadRecordBucket
  basis: string
  limitations: string[]
  occurredAt: string | null
  record: ThreadRecordRef
  recordId: string
  earlierRecordCount?: number
}

export type ThreadRecordSummary = {
  version: string
  threadId: string
  state: 'ready' | 'no_records' | 'withdrawn' | string
  items: ThreadRecordSummaryItem[]
  progress: ThreadRecordSummaryItem[]
  needsHelp: ThreadRecordSummaryItem[]
  toVerify: ThreadRecordSummaryItem[]
  withdrawnCount: number
  counts: {
    progress: number
    needsHelp: number
    toVerify: number
  }
  limitations: string[]
}

export type StudyThreadSummary = StudyThread & {
  schedule: StudyThreadScheduleProjection | null
  recordSummary?: ThreadRecordSummary | null
}

export type StudyThreadListResponse = {
  threads: StudyThreadSummary[]
  nextCursor: string | null
}

export type ArtifactNoteState =
  | { status: 'ready'; note: NoteRecord }
  | { status: 'missing'; note: null }
  | { status: 'deleted'; note: NoteRecord }

export type SourceStateStatus = 'none' | 'ready' | 'missing' | 'unlocatable'

export type SourceState = {
  status: SourceStateStatus
  source: StudyThreadSourceRef | null
  detail: string | null
}

export type SourceRecoveryOldReferenceStatus =
  | 'readable'
  | 'unavailable'
  | 'not_applicable'

export type SourceRecoveryOldReference = {
  status: SourceRecoveryOldReferenceStatus
  reason: string | null
  documentId: string | null
  learningUnitId: string | null
  chunkId: string | null
  contentRevisionId: string | null
  documentTitle: string | null
  unitTitle: string | null
  section: string | null
  excerpt: string | null
  canOpenOriginal: boolean
}

export type SourceRecoveryCurrentVersion = {
  documentId: string
  contentRevisionId: string | null
  status: 'ready' | 'unorganized' | 'missing' | string
  detail: string | null
}

export type SourceRecoveryCandidate = {
  documentId: string
  learningUnitId: string
  chunkId: string
  contentRevisionId: string
  unitTitle: string
  section: string | null
  pageStart: number
  excerpt: string
}

export type StudyThreadSourceRecovery = {
  threadId: string
  source: StudyThreadSourceRef | null
  oldReference: SourceRecoveryOldReference
  currentVersion: SourceRecoveryCurrentVersion | null
  candidates: SourceRecoveryCandidate[]
}

export type CheckpointEntryKind =
  | 'learning_record'
  | 'open_question'
  | 'correction'
  | 'next_action'
  | 'challenge_result'

export type StudyThreadCheckpoint = {
  id: string
  threadId: string
  sequence: number
  entryKind: CheckpointEntryKind | string
  learnerQuote: string | null
  source: StudyThreadSourceRef | null
  evidenceQuote: string | null
  checkpointSummary: string | null
  nextAction: string | null
  noteId: string | null
  noteRevision: number | null
  reviewSessionId: string | null
  promptId: string | null
  responseId: string | null
  createdAt: string
}

export type ChallengeMode = 'manual' | 'model' | 'new_condition'

/** The frozen pre-answer option set of a bound practice question (no answer). */
export type ChallengePracticeChoice = {
  interactionMode: string
  options: Array<{ key: string; text: string }>
}

export type StudyThreadChallenge = {
  id: string
  threadId: string
  reviewSessionId: string
  promptId: string
  promptBody: string | null
  interaction: string | null
  origin: string | null
  mode: ChallengeMode | string
  state: 'active' | 'submitted' | string
  targetSource: StudyThreadSourceRef | null
  /**
   * 这道题是否真的是一个可作答的题目（#782）。旧版本落库的模型题把「资料不足，
   * 无法出题」这类句子当成了题面，`answerable: false` 表示它不是待作答题；
   * bundle 也不会把它放进 `activeChallenge`。旧后端没有这个字段，视为可作答。
   */
  answerable?: boolean
  /** The stored question this challenge was bound to, or null for free text. */
  practiceQuestionId?: string | null
  /** Options frozen when the challenge started; null when not a choice question. */
  practiceChoice?: ChallengePracticeChoice | null
  createdAt: string
  updatedAt: string
}

/**
 * One saved answer as the backend stores it (submit receipt, GET
 * `.../challenges/{promptId}`, and `bundle.latestSubmission` share this shape).
 *
 * It is a `ChallengeSubmission` plus the题面 and the answer's own identity, so a
 * reload, an OpenUI card and the exported HTML can all read *one* snapshot
 * instead of re-deriving the answer from checkpoints.
 */
export type StudyThreadSavedSubmission = ChallengeSubmission & {
  challengeId: string
  promptBody: string | null
  interaction: string | null
  challengeState: string
  answerText: string
  responseId: string
  submittedAt: string
  /** Commentary attached to *this* saved answer only. */
  feedbacks: ReviewFeedback[]
}

export type StudyThreadContinuityState = {
  mainline: {
    checkpointSummary: string | null
    nextAction: string | null
  }
  activeQuestion: {
    checkpointId: string
    question: string | null
    mainlineCheckpointSummary: string | null
    mainlineNextAction: string | null
    sequence: number
    createdAt: string
  } | null
}

export type StudyThreadBundle = {
  thread: StudyThread
  artifactNoteState: ArtifactNoteState
  sourceState: SourceState
  /**
   * 线程自己的讲解（#782）：有它就有普通练习入口，不需要资料单元或密封能力目标。
   * `status: 'ready'` 时 `artifactId`/`revision` 是题包目标身份的一部分，讲解重新
   * 生成后旧题包不会被复用。旧后端没有这个字段，读侧按「没有讲解」处理。
   */
  explainerState?: {
    status: 'ready' | string
    artifactId: string
    revision: number
    materialScope: 'material' | 'none' | string
  } | null
  /**
   * 这个线程当前正在进行的讲解生成（#1228），没有则为 `null`/缺省。
   *
   * 刷新会丢掉面板的本地记忆，但丢不掉后端那次尝试：会话行在结算之前一直是
   * `running`。把它随 bundle 一起读出来，重新挂载的面板才能**继续观察**一次
   * 不是自己发起的生成——不额外发请求，更不新开一次（读接口绝不造出用户没要的
   * 工作，DEF-07）。
   *
   * 只报在途。已经结束的属于正常讲解读接口的事，重复报会让每次挂载都重读一份
   * 没人改动过的正文。
   */
  explainerGeneration?: {
    sessionId: string
    state: 'running' | string
    forceInteractive: boolean
    regenerate: boolean
    startedAt: string
  } | null
  /**
   * 这个线程当前正在进行的出题（#1229），没有则为 `null`/缺省。
   *
   * 与 `explainerGeneration` 同一个理由：刷新丢掉面板的本地相位，但丢不掉后端
   * 那次尝试。发布在途出题让重新挂载的面板**继续观察**一次不是自己发起的生成，
   * 而不是再开一次；只报在途，结束的属于正常题包读取。
   */
  practicePackGeneration?: StudyThreadPracticePackGeneration | null
  hasPracticePack?: boolean
  checkpoints: StudyThreadCheckpoint[]
  activeChallenge: StudyThreadChallenge | null
  /** Newest saved answer; `null` until a challenge is submitted. */
  latestSubmission: StudyThreadSavedSubmission | null
  /** Preserved mainline position plus the shelved question, when one is open. */
  continuityState?: StudyThreadContinuityState
  schedule: StudyThreadScheduleProjection | null
}

export type ExplainerMiss =
  | { status: 'missing' }
  | { status: 'model_unavailable'; reason: string; message: string }

export type StudyThreadBootstrapObjective = {
  versionId: string
  version: ObjectiveVersion
  evidence: ObjectiveEvidenceLedger
  claimProfile: ObjectiveClaimProfile
}

export type StudyThreadBootstrapConversation = {
  conversationId: string
  messages: MessageView[]
  nextCursor: number
  hasMore: boolean
  artifacts: ConversationArtifactRef[]
}

export type StudyThreadBootstrapLearningContext =
  | { status: 'ready'; context: LearningContextPreview }
  | { status: 'unavailable'; error: { code: string | null; message: string } }

export type StudyThreadBootstrap = {
  threadId: string
  threadRevision: number
  bundle: StudyThreadBundle
}

/**
 * The facts the workbench fills in after its first screen is readable (#1226).
 *
 * Opening a thread first paints from the lightweight bootstrap; everything here
 * is wanted but none of it is on the first screen, so it arrives in a second
 * read instead of making the first one wait.
 */
export type StudyThreadEntryExtras = {
  threadId: string
  sourceRecovery: StudyThreadSourceRecovery
  practicePack: PracticePackReadResponse
  practiceQuestions: ThreadPracticeQuestionsResponse
  sourceReading: ReadingResponse | null
  release: UnitRelease | null
  objective: StudyThreadBootstrapObjective | null
  threads: StudyThreadListResponse
  workspaceSnapshot: WorkspaceSnapshotResponse | null
  conversation: StudyThreadBootstrapConversation | null
  learningContext: StudyThreadBootstrapLearningContext
}

export type StudyThreadBootstrapOptions = {
  checkpointLimit?: number
  /** Sidebar window the entry read also answers; defaults to the shell's 20. */
  threadLimit?: number
  signal?: AbortSignal
  fresh?: boolean
}
export const DEFAULT_SHELL_THREAD_LIMIT = 20

/**
 * 在途出题的投影（#1229）。字段由后端会话投影给出，前端不重算。
 */
export interface StudyThreadPracticePackGeneration {
  sessionId: string
  state: 'running' | string
  regenerate: boolean
  focusHint: string | null
  startedAt: string
}

export type WriteReceiptStatus = 'applied' | 'already_applied'

export type FormalJudgement = {
  result: 'unknown' | string
  source: 'not_judged' | string
  /** `no_frozen_rubric` for a free-text answer; a judged answer may have no reason. */
  reason: string | null
  capabilityStatus: string
  /** The single Attempt the answer owner wrote with this verdict. */
  attemptId?: string | null
  weaknessItemId?: string | null
  weaknessEvidence?: string | null
  missingPoints?: string[]
  errorReason?: string
}

export type ChallengeSubmissionHint = {
  id: string
  body: string
  level: number | null
  revealedAt: string
}

export type ChallengeSubmission = {
  threadId: string
  reviewSessionId: string
  promptId: string
  response: ReviewResponse
  hintUsed: boolean | null
  hintState?: HintStateView
  hints: ChallengeSubmissionHint[]
  formalJudgement: FormalJudgement
  /**
   * 这道题冻结的选项集（只有选项，没有正确答案）。自由文本题为 null。
   * 与 `selectedOptionKeys` 一起，让页面事实、OpenUI 卡片与 HTML 导出读同一份快照。
   */
  practiceChoice?: ChallengePracticeChoice | null
  /** 本次作答记录的选项 key（不是下标）；自由文本题为 null。 */
  selectedOptionKeys?: string[] | null
}

export type CreateStudyThreadInput = {
  idempotencyKey: string
  problemStatement: string
  title?: string | null
  sourceRef?: StudyThreadSourceRef | null
  noteId?: string | null
}

export type CreateStudyThreadResult = {
  status: WriteReceiptStatus
  bundle: StudyThreadBundle
}

export type UpdateStudyThreadInput = {
  idempotencyKey: string
  expectedThreadRevision: number
  title?: string | null
  problemStatement?: string | null
  sourceRef?: StudyThreadSourceRef | null
  noteId?: string | null
  checkpointSummary?: string | null
  nextAction?: string | null
}

export type UpdateStudyThreadResult = {
  status: WriteReceiptStatus
  thread: StudyThread
}

export type AppendCheckpointNoteInput = {
  confirmed: true
  expectedRevision: number
  appendMarkdown: string
}

export type AppendCheckpointInput = {
  idempotencyKey: string
  expectedThreadRevision: number
  entryKind: CheckpointEntryKind
  learnerQuote?: string | null
  sourceRef?: StudyThreadSourceRef | null
  evidenceQuote?: string | null
  checkpointSummary?: string | null
  nextAction?: string | null
  note?: AppendCheckpointNoteInput | null
}

export type AppendCheckpointResult = {
  status: WriteReceiptStatus
  checkpoint: StudyThreadCheckpoint
  thread: StudyThread
  note: NoteRecord | null
}

export type ShelveQuestionInput = {
  idempotencyKey: string
  expectedThreadRevision: number
  question: string
}

export type ShelveQuestionResult = {
  status: WriteReceiptStatus
  checkpoint: StudyThreadCheckpoint
  thread: StudyThread
  continuityState: StudyThreadContinuityState
}

export type ReturnToMainlineInput = {
  idempotencyKey: string
  expectedThreadRevision: number
  nextAction?: string | null
}

export type ReturnToMainlineResult = {
  status: WriteReceiptStatus
  checkpoint: StudyThreadCheckpoint
  thread: StudyThread
  continuityState: StudyThreadContinuityState
}

export type WrapUpThreadInput = {
  idempotencyKey: string
  expectedThreadRevision: number
  nextAction: string
  checkpointSummary?: string | null
}

export type WrapUpThreadResult = {
  status: WriteReceiptStatus
  checkpoint: StudyThreadCheckpoint
  thread: StudyThread
  summarySkipped: boolean
  continuityState: StudyThreadContinuityState
}

export type StartChallengeInput = {
  idempotencyKey: string
  expectedThreadRevision: number
  mode?: ChallengeMode
  promptBody?: string | null
  targetSource?: StudyThreadSourceRef | null
  focusHint?: string | null
  /** An existing question this thread may bind; the server derives the standard. */
  practiceQuestionId?: string | null
}

export type StartChallengeResult = {
  status: WriteReceiptStatus
  challenge: StudyThreadChallenge
  thread: StudyThread
}

export type SubmitChallengeInput = {
  idempotencyKey: string
  answerText?: string | null
  noteRevision?: number | null
  /** Declared option keys of a bound choice question; never an index. */
  selectedOptionKeys?: string[] | null
  /** Learner self-report, stored apart from model feedback and any formal verdict. */
  selfAssessment?: ReviewSelfAssessment | null
}

/** One stored standard a thread may bind, as the server exposes it. */
export type ThreadPracticeQuestion = {
  questionId: string
  stem: string
  questionType: string
  interactionMode: string
  options: Array<{ key: string; text: string }>
  judgeable: boolean
  reason: string | null
}

export type ThreadPracticeQuestionsResponse = {
  threadId: string
  learningUnitId: string | null
  sourceStatus: string
  reason: string | null
  detail?: string | null
  questions: ThreadPracticeQuestion[]
}

export type ConceptCandidateSource = {
  sourceType: string
  revision: number | string | null
  locator: Record<string, unknown>
}

export type ConceptCandidateUncertainty = {
  state: string
  basis: string
}

export type ConceptCandidate = {
  id: string
  label: string
  description: string | null
  status: string
  confirmed: boolean
  uncertainty: ConceptCandidateUncertainty
  origin: string
  proposedBy: string[]
  sources: ConceptCandidateSource[]
}

export type ConceptRelationCandidate = {
  id: string
  fromConceptId: string
  toConceptId: string
  fromLabel: string
  toLabel: string
  relationType: string
  expression: string
  status: string
  confirmed: boolean
  uncertainty: ConceptCandidateUncertainty
  origin: string
  proposedBy: string[]
  sources: ConceptCandidateSource[]
}

export type ConceptCandidateProjection = {
  projectionVersion: string
  workspace: { id: string; revision: number }
  stamp: string
  readOnly: boolean
  writesFormalFacts: boolean
  limitations: string[]
  concepts: ConceptCandidate[]
  relations: ConceptRelationCandidate[]
}

export type ProposedConceptCandidateInput = {
  label: string
  description?: string | null
  sources?: ConceptCandidateSource[]
  proposedBy?: string | null
}

export type ProposedRelationCandidateInput = {
  fromLabel: string
  toLabel: string
  relationType?: string | null
  expression?: string | null
  sources?: ConceptCandidateSource[]
  proposedBy?: string | null
}

export type ConceptCandidatesPreviewInput = {
  proposedConcepts?: ProposedConceptCandidateInput[]
  proposedRelations?: ProposedRelationCandidateInput[]
}

export type ConceptOverlayResourceRef = {
  kind: string
  id: string
  revision: number | string | null
}

export type ConceptOverlayStateFact = {
  fact: string
  observationId?: string
  activityId?: string
  occurredAt?: string | null
  status?: string
  activityKind?: string
  value?: string
}

export type ConceptOverlayObjectiveAssociation = {
  objectiveVersionId: string | null
  associated: boolean
  match: string
  matchedFields: string[]
  basis: string
}

export type ConceptOverlayActivityTypeBasis = {
  activityKind: string | null
  resourceKinds: string[]
  rule: string
}

export type ConceptOverlayActivity = {
  activityId: string
  title: string | null
  activityKind: string
  activityType: string
  activityTypeLabel: string
  activityTypeBasis: ConceptOverlayActivityTypeBasis
  status: string
  startedAt: string | null
  endedAt: string | null
  resources: ConceptOverlayResourceRef[]
  goalIds: string[]
  matchBasis: string[]
}

export type ConceptOverlayEvidenceFact = {
  observationId: string
  activityId: string
  occurredAt: string | null
  sourceType: string
  method: string
  hintUsed: boolean | null
  result: string | null
  judged: boolean | null
  resourceRef: ConceptOverlayResourceRef
  observedRevision: string | null
  body: string
  bodyTruncated: boolean
  matchBasis: string[]
  capabilityConclusion: null
}

export type ConceptOverlayNextActivity = {
  activityKind: string
  activityType: string
  activityTypeLabel: string
  title: string
  objectiveVersionId: string | null
  objectiveAligned: boolean
  resource: ConceptOverlayResourceRef | null
  basis: string
  limitations: string[]
}

export type ConceptOverlay = {
  conceptId: string
  label: string
  state: string
  stateLabel: string
  stateBasis: {
    facts: ConceptOverlayStateFact[]
    basis: string
    limitations: string[]
  }
  objective: ConceptOverlayObjectiveAssociation
  activities: ConceptOverlayActivity[]
  recentEvidence: ConceptOverlayEvidenceFact[]
  nextActivity: ConceptOverlayNextActivity
  limitations: string[]
}

export type ConceptMapOverlayObjective = {
  objectiveVersionId: string | null
  available: boolean
  actionText: string | null
  contentText: string | null
  criterionAcceptedTexts: string[]
  basis: string
}

export type ConceptMapOverlays = {
  projectionVersion: string
  workspace: { id: string; revision: number }
  stamp: string
  readOnly: boolean
  writesFormalFacts: boolean
  limitations: string[]
  objective: ConceptMapOverlayObjective
  concepts: ConceptOverlay[]
}

export type LearningWorkspaceMounts = {
  learningUnits: Array<{
    documentId: string
    learningUnitId: string
    chunkId?: string
    contentRevisionId?: string
  }>
  objectiveVersionId: string | null
  activities: {
    noteId: string | null
    conversationId: string | null
    reviewSessionId: string | null
    activeChallengeId: string | null
    checkpointCount: number
  }
  sources: StudyThreadSourceRef[]
}

export type LearningWorkspaceFocusQuestion = {
  text: string
  source: string
  basis: 'problemStatement' | 'title' | 'none' | string
  alternatives: { problemStatement: string | null; title: string | null }
}

export type LearningWorkspaceProjection = {
  projectionVersion: string
  workspace: {
    id: string
    revision: number
    identity: { id: string; revision: number }
    title: string | null
    problemStatement: string
    objectiveVersionId: string | null
    sourceState: SourceState
    mounts: LearningWorkspaceMounts
  }
  focusQuestion: LearningWorkspaceFocusQuestion
  revision: number
  stamp: string
  readOnly: boolean
  writesFormalFacts: boolean
  limitations: string[]
  concepts: ConceptCandidate[]
  relations: ConceptRelationCandidate[]
  sources: ConceptCandidateSource[]
  objective: ConceptMapOverlayObjective
  activities: ConceptOverlayActivity[]
  evidenceOverlays: ConceptOverlay[]
  overlayLimitations: string[]
  recordSummary: ThreadRecordSummary | null
  checkpointSummary: string | null
  nextAction: string | null
  subProjections: {
    conceptCandidates: { projectionVersion: string; stamp: string }
    conceptOverlays: { projectionVersion: string; stamp: string }
    recordSummary: {
      version: string
      state: string
      counts: Record<string, number>
    } | null
    workspace: { id: string; revision: number }
  }
}

export type SubmitChallengeResult = {
  status: WriteReceiptStatus
  submission: ChallengeSubmission
  checkpoint: StudyThreadCheckpoint
  thread: StudyThread
}

export type RequestFeedbackResult = {
  status: WriteReceiptStatus
  feedback: ReviewFeedback
  /** The stored transfer question of a wrong-answer correction, when one was written. */
  transferQuestionId?: string
}

export class StudyThreadApiError extends Error {
  readonly code: string | null
  readonly status: number
  readonly details: Record<string, unknown> | undefined
  readonly reason: string | null

  constructor(
    message: string,
    code: string | null,
    status: number,
    details?: Record<string, unknown>,
    reason: string | null = null,
  ) {
    super(message)
    this.name = 'StudyThreadApiError'
    this.code = code
    this.status = status
    this.details = details
    this.reason = reason
  }
}

export function isStudyThreadCode(
  error: unknown,
  code: string,
): error is StudyThreadApiError {
  return error instanceof StudyThreadApiError && error.code === code
}

export function nextIdempotencyKey(prefix = 'study-thread'): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID()}`
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
}

function parseError(response: TransportResponse): StudyThreadApiError {
  let code: string | null = null
  let reason: string | null = null
  let message = '学习线程请求失败，请稍后重试'
  let details: Record<string, unknown> | undefined

  try {
    const parsed = JSON.parse(response.text) as { detail?: unknown; message?: unknown } | null
    const detail = parsed?.detail
    if (detail && typeof detail === 'object') {
      const record = detail as Record<string, unknown>
      if (typeof record.code === 'string') code = record.code
      if (typeof record.reason === 'string' && record.reason) reason = record.reason
      if (typeof record.message === 'string' && record.message) message = record.message
      if (record.details && typeof record.details === 'object') {
        details = record.details as Record<string, unknown>
      }
    } else if (typeof detail === 'string' && detail) {
      message = detail
    } else if (typeof parsed?.message === 'string' && parsed.message) {
      message = parsed.message
    }
  } catch {
    // Keep generic fallback message on non-JSON responses.
  }

  return new StudyThreadApiError(message, code, response.status, details, reason)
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

export async function listStudyThreads(
  options: { limit?: number; cursor?: string | null; signal?: AbortSignal } = {},
): Promise<StudyThreadListResponse> {
  if (!options.cursor && options.limit !== undefined) {
    const seeded = await takeThreadListSeed(options.limit)
    if (seeded) {
      return {
        threads: seeded.threads as StudyThreadListResponse['threads'],
        nextCursor: seeded.nextCursor,
      }
    }
  }
  const query: Record<string, string> = {}
  if (options.limit !== undefined) query.limit = String(options.limit)
  if (options.cursor) query.cursor = options.cursor
  return request<StudyThreadListResponse>({
    method: 'GET',
    path: '/api/study-threads',
    ...(Object.keys(query).length ? { query } : {}),
    signal: options.signal,
  })
}

export function compressStudyThreadTitle(
  problemStatement: string,
  signal?: AbortSignal,
): Promise<{ title: string }> {
  return request<{ title: string }>({
    method: 'POST',
    path: '/api/study-threads/title',
    json: { problemStatement },
    signal,
  })
}

export function createStudyThread(
  input: CreateStudyThreadInput,
  signal?: AbortSignal,
): Promise<CreateStudyThreadResult> {
  return request<CreateStudyThreadResult>({
    method: 'POST',
    path: '/api/study-threads',
    json: input,
    signal,
  })
}

export type OpenUnitThreadInput = {
  idempotencyKey: string
  problemStatement: string
  title?: string | null
  sourceRef: StudyThreadSourceRef
}

export type OpenUnitThreadResult = {
  /**
   * `reused` is the server saying this unit already had a thread; the bundle is
   * that thread's current state. `applied` means the call started it.
   */
  status: 'applied' | 'already_applied' | 'reused'
  bundle: StudyThreadBundle
}

/**
 * Open the learning thread a material unit already has, else start it (#389).
 *
 * Whether a thread exists is decided by the server inside the write transaction
 * that would create one. Listing threads and then creating from the client is
 * not atomic: two clients opening one unit at once both saw an empty list and
 * both created, leaving two threads, two artifact notes and two conversations.
 */
export async function openUnitThread(
  input: OpenUnitThreadInput,
  signal?: AbortSignal,
): Promise<OpenUnitThreadResult> {
  const epoch = threadWriteEpoch
  const result = await request<OpenUnitThreadResult>({
    method: 'POST',
    path: '/api/study-threads/open-unit',
    json: input,
    signal,
  })
  if (signal?.aborted || epoch !== threadWriteEpoch) return result
  const { bundle } = result
  const { id: threadId, revision: threadRevision } = bundle.thread
  if (result.status === 'already_applied') {
    invalidateStudyThreadBootstrap(threadId)
    return result
  }
  const key = bootstrapKey(threadId)
  const current = bootstrapEntries.get(key)
  if (current?.inFlight || (current?.data && current.data.threadRevision > threadRevision)) return result
  invalidateStudyThreadBootstrap(threadId)
  const now = Date.now()
  const data = { threadId, threadRevision, bundle }
  bootstrapEntries.set(key, { data, fetchedAt: now, lastUsedAt: now, inFlight: null, generation: 0 })
  pruneEntries(bootstrapEntries, now, key)
  notifyBootstrap(threadId, data)
  return result
}

type BootstrapEntry = {
  data: StudyThreadBootstrap | null
  fetchedAt: number
  lastUsedAt: number
  inFlight: Promise<StudyThreadBootstrap> | null
  generation: number
}

type ExtrasEntry = {
  data: StudyThreadEntryExtras | null
  fetchedAt: number
  lastUsedAt: number
  inFlight: Promise<StudyThreadEntryExtras> | null
  generation: number
}

export const STUDY_THREAD_BOOTSTRAP_CACHE_MAX_AGE_MS = 10 * 60_000
export const STUDY_THREAD_BOOTSTRAP_CACHE_MAX_ENTRIES = 32

let threadWriteEpoch = 0
const bootstrapEntries = new Map<string, BootstrapEntry>()
const extrasEntries = new Map<string, ExtrasEntry>()
const bootstrapListeners = new Map<string, Set<(bootstrap: StudyThreadBootstrap) => void>>()

function bootstrapKey(threadId: string, checkpointLimit?: number): string {
  const checkpoint = checkpointLimit === undefined ? '' : String(checkpointLimit)
  return `${threadId}|${checkpoint}`
}

function extrasKey(threadId: string, threadLimit: number): string {
  return `${threadId}|${threadLimit}`
}

function expireEntry<E extends { data: unknown; fetchedAt: number }>(entry: E, now: number): void {
  if (entry.data && now - entry.fetchedAt > STUDY_THREAD_BOOTSTRAP_CACHE_MAX_AGE_MS) {
    entry.data = null
    entry.fetchedAt = 0
  }
}

function pruneEntries<E extends { data: unknown; fetchedAt: number; lastUsedAt: number; inFlight: unknown; generation: number }>(
  entries: Map<string, E>,
  now: number,
  keepKey?: string,
): void {
  for (const [key, entry] of [...entries]) {
    expireEntry(entry, now)
    if (key !== keepKey && !entry.data && !entry.inFlight) {
      entries.delete(key)
    }
  }
  while (entries.size > STUDY_THREAD_BOOTSTRAP_CACHE_MAX_ENTRIES) {
    let oldestKey: string | null = null
    let oldestUsedAt = Number.POSITIVE_INFINITY
    for (const [key, entry] of entries) {
      if (key === keepKey) continue
      if (entry.lastUsedAt < oldestUsedAt) {
        oldestKey = key
        oldestUsedAt = entry.lastUsedAt
      }
    }
    if (oldestKey === null) break
    const oldest = entries.get(oldestKey)
    if (oldest) oldest.generation += 1
    entries.delete(oldestKey)
  }
}

function observeCallerSignal<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise
  if (signal.aborted) return Promise.reject(requestCancelledError())
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(requestCancelledError())
    signal.addEventListener('abort', onAbort, { once: true })
    promise.then(
      (value) => {
        signal.removeEventListener('abort', onAbort)
        resolve(value)
      },
      (reason: unknown) => {
        signal.removeEventListener('abort', onAbort)
        reject(reason)
      },
    )
  })
}

function normalizeObjective(raw: unknown): StudyThreadBootstrapObjective | null {
  if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) return null
  const record = raw as Record<string, unknown>
  return {
    versionId: String(record.versionId ?? ''),
    version: decodeObjectiveVersion(record.version),
    evidence: record.evidence as ObjectiveEvidenceLedger,
    claimProfile: record.claimProfile as ObjectiveClaimProfile,
  }
}

function normalizeBootstrap(raw: Record<string, unknown>): StudyThreadBootstrap {
  return {
    threadId: String(raw.threadId ?? ''),
    threadRevision: typeof raw.threadRevision === 'number' ? raw.threadRevision : 0,
    bundle: raw.bundle as StudyThreadBundle,
  }
}

function normalizeExtras(raw: Record<string, unknown>): StudyThreadEntryExtras {
  const releaseRaw = raw.release
  return {
    threadId: String(raw.threadId ?? ''),
    sourceRecovery: raw.sourceRecovery as StudyThreadSourceRecovery,
    practicePack: raw.practicePack as PracticePackReadResponse,
    practiceQuestions: raw.practiceQuestions as ThreadPracticeQuestionsResponse,
    sourceReading: (raw.sourceReading ?? null) as ReadingResponse | null,
    release: releaseRaw == null ? null : decodeUnitRelease(releaseRaw),
    objective: normalizeObjective(raw.objective),
    threads: (raw.threads ?? { threads: [], nextCursor: null }) as StudyThreadListResponse,
    workspaceSnapshot: (raw.workspaceSnapshot ?? null) as WorkspaceSnapshotResponse | null,
    conversation: (raw.conversation ?? null) as StudyThreadBootstrapConversation | null,
    learningContext: (raw.learningContext ?? {
      status: 'unavailable',
      error: { code: null, message: '' },
    }) as StudyThreadBootstrapLearningContext,
  }
}

function notifyBootstrap(threadId: string, bootstrap: StudyThreadBootstrap): void {
  const listeners = bootstrapListeners.get(threadId)
  if (!listeners) return
  for (const listener of listeners) listener(bootstrap)
}

export function peekStudyThreadBootstrap(
  threadId: string,
  checkpointLimit?: number,
): StudyThreadBootstrap | null {
  const key = bootstrapKey(threadId, checkpointLimit)
  const entry = bootstrapEntries.get(key)
  if (!entry) return null
  const now = Date.now()
  expireEntry(entry, now)
  if (!entry.data) return null
  entry.lastUsedAt = now
  return entry.data
}

/**
 * Reuse a cached bootstrap only while it still describes the thread.
 *
 * Another window can write the same thread, in which case this cache has no way
 * to hear about it: it only ages entries out by wall clock. The revision is the
 * owner's own fact, so a cached answer whose revision disagrees with the one the
 * caller just read is not this thread's first screen any more and is dropped
 * instead of shown.
 */
export function reuseStudyThreadBootstrap(
  threadId: string,
  threadRevision: number,
  checkpointLimit?: number,
): StudyThreadBootstrap | null {
  const cached = peekStudyThreadBootstrap(threadId, checkpointLimit)
  if (!cached) return null
  if (cached.threadRevision === threadRevision && cached.bundle.thread.revision === threadRevision) {
    return cached
  }
  invalidateStudyThreadBootstrap(threadId)
  return null
}

export function subscribeStudyThreadBootstrap(
  threadId: string,
  listener: (bootstrap: StudyThreadBootstrap) => void,
): () => void {
  const listeners = bootstrapListeners.get(threadId) ?? new Set<(bootstrap: StudyThreadBootstrap) => void>()
  listeners.add(listener)
  bootstrapListeners.set(threadId, listeners)
  return () => {
    const current = bootstrapListeners.get(threadId)
    if (!current) return
    current.delete(listener)
    if (current.size === 0) bootstrapListeners.delete(threadId)
  }
}

export function invalidateStudyThreadBootstrap(threadId: string): void {
  threadWriteEpoch += 1
  invalidateEntryExtras(threadId)
  for (const [key, entry] of [...bootstrapEntries]) {
    if (!key.startsWith(`${threadId}|`)) continue
    entry.generation += 1
    entry.data = null
    entry.fetchedAt = 0
    entry.inFlight = null
    bootstrapEntries.delete(key)
  }
}

function invalidateEntryExtras(threadId: string): void {
  dropThreadReadSeeds(threadId)
  for (const [key, entry] of [...extrasEntries]) {
    if (!key.startsWith(`${threadId}|`)) continue
    entry.generation += 1
    entry.data = null
    entry.fetchedAt = 0
    entry.inFlight = null
    extrasEntries.delete(key)
  }
}

export function resetStudyThreadBootstrapForTests(): void {
  bootstrapEntries.clear()
  extrasEntries.clear()
  bootstrapListeners.clear()
}

function afterThreadWrite<T>(threadId: string, promise: Promise<T>): Promise<T> {
  return promise.then((result) => {
    invalidateStudyThreadBootstrap(threadId)
    return result
  })
}

export function getStudyThreadBootstrap(
  threadId: string,
  options: StudyThreadBootstrapOptions = {},
): Promise<StudyThreadBootstrap> {
  if (options.signal?.aborted) return Promise.reject(requestCancelledError())
  const key = bootstrapKey(threadId, options.checkpointLimit)
  const now = Date.now()
  let entry = bootstrapEntries.get(key)
  if (!entry) {
    entry = {
      data: null,
      fetchedAt: 0,
      lastUsedAt: now,
      inFlight: null,
      generation: 0,
    }
    bootstrapEntries.set(key, entry)
  }
  expireEntry(entry, now)
  pruneEntries(bootstrapEntries, now, key)
  if (entry.inFlight) return observeCallerSignal(entry.inFlight, options.signal)
  if (!options.fresh && entry.data) {
    entry.lastUsedAt = now
    return Promise.resolve(entry.data)
  }
  if (options.fresh) {
    invalidateEntryExtras(threadId)
    entry.data = null
    entry.fetchedAt = 0
  }
  const query: Record<string, string> = {}
  if (options.checkpointLimit !== undefined) {
    query.checkpoint_limit = String(options.checkpointLimit)
  }
  const generation = entry.generation
  const inFlight = request<Record<string, unknown>>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/bootstrap`,
    ...(Object.keys(query).length ? { query } : {}),
  })
    .then((raw) => {
      const bootstrap = normalizeBootstrap(raw)
      if (bootstrapEntries.get(key) === entry && entry.generation === generation) {
        const completedAt = Date.now()
        entry.inFlight = null
        entry.data = bootstrap
        entry.fetchedAt = completedAt
        entry.lastUsedAt = completedAt
        pruneEntries(bootstrapEntries, completedAt, key)
        seedExplainerMiss(bootstrap, raw.explainerMiss)
        notifyBootstrap(threadId, bootstrap)
      }
      return bootstrap
    })
    .catch((reason: unknown) => {
      if (bootstrapEntries.get(key) === entry && entry.generation === generation) {
        entry.inFlight = null
      }
      throw reason
    })
  entry.inFlight = inFlight
  entry.lastUsedAt = now
  return observeCallerSignal(inFlight, options.signal)
}

/**
 * The facts that are wanted but not needed for the first screen (#1226).
 *
 * Single-flight per `(thread, threadLimit)`: the thread page and every shell
 * reader that wants a slice share one request, and the request is not tied to any
 * caller's signal so one reader leaving cannot cancel another's answer. A thread
 * write invalidates it together with the bootstrap.
 */
export function getStudyThreadEntryExtras(
  threadId: string,
  options: StudyThreadBootstrapOptions = {},
): Promise<StudyThreadEntryExtras> {
  if (options.signal?.aborted) return Promise.reject(requestCancelledError())
  const threadLimit = options.threadLimit ?? DEFAULT_SHELL_THREAD_LIMIT
  const key = extrasKey(threadId, threadLimit)
  const now = Date.now()
  let entry = extrasEntries.get(key)
  if (!entry) {
    entry = {
      data: null,
      fetchedAt: 0,
      lastUsedAt: now,
      inFlight: null,
      generation: 0,
    }
    extrasEntries.set(key, entry)
  }
  expireEntry(entry, now)
  pruneEntries(extrasEntries, now, key)
  if (entry.inFlight) return observeCallerSignal(entry.inFlight, options.signal)
  if (!options.fresh && entry.data) {
    entry.lastUsedAt = now
    return Promise.resolve(entry.data)
  }
  if (options.fresh) {
    entry.data = null
    entry.fetchedAt = 0
  }
  const generation = entry.generation
  const inFlight = request<Record<string, unknown>>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/entry-extras`,
    query: { thread_limit: String(threadLimit) },
    priority: 'low',
  })
    .then((raw) => {
      const extras = normalizeExtras(raw)
      if (extrasEntries.get(key) === entry && entry.generation === generation) {
        const completedAt = Date.now()
        entry.inFlight = null
        entry.data = extras
        entry.fetchedAt = completedAt
        entry.lastUsedAt = completedAt
        pruneEntries(extrasEntries, completedAt, key)
      }
      return extras
    })
    .catch((reason: unknown) => {
      if (extrasEntries.get(key) === entry && entry.generation === generation) {
        entry.inFlight = null
      }
      throw reason
    })
  entry.inFlight = inFlight
  entry.lastUsedAt = now
  return observeCallerSignal(inFlight, options.signal)
}

export function getStudyThreadBundle(
  threadId: string,
  options: StudyThreadBootstrapOptions = {},
): Promise<StudyThreadBundle> {
  return getStudyThreadBootstrap(threadId, options).then((bootstrap) => bootstrap.bundle)
}

export function getStudyThreadSourceRecovery(
  threadId: string,
  signal?: AbortSignal,
): Promise<StudyThreadSourceRecovery> {
  return request<StudyThreadSourceRecovery>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/source-recovery`,
    signal,
  })
}

export function getConceptCandidates(
  threadId: string,
  signal?: AbortSignal,
): Promise<ConceptCandidateProjection> {
  return request<ConceptCandidateProjection>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/concept-candidates`,
    signal,
  })
}

export function getConceptMapOverlays(
  threadId: string,
  signal?: AbortSignal,
): Promise<ConceptMapOverlays> {
  return request<ConceptMapOverlays>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/concept-map-overlays`,
    signal,
  })
}

export function getLearningWorkspaceProjection(
  threadId: string,
  options: { signal?: AbortSignal } = {},
): Promise<LearningWorkspaceProjection> {
  return request<LearningWorkspaceProjection>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/workspace-projection`,
    signal: options.signal,
  })
}

export function previewConceptCandidates(
  threadId: string,
  input: ConceptCandidatesPreviewInput,
  signal?: AbortSignal,
): Promise<ConceptCandidateProjection> {
  return request<ConceptCandidateProjection>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/concept-candidates/preview`,
    json: input,
    signal,
  })
}

export function updateStudyThread(
  threadId: string,
  input: UpdateStudyThreadInput,
  signal?: AbortSignal,
): Promise<UpdateStudyThreadResult> {
  return afterThreadWrite(threadId, request<UpdateStudyThreadResult>({
    method: 'PATCH',
    path: `/api/study-threads/${encodeURIComponent(threadId)}`,
    json: input,
    signal,
  }))
}

export function appendThreadCheckpoint(
  threadId: string,
  input: AppendCheckpointInput,
  signal?: AbortSignal,
): Promise<AppendCheckpointResult> {
  return afterThreadWrite(threadId, request<AppendCheckpointResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/checkpoints`,
    json: input,
    signal,
  }))
}

export function shelveThreadQuestion(
  threadId: string,
  input: ShelveQuestionInput,
  signal?: AbortSignal,
): Promise<ShelveQuestionResult> {
  return afterThreadWrite(threadId, request<ShelveQuestionResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/questions`,
    json: input,
    signal,
  }))
}

export function returnThreadToMainline(
  threadId: string,
  input: ReturnToMainlineInput,
  signal?: AbortSignal,
): Promise<ReturnToMainlineResult> {
  return afterThreadWrite(threadId, request<ReturnToMainlineResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/return`,
    json: input,
    signal,
  }))
}

export function wrapUpThread(
  threadId: string,
  input: WrapUpThreadInput,
  signal?: AbortSignal,
): Promise<WrapUpThreadResult> {
  return afterThreadWrite(threadId, request<WrapUpThreadResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/wrap-up`,
    json: input,
    signal,
  }))
}

export function startThreadChallenge(
  threadId: string,
  input: StartChallengeInput,
  signal?: AbortSignal,
): Promise<StartChallengeResult> {
  return afterThreadWrite(threadId, request<StartChallengeResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/challenges`,
    json: input,
    signal,
  }))
}

export function listThreadPracticeQuestions(
  threadId: string,
  signal?: AbortSignal,
): Promise<ThreadPracticeQuestionsResponse> {
  return request<ThreadPracticeQuestionsResponse>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/practice-questions`,
    signal,
  })
}

export function submitThreadChallenge(
  threadId: string,
  promptId: string,
  input: SubmitChallengeInput,
  signal?: AbortSignal,
): Promise<SubmitChallengeResult> {
  return afterThreadWrite(threadId, request<SubmitChallengeResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/challenges/${encodeURIComponent(promptId)}/submit`,
    json: input,
    signal,
  }))
}

export function getThreadChallengeSubmission(
  threadId: string,
  promptId: string,
  signal?: AbortSignal,
): Promise<StudyThreadSavedSubmission> {
  return request<StudyThreadSavedSubmission>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/challenges/${encodeURIComponent(promptId)}`,
    signal,
  })
}

/**
 * 题包题型：判断、单选、多选由服务端冻结选项集判定；简答只带固定参考要点，
 * 提交后记为「未自动判定」（`result: 'unknown'`），不进复习排期。
 */
export type PracticePackItemKind =
  | 'true_false'
  | 'single_choice'
  | 'multiple_choice'
  | 'short_answer'

/**
 * 客户端能读到的选项：只有身份与显示文本。
 *
 * 答案不在读侧（#524 F1）：后端提交前只下发 `key`/`label`，`isCorrect` 与
 * 选项级 `explanation` 一律留在服务端。提交后的解析来自提交回执
 * （`SubmitPracticePackItemResult.correctKey` / `correctExplanation`），不要
 * 在这里恢复答案字段。
 */
export interface PracticePackOption {
  key: string
  label: string
}

/**
 * 客户端能读到的题包题目：身份、题型、题干与选项文本。
 *
 * 这里**没有** `noteTakeaway`（#524 F1 复审）：冻结题包里它是答案的散文版
 * （如判断题「两个变量同时变化。」的 takeaway 写的是「两个变量是先后关系。」），
 * 提交前下发等于直接给答案。提交后小结走提交回执
 * `SubmitPracticePackItemResult.noteTakeaway`，不要在这里加回来。
 *
 * 这里也**没有** `cardId`（#577）：一个题项不是一张卡，提交前它没有卡片身份；
 * 作答落在哪个复习目标上由提交回执的 `cardId` 给出，卡片 id 的唯一规则在后端
 * `release_projection_service.practice_card_id`。
 */
export interface PracticePackItem {
  itemId: string
  questionId: string
  kind: PracticePackItemKind
  prompt: string
  options: PracticePackOption[]
  /**
   * 服务端派生的需回看状态（#1075）：读取时基于已落库的非独立暴露观测得出，
   * 未暴露过的题为 `false`/`false`/`null`。旧响应或缓存可能不带这三个字段。
   */
  needsReview?: boolean
  coachRevealed?: boolean
  lastRevealedAt?: string | null
}

export interface PracticePack {
  packId?: string
  /** 题包练的目标：学习单元，或（`unitId` 为 null 时）已密封的能力目标版本。 */
  unitId?: string | null
  objectiveVersionId?: string | null
  hint?: string | null
  items: PracticePackItem[]
}

export interface PracticePackResponse {
  threadId: string
  unitId: string | null
  /** 无资料线程的题包练它密封的能力目标版本；有资料线程为 null。 */
  objectiveVersionId?: string | null
  status: 'ready' | 'missing' | string
  pack: PracticePack | null
  reason?: string
}

export interface PracticePackReadResponse extends PracticePackResponse {
  submissions: Record<string, SubmitPracticePackItemResult>
}

export interface SubmitPracticePackItemInput {
  idempotencyKey: string
  /** 判断/单选的选项键；多选也可以走这里（一个键的数组）。 */
  selectedKey?: string | null
  /** 多选的选项键集合。 */
  selectedKeys?: string[] | null
  /** 简答的作答文本。 */
  text?: string | null
  hintUsed?: boolean
}

export interface SubmitPracticePackItemResult {
  status: 'applied' | 'already_applied' | string
  itemId: string
  questionId: string
  unitId: string | null
  objectiveVersionId?: string | null
  /**
   * 这次作答落在哪张复习卡上。#782 起**可以是 `null`**：无资料线程用自己的讲解做
   * 普通练习时没有 release 目标，回执只说「没有排程」（`review.scheduled === false`），
   * 不发明一张卡。有资料单元或已密封能力目标的题包仍然给出真实卡 id。
   */
  cardId: string | null
  result: 'correct' | 'wrong' | 'unknown' | string
  /** 单选/判断的旧写字面量：单键时等于 `selectedKeys` 里的那一个。 */
  selectedKey: string
  selectedLabel: string
  /**
   * 完整的选择/答案键集合。**可能缺省**：它们是在支持多选时新增的，本次
   * 变更前落库的提交回执只有 `selectedKey`/`correctKey` 两个字符串，读出来
   * 也仍然要能渲染（用 `selectedKeysOf` / `correctKeysOf` 读）。
   */
  selectedKeys?: string[]
  selectedLabels?: string[]
  correctKey: string
  correctLabel: string
  correctKeys?: string[]
  correctLabels?: string[]
  correctExplanation: string
  /**
   * 简答的作答文本；选择题为空字符串。和数组字段一样**可能缺省**（本次变更前
   * 落库的回执没有它），读侧按缺省处理成「不是简答」。
   */
  answerText?: string
  /** 简答的固定参考要点；选择题为空字符串。旧回执缺省。 */
  expectedAnswer?: string
  /** false 表示服务端没有比较这次作答（简答题）。旧回执缺省，视为已判定。 */
  judged?: boolean
  hintUsed: boolean | null
  hintState?: HintStateView
  weaknessItemId?: string | null
  weaknessEvidence?: unknown
  observationId?: string | null
  noteTakeaway?: string | null
  wrongOrHint: boolean
  review?: {
    cardId: string | null
    dueAt?: string | null
    state?: string | null
    scheduled: boolean
  } | null
}

export function getPracticePack(
  threadId: string,
  signal?: AbortSignal,
): Promise<PracticePackReadResponse> {
  return request<PracticePackReadResponse>({
    method: 'GET',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack`,
    signal,
  })
}

export function generatePracticePack(
  threadId: string,
  input: { focusHint?: string; regenerate?: boolean; idempotencyKey?: string } = {},
  signal?: AbortSignal,
): Promise<PracticePackResponse> {
  return afterThreadWrite(threadId, request<PracticePackResponse>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack`,
    json: input,
    // 一次请求后端最多做两次模型调用（每次 120 s），不能吃传输层默认上限：
    // 否则前端先报超时、后端还在出题（#149 R-02）。
    timeoutMs: PRACTICE_PACK_TIMEOUT_MS,
    signal,
  }))
}

/**
 * 回执里本次选了哪些选项键。
 *
 * 新回执带 `selectedKeys`；本次变更前落库的回执只有单个 `selectedKey`，它们
 * 仍是已提交的事实，所以按旧字段读回一个键。
 */
export function selectedKeysOf(result: {
  selectedKeys?: string[]
  selectedKey?: string
}): string[] {
  if (Array.isArray(result.selectedKeys)) return result.selectedKeys
  return result.selectedKey ? [result.selectedKey] : []
}

/** 回执里正确答案的选项键集合；旧回执回退到 `correctKey`。 */
export function correctKeysOf(result: {
  correctKeys?: string[]
  correctKey?: string
}): string[] {
  if (Array.isArray(result.correctKeys)) return result.correctKeys
  return result.correctKey ? [result.correctKey] : []
}

export function submitPracticePackItem(
  threadId: string,
  itemId: string,
  input: SubmitPracticePackItemInput,
  signal?: AbortSignal,
): Promise<SubmitPracticePackItemResult> {
  return afterThreadWrite(threadId, request<SubmitPracticePackItemResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack/items/${encodeURIComponent(itemId)}/submit`,
    json: { ...input, hintUsed: input.hintUsed ?? false },
    signal,
  }))
}

export type SubmitPracticePackRetestVariantInput = SubmitPracticePackItemInput

export interface SubmitPracticePackRetestVariantResult
  extends Omit<SubmitPracticePackItemResult, 'itemId'> {
  threadId?: string
  itemId: string
  sourceItemId: string
  variantId: string
  firstAttempt: boolean
  unaided: boolean
  reviewState: 'cleared_independently' | 'needs_review' | string
  needsReview: boolean
  coachRevealed: boolean
  lastRevealedAt: string | null
  attemptId?: string | null
}

export function submitPracticePackRetestVariant(
  threadId: string,
  itemId: string,
  variantId: string,
  input: SubmitPracticePackRetestVariantInput,
  signal?: AbortSignal,
): Promise<SubmitPracticePackRetestVariantResult> {
  return afterThreadWrite(threadId, request<SubmitPracticePackRetestVariantResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack/items/${encodeURIComponent(itemId)}/retest-variant/${encodeURIComponent(variantId)}/submit`,
    json: { ...input, hintUsed: input.hintUsed ?? false },
    signal,
  }))
}

export type PracticePackCoachRevealResult = {
  status: string
  threadId: string
  itemId: string
  packId: string | null
  observationId: string | null
  tag: string
  tagLabel: string
  independentMastery: boolean
}

export interface PracticePackRetestVariant {
  itemId: string
  questionId: string
  kind: PracticePackItemKind
  prompt: string
  options: PracticePackOption[]
}

export interface PracticePackRetestVariantResult {
  status: 'applied' | 'already_applied' | string
  threadId: string
  sourcePackId: string | null
  sourceItemId: string
  sourceQuestionId: string | null
  variantId: string
  itemId: string
  questionId: string
  generatedAt: string
  idempotencyKey: string
  variant: PracticePackRetestVariant
}

export function requestPracticePackRetestVariant(
  threadId: string,
  itemId: string,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<PracticePackRetestVariantResult> {
  return afterThreadWrite(threadId, request<PracticePackRetestVariantResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack/items/${encodeURIComponent(itemId)}/retest-variant`,
    json: { idempotencyKey },
    timeoutMs: PRACTICE_PACK_TIMEOUT_MS,
    signal,
  }))
}

export type PracticePackHintExposureResult = {
  status: string
  threadId: string
  packId: string | null
  observationId: string | null
  tag: string
  tagLabel: string
  independentMastery: boolean
}

export function recordPracticePackHintExposure(
  threadId: string,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<PracticePackHintExposureResult> {
  return afterThreadWrite(threadId, request<PracticePackHintExposureResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack/hint-exposure`,
    json: { idempotencyKey },
    signal,
  }))
}

export function recordPracticePackCoachReveal(
  threadId: string,
  itemId: string,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<PracticePackCoachRevealResult> {
  return afterThreadWrite(threadId, request<PracticePackCoachRevealResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack/items/${encodeURIComponent(itemId)}/coach-reveal`,
    json: { idempotencyKey },
    signal,
  }))
}

export type AcceptCoachRecommendationInput = {
  expectedThreadRevision: number
}

export type CoachRecommendationTarget =
  | { kind: 'challenge'; challengeId: string; promptId: string }
  | { kind: 'explain_step'; prompt: string }

export type AcceptCoachRecommendationResult = {
  status: 'applied' | 'already_applied'
  threadId: string
  threadRevision: number
  target: CoachRecommendationTarget
}

export function acceptCoachRecommendation(
  threadId: string,
  recommendationId: string,
  input: AcceptCoachRecommendationInput,
  signal?: AbortSignal,
): Promise<AcceptCoachRecommendationResult> {
  return afterThreadWrite(threadId, request<AcceptCoachRecommendationResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/coach-recommendations/${encodeURIComponent(recommendationId)}/accept`,
    json: input,
    signal,
  }))
}

export type StartCoachExplainResult = {
  status: 'applied' | 'already_applied'
  threadId: string
  recommendationId: string
  conversationId: string
  runId: string
}

/**
 * 真正发起「解释这一步」：服务端组装提示词并开一次 run。
 *
 * 它只负责请求发送：回执里的 `status` 说明服务端是否受理，「已发起」这一事实
 * 仍然只由回读投影里的 `explainRunId` 给出（不在这里写本地状态）。
 *
 * `options.context` 携带当前线程的中央工作台快照（#1073），不传则不发送请求体。
 */
export type StartCoachExplainOptions = {
  signal?: AbortSignal
  context?: { centralWorkbench?: CentralWorkbenchState }
}

export function startCoachExplain(
  threadId: string,
  recommendationId: string,
  options: StartCoachExplainOptions = {},
): Promise<StartCoachExplainResult> {
  return request<StartCoachExplainResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/coach-recommendations/${encodeURIComponent(recommendationId)}/explain-run`,
    ...(options.context ? { json: { context: options.context } } : {}),
    ...(options.signal ? { signal: options.signal } : {}),
  })
}

export function requestThreadChallengeFeedback(
  threadId: string,
  promptId: string,
  signal?: AbortSignal,
): Promise<RequestFeedbackResult> {
  return afterThreadWrite(threadId, request<RequestFeedbackResult>({
    method: 'POST',
    path: `/api/study-threads/${encodeURIComponent(threadId)}/challenges/${encodeURIComponent(promptId)}/feedback`,
    signal,
  }))
}

const threadChangeListeners = new Set<() => void>()

export function subscribeStudyThreadsChanged(listener: () => void): () => void {
  threadChangeListeners.add(listener)
  return () => {
    threadChangeListeners.delete(listener)
  }
}

export function notifyStudyThreadsChanged(): void {
  for (const listener of threadChangeListeners) {
    listener()
  }
}
