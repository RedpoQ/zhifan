import type {
  CurrentDocumentResponse,
  QAViewData,
  QaMockResponse,
  QuizResponse,
  SettingsResponse,
  SourceResponse,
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
