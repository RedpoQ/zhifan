import { useEffect, useMemo, useState } from 'react'
import { BookOpen, Brain, CircleCheckBig, CircleHelp, CircleX, ListChecks, Loader2, MessageSquare } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { QuestionAnswerCard } from '@/components/workspace/QuestionAnswerCard'
import { generateQuestions, getDocumentById, getLearningUnits, getQuestions, submitAnswer } from '@/lib/api'
import type { AnswerSubmitResponse, DocumentDetailResponse, LearningUnitResponse, QuestionResponse } from '@/lib/api-types'

type JudgmentState = 'idle' | 'submitting' | 'correct' | 'partial' | 'wrong' | 'unknown'

export function StudyWorkbenchPage() {
  const params = useParams()
  const documentId = params.documentId ?? ''

  const [document, setDocument] = useState<DocumentDetailResponse | null>(null)
  const [docLoading, setDocLoading] = useState(!!documentId)
  const [docError, setDocError] = useState<string | null>(
    documentId ? null : '缺少文档 ID，请从资料库进入。',
  )

  const [units, setUnits] = useState<LearningUnitResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [activeUnitId, setActiveUnitId] = useState('')
  const [retryCount, setRetryCount] = useState(0)

  // Load document metadata from backend
  useEffect(() => {
    if (!documentId) return

    let cancelled = false

    async function loadDocument() {
      setDocLoading(true)
      setDocError(null)
      try {
        const doc = await getDocumentById(documentId)
        if (!cancelled) {
          setDocument(doc)
        }
      } catch (err) {
        if (!cancelled) {
          setDocError(err instanceof Error ? err.message : '加载文档信息失败')
        }
      } finally {
        if (!cancelled) {
          setDocLoading(false)
        }
      }
    }

    void loadDocument()

    return () => {
      cancelled = true
    }
  }, [documentId])

  // Question state
  const [question, setQuestion] = useState<QuestionResponse | null>(null)
  const [questionLoading, setQuestionLoading] = useState(false)
  const [questionError, setQuestionError] = useState<string | null>(null)
  const [answerDraft, setAnswerDraft] = useState('')
  const [judgment, setJudgment] = useState<JudgmentState>('idle')
  const [judgmentResult, setJudgmentResult] = useState<AnswerSubmitResponse | null>(null)

  // Load learning units
  useEffect(() => {
    let cancelled = false

    async function loadUnits() {
      setLoading(true)
      setError(null)
      try {
        const data = await getLearningUnits(documentId)
        if (cancelled) return
        setUnits(data.units)
        setActiveUnitId(data.units[0]?.id ?? '')
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '加载学习单元失败')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    void loadUnits()

    return () => {
      cancelled = true
    }
  }, [documentId, retryCount])

  // Load question when active unit changes
  useEffect(() => {
    if (!activeUnitId) return

    let cancelled = false

    async function loadQuestion() {
      setQuestionLoading(true)
      setQuestionError(null)
      setJudgment('idle')
      setJudgmentResult(null)
      setAnswerDraft('')
      try {
        let data = await getQuestions(activeUnitId)
        if (cancelled) return
        if (data.questions.length === 0) {
          const generated = await generateQuestions(activeUnitId)
          if (cancelled) return
          data = { ...data, questions: generated.questions }
        }
        if (!cancelled && data.questions.length > 0) {
          setQuestion(data.questions[0])
        }
      } catch (err) {
        if (!cancelled) {
          setQuestionError(err instanceof Error ? err.message : '加载检查题失败')
        }
      } finally {
        if (!cancelled) {
          setQuestionLoading(false)
        }
      }
    }

    void loadQuestion()

    return () => {
      cancelled = true
    }
  }, [activeUnitId])

  const currentDocument = document?.id === documentId ? document : null
  const currentUnits = useMemo(
    () => units.filter((unit) => unit.documentId === documentId),
    [documentId, units],
  )
  const activeUnit = useMemo(
    () => currentUnits.find((unit) => unit.id === activeUnitId) ?? currentUnits[0],
    [currentUnits, activeUnitId],
  )
  const currentQuestion =
    question && activeUnit && question.learningUnitId === activeUnit.id ? question : null

  async function handleSubmitAnswer() {
    if (!currentQuestion || !answerDraft.trim()) return

    setJudgment('submitting')
    try {
      const result = await submitAnswer(currentQuestion.id, answerDraft.trim())
      setJudgmentResult(result)
      setJudgment(result.result)
    } catch {
      setJudgment('idle')
    }
  }

  // Document loading / error states
  if (docLoading || (documentId && document !== null && document.id !== documentId)) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">
          正在加载文档信息...
        </span>
      </div>
    )
  }

  if (docError || !currentDocument) {
    return (
      <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{docError ?? '文档不存在'}</p>
        <Link
          to="/"
          className="mt-4 inline-block rounded-full border border-[var(--border)] bg-white px-4 py-2 text-sm"
        >
          返回资料库
        </Link>
      </div>
    )
  }

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">
          正在加载学习单元...
        </span>
      </div>
    )
  }

  if (error) {
    return (
      <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{error}</p>
        <button
          type="button"
          className="mt-4 rounded-full border border-[var(--border)] bg-white px-4 py-2 text-sm"
          onClick={() => setRetryCount((c) => c + 1)}
        >
          重试
        </button>
      </div>
    )
  }

  if (currentUnits.length === 0) {
    return (
      <div className="rounded-[28px] border border-[var(--border)] bg-white p-6 text-center">
        <p className="text-sm text-[var(--secondary)]">
          暂无学习单元。请先上传资料并等待分析完成。
        </p>
      </div>
    )
  }

  const judgmentStyles: Record<string, string> = {
    idle: 'hidden',
    submitting: 'hidden',
    correct:
      'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]',
    partial: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]',
    wrong:
      'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]',
    unknown: 'border-[var(--border)] bg-white text-[var(--secondary)]',
  }

  const judgmentLabels: Record<string, string> = {
    idle: '',
    submitting: '',
    correct: '回答正确',
    partial: '部分正确',
    wrong: '回答有误',
    unknown: '未判定',
  }

  const judgmentIcons: Record<string, typeof CircleCheckBig> = {
    idle: CircleHelp,
    submitting: CircleHelp,
    correct: CircleCheckBig,
    partial: CircleHelp,
    wrong: CircleX,
    unknown: CircleHelp,
  }

  const JudgmentIcon = judgmentIcons[judgment]

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <p className="text-sm font-medium text-[var(--primary-dark)]">学习工作台</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">{currentDocument.title}</h1>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          左侧选择学习单元，中间阅读重点与原文依据，右侧完成系统主动检查与作答。
        </p>
      </section>

      <div className="grid gap-6 xl:grid-cols-[280px_minmax(0,1fr)_380px]">
        {/* 左侧：学习单元列表 */}
        <aside className="rounded-[28px] border border-[var(--border)] bg-white p-5 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
          <div className="flex items-center gap-3 border-b border-[var(--border)] pb-4">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
              <ListChecks className="h-5 w-5" />
            </div>
            <div>
              <p className="text-base font-semibold text-[var(--ink)]">学习单元列表</p>
              <p className="text-sm text-[var(--muted)]">共 {currentUnits.length} 个单元</p>
            </div>
          </div>

          <div className="mt-4 space-y-3">
            {currentUnits.map((unit, index) => (
              <button
                key={unit.id}
                type="button"
                onClick={() => setActiveUnitId(unit.id)}
                className={[
                  'w-full rounded-[22px] border px-4 py-4 text-left transition-colors',
                  unit.id === activeUnit?.id
                    ? 'border-[var(--border-green)] bg-[var(--surface-soft)]'
                    : 'border-[var(--border)] bg-white hover:bg-[var(--surface-soft)]/70',
                ].join(' ')}
              >
                <div className="flex items-center justify-between gap-3">
                  <span className="text-sm font-semibold text-[var(--ink)]">{index + 1}</span>
                  <span className="rounded-full border border-[var(--border)] bg-white px-3 py-1 text-xs text-[var(--secondary)]">
                    未开始
                  </span>
                </div>
                <p className="mt-3 text-sm font-medium leading-6 text-[var(--ink)]">
                  {unit.title}
                </p>
                <p className="mt-2 text-xs leading-6 text-[var(--secondary)] line-clamp-2">
                  {unit.summary}
                </p>
              </button>
            ))}
          </div>
        </aside>

        {/* 中间：学习单元内容 */}
        {activeUnit && (
          <section className="space-y-6">
            <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
                  <BookOpen className="h-5 w-5" />
                </div>
                <p className="text-lg font-semibold text-[var(--ink)]">{activeUnit.title}</p>
              </div>
              <p className="mt-5 text-sm leading-7 text-[var(--secondary)]">
                {activeUnit.summary}
              </p>
            </article>

            <div className="grid gap-6 lg:grid-cols-2">
              <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
                <p className="text-base font-semibold text-[var(--ink)]">重点</p>
                <ul className="mt-4 space-y-3 text-sm leading-7 text-[var(--secondary)]">
                  {activeUnit.keyPoints.map((point) => (
                    <li key={point}>• {point}</li>
                  ))}
                </ul>
              </article>

              <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
                <p className="text-base font-semibold text-[var(--ink)]">难点</p>
                <ul className="mt-4 space-y-3 text-sm leading-7 text-[var(--secondary)]">
                  {activeUnit.difficulties.length > 0 ? (
                    activeUnit.difficulties.map((point) => (
                      <li key={point}>• {point}</li>
                    ))
                  ) : (
                    <li className="text-[var(--muted)]">暂无难点</li>
                  )}
                </ul>
              </article>
            </div>

            <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
                  <Brain className="h-5 w-5" />
                </div>
                <p className="text-base font-semibold text-[var(--ink)]">原文依据</p>
              </div>
              <div className="mt-5 space-y-4">
                {activeUnit.sourceRefs.map((source, index) => (
                  <div
                    key={`${source.page}-${index}`}
                    className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5"
                  >
                    <p className="text-sm font-medium text-[var(--primary-dark)]">
                      第 {source.page} 页
                    </p>
                    <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
                      {source.excerpt}
                    </p>
                  </div>
                ))}
              </div>
            </article>
          </section>
        )}

        {/* 右侧：练习区 */}
        <aside className="space-y-6">
          <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
                <Brain className="h-5 w-5" />
              </div>
              <div>
                <p className="text-base font-semibold text-[var(--ink)]">AI 主动检查题</p>
                <p className="text-sm text-[var(--muted)]">
                  {currentQuestion ? currentQuestion.type : questionLoading ? '加载中...' : '暂无题目'}
                </p>
              </div>
            </div>

            {questionLoading && (
              <div className="mt-5 flex items-center justify-center py-6">
                <Loader2 className="h-5 w-5 animate-spin text-[var(--primary)]" />
                <span className="ml-2 text-sm text-[var(--secondary)]">
                  正在加载检查题...
                </span>
              </div>
            )}

            {questionError && !questionLoading && (
              <div className="mt-5 rounded-[22px] border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-5">
                <p className="text-sm text-[var(--error-text)]">{questionError}</p>
              </div>
            )}

            {currentQuestion && !questionLoading && !questionError && (
              <>
                <div className="mt-5 rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5">
                  <p className="text-sm font-medium leading-7 text-[var(--ink)]">
                    {currentQuestion.stem}
                  </p>
                </div>

                <div className="mt-5">
                  <p className="text-sm font-medium text-[var(--ink)]">用户作答</p>
                  <textarea
                    className="mt-3 min-h-32 w-full resize-y rounded-[22px] border border-[var(--border)] bg-white px-4 py-3 text-sm leading-7 text-[var(--ink)] focus:border-[var(--primary)] focus:outline-none"
                    value={answerDraft}
                    onChange={(event) => setAnswerDraft(event.target.value)}
                    placeholder="请在此输入你的答案..."
                  />
                  <button
                    type="button"
                    className="mt-3 w-full rounded-full border border-[var(--primary)] bg-[var(--primary)] px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-[var(--primary-dark)] disabled:opacity-50"
                    onClick={() => void handleSubmitAnswer()}
                    disabled={!answerDraft.trim() || judgment === 'submitting'}
                  >
                    {judgment === 'submitting' ? '判定中...' : '提交答案'}
                  </button>
                </div>
              </>
            )}
          </section>

          {judgment !== 'idle' && judgment !== 'submitting' && judgmentResult && (
            <section
              className={`rounded-[28px] border p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)] ${judgmentStyles[judgment]}`}
            >
              <div className="flex items-center gap-3">
                <JudgmentIcon className="h-5 w-5" />
                <p className="text-base font-semibold">
                  {judgmentLabels[judgment]}
                </p>
              </div>

              {currentQuestion && (
                <div className="mt-5">
                  <p className="text-sm font-medium">标准要点</p>
                  <p className="mt-2 rounded-[18px] bg-white/70 px-4 py-4 text-sm leading-7 text-[var(--ink)]">
                    {currentQuestion.answer}
                  </p>
                </div>
              )}

              {judgmentResult.missingPoints.length > 0 && (
                <div className="mt-5">
                  <p className="text-sm font-medium">遗漏点</p>
                  <ul className="mt-2 space-y-2 text-sm leading-7">
                    {judgmentResult.missingPoints.map((point) => (
                      <li key={point}>• {point}</li>
                    ))}
                  </ul>
                </div>
              )}

              {judgmentResult.errorReason && (
                <div className="mt-5">
                  <p className="text-sm font-medium">错误原因</p>
                  <p className="mt-2 text-sm leading-7">
                    {judgmentResult.errorReason}
                  </p>
                </div>
              )}

              {judgmentResult.weaknessItemId && (
                <p className="mt-4 text-sm font-medium">
                  该错误已进入"未掌握点"，可在未掌握点页面继续复习。
                </p>
              )}
            </section>
          )}

          <div className="rounded-[28px] border border-[var(--border)] bg-white p-4 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <div className="mb-3 flex items-center gap-2 px-2 text-sm font-medium text-[var(--secondary)]">
              <MessageSquare className="h-4 w-4 text-[var(--primary)]" />
              自由问答（辅助入口）
            </div>
            <QuestionAnswerCard
              documentId={documentId}
              title="基于资料追问"
              description="当你需要额外澄清概念时，可以补充追问。"
              placeholder="补充追问当前学习单元的细节"
              submitLabel="辅助提问"
            />
          </div>
        </aside>
      </div>
    </div>
  )
}
