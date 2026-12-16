/**
 * 复习会话里的作答区（#120 / W6-04）。
 *
 * 形状判定与正文拼接都在 `lib/review/question-shape.ts`（纯函数、唯一所有者）：
 * 这里只把已记录的 `interaction` + 题目正文渲染成输入控件，再把草稿交给
 * `composeAnswer`。后端不判分，拼接后的字符串就是这条证据的原文。
 *
 * 边界：
 * - 不新增状态：写入走 `ReviewSessionAdapter.submitAnswer`，会话状态仍只由
 *   `review_session_service` 决定；
 * - 文字作答复用 adapter 的草稿（可随标签恢复）；填空与选项是组件本地状态，
 *   关掉标签就丢——界面自己说明这一点，不假装它们被保存。
 */

import { useState } from 'react'

import { Button } from '@/components/ui/button'
import type { ReviewPrompt, ReviewSelfAssessment } from '@/lib/clients/review'
import { REVIEW_SELF_ASSESSMENT_TEXT } from '@/lib/review/review-labels'
import {
  answerDraftFor,
  composeAnswer,
  questionShapeFor,
  REVIEW_QUESTION_KIND_LABELS,
} from '@/lib/review/question-shape'

export function ReviewAnswerForm({
  prompt,
  draft,
  pending,
  onDraftChange,
  onSubmit,
}: {
  prompt: ReviewPrompt
  draft: string
  pending: boolean
  onDraftChange: (value: string) => void
  onSubmit: (body: string, selfAssessment?: ReviewSelfAssessment) => void
}) {
  const shape = questionShapeFor(prompt.interaction, prompt.body)
  const [answers, setAnswers] = useState(() => answerDraftFor(shape))
  const [reason, setReason] = useState<string | null>(null)
  const [assessment, setAssessment] = useState<ReviewSelfAssessment | ''>('')

  function submit() {
    const composed = composeAnswer(shape, { ...answers, text: draft })
    if (!composed.ok) {
      setReason(composed.reason)
      return
    }
    setReason(null)
    if (assessment === '') onSubmit(composed.body)
    else onSubmit(composed.body, assessment)
  }

  const freeText = 'freeText' in shape ? shape.freeText : false
  const usesTextarea = shape.kind === 'explain' || shape.kind === 'code' || freeText

  return (
    <section className="space-y-2" data-testid="review-answer-form">
      <h2 className="text-sm font-medium">
        作答（{REVIEW_QUESTION_KIND_LABELS[shape.kind]}）
      </h2>

      {shape.kind === 'single' && !shape.freeText ? (
        <ul className="space-y-1 text-sm">
          {shape.choices.map((choice) => (
            <li key={choice.key}>
              <label className="flex items-start gap-2">
                <input
                  type="radio"
                  name={`review-answer-${prompt.id}`}
                  checked={answers.choice === choice.key}
                  onChange={() => setAnswers({ ...answers, choice: choice.key })}
                  data-testid="review-answer-choice"
                />
                <span>
                  {choice.key}. {choice.text}
                </span>
              </label>
            </li>
          ))}
        </ul>
      ) : null}

      {shape.kind === 'fill' && !shape.freeText ? (
        <div className="space-y-1 text-sm">
          {shape.blanks > 0 ? (
            <div className="space-y-1">
              {answers.blanks.map((value, index) => (
                <label key={index} className="flex items-center gap-2">
                  <span className="text-xs text-muted-foreground">填空 {index + 1}</span>
                  <input
                    className="w-full rounded border border-border bg-background p-2 text-sm"
                    value={value}
                    onChange={(event) => {
                      const blanks = [...answers.blanks]
                      blanks[index] = event.target.value
                      setAnswers({ ...answers, blanks })
                    }}
                    data-testid="review-answer-blank"
                  />
                </label>
              ))}
            </div>
          ) : null}
          {shape.choices.length > 0 ? (
            <ul className="space-y-1">
              {shape.choices.map((choice) => (
                <li key={choice.key}>
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={answers.checked.includes(choice.key)}
                      onChange={(event) =>
                        setAnswers({
                          ...answers,
                          checked: event.target.checked
                            ? [...answers.checked, choice.key]
                            : answers.checked.filter((key) => key !== choice.key),
                        })
                      }
                      data-testid="review-answer-checkbox"
                    />
                    <span>
                      {choice.key}. {choice.text}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {usesTextarea ? (
        <label className="block space-y-1 text-sm">
          <span className="font-medium">
            {shape.kind === 'code' ? '代码或运行结论（后端不执行代码）' : '你的回答'}
          </span>
          <textarea
            value={draft}
            onChange={(event) => onDraftChange(event.target.value)}
            rows={4}
            className="w-full rounded border border-border bg-background p-2 text-sm"
            placeholder="写下你记得的内容；保存后这条回答就是这次复习的证据。"
            data-testid="review-answer-input"
          />
        </label>
      ) : null}

      {freeText && shape.kind !== 'explain' && shape.kind !== 'code' ? (
        <p className="text-xs text-muted-foreground" data-testid="review-answer-free-text-reason">
          题目正文里没有可解析的空位或选项，所以这里只收文字答案。
        </p>
      ) : null}

      <fieldset className="space-y-1 text-xs" data-testid="review-answer-self-assessment">
        <legend className="font-medium">自评（可选，只记录你自己的判断）</legend>
        <p className="text-muted-foreground">
          自评与 AI 要点反馈分开保存；它不是客观判定，也不推进复习排期。
        </p>
        <div className="flex flex-wrap gap-3">
          {(Object.keys(REVIEW_SELF_ASSESSMENT_TEXT) as ReviewSelfAssessment[]).map((value) => (
            <label key={value} className="inline-flex items-center gap-1">
              <input
                type="radio"
                name={`review-self-${prompt.id}`}
                value={value}
                checked={assessment === value}
                onChange={() => setAssessment(value)}
                data-testid="review-self-assessment-option"
              />
              {REVIEW_SELF_ASSESSMENT_TEXT[value]}
            </label>
          ))}
        </div>
      </fieldset>

      {reason === null ? null : (
        <p role="alert" className="text-xs text-[var(--error-text)]" data-testid="review-answer-reason">
          {reason}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" onClick={submit} disabled={pending}>
          {pending ? '正在保存…' : '保存这条作答'}
        </Button>
        <span className="text-xs text-muted-foreground">
          {usesTextarea
            ? '回答保存在这个会话里；关闭标签只丢没保存的草稿。'
            : '填空与勾选是本地输入，保存后进入会话记录。'}
        </span>
      </div>
    </section>
  )
}
