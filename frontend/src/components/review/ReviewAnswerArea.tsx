/**
 * 作答区：按题目形状渲染输入控件，不做请求、不做判分。
 *
 * 输入形状与 `lib/review/question-shape.ts` 的 `QuestionShape` 一一对应：
 * 填空/多选渲染空位与勾选项，单选渲染单选组，概念自述与代码实践渲染文本区。
 * 正文里没有可解析的空位/选项时渲染简答文本并说明原因，而不是编造选项。
 *
 * 代码实践**没有**「运行代码」按钮：后端没有代码执行接口，画一个按钮只会造出
 * 「看起来能跑」的假交互。界面上明确写出这一点。
 */

import type { QuestionShape, ReviewAnswerDraft } from '@/lib/review/question-shape'

const FIELD_CLASS =
  'w-full rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm leading-6 text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

type Props = {
  shape: QuestionShape
  draft: ReviewAnswerDraft
  disabled: boolean
  onChange: (next: ReviewAnswerDraft) => void
}

function describeMissingMarks(shape: QuestionShape): string | null {
  if (shape.kind === 'fill' && shape.freeText) {
    return '题目正文没有可解析的空位（___ 或 {{…}}）或多选项（A. …），已按简答作答；这里不会替你补出选项。'
  }
  if (shape.kind === 'single' && shape.freeText) {
    return '题目正文没有至少两个可解析的选项（A. …），已按简答作答；这里不会替你补出选项。'
  }
  return null
}

export function ReviewAnswerArea({ shape, draft, disabled, onChange }: Props) {
  const fallback = describeMissingMarks(shape)

  if (shape.kind === 'explain') {
    return (
      <div className="space-y-2" data-testid="review-answer-explain">
        <label htmlFor="review-explain-input" className="block text-sm font-medium text-[var(--ink)]">
          用你自己的话说明
        </label>
        <textarea
          id="review-explain-input"
          rows={5}
          value={draft.text}
          disabled={disabled}
          onChange={(event) => onChange({ ...draft, text: event.target.value })}
          placeholder="先写结论，再写依据。系统只记录你写下的原文。"
          className={FIELD_CLASS}
        />
        <p className="text-xs text-[var(--secondary)]">
          已输入 {draft.text.trim().length} 字 · 自述是你自己的陈述，不会被当作掌握结论。
        </p>
      </div>
    )
  }

  if (shape.kind === 'code') {
    return (
      <div className="space-y-2" data-testid="review-answer-code">
        <p
          role="note"
          data-testid="review-code-unsupported"
          className="rounded-lg border border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs leading-5 text-[var(--warning-text)]"
        >
          后端没有代码执行接口：本页不能运行代码，也不会替你判定运行结果。请在本机运行后，把代码与结论写进下方作答框。
        </p>
        <label htmlFor="review-code-input" className="block text-sm font-medium text-[var(--ink)]">
          代码与运行结论
        </label>
        <textarea
          id="review-code-input"
          rows={8}
          value={draft.text}
          disabled={disabled}
          spellCheck={false}
          onChange={(event) => onChange({ ...draft, text: event.target.value })}
          placeholder={'# 在这里粘贴你的实现与运行输出\n'}
          className={`${FIELD_CLASS} font-mono text-sm`}
        />
      </div>
    )
  }

  if (shape.kind === 'single') {
    return (
      <div className="space-y-2" data-testid="review-answer-single">
        {shape.freeText ? (
          <>
            <p className="rounded-lg border border-[var(--border)] bg-[var(--state-hover)] px-3 py-2 text-xs leading-5 text-[var(--secondary)]">
              {fallback}
            </p>
            <label htmlFor="review-single-fallback" className="block text-sm font-medium text-[var(--ink)]">
              你的答案
            </label>
            <textarea
              id="review-single-fallback"
              rows={3}
              value={draft.text}
              disabled={disabled}
              onChange={(event) => onChange({ ...draft, text: event.target.value })}
              className={FIELD_CLASS}
            />
          </>
        ) : (
          <fieldset className="space-y-2" disabled={disabled}>
            <legend className="text-sm font-medium text-[var(--ink)]">选出符合题意的一项</legend>
            {shape.choices.map((choice) => (
              <label
                key={choice.key}
                className="flex cursor-pointer items-start gap-2 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] hover:bg-[var(--state-hover)]"
              >
                <input
                  type="radio"
                  name="review-single-choice"
                  value={choice.key}
                  checked={draft.choice === choice.key}
                  disabled={disabled}
                  onChange={() => onChange({ ...draft, choice: choice.key })}
                  className="mt-1"
                  data-testid={`review-option-${choice.key}`}
                />
                <span>
                  <b>{choice.key}.</b> {choice.text}
                </span>
              </label>
            ))}
          </fieldset>
        )}
      </div>
    )
  }

  // 填空与多选
  if (shape.freeText) {
    return (
      <div className="space-y-2" data-testid="review-answer-fill">
        <p className="rounded-lg border border-[var(--border)] bg-[var(--state-hover)] px-3 py-2 text-xs leading-5 text-[var(--secondary)]">
          {fallback}
        </p>
        <label htmlFor="review-fill-fallback" className="block text-sm font-medium text-[var(--ink)]">
          你的答案
        </label>
        <textarea
          id="review-fill-fallback"
          rows={4}
          value={draft.text}
          disabled={disabled}
          onChange={(event) => onChange({ ...draft, text: event.target.value })}
          className={FIELD_CLASS}
        />
      </div>
    )
  }

  return (
    <div className="space-y-3" data-testid="review-answer-fill">
      {shape.blanks > 0 ? (
        <div className="grid gap-2 sm:grid-cols-2">
          {Array.from({ length: shape.blanks }, (_, index) => (
            <label key={index} className="block space-y-1 text-xs text-[var(--secondary)]">
              <span>空位 {index + 1}</span>
              <input
                type="text"
                value={draft.blanks[index] ?? ''}
                disabled={disabled}
                aria-label={`空位 ${index + 1}`}
                data-testid={`review-blank-${index + 1}`}
                onChange={(event) => {
                  const blanks = [...draft.blanks]
                  blanks[index] = event.target.value
                  onChange({ ...draft, blanks })
                }}
                className={FIELD_CLASS}
              />
            </label>
          ))}
        </div>
      ) : null}
      {shape.choices.length > 0 ? (
        <fieldset className="space-y-2" disabled={disabled}>
          <legend className="text-xs font-semibold text-[var(--ink)]">
            多选勾选（可选）：以下哪些做法同样成立？
          </legend>
          {shape.choices.map((choice) => (
            <label
              key={choice.key}
              className="flex cursor-pointer items-start gap-2 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] hover:bg-[var(--state-hover)]"
            >
              <input
                type="checkbox"
                value={choice.key}
                checked={draft.checked.includes(choice.key)}
                disabled={disabled}
                data-testid={`review-check-${choice.key}`}
                onChange={(event) => {
                  const checked = event.target.checked
                    ? [...draft.checked, choice.key]
                    : draft.checked.filter((key) => key !== choice.key)
                  onChange({ ...draft, checked })
                }}
                className="mt-1"
              />
              <span>
                <b>{choice.key}.</b> {choice.text}
              </span>
            </label>
          ))}
        </fieldset>
      ) : null}
    </div>
  )
}
