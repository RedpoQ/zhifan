import type {
  AskDocumentQuestionResponse,
  CurrentDocumentResponse,
  QAViewData,
  QaMockResponse,
  QuizResponse,
  SettingsResponse,
  SourceResponse,
  UploadDocumentResponse,
  WrongQuestionDetailResponse,
  WrongQuestionListItemResponse,
} from '@/lib/api-types'

const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8000'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || DEFAULT_API_BASE_URL).replace(/\/+$/, '')

async function fetchJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`)

  if (!response.ok) {
    throw new Error(`Request failed with status ${response.status}`)
  }

  return response.json() as Promise<T>
}

export function getCurrentDocument() {
  return fetchJson<CurrentDocumentResponse>('/api/documents/current')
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
  UNSUPPORTED_FILE_TYPE: '只支持文本型 PDF 文件',
  FILE_TOO_LARGE: '文件过大，当前最大支持 10MB',
  NO_TEXT_EXTRACTED: '没有提取到文本。当前不支持扫描版 PDF 或图片型 PDF',
  DOCUMENT_PROCESSING_FAILED: '文档处理失败，请更换 PDF 后重试',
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

  const response = await fetch(`${API_BASE_URL}/api/documents/upload`, {
    method: 'POST',
    body: formData,
  })

  if (!response.ok) {
    let errorCode: string | undefined
    try {
      const errorBody = await response.json()
      errorCode = errorBody?.detail?.code
    } catch {
      // ignore parse error
    }
    const message = UPLOAD_ERROR_MESSAGES[errorCode ?? ''] ?? '上传失败，请稍后重试'
    throw new Error(message)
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
  const response = await fetch(`${API_BASE_URL}/api/documents/${documentId}/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question: question.trim(), topK }),
  })

  if (!response.ok) {
    let errorCode: string | undefined
    try {
      const errorBody = await response.json()
      errorCode = errorBody?.detail?.code ?? errorBody?.code
    } catch {
      // ignore parse error
    }
    const message = ASK_ERROR_MESSAGES[errorCode ?? ''] ?? '问答请求失败，请稍后重试'
    throw new Error(message)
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
