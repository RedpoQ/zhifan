import { Badge } from '@/components/ui/badge'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { TASK_STATUS_LABELS, type GoalProgress } from '@/lib/clients/goals'

/**
 * Four progress sections, never one number.
 *
 * The panel deliberately has no total, no ring and no percentage anywhere: a
 * finished task, a reported score and a bounded evidence conclusion are not
 * interchangeable, so they stay in their own boxes (`combinedPercentage` is
 * `null` in the payload and there is nothing to render even if it were not).
 */
export function ProgressPanel({ projection }: { projection: GoalProgress }) {
  const { activityCompletion, taskCompletion, selfReport, evidenceConclusion } = projection.progress
  const done = taskCompletion.byStatus.done ?? 0

  return (
    <section
      aria-labelledby="goal-progress-heading"
      className={`${SURFACE_SECTION} space-y-3 p-4`}
      data-progress-status="ready"
      data-progress-combined="none"
      data-evidence-status={evidenceConclusion.status}
      data-self-report-source={selfReport.sourceType}
      data-self-report-verification={selfReport.verification}
      data-self-report-percentages={selfReport.reportedPercentages.join(',')}
      data-self-report-records={selfReport.records}
      data-task-completion={taskCompletion.tasks > 0 ? `${done}/${taskCompletion.tasks}` : 'none'}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 id="goal-progress-heading" className="font-semibold">
          学习进度（四类分开）
        </h3>
        <Badge variant="outline">不合并成百分比</Badge>
        <Badge variant="secondary">只读投影</Badge>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className={`${SURFACE_BLOCK} p-3`} data-progress-section="activity">
          <h4 className="font-medium">活动完成</h4>
          <p className="text-sm">
            {activityCompletion.activities} 次活动 · 时长记录{' '}
            {activityCompletion.recordedMinutes === null
              ? '未知'
              : `${activityCompletion.recordedMinutes} 分钟`}{' '}
            · 观察 {activityCompletion.observations} 条
          </p>
          <p className="text-sm text-[var(--secondary)]">{activityCompletion.note}</p>
        </div>

        <div className={`${SURFACE_BLOCK} p-3`} data-progress-section="task">
          <h4 className="font-medium">任务完成</h4>
          <p className="text-sm">
            {taskCompletion.planRevisionNo === null
              ? '尚无已采纳计划'
              : `第 ${taskCompletion.planRevisionNo} 版计划`}{' '}
            · 完成 {done}/{taskCompletion.tasks}
            {Object.entries(taskCompletion.byStatus).length > 0 ? (
              <span>
                {' '}
                （
                {Object.entries(taskCompletion.byStatus)
                  .map(
                    ([status, count]) =>
                      `${TASK_STATUS_LABELS[status as keyof typeof TASK_STATUS_LABELS] ?? status} ${count}`,
                  )
                  .join(' · ')}
                ）
              </span>
            ) : null}
          </p>
          <p className="text-sm text-[var(--secondary)]">{taskCompletion.note}</p>
        </div>

        <div className={`${SURFACE_BLOCK} p-3`} data-progress-section="self_report">
          <h4 className="font-medium">自报</h4>
          <p className="text-sm">
            {selfReport.records} 条自报
            {selfReport.reportedPercentages.length > 0
              ? ` · 自报百分比 ${selfReport.reportedPercentages.join('%、')}%`
              : ' · 未提供百分比'}
          </p>
          <div className="mt-1 flex flex-wrap gap-1">
            <Badge variant="outline">user_report</Badge>
            <Badge variant="outline">未验证</Badge>
          </div>
          <p className="text-sm text-[var(--secondary)]">{selfReport.note}</p>
          {selfReport.recentClaims.length > 0 ? (
            <ul className="mt-2 space-y-1 text-sm">
              {selfReport.recentClaims.slice(0, 3).map((claim) => (
                <li key={claim.recordId}>
                  {claim.occurredOn ?? claim.reportedAt} · 自报
                  {claim.accuracyPercent === null ? '未给出百分比' : ` ${claim.accuracyPercent}%`}
                  {claim.topics.length > 0 ? ` · ${claim.topics.join('、')}` : ''}
                </li>
              ))}
            </ul>
          ) : null}
        </div>

        <div className={`${SURFACE_BLOCK} p-3`} data-progress-section="evidence">
          <h4 className="font-medium">证据结论</h4>
          {evidenceConclusion.status === 'not_established' ? (
            <p className="text-sm">尚未建立严格能力模型（证据不足），不等同于能力为零。</p>
          ) : (
            <ul className="space-y-1 text-sm">
              {evidenceConclusion.objectiveProfiles.map((profile) => (
                <li key={profile.objectiveVersionId}>
                  {profile.status === 'unavailable'
                    ? '结论不可用'
                    : `${profile.supported ? '有支持证据' : '暂无支持证据'}${
                        profile.contested ? ' · 存在反证' : ''
                      } · 覆盖 ${profile.coverageStatus ?? 'unknown'}`}
                </li>
              ))}
            </ul>
          )}
          <p className="text-sm text-[var(--secondary)]">{evidenceConclusion.note}</p>
        </div>
      </div>

      {projection.goal.capabilityNames.length > 0 || projection.goal.phaseNames.length > 0 ? (
        <p className="text-sm text-[var(--secondary)]">
          能力维度：{projection.goal.capabilityNames.join('、') || '未定义'} · 阶段：
          {projection.goal.phaseNames.join('、') || '未划分'}
        </p>
      ) : null}
    </section>
  )
}
