import {
  reviewSelfAssessmentHeading,
  reviewSelfAssessmentLabel,
} from '@/lib/review/review-labels'
import { challengeFacts, type ChallengeSnapshot } from '@/lib/study-thread/challenge-snapshot'

export function ChallengeFactsView({ snapshot }: { snapshot: ChallengeSnapshot }) {
  const facts = challengeFacts(snapshot)
  return (
    <dl className="space-y-2 break-words text-sm text-[var(--ink)]">
      <div>
        <dt className="text-xs font-medium text-[var(--secondary)]">题面</dt>
        <dd className="whitespace-pre-wrap">{facts.prompt}</dd>
      </div>
      <div>
        <dt className="text-xs font-medium text-[var(--secondary)]">你的原答</dt>
        <dd className="whitespace-pre-wrap">{facts.answer}</dd>
      </div>
      <div>
        <dt className="text-xs font-medium text-[var(--secondary)]">提示记录</dt>
        <dd>{facts.hintStatus}</dd>
        {facts.hints.length > 0 && (
          <dd>
            <ul className="list-disc space-y-1 pl-5">
              {facts.hints.map((hint) => <li key={hint.id} className="whitespace-pre-wrap">{hint.body}</li>)}
            </ul>
          </dd>
        )}
      </div>
      <div>
        <dt className="text-xs font-medium text-[var(--secondary)]">正式判定</dt>
        <dd>{facts.judgement}{facts.judgementReason && ` · ${facts.judgementReason}`}</dd>
        {facts.missingPoints.length > 0 && (
          <dd>
            <ul className="list-disc space-y-1 pl-5 text-xs text-[var(--secondary)]">
              {facts.missingPoints.map((point) => <li key={point}>{point}</li>)}
            </ul>
          </dd>
        )}
      </div>
      <div>
        <dt className="text-xs font-medium text-[var(--secondary)]">
          {reviewSelfAssessmentHeading(
            snapshot.submission.response.selfAssessmentSource ??
              snapshot.submission.response.sourceType,
          )}
        </dt>
        <dd data-testid="challenge-facts-self-assessment">
          {snapshot.submission.response.selfAssessment === null
            ? '未记录自评。'
            : reviewSelfAssessmentLabel(
                snapshot.submission.response.selfAssessment,
                snapshot.submission.response.selfAssessmentSource ??
                  snapshot.submission.response.sourceType,
              )}
        </dd>
      </div>
      <div>
        <dt className="text-xs font-medium text-[var(--secondary)]">模型点评（仅供参考，错因推测待确认）</dt>
        <dd className="whitespace-pre-wrap">{facts.feedback ?? '暂无模型点评。'}</dd>
      </div>
    </dl>
  )
}
