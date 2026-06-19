import { useState } from 'react'
import { MessageSquare, Send } from 'lucide-react'

import { askDocumentQuestion } from '@/lib/api'
import { formatSourceRef } from '@/lib/utils'
import type { AnswerCitation, AskDocumentQuestionResponse } from '@/lib/api-types'

type QuestionAnswerCardProps = {
  documentId: string
  onAnswered?: (citations: AnswerCitation[]) => void
  title?: string
  description?: string
  placeholder?: string
  submitLabel?: string
}

type AskStatus = 'idle' | 'asking' | 'answered' | 'error'

export function QuestionAnswerCard({
  documentId,
  onAnswered,
  title = '基于资料追问',
  description = '根据已解析的资料内容提问，回答会尽量附引用依据',
  placeholder = '输入你想问的问题，基于当前资料回答',
  submitLabel = '提交问题',
}: QuestionAnswerCardProps) {
  const [question, setQuestion] = useState('')
  const [askStatus, setAskStatus] = useState<AskStatus>('idle')
  const [answerResult, setAnswerResult] = useState<AskDocumentQuestionResponse | null>(null)
  const [errorMessage, setErrorMessage] = useState('')

  async function handleAsk() {
    const trimmed = question.trim()
    if (!trimmed) return

    setAskStatus('asking')
    setErrorMessage('')

    try {
      const result = await askDocumentQuestion(documentId, trimmed)
      setAnswerResult(result)
      setAskStatus('answered')
      onAnswered?.(result.citations)
    } catch (err) {
      setAskStatus('error')
      setErrorMessage(err instanceof Error ? err.message : '问答请求失败，请稍后重试')
    }
  }

  function handleKeyDown(event: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== 'Enter') return
    if (event.nativeEvent.isComposing) return
    if (event.shiftKey) return
    if (!question.trim()) return
    if (askStatus === 'asking') return
    event.preventDefault()
    void handleAsk()
  }

  const canAsk = question.trim().length > 0 && askStatus !== 'asking'

  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
      <div className="flex items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
          <MessageSquare className="h-5 w-5" />
        </div>
        <p className="text-lg font-semibold text-[var(--ink)]">{title}</p>
      </div>
      <p className="mt-2 text-sm text-[var(--secondary)]">
        {description}
      </p>

      <div className="mt-5">
        <textarea
          className="w-full resize-none rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3 text-sm text-[var(--ink)] placeholder:text-[var(--muted)] focus:border-[var(--primary)] focus:outline-none"
          rows={3}
          placeholder={placeholder}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={askStatus === 'asking'}
        />
        <div className="mt-3 flex justify-end">
          <button
            type="button"
            className="inline-flex items-center gap-2 rounded-full bg-[var(--primary)] px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-[var(--primary-dark)] disabled:cursor-not-allowed disabled:opacity-50"
            disabled={!canAsk}
            onClick={() => void handleAsk()}
          >
            <Send className="h-4 w-4" />
            {askStatus === 'asking' ? '正在回答...' : submitLabel}
          </button>
        </div>
      </div>

      {askStatus === 'error' && errorMessage && (
        <div className="mt-5 rounded-2xl border border-[var(--error-border, #fca5a5)] bg-[var(--error-bg, #fef2f2)] px-5 py-4 text-sm text-[var(--error-text, #b91c1c)]">
          {errorMessage}
        </div>
      )}

      {askStatus === 'answered' && answerResult && (
        <div className="mt-6 space-y-5">
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-4">
            <p className="text-sm font-semibold text-[var(--ink)]">回答</p>
            <p className="mt-2 whitespace-pre-wrap text-sm leading-7 text-[var(--secondary)]">
              {answerResult.answer}
            </p>
            {answerResult.status === 'no_context' && (
              <p className="mt-2 text-xs text-[var(--muted)]">
                资料中未检索到相关内容，以上为系统提示
              </p>
            )}
          </div>

          <div>
            <p className="text-sm font-semibold text-[var(--ink)]">
              {answerResult.citations.length > 0 ? '引用依据' : '不含引用依据'}
            </p>
            {answerResult.citations.length > 0 && (
              <ul className="mt-3 space-y-3">
                {answerResult.citations.map((citation) => (
                  <li
                    key={citation.chunkId}
                    className="rounded-2xl border border-[var(--border)] bg-white px-4 py-3"
                  >
                    <p className="text-xs text-[var(--muted)]">
                      {formatSourceRef({ page: citation.pageNumber, chunkId: citation.chunkId })}
                    </p>
                    <p className="mt-1.5 text-sm leading-6 text-[var(--secondary)]">
                      {citation.quote}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
