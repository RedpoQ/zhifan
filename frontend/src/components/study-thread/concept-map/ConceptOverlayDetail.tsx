import { Link } from 'react-router-dom'

import type { ConceptOverlay, ConceptOverlayNextActivity } from '@/lib/clients/study-threads'
import { studyThreadPath } from '@/lib/routes'
import { verdictLabel } from '@/lib/verdict-labels'
import {
  activityStatusLabel,
  activityTypeLabel,
  hintUsedLabel,
  overlayStateLabel,
} from './concept-map-labels'

function nextActivityPath(threadId: string, next: ConceptOverlayNextActivity): string {
  const params = new URLSearchParams()
  if (next.activityType === 'question' || next.activityType === 'review') {
    params.set('tab', 'challenge')
  } else if (next.activityType === 'explanation' || next.activityType === 'diagram') {
    params.set('tab', 'explainer')
  }
  if (next.objectiveVersionId) {
    params.set('objective', next.objectiveVersionId)
  }
  const query = params.toString()
  return `${studyThreadPath(threadId)}${query ? `?${query}` : ''}`
}

export function ConceptOverlayDetail({
  overlay,
  threadId,
}: {
  overlay: ConceptOverlay
  threadId: string
}) {
  const stateLabel = overlayStateLabel(overlay.state, overlay.stateLabel)
  const next = overlay.nextActivity
  return (
    <section
      aria-label="Concept 覆盖层"
      data-testid="concept-overlay-detail"
      className="space-y-3 border-t border-[var(--border-soft)] pt-3"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-xs font-medium text-[var(--ink)]">学习覆盖层（只读）</h4>
        <span
          data-testid="concept-overlay-state"
          data-overlay-state={overlay.state}
          className="rounded-full border border-[var(--border)] px-2 py-1 text-xs font-medium text-[var(--ink)]"
        >
          {stateLabel}
        </span>
      </header>
      <div className="space-y-1">
        <p data-testid="concept-overlay-state-basis" className="text-xs leading-relaxed text-[var(--secondary)]">
          状态依据：{overlay.stateBasis.basis}
        </p>
        {overlay.stateBasis.facts.length > 0 ? (
          <ul data-testid="concept-overlay-state-facts" className="list-disc space-y-1 pl-4 text-xs text-[var(--secondary)]">
            {overlay.stateBasis.facts.map((fact, index) => (
              <li key={`${fact.fact}-${fact.observationId ?? fact.activityId ?? index}`}>
                {fact.fact}
                {fact.value ? `：${fact.value}` : ''}
                {fact.observationId ? ` · 观察 ${fact.observationId}` : ''}
                {fact.activityId ? ` · Activity ${fact.activityId}` : ''}
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      <div data-testid="concept-overlay-objective" className="space-y-1">
        <h5 className="text-xs font-medium text-[var(--ink)]">Objective 关联</h5>
        <p
          data-testid="concept-overlay-objective-version"
          data-objective-version-id={overlay.objective.objectiveVersionId ?? ''}
          data-objective-match={overlay.objective.match}
          className="text-xs leading-relaxed text-[var(--secondary)]"
        >
          {overlay.objective.objectiveVersionId
            ? `ObjectiveVersion ${overlay.objective.objectiveVersionId}`
            : '当前没有可关联的 ObjectiveVersion'}
        </p>
        <p data-testid="concept-overlay-objective-basis" className="text-xs leading-relaxed text-[var(--secondary)]">
          关联依据：{overlay.objective.basis}
        </p>
        {overlay.objective.match === 'unavailable' ? (
          <p
            data-testid="concept-overlay-objective-unavailable"
            data-objective-match={overlay.objective.match}
            className="text-xs leading-relaxed text-[var(--secondary)]"
          >
            Objective 关联不可用：当前投影没有可关联的 ObjectiveVersion，不表示该 Concept 未对齐。
          </p>
        ) : null}
        {overlay.objective.matchedFields.length > 0 ? (
          <p className="break-all text-xs text-[var(--secondary)]">
            命中字段：{overlay.objective.matchedFields.join('、')}
          </p>
        ) : null}
      </div>

      <div data-testid="concept-overlay-activities" className="space-y-1">
        <h5 className="text-xs font-medium text-[var(--ink)]">相关 Activity</h5>
        {overlay.activities.length === 0 ? (
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            暂无与该 Concept 关联的 Activity。
          </p>
        ) : (
          <ul className="space-y-1">
            {overlay.activities.map((activity) => (
              <li
                key={activity.activityId}
                data-testid="concept-overlay-activity"
                data-activity-id={activity.activityId}
                data-activity-kind={activity.activityKind}
                data-activity-type={activity.activityType}
                data-activity-status={activity.status}
                className="rounded-control border border-[var(--border-soft)] bg-[var(--surface-soft)] p-2 text-xs leading-relaxed text-[var(--secondary)]"
              >
                <p className="font-medium text-[var(--ink)]">
                  {activity.title ?? activityTypeLabel(activity.activityType, activity.activityTypeLabel)}
                </p>
                <p>
                  <span data-testid="concept-overlay-activity-type">
                    {activityTypeLabel(activity.activityType, activity.activityTypeLabel)}
                  </span>
                  {' · '}
                  {activity.activityKind}
                  {' · '}
                  {activityStatusLabel(activity.status)}
                </p>
                {activity.matchBasis.length > 0 ? (
                  <p className="break-all">匹配依据：{activity.matchBasis.join('、')}</p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div data-testid="concept-overlay-evidence" className="space-y-1">
        <h5 className="text-xs font-medium text-[var(--ink)]">近期表现事实（Evidence / 观察）</h5>
        <p data-testid="concept-overlay-evidence-note" className="text-xs text-[var(--secondary)]">
          只显示表现事实，不给出掌握结论。
        </p>
        {overlay.recentEvidence.length === 0 ? (
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            暂无近期观察记录。
          </p>
        ) : (
          <ul className="space-y-1">
            {overlay.recentEvidence.map((fact) => (
              <li
                key={fact.observationId}
                data-testid="concept-overlay-evidence-item"
                data-observation-id={fact.observationId}
                data-hint-used={String(fact.hintUsed)}
                data-result={fact.result ?? ''}
                className="rounded-control border border-[var(--border-soft)] bg-[var(--surface-soft)] p-2 text-xs leading-relaxed text-[var(--secondary)]"
              >
                <p>
                  {fact.occurredAt ?? '时间未知'} · {fact.sourceType} / {fact.method}
                </p>
                <p>
                  {hintUsedLabel(fact.hintUsed)}
                  {fact.result ? (
                    <>
                      {' · '}
                      <span data-testid="concept-overlay-evidence-result">
                        {verdictLabel(fact.result)}（{fact.result}）
                      </span>
                    </>
                  ) : null}
                  {fact.judged === false ? ' · 未判分' : ''}
                </p>
                <p>
                  {fact.resourceRef.kind}:{fact.resourceRef.id}
                  {fact.capabilityConclusion === null ? ' · 不判定掌握' : ''}
                </p>
                {fact.body ? <p className="break-words">{fact.body}</p> : null}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div
        data-testid="concept-overlay-next-activity"
        data-activity-kind={next.activityKind}
        data-activity-type={next.activityType}
        data-objective-version-id={next.objectiveVersionId ?? ''}
        data-objective-aligned={String(next.objectiveAligned)}
        className="space-y-1 rounded-control border border-[var(--border)] bg-[var(--surface-soft)] p-2"
      >
        <h5 className="text-xs font-medium text-[var(--ink)]">下一步 Activity</h5>
        <p className="text-xs leading-relaxed text-[var(--ink)]">
          {next.title} · {activityTypeLabel(next.activityType, next.activityTypeLabel)}
        </p>
        <p data-testid="concept-overlay-next-activity-objective" className="text-xs text-[var(--secondary)]">
          {next.objectiveVersionId
            ? `与当前 Objective ${next.objectiveVersionId} 对齐`
            : '当前没有可对齐的 ObjectiveVersion'}
        </p>
        <Link
          to={nextActivityPath(threadId, next)}
          data-testid="concept-overlay-next-activity-link"
          className="inline-flex min-h-8 items-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--ink)]"
        >
          进入下一步 Activity
        </Link>
      </div>
    </section>
  )
}
