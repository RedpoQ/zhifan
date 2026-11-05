import { useCallback, useEffect, useState } from 'react'

import { BudgetConflictPanel } from '@/components/goals/BudgetConflictPanel'
import { ExternalLearningForm } from '@/components/goals/ExternalLearningForm'
import { GoalCard } from '@/components/goals/GoalCard'
import { ProgressPanel } from '@/components/goals/ProgressPanel'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  GOAL_KIND_LABELS,
  LIFECYCLE_LABELS,
  TASK_STATUS_LABELS,
  acceptPlan,
  changeGoalLifecycle,
  createGoal,
  createGoalCapability,
  createGoalPhase,
  getBudgetConflicts,
  getGoal,
  getGoalProgress,
  listGoals,
  proposePlan,
  updatePlanTask,
  type BudgetConflictResult,
  type GoalDetail,
  type GoalKind,
  type GoalProgress,
  type GoalSummary,
  type LifecycleStatus,
  type TaskStatus,
} from '@/lib/clients/goals'

/**
 * Minimal goals workspace.
 *
 * It is deliberately not mounted on a route yet (route registration belongs to
 * W0). Three product rules are visible here, not hidden in the layout:
 * - a goal can be created with only a name and a kind;
 * - the short name is shown next to the full name with equal weight;
 * - finishing a plan task never marks the goal complete — the goal keeps its own
 *   lifecycle, and a goal without sealed versions says so instead of pretending.
 */
export function GoalsPage() {
  const [goals, setGoals] = useState<GoalSummary[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<GoalDetail | null>(null)
  const [goalProgress, setGoalProgress] = useState<GoalProgress | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const [name, setName] = useState('')
  const [shortName, setShortName] = useState('')
  const [goalKind, setGoalKind] = useState<GoalKind>('open_learning')
  const [deadline, setDeadline] = useState('')
  const [weeklyBudget, setWeeklyBudget] = useState('')
  const [completionCriteria, setCompletionCriteria] = useState('')

  const [capabilityName, setCapabilityName] = useState('')
  const [phaseName, setPhaseName] = useState('')
  const [planTitle, setPlanTitle] = useState('')
  const [planTasks, setPlanTasks] = useState('')
  const [availableMinutes, setAvailableMinutes] = useState('')
  const [budgetResult, setBudgetResult] = useState<BudgetConflictResult | null>(null)

  const loadGoals = useCallback(async () => {
    const result = await listGoals()
    setGoals(result.goals)
    return result.goals
  }, [])

  const openGoal = useCallback(async (goalId: string) => {
    const loaded = await getGoal(goalId)
    setSelectedId(goalId)
    setDetail(loaded)
    setGoalProgress(await getGoalProgress(goalId))
    return loaded
  }, [])

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const result = await listGoals()
        if (!cancelled) setGoals(result.goals)
      } catch (reason) {
        if (!cancelled) setError(messageOf(reason))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [])

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (reason) {
      setError(messageOf(reason))
    } finally {
      setBusy(false)
    }
  }

  function resetCreateForm() {
    setName('')
    setShortName('')
    setGoalKind('open_learning')
    setDeadline('')
    setWeeklyBudget('')
    setCompletionCriteria('')
  }

  async function submitCreate() {
    await run(async () => {
      const created = await createGoal({
        name,
        goalKind,
        shortName: shortName.trim() ? shortName.trim() : null,
        deadline: deadline.trim() ? deadline.trim() : null,
        weeklyBudgetMinutes: weeklyBudget.trim() ? Number(weeklyBudget) : null,
        completionCriteria: completionCriteria.trim() ? completionCriteria.trim() : null,
      })
      resetCreateForm()
      await loadGoals()
      setSelectedId(created.id)
      setDetail(created)
      setGoalProgress(await getGoalProgress(created.id))
    })
  }

  async function selectGoal(goalId: string) {
    await run(async () => {
      await openGoal(goalId)
    })
  }

  async function changeLifecycle(status: LifecycleStatus) {
    if (!selectedId) return
    await run(async () => {
      await changeGoalLifecycle(selectedId, { status })
      await openGoal(selectedId)
      await loadGoals()
    })
  }

  async function addCapability() {
    if (!selectedId || !capabilityName.trim()) return
    await run(async () => {
      await createGoalCapability(selectedId, { name: capabilityName.trim() })
      setCapabilityName('')
      await openGoal(selectedId)
    })
  }

  async function addPhase() {
    if (!selectedId || !phaseName.trim()) return
    await run(async () => {
      await createGoalPhase(selectedId, { name: phaseName.trim() })
      setPhaseName('')
      await openGoal(selectedId)
    })
  }

  async function submitPlan() {
    if (!selectedId || !planTitle.trim()) return
    const tasks = planTasks
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .map((title) => ({ title }))
    await run(async () => {
      await proposePlan(selectedId, { title: planTitle.trim(), tasks })
      setPlanTitle('')
      setPlanTasks('')
      await openGoal(selectedId)
    })
  }

  async function adoptPlan(revisionId: string) {
    if (!selectedId) return
    await run(async () => {
      await acceptPlan(selectedId, revisionId)
      await openGoal(selectedId)
      await loadGoals()
    })
  }

  async function moveTask(taskId: string, status: TaskStatus) {
    if (!selectedId) return
    await run(async () => {
      await updatePlanTask(selectedId, taskId, { status })
      await openGoal(selectedId)
    })
  }

  async function checkBudget() {
    await run(async () => {
      setBudgetResult(
        await getBudgetConflicts(availableMinutes.trim() ? Number(availableMinutes) : null),
      )
    })
  }

  const proposals = detail?.planRevisions.filter((revision) => revision.status === 'proposal') ?? []
  const goalStatus = detail?.lifecycleStatus

  return (
    <main className="mx-auto min-w-0 max-w-5xl space-y-6 p-6 text-[var(--ink)] [overflow-wrap:anywhere]">
      <header className="space-y-1">
        <h1 className="text-2xl font-bold">目标与计划</h1>
        <p className="text-sm text-[var(--muted-ink)]">
          目标可以没有资料、没有 Objective、没有任务。计划先作为建议保存，采纳后才成为当前版本。
        </p>
      </header>

      {error ? <p role="alert" className="text-[var(--destructive)]">{error}</p> : null}

      <section aria-labelledby="create-goal-heading" className="space-y-3 rounded-xl border p-4">
        <h2 id="create-goal-heading" className="text-lg font-semibold">新建目标</h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-sm">
            <span>名称</span>
            <Input value={name} onChange={(event) => setName(event.target.value)} />
          </label>
          <label className="space-y-1 text-sm">
            <span>简称（可选，等权展示）</span>
            <Input value={shortName} onChange={(event) => setShortName(event.target.value)} />
          </label>
          <label className="space-y-1 text-sm">
            <span>目标类型</span>
            <select
              className="min-h-10 w-full rounded-md border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-sm"
              value={goalKind}
              onChange={(event) => setGoalKind(event.target.value as GoalKind)}
            >
              {Object.entries(GOAL_KIND_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-sm">
            <span>截止日期（可选，YYYY-MM-DD）</span>
            <Input
              value={deadline}
              placeholder="开放学习可以留空"
              onChange={(event) => setDeadline(event.target.value)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span>周预算（分钟，可选）</span>
            <Input
              value={weeklyBudget}
              inputMode="numeric"
              onChange={(event) => setWeeklyBudget(event.target.value)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span>完成标准（可选）</span>
            <Input
              value={completionCriteria}
              onChange={(event) => setCompletionCriteria(event.target.value)}
            />
          </label>
        </div>
        <Button type="button" disabled={busy || !name.trim()} onClick={() => void submitCreate()}>
          保存目标
        </Button>
      </section>

      <section aria-labelledby="goal-list-heading" className="space-y-3">
        <h2 id="goal-list-heading" className="text-lg font-semibold">全部目标</h2>
        {goals.length === 0 ? <p>还没有目标。</p> : null}
        <ul className="space-y-3">
          {goals.map((goal) => (
            <GoalCard
              key={goal.id}
              goal={goal}
              selected={goal.id === selectedId}
              busy={busy}
              onSelect={(goalId) => void selectGoal(goalId)}
              onChangeLifecycle={(goalId, status) => {
                if (goalId === selectedId) {
                  void changeLifecycle(status)
                  return
                }
                void run(async () => {
                  await changeGoalLifecycle(goalId, { status })
                  await loadGoals()
                })
              }}
            />
          ))}
        </ul>
      </section>

      <section aria-labelledby="budget-check-heading" className="space-y-2 rounded-xl border p-4">
        <h2 id="budget-check-heading" className="text-lg font-semibold">
          多目标预算检查
        </h2>
        <div className="flex flex-wrap items-end gap-2">
          <label className="space-y-1 text-sm">
            <span>每周可用时间（分钟，可留空）</span>
            <Input
              aria-label="每周可用时间（分钟）"
              inputMode="numeric"
              value={availableMinutes}
              onChange={(event) => setAvailableMinutes(event.target.value)}
            />
          </label>
          <Button type="button" variant="secondary" disabled={busy} onClick={() => void checkBudget()}>
            检查冲突
          </Button>
        </div>
        {budgetResult ? <BudgetConflictPanel result={budgetResult} /> : null}
      </section>

      {goalProgress && detail ? <ProgressPanel projection={goalProgress} /> : null}

      <ExternalLearningForm
        onSaved={() => {
          if (!selectedId) return
          void run(async () => {
            await openGoal(selectedId)
          })
        }}
      />

      {detail ? (
        <section aria-labelledby="goal-detail-heading" className="space-y-4 rounded-xl border p-4">
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="goal-detail-heading" className="text-lg font-semibold">
              {detail.intent?.name ?? '尚未建立意图版本的目标'}
            </h2>
            {detail.intent?.shortName ? (
              <Badge variant="secondary">{detail.intent.shortName}</Badge>
            ) : null}
            {detail.intent ? (
              <Badge variant="outline">{GOAL_KIND_LABELS[detail.intent.goalKind]}</Badge>
            ) : null}
            <span className="text-sm text-[var(--muted-ink)]">
              {goalStatus === 'unspecified' || !goalStatus
                ? '状态未知'
                : LIFECYCLE_LABELS[goalStatus]}
            </span>
          </div>

          {detail.strictModel.capabilityModel === 'not_established' ? (
            <p className="text-sm text-[var(--muted-ink)]">
              尚未建立严格能力模型：当前没有密封的 Objective 版本，学习和计划仍可进行。
            </p>
          ) : null}

          <div className="space-y-1">
            <h3 className="font-semibold">意图版本（不可变）</h3>
            <ol className="space-y-1 text-sm">
              {detail.intentVersions.map((intent) => (
                <li key={intent.id}>
                  v{intent.versionNo} · 截止 {intent.deadline ?? '未设'} · 周预算{' '}
                  {intent.weeklyBudgetMinutes === null ? '未设' : `${intent.weeklyBudgetMinutes} 分钟`} ·
                  完成标准 {intent.completionCriteria ?? '未设'}
                </li>
              ))}
            </ol>
          </div>

          <div className="space-y-1">
            <h3 className="font-semibold">能力维度</h3>
            {detail.capabilities.length === 0 ? (
              <p className="text-sm text-[var(--muted-ink)]">尚未定义能力维度。</p>
            ) : (
              <ul className="flex flex-wrap gap-2">
                {detail.capabilities.map((capability) => (
                  <li key={capability.id}>
                    <Badge variant="outline">{capability.name}</Badge>
                  </li>
                ))}
              </ul>
            )}
            <div className="flex gap-2">
              <Input
                aria-label="能力维度名称"
                value={capabilityName}
                onChange={(event) => setCapabilityName(event.target.value)}
              />
              <Button
                type="button"
                variant="secondary"
                disabled={busy || !capabilityName.trim()}
                onClick={() => void addCapability()}
              >
                添加能力维度
              </Button>
            </div>
          </div>

          <div className="space-y-1">
            <h3 className="font-semibold">阶段</h3>
            {detail.phases.length === 0 ? (
              <p className="text-sm text-[var(--muted-ink)]">尚未划分阶段。</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {detail.phases.map((phase) => (
                  <li key={phase.id}>
                    {phase.name} · {phase.startOn ?? '未设开始'} → {phase.endOn ?? '未设结束'}
                  </li>
                ))}
              </ul>
            )}
            <div className="flex gap-2">
              <Input
                aria-label="阶段名称"
                value={phaseName}
                onChange={(event) => setPhaseName(event.target.value)}
              />
              <Button
                type="button"
                variant="secondary"
                disabled={busy || !phaseName.trim()}
                onClick={() => void addPhase()}
              >
                添加阶段
              </Button>
            </div>
          </div>

          <div className="space-y-2">
            <h3 className="font-semibold">当前计划</h3>
            {detail.plan ? (
              <>
                <p className="text-sm">
                  第 {detail.plan.revisionNo} 版 · {detail.plan.title}
                </p>
                <ul className="space-y-2">
                  {detail.plan.tasks.map((task) => (
                    <li key={task.id} className="rounded-lg border p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{task.title}</span>
                        <span className="text-sm text-[var(--muted-ink)]">
                          {TASK_STATUS_LABELS[task.status]}
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {task.status === 'todo' || task.status === 'in_progress' ? (
                          <>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busy}
                              onClick={() => void moveTask(task.id, 'in_progress')}
                            >
                              开始
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busy}
                              onClick={() => void moveTask(task.id, 'done')}
                            >
                              完成
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busy}
                              onClick={() => void moveTask(task.id, 'skipped')}
                            >
                              跳过
                            </Button>
                          </>
                        ) : null}
                      </div>
                    </li>
                  ))}
                </ul>
                <p className="text-sm text-[var(--muted-ink)]">
                  完成任务不会改变目标状态，也不构成能力结论。
                </p>
              </>
            ) : (
              <p className="text-sm text-[var(--muted-ink)]">尚无已采纳的计划。</p>
            )}

            <div className="space-y-2 rounded-lg border p-3">
              <label className="block space-y-1 text-sm">
                <span>计划建议标题</span>
                <Input value={planTitle} onChange={(event) => setPlanTitle(event.target.value)} />
              </label>
              <label className="block space-y-1 text-sm">
                <span>任务（每行一个）</span>
                <textarea
                  className="min-h-20 w-full rounded-md border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-sm"
                  value={planTasks}
                  onChange={(event) => setPlanTasks(event.target.value)}
                />
              </label>
              <Button
                type="button"
                variant="secondary"
                disabled={busy || !planTitle.trim()}
                onClick={() => void submitPlan()}
              >
                保存计划建议
              </Button>
            </div>

            {proposals.length > 0 ? (
              <div className="space-y-2">
                <h4 className="font-semibold">待采纳的计划建议</h4>
                <ul className="space-y-2">
                  {proposals.map((proposal) => (
                    <li key={proposal.id} className="flex flex-wrap items-center gap-2">
                      <span>{proposal.title}</span>
                      <Button
                        type="button"
                        disabled={busy}
                        onClick={() => void adoptPlan(proposal.id)}
                      >
                        采纳为当前计划
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        </section>
      ) : null}
    </main>
  )
}

function messageOf(reason: unknown): string {
  return reason instanceof Error ? reason.message : '操作失败'
}
