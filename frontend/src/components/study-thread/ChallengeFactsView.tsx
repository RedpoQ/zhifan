import { AlertTriangle, CheckCircle2, Info, XCircle } from 'lucide-react'

import { Icon } from '@/components/ui/icon'
import { Button } from '@/components/ui/button'
import { MarkdownText } from '@/components/ui/markdown-text'
import {
  REVIEW_SELF_ASSESSMENT_TEXT,
  reviewSelfAssessmentHeading,
  reviewSelfAssessmentLabel,
} from '@/lib/review/review-labels'
import { challengeFacts, type ChallengeSnapshot } from '@/lib/study-thread/challenge-snapshot'

function judgementToneOf(snapshot: ChallengeSnapshot) {
  const judgement = snapshot.submission.formalJudgement
  if (judgement?.source === 'app_judged' && judgement.reason !== 'no_frozen_rubric') {
    if (judgement.result === 'correct') {
      return {
        tone: 'correct',
        icon: CheckCircle2,
        containerClass: 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]',
      }
    }
    if (judgement.result === 'partial') {
      return {
        tone: 'partial',
        icon: AlertTriangle,
        containerClass: 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]',
      }
    }
    if (judgement.result === 'wrong') {
      return {
        tone: 'wrong',
        icon: XCircle,
        containerClass: 'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]',
      }
    }
  }
  return {
    tone: 'unjudged',
    icon: Info,
    containerClass: 'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--ink)]',
  }
}

export function ChallengeFactsView({
  snapshot,
  onStartTransfer,
  transferStarting = false,
}: {
  snapshot: ChallengeSnapshot
  onStartTransfer?: (questionId: string) => void
  transferStarting?: boolean
}) {
  const facts = challengeFacts(snapshot)
  const judgementTone = judgementToneOf(snapshot)
  const correction = facts.correction
  const transfer = correction?.transfer ?? null
  const selfAssessmentSource =
    snapshot.submission.response.selfAssessmentSource ?? snapshot.submission.response.sourceType

  return (
    <dl className="space-y-3 break-words text-sm text-[var(--ink)]">
      <div
        data-testid="challenge-facts-judgement"
        data-tone={judgementTone.tone}
        className={`rounded-control border-l-2 px-3 py-2.5 ${judgementTone.containerClass}`}
      >
        <dt className="text-xs font-medium opacity-80">正式判定</dt>
        <dd className="mt-1 flex items-start gap-2 font-medium">
          <Icon icon={judgementTone.icon} className="mt-0.5 size-4 shrink-0" iconClassName="size-4" />
          <span>
            {facts.judgement}
            {facts.judgementReason && (
              <span className="font-normal opacity-90"> · {facts.judgementReason}</span>
            )}
          </span>
        </dd>
        {facts.missingPoints.length > 0 && (
          <dd className="mt-2 border-t border-current/15 pt-2">
            <p className="text-xs font-medium opacity-85">需要补充的要点</p>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-xs">
              {facts.missingPoints.map((point) => <li key={point}>{point}</li>)}
            </ul>
          </dd>
        )}
      </div>

      <div className="space-y-2.5 rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] p-3">
        <div>
          <dt className="text-xs font-medium text-[var(--secondary)]">题面</dt>
          <dd className="mt-1 whitespace-pre-wrap leading-relaxed text-[var(--ink)]">{facts.prompt}</dd>
        </div>
        <div className="border-t border-[var(--border-soft)] pt-2.5">
          <dt className="text-xs font-medium text-[var(--secondary)]">你的原答</dt>
          <dd className="mt-1 whitespace-pre-wrap leading-relaxed text-[var(--ink)]">{facts.answer}</dd>
        </div>
      </div>

      <div className="grid gap-2.5 sm:grid-cols-2">
        <div className="rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] px-3 py-2.5">
          <dt className="text-xs font-medium text-[var(--secondary)]">提示记录</dt>
          <dd className="mt-1 text-xs leading-relaxed text-[var(--ink)]">{facts.hintStatus}</dd>
          {facts.hints.length > 0 && (
            <dd className="mt-1.5">
              <ul className="list-disc space-y-1 pl-4 text-xs text-[var(--secondary)]">
                {facts.hints.map((hint) => <li key={hint.id} className="whitespace-pre-wrap">{hint.body}</li>)}
              </ul>
            </dd>
          )}
        </div>
        <div className="rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] px-3 py-2.5">
          <dt className="text-xs font-medium text-[var(--secondary)]">
            {reviewSelfAssessmentHeading(selfAssessmentSource)}
          </dt>
          <dd data-testid="challenge-facts-self-assessment" className="mt-1 text-xs leading-relaxed text-[var(--ink)]">
            {snapshot.submission.response.selfAssessment === null
              ? '未记录自评。'
              : selfAssessmentSource === 'user_report'
                ? REVIEW_SELF_ASSESSMENT_TEXT[snapshot.submission.response.selfAssessment]
                : reviewSelfAssessmentLabel(
                    snapshot.submission.response.selfAssessment,
                    selfAssessmentSource,
                  )}
          </dd>
        </div>
      </div>

      {correction ? (
        <div
          data-testid="challenge-correction"
          className="space-y-2 rounded-control border-l-2 border-[var(--brand-border)] bg-[var(--brand-blue-soft)] px-3 py-2.5 text-xs leading-relaxed text-[var(--ink)]"
        >
          <dt className="font-medium">错因与纠正</dt>
          <dd className="space-y-1.5">
            <p data-testid="challenge-correction-cause" className="whitespace-pre-wrap">
              <span className="font-medium">错因：</span>
              {correction.cause}
            </p>
            <p data-testid="challenge-correction-fix" className="whitespace-pre-wrap">
              <span className="font-medium">纠正：</span>
              {correction.correction}
            </p>
            {correction.approach && (
              <p data-testid="challenge-correction-approach" className="whitespace-pre-wrap">
                换一种讲法：{correction.approach}
              </p>
            )}
          </dd>
          {transfer && (
            <dd
              data-testid="challenge-correction-transfer"
              className="space-y-2 border-t border-current/15 pt-2"
            >
              <p className="font-medium">迁移题（同知识点、新情境，作答后自动判定）</p>
              <p
                data-testid="challenge-transfer-prompt"
                className="whitespace-pre-wrap text-sm leading-relaxed"
              >
                {transfer.prompt}
              </p>
              {onStartTransfer && (
                <Button
                  type="button"
                  variant="secondary"
                  className="min-h-8 px-3 text-xs"
                  data-testid="challenge-transfer-start"
                  disabled={transferStarting}
                  onClick={() => onStartTransfer(transfer.questionId)}
                >
                  {transferStarting ? '正在准备迁移题…' : '做这道迁移题'}
                </Button>
              )}
            </dd>
          )}
        </div>
      ) : (
        <div className="rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] px-3 py-2.5">
          <dt className="text-xs font-medium text-[var(--secondary)]">模型点评（仅供参考，错因推测待确认）</dt>
          <dd data-testid="challenge-facts-feedback" className="mt-1 text-xs leading-relaxed text-[var(--secondary)]">
            {facts.feedback ? (
              <MarkdownText
                text={facts.feedback}
                className="space-y-2 break-words text-xs leading-relaxed text-[var(--secondary)]"
              />
            ) : (
              '暂无模型点评。'
            )}
          </dd>
        </div>
      )}
    </dl>
  )
}
