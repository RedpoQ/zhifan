import type {
  ActiveReviewTaskStatus,
  ReadingResponse,
  RecallQuestion,
  LearningRecord,
  LearningHistory,
  SelfAssessment,
  AnswerPayload,
  AnswerSubmitResponse,
  AskDocumentQuestionResponse,
  DocumentDetailResponse,
  DocumentListResponse,
  GenerateLearningUnitsResponse,
  GenerateQuestionsResponse,
  LearningUnitListResponse,
  NextPracticeQuestionResponse,
  QuestionListResponse,
  QAViewData,
  QaMockResponse,
  QuizResponse,
  SettingsResponse,
  SourceResponse,
  ReprocessDocumentResponse,
  ReviewTaskListResponse,
  ReviewTaskResponse,
  ReviewValidationQuestion,
  ReviewValidationResponse,
  UploadDocumentResponse,
  WeaknessItemListResponse,
  WrongQuestionDetailResponse,
  WrongQuestionListItemResponse,
} from '@/lib/api-types'
import { createApiError } from '@/lib/api-errors'

const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8010'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || DEFAULT_API_BASE_URL).replace(/\/+$/, '')

function backendUnreachableMessage() {
  try {
    // Show only the effective origin, never credentials or private path/query/fragment values.
    const url = new URL(API_BASE_URL, window.location.href)
    if (url.protocol === 'http:' || url.protocol === 'https:') {
      return `无法连接本地后端服务，请确认 ${url.origin} 已启动。`
    }
  } catch {
    // Invalid configuration must not be echoed into user-visible errors.
  }
  return '无法连接本地后端服务，请确认后端服务已启动。'
}

const BACKEND_UNREACHABLE_MESSAGE = backendUnreachableMessage()

function isNetworkError(error: unknown) {
  return error instanceof TypeError
}

async function safeFetch(input: string, init?: RequestInit) {
  try {
    return await fetch(input, init)
  } catch (error) {
    if (isNetworkError(error)) {
      throw new Error(BACKEND_UNREACHABLE_MESSAGE, { cause: error })
    }
    throw error
  }
}

async function readErrorCode(response: Response) {
  try {
    const errorBody = await response.json()
    const detail = errorBody?.detail
    if (typeof detail === 'string') {
      return { code: undefined, message: detail }
    }
    return {
      code: detail?.code ?? errorBody?.code,
      message:
        typeof detail?.message === 'string'
          ? detail.message
          : typeof errorBody?.message === 'string'
            ? errorBody.message
            : undefined,
    }
  } catch {
    return { code: undefined, message: undefined }
  }
}

async function fetchJson<T>(path: string, fallbackMessage = '请求失败，请稍后重试'): Promise<T> {
  const response = await safeFetch(`${API_BASE_URL}${path}`)

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    throw createApiError(errorInfo.code, errorInfo.message ?? fallbackMessage)
  }

  return response.json() as Promise<T>
}

export function getLearningUnitReading(documentId: string, unitId: string): Promise<ReadingResponse> {
  return fetchJson<ReadingResponse>(`/api/documents/${encodeURIComponent(documentId)}/learning-units/${encodeURIComponent(unitId)}/reading`, '读取正文失败')
}

async function postRecall<T>(path: string, body: object = {}): Promise<T> {
  const response = await safeFetch(`${API_BASE_URL}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  if (!response.ok) {
    const info = await readErrorCode(response)
    throw createApiError(info.code, info.message ?? '学习记录操作失败')
  }
  return response.json() as Promise<T>
}

export function createRecall(documentId: string, unitId: string) {
  return postRecall<RecallQuestion>(`/api/documents/${encodeURIComponent(documentId)}/learning-units/${encodeURIComponent(unitId)}/recall`)
}
export function getRecall(questionId: string) {
  return fetchJson<RecallQuestion>(`/api/recall/questions/${encodeURIComponent(questionId)}`)
}
export function getRecallReview(reviewTaskId: string) {
  return fetchJson<{ reviewTaskId: string; status: ActiveReviewTaskStatus; attemptId: string | null; question: RecallQuestion }>(`/api/recall/reviews/${encodeURIComponent(reviewTaskId)}`)
}
export function submitRecall(questionId: string, answer: string, action: 'answer' | 'skip', idempotencyKey: string, reviewTaskId?: string) {
  return postRecall<LearningRecord>(`/api/recall/questions/${encodeURIComponent(questionId)}/answer`, { answer, action, idempotencyKey, reviewTaskId })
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
  const response = await safeFetch(
    `${API_BASE_URL}/api/documents/${documentId}`,
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      DOC_DETAIL_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '获取文档信息失败'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<DocumentDetailResponse>
}

export function getSources() {
  return fetchJson<SourceResponse[]>('/api/sources/mock')
}

export function getMockQA() {
  return fetchJson<QaMockResponse>('/api/qa/mock')
}

export function getMockQuiz() {
  return fetchJson<QuizResponse>('/api/quiz/mock')
}

export function getWrongQuestions() {
  return fetchJson<WrongQuestionListItemResponse[]>('/api/wrong-questions/mock')
}

export function getWrongQuestion(id: string) {
  return fetchJson<WrongQuestionDetailResponse>(`/api/wrong-questions/${id}`)
}

export function getSettings() {
  return fetchJson<SettingsResponse>('/api/settings/mock')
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
  const formData = new FormData()
  formData.append('file', file)
  if (title) {
    formData.append('title', title)
  }

  const response = await safeFetch(`${API_BASE_URL}/api/documents/upload`, {
    method: 'POST',
    body: formData,
  })

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      errorInfo.message ??
      UPLOAD_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      '上传失败，请稍后重试'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<UploadDocumentResponse>
}

const ASK_ERROR_MESSAGES: Record<string, string> = {
  INVALID_QUESTION: '请输入问题',
  DOCUMENT_NOT_FOUND: '文档不存在，请重新上传',
  DOCUMENT_NOT_READY: '文档还未完成解析，请稍后再试',
  LLM_NOT_CONFIGURED: '后端还没有配置 DeepSeek API Key，暂时无法生成回答',
  LLM_FAILED: '回答生成失败，请稍后重试',
}

export async function askDocumentQuestion(
  documentId: string,
  question: string,
  topK = 5,
): Promise<AskDocumentQuestionResponse> {
  const response = await safeFetch(`${API_BASE_URL}/api/documents/${documentId}/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question: question.trim(), topK }),
  })

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      ASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '问答请求失败，请稍后重试'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<AskDocumentQuestionResponse>
}

export function mapQaToViewData(qa: QaMockResponse): QAViewData {
  return {
    question: qa.question,
    answerTitle: '知返 AI 解析',
    answerLead: qa.answer,
    answerHighlight: qa.answer,
    answerDetails: [
      '当前为 FastAPI mock API 联调数据，用于验证问答、出处和题目生成入口的前端链路。',
    ],
    citations: qa.citationIds,
  }
}

export { API_BASE_URL }

// ---------------------------------------------------------------------------
// Learning Units API
// ---------------------------------------------------------------------------

const LU_ERROR_MESSAGES: Record<string, string> = {
  DOCUMENT_NOT_FOUND: '文档不存在，请重新上传',
  DOCUMENT_NOT_READY: '文档还未完成解析，请稍后再试',
  NO_CHUNKS: '文档没有可学习的内容，无法生成学习单元',
  SOURCE_FILE_MISSING: '原始文件不存在，请重新上传资料',
  REPROCESS_FAILED: '重新解析资料失败，请检查原始文件是否可读',
}

export async function getLearningUnits(
  documentId: string,
): Promise<LearningUnitListResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/documents/${documentId}/learning-units`,
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '获取学习单元失败'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<LearningUnitListResponse>
}

export async function generateLearningUnits(
  documentId: string,
): Promise<GenerateLearningUnitsResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/documents/${documentId}/generate-learning-units`,
    { method: 'POST' },
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '生成学习单元失败'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<GenerateLearningUnitsResponse>
}

export async function reprocessDocument(
  documentId: string,
): Promise<ReprocessDocumentResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/documents/${documentId}/reprocess`,
    { method: 'POST' },
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      LU_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '重新解析资料失败'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<ReprocessDocumentResponse>
}

// ---------------------------------------------------------------------------
// Questions API
// ---------------------------------------------------------------------------

const Q_ERROR_MESSAGES: Record<string, string> = {
  LEARNING_UNIT_NOT_FOUND: '学习单元不存在',
  NO_KEY_POINTS: '学习单元没有核心要点，无法生成检查题',
}

export async function getQuestions(
  learningUnitId: string,
): Promise<QuestionListResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/learning-units/${learningUnitId}/questions`,
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      Q_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '获取检查题失败'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<QuestionListResponse>
}

export async function generateQuestions(
  learningUnitId: string,
): Promise<GenerateQuestionsResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/learning-units/${learningUnitId}/generate-questions`,
    { method: 'POST' },
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      Q_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '生成检查题失败'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<GenerateQuestionsResponse>
}

export async function getNextPracticeQuestion(
  learningUnitId: string,
): Promise<NextPracticeQuestionResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/learning-units/${learningUnitId}/practice/next`,
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      Q_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '获取下一题失败'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<NextPracticeQuestionResponse>
}

// ---------------------------------------------------------------------------
// Answer API
// ---------------------------------------------------------------------------

const ANSWER_ERROR_MESSAGES: Record<string, string> = {
  QUESTION_NOT_FOUND: '检查题不存在',
  EMPTY_ANSWER: '请输入答案',
}

export async function submitAnswer(
  questionId: string,
  answer: string,
  answerPayload?: AnswerPayload,
  action?: 'skip',
): Promise<AnswerSubmitResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/questions/${questionId}/answer`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        answer: answer.trim(),
        ...(answerPayload ? { answerPayload } : {}),
        ...(action ? { action } : {}),
      }),
    },
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    const message =
      ANSWER_ERROR_MESSAGES[errorInfo.code ?? ''] ??
      errorInfo.message ??
      '提交答案失败'
    throw createApiError(errorInfo.code, message)
  }

  return response.json() as Promise<AnswerSubmitResponse>
}

// ---------------------------------------------------------------------------
// Weakness Items API
// ---------------------------------------------------------------------------

export async function getWeaknessItems(
  documentId: string,
): Promise<WeaknessItemListResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/documents/${documentId}/weakness-items`,
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    throw createApiError(errorInfo.code, errorInfo.message ?? '获取未掌握点失败')
  }

  return response.json() as Promise<WeaknessItemListResponse>
}

// ---------------------------------------------------------------------------
// Review Tasks API
// ---------------------------------------------------------------------------

const REVIEW_TASK_ERROR_MESSAGES: Record<string, string> = {
  DOCUMENT_NOT_FOUND: '文档不存在，请重新上传',
  REVIEW_TASK_NOT_FOUND: '复习任务不存在，请返回队列刷新',
  INVALID_REVIEW_TASK_TRANSITION: '当前任务状态已变化，请返回复习队列刷新',
  INVALID_REVIEW_TASK_VALIDATION_STATE: '当前任务状态已变化，请返回复习队列刷新',
  REVIEW_TASK_ASSOCIATION_BROKEN: '关联的原始题目已损坏，请返回复习队列重新处理',
  IDEMPOTENCY_KEY_REUSED: '本次验证请求与已提交内容不一致，请刷新后重试',
}

export async function getReviewTasks(
  documentId: string,
): Promise<ReviewTaskListResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/documents/${documentId}/review-tasks`,
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '获取复习任务失败',
    )
  }

  return response.json() as Promise<ReviewTaskListResponse>
}

export async function getReviewTask(reviewTaskId: string): Promise<ReviewTaskResponse> {
  const response = await safeFetch(`${API_BASE_URL}/api/review-tasks/${reviewTaskId}`)

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '获取复习任务详情失败',
    )
  }

  return response.json() as Promise<ReviewTaskResponse>
}

async function updateReviewTask(
  reviewTaskId: string,
  action: 'start' | 'complete',
): Promise<ReviewTaskResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/review-tasks/${reviewTaskId}/${action}`,
    { method: 'POST' },
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '更新复习任务失败',
    )
  }

  return response.json() as Promise<ReviewTaskResponse>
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
  const response = await safeFetch(
    `${API_BASE_URL}/api/review-tasks/${reviewTaskId}/validation-question`,
  )
  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '获取验证题失败',
    )
  }
  return response.json() as Promise<ReviewValidationQuestion>
}

export async function submitReviewValidation(
  reviewTaskId: string,
  answer: string,
  answerPayload: AnswerPayload | undefined,
  idempotencyKey: string,
): Promise<ReviewValidationResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/review-tasks/${reviewTaskId}/validate`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        answer: answer.trim(),
        ...(answerPayload ? { answerPayload } : {}),
        idempotencyKey,
      }),
    },
  )
  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    throw createApiError(
      errorInfo.code,
      REVIEW_TASK_ERROR_MESSAGES[errorInfo.code ?? ''] ??
        errorInfo.message ??
        '提交复习验证失败',
    )
  }
  return response.json() as Promise<ReviewValidationResponse>
}

export async function getWeaknessDetail(
  weaknessItemId: string,
): Promise<import('@/lib/api-types').WeaknessItemResponse> {
  const response = await safeFetch(
    `${API_BASE_URL}/api/weakness-items/${weaknessItemId}`,
  )

  if (!response.ok) {
    const errorInfo = await readErrorCode(response)
    throw createApiError(errorInfo.code, errorInfo.message ?? '获取未掌握点详情失败')
  }

  return response.json() as Promise<import('@/lib/api-types').WeaknessItemResponse>
}

export function createAiTasks(documentId: string, unitId: string) {
  return postRecall<{ status: 'generated' | 'reused'; questions: RecallQuestion[]; rejectedCount?: number }>(`/api/documents/${encodeURIComponent(documentId)}/learning-units/${encodeURIComponent(unitId)}/ai-tasks`)
}
