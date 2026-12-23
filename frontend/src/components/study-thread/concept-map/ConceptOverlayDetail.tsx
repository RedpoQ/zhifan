import { Disclosure } from '@/components/ui/collapse'
import { SURFACE_FLAT } from '@/components/ui/surface'
import type { ConceptOverlay } from '@/lib/clients/study-threads'
import { verdictLabel } from '@/lib/verdict-labels'
import {
  activityStatusLabel,
  activityTypeLabel,
  hintUsedLabel,
  overlayStateLabel,
  overlayStateMarker,
  overlayStateTone,
  sourceTypeLabel,
} from './concept-map-labels'

export function ConceptOverlayDetail({
  overlay,
}: {
  overlay: ConceptOverlay
}) {
  const tone = overlayStateTone(overlay.state)
  const stateLabel = overlayStateLabel(overlay.state, overlay.stateLabel)
  const next = overlay.nextActivity

  return (
    <section
      aria-label="学习状态与记录"
      data-testid="concept-overlay-detail"
      className="space-y-3 border-t border-[var(--border-soft)] pt-3"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-xs font-medium text-[var(--ink)]">学习状态</h4>
        <span
          data-testid="concept-overlay-state"
          data-overlay-state={overlay.state}
          className={`concept-map-state-pill concept-map-state-pill--${tone}`}
        >
          <span aria-hidden="true">{overlayStateMarker(overlay.state)}</span>
          <span>{stateLabel}</span>
        </span>
      </header>

      <p
        data-testid="concept-overlay-state-basis"
        className="text-xs leading-relaxed text-[var(--secondary)]"
      >
        {overlay.state === 'unavailable'
          ? '学习状态暂不可用，不表示未掌握。'
          : `${overlay.stateBasis.basis}（不作为掌握结论）`}
      </p>

      {overlay.objective.match === 'unavailable' ? (
        <p
          data-testid="concept-overlay-objective-unavailable"
          data-objective-match={overlay.objective.match}
          className="text-xs leading-relaxed text-[var(--secondary)]"
        >
          学习目标暂不可用：当前没有可关联的学习目标，不表示未对齐。
        </p>
      ) : null}

      <div data-testid="concept-overlay-activities" className="space-y-2">
        <h5 className="text-xs font-medium text-[var(--ink)]">相关学习活动</h5>
        {overlay.activities.length === 0 ? (
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            暂无与该概念关联的学习活动。
          </p>
        ) : (
          <ul className="space-y-2">
            {overlay.activities.map((activity) => (
              <li
                key={activity.activityId}
                data-testid="concept-overlay-activity"
                data-activity-id={activity.activityId}
                data-activity-kind={activity.activityKind}
                data-activity-type={activity.activityType}
                data-activity-status={activity.status}
                className={`${SURFACE_FLAT} px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]`}
              >
                <p className="font-medium text-[var(--ink)]">
                  {activity.title ?? activityTypeLabel(activity.activityType, activity.activityTypeLabel)}
                </p>
                <p>
                  <span data-testid="concept-overlay-activity-type">
                    {activityTypeLabel(activity.activityType, activity.activityTypeLabel)}
                  </span>
                  {' · '}
                  {activityStatusLabel(activity.status)}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div data-testid="concept-overlay-evidence" className="space-y-2">
        <div className="space-y-1">
          <h5 className="text-xs font-medium text-[var(--ink)]">近期学习记录</h5>
          <p data-testid="concept-overlay-evidence-note" className="text-xs text-[var(--secondary)]">
            只记录学习事实，不给出掌握结论。
          </p>
        </div>
        {overlay.recentEvidence.length === 0 ? (
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            暂无近期学习记录。
          </p>
        ) : (
          <ul className="space-y-2">
            {overlay.recentEvidence.map((fact) => (
              <li
                key={fact.observationId}
                data-testid="concept-overlay-evidence-item"
                data-observation-id={fact.observationId}
                data-hint-used={String(fact.hintUsed)}
                data-result={fact.result ?? ''}
                className={`${SURFACE_FLAT} space-y-1 border-l-2 border-[var(--secondary)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]`}
              >
                <p className="font-medium text-[var(--ink)]">
                  {hintUsedLabel(fact.hintUsed)}
                  {fact.result ? (
                    <>
                      {' · '}
                      <span data-testid="concept-overlay-evidence-result">
                        {verdictLabel(fact.result)}
                      </span>
                    </>
                  ) : null}
                  {fact.judged === false ? ' · 未判分' : ''}
                </p>
                <p>
                  {sourceTypeLabel(fact.sourceType)}
                  {fact.occurredAt ? ` · ${fact.occurredAt.slice(0, 10)}` : ''}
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
        className={`${SURFACE_FLAT} space-y-1 px-3 py-2 text-xs text-[var(--secondary)]`}
      >
        <p className="font-medium text-[var(--ink)]">
          建议下一步：{next.title} · {activityTypeLabel(next.activityType, next.activityTypeLabel)}
        </p>
        <p data-testid="concept-overlay-next-activity-objective">
          {next.objectiveAligned ? '已与当前学习目标对齐' : '暂未关联明确学习目标'}
        </p>
      </div>

      <Disclosure
        title="查看学习记录技术详情"
        data-testid="concept-overlay-tech-details"
        summaryClassName="text-xs text-[var(--secondary)]"
        contentClassName="pt-2 space-y-2 break-all text-xs text-[var(--secondary)]"
      >
        <p data-testid="concept-overlay-objective-version" data-objective-version-id={overlay.objective.objectiveVersionId ?? ''} data-objective-match={overlay.objective.match}>
          目标版本 ID：{overlay.objective.objectiveVersionId ?? '无'}（match: {overlay.objective.match}）
        </p>
        <p data-testid="concept-overlay-objective-basis">目标关联依据：{overlay.objective.basis}</p>
        {overlay.objective.matchedFields.length > 0 ? (
          <p>命中字段：{overlay.objective.matchedFields.join('、')}</p>
        ) : null}
        {overlay.stateBasis.facts.length > 0 ? (
          <ul data-testid="concept-overlay-state-facts" className="list-disc space-y-1 pl-4">
            {overlay.stateBasis.facts.map((fact, index) => (
              <li key={`${fact.fact}-${fact.observationId ?? fact.activityId ?? index}`}>
                {fact.fact}
                {fact.value ? `：${fact.value}` : ''}
                {fact.observationId ? ` · 观察 ${fact.observationId}` : ''}
                {fact.activityId ? ` · 活动 ${fact.activityId}` : ''}
              </li>
            ))}
          </ul>
        ) : null}
        {overlay.recentEvidence.map((fact) => (
          <p key={`tech-${fact.observationId}`}>
            {fact.observationId} · {fact.sourceType}/{fact.method} · {fact.resourceRef.kind}:{fact.resourceRef.id}
            {fact.result ? ` · ${fact.result}` : ''}
          </p>
        ))}
      </Disclosure>
    </section>
  )
}
