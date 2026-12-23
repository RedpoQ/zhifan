import type {
  ActiveReviewTaskStatus,
  AgentActiveProviderResponse,
  AgentCapability,
  AgentProvider,
  AgentProviderConnectionTest,
  AgentProviderDraftProbeRequest,
  AgentProviderListResponse,
  AgentProviderPrice,
  AgentProviderPriceListResponse,
  AgentProviderPriceRequest,
  AgentProviderRequest,
  AgentUsageByModelReport,
  AgentUsageDailyReport,
  ReadingResponse,
  SectionReadingResponse,
  RecallQuestion,
  DueRecallSnapshot,
  LearningRecord,
  LearningHistory,
  SelfAssessment,
  AnswerPayload,
  AnswerSubmitResponse,
  BatchImportResponse,
  DocumentDetailResponse,
  DocumentListResponse,
  GenerateLearningUnitsResponse,
  GenerateQuestionsResponse,
  HideLearningUnitResponse,
  LearningUnitListResponse,
  MergeLearningUnitsResponse,
  NextPracticeQuestionResponse,
  QuestionListResponse,
  ReprocessDocumentResponse,
  ReviewTaskListResponse,
  ReviewTaskResponse,
  ReviewValidationQuestion,
  ReviewValidationResponse,
  TeachingOutlineResponse,
  UnitsPolicyResponse,
  UploadDocumentResponse,
  WeaknessItemListResponse,
} from '@/lib/api-types'
import {
  REPROCESS_NO_CHUNKS_CODE,
  REPROCESS_SOURCE_FILE_MISSING_CODE,
  createApiError,
  createReprocessError,
} from '@/lib/api-errors'
import {
  DOCUMENT_REPROCESS_TIMEOUT_MS,
  LEARNING_UNIT_GENERATION_TIMEOUT_MS,
  QUESTION_GENERATION_TIMEOUT_MS,
} from '@/lib/request-timeouts'
import { notifyModelConfigChanged } from '@/lib/model-config-events'
import { getTransport, type TransportResponse } from '@/lib/transport'

export { API_BASE_URL } from '@/lib/transport'

function isSuccess(status: number) {
  return status >= 200 && status < 300
}

function parseJson<T>(response: TransportResponse): T {
  return JSON.parse(response.text) as T
}

type ErrorBody = {
  detail?: string | { code?: string; message?: string; reason?: string; settingsPath?: string }
  code?: string
  message?: string
}

function readErrorCode(response: TransportResponse): {
  code: string | undefined
  message: string | undefined
  reason: string | undefined
} {
  try {
    const errorBody = JSON.parse(response.text) as ErrorBody | null
    const detail = errorBody?.detail
    if (typeof detail === 'string') {
      return { code: undefined, message: detail, reason: undefined }
    }
    return {
      code: detail?.code ?? errorBody?.code,
      reason: typeof detail?.reason === 'string' ? detail.reason : undefined,
      message:
        typeof detail?.message === 'string'
          ? detail.message
          : typeof errorBody?.message === 'string'
            ? errorBody.message
            : undefined,
    }
  } catch {
    return { code: undefined, message: undefined, reason: undefined }
  }
}

async function fetchJson<T>(path: string, fallbackMessage = '请求失败，请稍后重试'): Promise<T> {
  const response = await getTransport().send({ method: 'GET', path })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(errorInfo.code, errorInfo.message ?? fallbackMessage, errorInfo.reason)
  }

  return parseJson<T>(response)
}

export function getLearningUnitReading(documentId: string, unitId: string): Promise<ReadingResponse> {
  return fetchJson<ReadingResponse>(`/api/documents/${encodeURIComponent(documentId)}/learning-units/${encodeURIComponent(unitId)}/reading`, '读取正文失败')
}

/**
 * 资料结构区间的正文：不需要学习单元，导入后即可读（#387）。
 *
 * 键是按大纲已经显示的那个 `section.key`（标题路径的唯一所有者是 `chunks.section`），
 * 不在客户端重算章节。读取只读：不创建单元、线程或题目，也不调用模型；
 * 旧的学习单元阅读（{@link getLearningUnitReading}）不变。
 */
export function getDocumentSectionReading(
  documentId: string,
  sectionKey: string,
): Promise<SectionReadingResponse> {
  const query = new URLSearchParams({ section: sectionKey })
  return fetchJson<SectionReadingResponse>(
    `/api/documents/${encodeURIComponent(documentId)}/reading?${query.toString()}`,
    '读取正文失败',
  )
}

async function postRecall<T>(path: string, body: object = {}): Promise<T> {
  const response = await getTransport().send({ method: 'POST', path, json: body })
  if (!isSuccess(response.status)) {
    const info = readErrorCode(response)
    throw createApiError(info.code, info.message ?? '学习记录操作失败', info.reason)
  }
  return parseJson<T>(response)
}

export function createRecall(documentId: string, unitId: string) {
  return postRecall<RecallQuestion>(`/api/documents/${encodeURIComponent(documentId)}/learning-units/${encodeURIComponent(unitId)}/recall`)
}
export function createDueRecall({ cardId, expectedReviewDueAt }: DueRecallSnapshot) {
  return postRecall<RecallQuestion>(`/api/review/today/${encodeURIComponent(cardId)}/recall`, { expectedReviewDueAt })
}
export function getRecall(questionId: string) {
  return fetchJson<RecallQuestion>(`/api/recall/questions/${encodeURIComponent(questionId)}`)
}
export function getRecallReview(reviewTaskId: string) {
  return fetchJson<{ reviewTaskId: string; status: ActiveReviewTaskStatus; attemptId: string | null; question: RecallQuestion }>(`/api/recall/reviews/${encodeURIComponent(reviewTaskId)}`)
}
export function submitRecall(questionId: string, answer: string, action: 'answer' | 'skip', idempotencyKey: string, reviewTaskId?: string, dueReview?: DueRecallSnapshot) {
  return postRecall<LearningRecord>(`/api/recall/questions/${encodeURIComponent(questionId)}/answer`, { answer, action, idempotencyKey, reviewTaskId, dueReview })
}
export function getLearningHistory(documentId: string) {
  return fetchJson<LearningHistory>(`/api/documents/${encodeURIComponent(documentId)}/history`)
}
export function getLearningRecord(documentId: string, attemptId: string) {
  return fetchJson<LearningRecord>(`/api/documents/${encodeURIComponent(documentId)}/history/${encodeURIComponent(attemptId)}`)
}
export function saveSelfCheck(documentId: string, attemptId: string, selfAssessment: SelfAssessment, idempotencyKey: string) {
  return postRecall<LearningRecord>(`/api/documents/${encodeURIComponent(documentId)}/history/${encodeURIComponent(attemptId)}/self-check`, { selfAssessment, idempotencyKey })
}
export function startRecallReview(documentId: string, attemptId: string, idempotencyKey: string) {
  return postRecall<{ reviewTaskId: string; question: RecallQuestion }>(`/api/documents/${encodeURIComponent(documentId)}/history/${encodeURIComponent(attemptId)}/review`, { idempotencyKey })
}

export function getDocuments(): Promise<DocumentListResponse> {
  return fetchJson<DocumentListResponse>('/api/documents', '获取最近资料失败')
}

const DOC_DETAIL_ERROR_MESSAGES: Record<string, string> = {
  DOCUMENT_NOT_FOUND: '文档不存在，请重新上传',
}

export async function getDocumentById(
  documentId: string,
): Promise<DocumentDetailResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/documents/${documentId}`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      DOC_DETAIL_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '获取文档信息失败'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<DocumentDetailResponse>(response)
}

const UPLOAD_ERROR_MESSAGES: Record<string, string> = {
  UNSUPPORTED_FILE_TYPE: '支持的格式：PDF / Markdown / PPTX / DOCX',
  FILE_TOO_LARGE: '文件过大，当前最大支持 10MB',
  NO_TEXT_EXTRACTED: '没有提取到文本。当前不支持扫描版 PDF 或图片型 PDF',
  DOCUMENT_PROCESSING_FAILED: '文档处理失败，请更换文件后重试',
}

export async function uploadDocument(
  file: File,
  title?: string,
): Promise<UploadDocumentResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: '/api/documents/upload',
    form: {
      ...(title ? { fields: { title } } : {}),
      file,
    },
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      errorInfo.message ??
      UPLOAD_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      '上传失败，请稍后重试'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<UploadDocumentResponse>(response)
}

// ---------------------------------------------------------------------------
// Batch import: many materials in one request
// ---------------------------------------------------------------------------

const BATCH_IMPORT_ERROR_MESSAGES: Record<string, string> = {
  IMPORT_SOURCE_INVALID: '导入请求的来源不合法，请重试',
  DIRECTORY_NOT_FOUND: '这个目录不存在，请重新选择',
  NO_IMPORTABLE_FILES: '这个目录里没有可导入的 PDF / Markdown / PPTX / DOCX 文件',
  TOO_MANY_FILES: '一次能导入的文件太多，请选择更小的目录',
  BATCH_TOO_LARGE: '一次上传的内容太多，请分批导入',
}

export type BatchImportUpload = {
  fileName: string
  /** Folder-relative label the client shows; it is not the material identity. */
  relativePath?: string | null
  file: File
}

export type BatchImportOptions = {
  /** Whether this request also organizes chapters (owner: teaching organization). */
  organizeUnits?: boolean
  /** Called after each file is read, so the UI can show real, not invented, progress. */
  onProgress?: (prepared: number, total: number) => void
}

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer)
  const chunkSize = 0x8000
  let binary = ''
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...Array.from(bytes.subarray(offset, offset + chunkSize)))
  }
  return btoa(binary)
}

/**
 * 一个请求导入多份资料：每份资料走同一条后端入口，逐份返回结果。
 *
 * 文件夹与多选都经这个函数：浏览器只能给文件内容（base64），所以请求体是
 * 内容列表，而不是本地路径。逐条结果由响应给出，客户端不自己判定成功。
 */
export async function importDocumentsBatch(
  uploads: BatchImportUpload[],
  options?: BatchImportOptions,
): Promise<BatchImportResponse> {
  const files: { fileName: string; relativePath: string | null; contentBase64: string }[] = []
  for (const [index, upload] of uploads.entries()) {
    files.push({
      fileName: upload.fileName,
      relativePath: upload.relativePath ?? null,
      contentBase64: arrayBufferToBase64(await upload.file.arrayBuffer()),
    })
    options?.onProgress?.(index + 1, uploads.length)
  }

  const response = await getTransport().send({
    method: 'POST',
    path: '/api/documents/import-batch',
    json: {
      files,
      ...(options?.organizeUnits === false ? { organizeUnits: false } : {}),
    },
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      errorInfo.message ??
      BATCH_IMPORT_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      '批量导入失败，请稍后重试'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<BatchImportResponse>(response)
}

// ---------------------------------------------------------------------------
// Learning Units API
// ---------------------------------------------------------------------------

const LU_ERROR_MESSAGES: Record<string, string> = {
  DOCUMENT_NOT_FOUND: '文档不存在，请重新上传',
  DOCUMENT_NOT_READY: '文档还未完成解析，请稍后再试',
  [REPROCESS_NO_CHUNKS_CODE]: '文档没有可学习的内容，无法生成学习单元',
  [REPROCESS_SOURCE_FILE_MISSING_CODE]: '原始文件不存在，请重新上传资料',
  REPROCESS_FAILED: '重新解析资料失败，请检查原始文件是否可读',
}

export async function getLearningUnits(
  documentId: string,
): Promise<LearningUnitListResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/documents/${documentId}/learning-units`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '获取学习单元失败'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<LearningUnitListResponse>(response)
}

/**
 * 显式的教学组织动作（Issue #287 P2）。
 *
 * `ranges` 是调用方声明的组织计划（按文档顺序的 chunk id 区间）。省略它表示
 * 「按资料自身的结构组织」。只声明一部分是合法结果：没覆盖的区间会出现在
 * `coverage.unorganizedRanges` 里，不会被拒绝，也不会为了凑覆盖率自动补生成。
 */
export async function generateLearningUnits(
  documentId: string,
  options?: { ranges?: string[][] },
): Promise<GenerateLearningUnitsResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/documents/${documentId}/generate-learning-units`,
    json: options?.ranges ? { ranges: options.ranges } : {},
    timeoutMs: LEARNING_UNIT_GENERATION_TIMEOUT_MS,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '生成学习单元失败'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<GenerateLearningUnitsResponse>(response)
}

/** 当前后端进程采用哪一条教学组织路径（开关的唯读入口）。 */
export async function getUnitsPolicy(): Promise<UnitsPolicyResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: '/api/units-policy',
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      errorInfo.message ?? '读取教学组织开关失败',
    )
  }

  return parseJson<UnitsPolicyResponse>(response)
}

/**
 * 资料自身的结构，以及哪些区间已经被组织。只读：不需要任何章节存在。
 *
 * 这是「有资料但还没有教学分组」时侧栏能显示的大纲来源。
 */
export async function getTeachingOutline(
  documentId: string,
): Promise<TeachingOutlineResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/documents/${documentId}/teaching-outline`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '读取资料结构失败'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<TeachingOutlineResponse>(response)
}

export async function hideLearningUnit(
  unitId: string,
): Promise<HideLearningUnitResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/learning-units/${encodeURIComponent(unitId)}/hide`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '移除章节失败'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<HideLearningUnitResponse>(response)
}

export async function mergeLearningUnits(
  targetUnitId: string,
  sourceUnitId: string,
): Promise<MergeLearningUnitsResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: '/api/learning-units/merge',
    json: { targetUnitId, sourceUnitId },
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '合并章节失败'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<MergeLearningUnitsResponse>(response)
}

export async function reprocessDocument(
  documentId: string,
): Promise<ReprocessDocumentResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/documents/${documentId}/reprocess`,
    timeoutMs: DOCUMENT_REPROCESS_TIMEOUT_MS,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '重新解析资料失败'
    // 这里的失败要靠码值分流下一步（换文件 / 找回原始文件），所以不丢码值。
    throw createReprocessError(errorInfo.code, message)
  }

  return parseJson<ReprocessDocumentResponse>(response)
}

// ---------------------------------------------------------------------------
// Questions API
// ---------------------------------------------------------------------------

const Q_ERROR_MESSAGES: Record<string, string> = {
  LEARNING_UNIT_NOT_FOUND: '学习单元不存在',
}

export async function getQuestions(
  learningUnitId: string,
): Promise<QuestionListResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/learning-units/${learningUnitId}/questions`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      Q_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '获取检查题失败'
    throw createApiError(errorInfo.code, message, errorInfo.reason)
  }

  return parseJson<QuestionListResponse>(response)
}

export async function generateQuestions(
  learningUnitId: string,
): Promise<GenerateQuestionsResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/learning-units/${learningUnitId}/generate-questions`,
    timeoutMs: QUESTION_GENERATION_TIMEOUT_MS,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      Q_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '生成检查题失败'
    throw createApiError(errorInfo.code, message, errorInfo.reason)
  }

  return parseJson<GenerateQuestionsResponse>(response)
}

export async function getNextPracticeQuestion(
  learningUnitId: string,
): Promise<NextPracticeQuestionResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/learning-units/${learningUnitId}/practice/next`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      Q_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '获取下一题失败'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<NextPracticeQuestionResponse>(response)
}

// ---------------------------------------------------------------------------
// Answer API
// ---------------------------------------------------------------------------

const ANSWER_ERROR_MESSAGES: Record<string, string> = {
  QUESTION_NOT_FOUND: '检查题不存在',
  EMPTY_ANSWER: '请输入答案',
  REVIEW_CARD_MISMATCH: '这张到期卡已变化，请返回今日学习台重新打开',
  IDEMPOTENCY_CONFLICT: '同一作答已提交过不同内容，请重新打开这张卡',
}

export async function submitAnswer(
  questionId: string,
  answer: string,
  answerPayload?: AnswerPayload,
  action?: 'skip',
  /**
   * Scopes this submission intent. A retried POST carrying the same key replays
   * the attempt the backend already recorded instead of creating a second one
   * (migration 0014). Optional because callers without a session still work.
   */
  idempotencyKey?: string,
  /** Due-card entry only: the GET snapshot this submission was built from. */
  dueReview?: { cardId: string; dueAt: string },
  hintUsed = false,
): Promise<AnswerSubmitResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/questions/${questionId}/answer`,
    json: {
      answer: answer.trim(),
      ...(answerPayload ? { answerPayload } : {}),
      ...(action ? { action } : {}),
      ...(idempotencyKey ? { idempotencyKey } : {}),
      ...(dueReview
        ? { reviewCardId: dueReview.cardId, expectedReviewDueAt: dueReview.dueAt }
        : {}),
      hintUsed,
    },
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    const message =
      ANSWER_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '提交答案失败'
    throw createApiError(errorInfo.code, message)
  }

  return parseJson<AnswerSubmitResponse>(response)
}

// ---------------------------------------------------------------------------
// Weakness Items API
// ---------------------------------------------------------------------------

export async function getWeaknessItems(
  documentId: string,
): Promise<WeaknessItemListResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/documents/${documentId}/weakness-items`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(errorInfo.code, errorInfo.message ?? '获取未掌握点失败')
  }

  return parseJson<WeaknessItemListResponse>(response)
}

// ---------------------------------------------------------------------------
// Review Tasks API
// ---------------------------------------------------------------------------

const REVIEW_TASK_ERROR_MESSAGES: Record<string, string> = {
  DOCUMENT_NOT_FOUND: '文档不存在，请重新上传',
  REVIEW_TASK_NOT_FOUND: '复习任务不存在，请返回弱点刷新',
  INVALID_REVIEW_TASK_TRANSITION: '当前任务状态已变化，请返回弱点刷新',
  INVALID_REVIEW_TASK_VALIDATION_STATE: '当前任务状态已变化，请返回弱点刷新',
  REVIEW_TASK_ASSOCIATION_BROKEN: '关联的原始题目已损坏，请返回弱点重新处理',
  IDEMPOTENCY_KEY_REUSED: '本次验证请求与已提交内容不一致，请刷新后重试',
  // R1-005 phase 1: the weakness queue is history. The backend answers 409 so
  // the row keeps its meaning; the client explains the freeze instead of
  // pretending the task vanished.
  LEGACY_WEAKNESS_READ_ONLY: '历史弱点任务已只读，请返回弱点',
}

export async function getReviewTasks(
  documentId: string,
): Promise<ReviewTaskListResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/documents/${documentId}/review-tasks`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '获取复习任务失败',
    )
  }

  return parseJson<ReviewTaskListResponse>(response)
}

export async function getReviewTask(reviewTaskId: string): Promise<ReviewTaskResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/review-tasks/${reviewTaskId}`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '获取复习任务详情失败',
    )
  }

  return parseJson<ReviewTaskResponse>(response)
}

async function updateReviewTask(
  reviewTaskId: string,
  action: 'start' | 'complete',
): Promise<ReviewTaskResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/review-tasks/${reviewTaskId}/${action}`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '更新复习任务失败',
    )
  }

  return parseJson<ReviewTaskResponse>(response)
}

export function startReviewTask(reviewTaskId: string): Promise<ReviewTaskResponse> {
  return updateReviewTask(reviewTaskId, 'start')
}

export function completeReviewTask(reviewTaskId: string): Promise<ReviewTaskResponse> {
  return updateReviewTask(reviewTaskId, 'complete')
}

export async function getReviewValidationQuestion(
  reviewTaskId: string,
): Promise<ReviewValidationQuestion> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/review-tasks/${reviewTaskId}/validation-question`,
  })
  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '获取验证题失败',
    )
  }
  return parseJson<ReviewValidationQuestion>(response)
}

export async function submitReviewValidation(
  reviewTaskId: string,
  answer: string,
  answerPayload: AnswerPayload | undefined,
  idempotencyKey: string,
): Promise<ReviewValidationResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/review-tasks/${reviewTaskId}/validate`,
    json: {
      answer: answer.trim(),
      ...(answerPayload ? { answerPayload } : {}),
      idempotencyKey,
    },
  })
  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '提交复习验证失败',
    )
  }
  return parseJson<ReviewValidationResponse>(response)
}

export async function getWeaknessDetail(
  weaknessItemId: string,
): Promise<import('@/lib/api-types').WeaknessItemResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: `/api/weakness-items/${weaknessItemId}`,
  })

  if (!isSuccess(response.status)) {
    const errorInfo = readErrorCode(response)
    throw createApiError(errorInfo.code, errorInfo.message ?? '获取未掌握点详情失败')
  }

  return parseJson<import('@/lib/api-types').WeaknessItemResponse>(response)
}

export function createAiTasks(documentId: string, unitId: string) {
  return postRecall<{ status: 'generated' | 'reused'; questions: RecallQuestion[]; rejectedCount?: number }>(`/api/documents/${encodeURIComponent(documentId)}/learning-units/${encodeURIComponent(unitId)}/ai-tasks`)
}

// ---------------------------------------------------------------------------
// Agent Provider API
// ---------------------------------------------------------------------------

/**
 * Wire codes come from `backend/app/api/agent.py` `_ERROR_STATUS`; the copy is
 * mapped here (not in the component) so one code has one sentence everywhere,
 * same as the upload/review mappings above.
 *
 * A stored provider is configuration, not readiness: `SOURCE_UNAVAILABLE` on a
 * *configuration* endpoint does not happen, but a 503 from `.../test` or the
 * capability endpoint is not a save failure — the settings screen keeps the
 * form usable and says the runtime is missing.
 */
const AGENT_PROVIDER_ERROR_MESSAGES: Record<string, string> = {
  RESOURCE_NOT_FOUND: '这个 Provider 已不存在，请刷新列表',
  REVISION_CONFLICT: '同名 Provider 已存在，请换一个名称',
  MODEL_CAPABILITY_UNSUPPORTED: 'Provider 配置不合法，请检查名称、地址与模型',
  MODEL_NOT_CONFIGURED: '还没有可用的 Agent 运行时',
  SOURCE_UNAVAILABLE: '本地服务缺少 Agent 运行时',
  VALIDATION_FAILED: '输入不完整或格式不正确',
  AUTH_INVALID: 'Provider 拒绝了这组凭据，请检查 API Key',
  PROVIDER_UNAVAILABLE: '连不上 Provider，请检查网络与地址',
}

/**
 * 同一码值下不同动作的文案。`detail.reason` 是可执行的那一半（后端
 * `provider_service.CREDENTIAL_REQUIRES_REENTRY`）：地址变了以后旧密钥不会
 * 被发到新地址，保存会被拒绝，用户要做的动作是重填，而不是「检查配置」。
 */
const AGENT_PROVIDER_REASON_MESSAGES: Record<string, string> = {
  CREDENTIAL_REQUIRES_REENTRY:
    '服务地址已变更：已保存的密钥只对原地址有效，请重新填写 API 密钥后再保存',
}

/**
 * Keeps the frozen domain `code` on the thrown error. Two callers need it: the
 * edit form only shows a sentence, while the models.json import must classify
 * each provider as created / already exists / invalid without matching copy.
 */
export class AgentProviderRequestError extends Error {
  readonly code: string | undefined
  readonly reason: string | undefined

  constructor(code: string | undefined, message: string, reason?: string) {
    super(message)
    this.name = 'AgentProviderRequestError'
    this.code = code
    this.reason = reason
  }
}

async function agentProviderRequest<T>(
  method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  path: string,
  options: { json?: object; query?: Record<string, string> } = {},
): Promise<T> {
  const response = await getTransport().send({
    method,
    path,
    ...(options.json !== undefined ? { json: options.json } : {}),
    ...(options.query !== undefined ? { query: options.query } : {}),
  })

  if (!isSuccess(response.status)) {
    const info = readErrorCode(response)
    throw new AgentProviderRequestError(
      info.code,
      AGENT_PROVIDER_REASON_MESSAGES[info.reason ?? ''] ??
        AGENT_PROVIDER_ERROR_MESSAGES[info.code ?? ''] ??
        info.message ??
        'Provider 配置请求失败',
      info.reason,
    )
  }

  if (response.status === 204 || response.text.trim() === '') {
    return undefined as T
  }

  return parseJson<T>(response)
}

function providerPath(providerId: string) {
  return `/api/agent/providers/${encodeURIComponent(providerId)}`
}

export function listAgentProviders(): Promise<AgentProviderListResponse> {
  return agentProviderRequest<AgentProviderListResponse>('GET', '/api/agent/providers')
}

/**
 * The one entry that changes which provider a run without `profileId` uses.
 *
 * There is deliberately no `isActive` field on a provider: the stored choice is
 * a single fact (`agent_settings.active_provider_id`) reported by the list,
 * capability and this response. Creation only claims it when it is unset and
 * deletion clears it through the foreign key, so the settings screen must not
 * invent a second selection by ordering the list.
 */
export async function setAgentActiveProvider(
  providerId: string,
): Promise<AgentActiveProviderResponse> {
  const result = await agentProviderRequest<AgentActiveProviderResponse>(
    'PUT',
    '/api/agent/active-provider',
    { json: { providerId } },
  )
  notifyModelConfigChanged()
  return result
}

export async function createAgentProvider(request: AgentProviderRequest): Promise<AgentProvider> {
  const result = await agentProviderRequest<AgentProvider>('POST', '/api/agent/providers', {
    json: request,
  })
  notifyModelConfigChanged()
  return result
}

export async function updateAgentProvider(
  providerId: string,
  request: AgentProviderRequest,
): Promise<AgentProvider> {
  const result = await agentProviderRequest<AgentProvider>('PUT', providerPath(providerId), {
    json: request,
  })
  notifyModelConfigChanged()
  return result
}

export async function deleteAgentProvider(providerId: string): Promise<void> {
  await agentProviderRequest<void>('DELETE', providerPath(providerId))
  notifyModelConfigChanged()
}

export function testAgentProvider(
  providerId: string,
  options?: { verifyChat?: boolean },
): Promise<AgentProviderConnectionTest> {
  return agentProviderRequest<AgentProviderConnectionTest>(
    'POST',
    `${providerPath(providerId)}/test`,
    { json: { verifyChat: options?.verifyChat ?? true } },
  )
}

/**
 * Read the model list of a configuration that has not been saved (#413).
 *
 * The settings screen uses this to answer "does this endpoint and key work"
 * before the first save, so a refused key never has to be stored first. It is a
 * read: no provider row, no credential file, and the typed key never comes back.
 */
export function probeAgentProviderDraft(
  request: AgentProviderDraftProbeRequest,
): Promise<AgentProviderConnectionTest> {
  return agentProviderRequest<AgentProviderConnectionTest>(
    'POST',
    '/api/agent/providers/probe',
    { json: request },
  )
}

export function listAgentProviderPrices(
  providerId: string,
): Promise<AgentProviderPriceListResponse> {
  return agentProviderRequest<AgentProviderPriceListResponse>(
    'GET',
    `${providerPath(providerId)}/prices`,
  )
}

export function setAgentProviderPrice(
  providerId: string,
  request: AgentProviderPriceRequest,
): Promise<AgentProviderPrice> {
  return agentProviderRequest<AgentProviderPrice>(
    'PUT',
    `${providerPath(providerId)}/prices`,
    { json: request },
  )
}

export function deleteAgentProviderPrice(providerId: string, modelId: string): Promise<void> {
  // `modelId` travels as a query parameter because a model id may contain `/`.
  return agentProviderRequest<void>('DELETE', `${providerPath(providerId)}/prices`, {
    query: { modelId },
  })
}

export function getAgentUsageDaily(): Promise<AgentUsageDailyReport> {
  return agentProviderRequest<AgentUsageDailyReport>('GET', '/api/agent/usage/daily')
}

export function getAgentUsageByModel(): Promise<AgentUsageByModelReport> {
  return agentProviderRequest<AgentUsageByModelReport>('GET', '/api/agent/usage/by-model')
}

export function getAgentCapability(): Promise<AgentCapability> {
  return agentProviderRequest<AgentCapability>('GET', '/api/agent/capability')
}
