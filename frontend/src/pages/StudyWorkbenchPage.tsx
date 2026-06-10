import { useMemo, useState } from 'react'
import { BookOpen, Brain, CircleCheckBig, CircleHelp, CircleX, ListChecks, MessageSquare } from 'lucide-react'
import { useParams } from 'react-router-dom'

import { QuestionAnswerCard } from '@/components/workspace/QuestionAnswerCard'
import { getCurrentDocumentFromStorage } from '@/lib/document-session'
import { fallbackDocument, learningUnits, type JudgmentResult } from '@/mock/study'

const masteryStyles = {
  not_started: 'border-[var(--border)] bg-white text-[var(--secondary)]',
  learning: 'border-[var(--border-green)] bg-[var(--success-bg)] text-[var(--primary-dark)]',
  partial: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]',
  mastered: 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]',
}

const judgmentStyles: Record<JudgmentResult, string> = {
  correct: 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]',
  partial: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]',
  wrong: 'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]',
  unknown: 'border-[var(--border)] bg-white text-[var(--secondary)]',
}

export function StudyWorkbenchPage() {
  const params = useParams()
  const storedDocument = getCurrentDocumentFromStorage()
  const document = storedDocument && storedDocument.id === params.documentId ? storedDocument : fallbackDocument
  const [activeUnitId, setActiveUnitId] = useState(learningUnits[0]?.id ?? '')
  const [answerDraft, setAnswerDraft] = useState('内在认知负荷来自内容本身的难度，但我还不确定为什么不能直接删掉难点。')

  const activeUnit = useMemo(
    () => learningUnits.find((unit) => unit.id === activeUnitId) ?? learningUnits[0],
    [activeUnitId],
  )

  const resultIcon = activeUnit.question.judgment.result === 'correct'
    ? CircleCheckBig
    : activeUnit.question.judgment.result === 'unknown'
      ? CircleHelp
      : CircleX
  const ResultIcon = resultIcon

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <p className="text-sm font-medium text-[var(--primary-dark)]">学习工作台</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">{document.title}</h1>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          左侧选择学习单元，中间阅读重点与原文依据，右侧完成系统主动检查、作答与判定反馈。自由问答保留在右侧底部，仅作辅助。
        </p>
      </section>

      <div className="grid gap-6 xl:grid-cols-[280px_minmax(0,1fr)_380px]">
        <aside className="rounded-[28px] border border-[var(--border)] bg-white p-5 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
          <div className="flex items-center gap-3 border-b border-[var(--border)] pb-4">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
              <ListChecks className="h-5 w-5" />
            </div>
            <div>
              <p className="text-base font-semibold text-[var(--ink)]">学习单元列表</p>
              <p className="text-sm text-[var(--muted)]">共 {learningUnits.length} 个单元</p>
            </div>
          </div>

          <div className="mt-4 space-y-3">
            {learningUnits.map((unit, index) => (
              <button
                key={unit.id}
                type="button"
                onClick={() => setActiveUnitId(unit.id)}
                className={[
                  'w-full rounded-[22px] border px-4 py-4 text-left transition-colors',
                  unit.id === activeUnit.id
                    ? 'border-[var(--border-green)] bg-[var(--surface-soft)]'
                    : 'border-[var(--border)] bg-white hover:bg-[var(--surface-soft)]/70',
                ].join(' ')}
              >
                <div className="flex items-center justify-between gap-3">
                  <span className="text-sm font-semibold text-[var(--ink)]">{index + 1}</span>
                  <span className={`rounded-full border px-3 py-1 text-xs ${masteryStyles[unit.mastery]}`}>
                    {unit.mastery === 'not_started'
                      ? '未开始'
                      : unit.mastery === 'learning'
                        ? '学习中'
                        : unit.mastery === 'partial'
                          ? '部分掌握'
                          : '已掌握'}
                  </span>
                </div>
                <p className="mt-3 text-sm font-medium leading-6 text-[var(--ink)]">{unit.title}</p>
                <p className="mt-2 text-xs leading-6 text-[var(--secondary)]">{unit.summary}</p>
              </button>
            ))}
          </div>
        </aside>

        <section className="space-y-6">
          <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
                <BookOpen className="h-5 w-5" />
              </div>
              <div>
                <p className="text-lg font-semibold text-[var(--ink)]">{activeUnit.title}</p>
                <p className="text-sm text-[var(--muted)]">{activeUnit.question.type}</p>
              </div>
            </div>
            <p className="mt-5 text-sm leading-7 text-[var(--secondary)]">{activeUnit.summary}</p>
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
                {activeUnit.difficulties.map((point) => (
                  <li key={point}>• {point}</li>
                ))}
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
              {activeUnit.sourceRefs.map((source) => (
                <div
                  key={source.id}
                  className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5"
                >
                  <p className="text-sm font-medium text-[var(--primary-dark)]">
                    第 {source.page} 页{source.section ? ` · ${source.section}` : ''}
                  </p>
                  <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{source.excerpt}</p>
                </div>
              ))}
            </div>
          </article>
        </section>

        <aside className="space-y-6">
          <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
                <Brain className="h-5 w-5" />
              </div>
              <div>
                <p className="text-base font-semibold text-[var(--ink)]">AI 主动检查题</p>
                <p className="text-sm text-[var(--muted)]">{activeUnit.question.type}</p>
              </div>
            </div>
            <div className="mt-5 rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5">
              <p className="text-sm font-medium leading-7 text-[var(--ink)]">{activeUnit.question.stem}</p>
              <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">{activeUnit.question.prompt}</p>
            </div>

            <div className="mt-5">
              <p className="text-sm font-medium text-[var(--ink)]">用户作答</p>
              <textarea
                className="mt-3 min-h-32 w-full resize-y rounded-[22px] border border-[var(--border)] bg-white px-4 py-3 text-sm leading-7 text-[var(--ink)] focus:border-[var(--primary)] focus:outline-none"
                value={answerDraft}
                onChange={(event) => setAnswerDraft(event.target.value)}
              />
              <p className="mt-2 text-xs leading-6 text-[var(--muted)]">当前为静态判定演示，提交动作不接真实 API。</p>
            </div>
          </section>

          <section className={`rounded-[28px] border p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)] ${judgmentStyles[activeUnit.question.judgment.result]}`}>
            <div className="flex items-center gap-3">
              <ResultIcon className="h-5 w-5" />
              <p className="text-base font-semibold">答案判定反馈</p>
            </div>
            <p className="mt-4 text-sm leading-7">{activeUnit.question.judgment.summary}</p>

            <div className="mt-5">
              <p className="text-sm font-medium">标准要点</p>
              <p className="mt-2 rounded-[18px] bg-white/70 px-4 py-4 text-sm leading-7 text-[var(--ink)]">
                {activeUnit.question.sampleAnswer}
              </p>
            </div>

            <div className="mt-5">
              <p className="text-sm font-medium">遗漏点</p>
              <ul className="mt-2 space-y-2 text-sm leading-7">
                {activeUnit.question.judgment.missingPoints.map((point) => (
                  <li key={point}>• {point}</li>
                ))}
              </ul>
            </div>

            <div className="mt-5">
              <p className="text-sm font-medium">错误原因</p>
              <p className="mt-2 text-sm leading-7">{activeUnit.question.judgment.errorReason}</p>
            </div>

            <div className="mt-5 rounded-[18px] border border-white/70 bg-white/70 px-4 py-4 text-sm leading-7 text-[var(--ink)]">
              {activeUnit.question.judgment.reviewHint}
            </div>

            {activeUnit.question.judgment.weaknessRecorded && (
              <p className="mt-4 text-sm font-medium">该错误已进入“未掌握点”，可在错题页继续复习。</p>
            )}
          </section>

          <div className="rounded-[28px] border border-[var(--border)] bg-white p-4 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <div className="mb-3 flex items-center gap-2 px-2 text-sm font-medium text-[var(--secondary)]">
              <MessageSquare className="h-4 w-4 text-[var(--primary)]" />
              自由问答（辅助入口）
            </div>
            <QuestionAnswerCard
              documentId={document.id}
              title="基于资料追问"
              description="当你需要额外澄清概念时，可以补充追问，但它不替代右侧的主动检查流程。"
              placeholder="补充追问当前学习单元的细节"
              submitLabel="辅助提问"
            />
          </div>
        </aside>
      </div>
    </div>
  )
}
