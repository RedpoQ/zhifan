import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowRight, Clock, Cpu, Loader2, RefreshCw } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { PageHeader } from '@/components/ui/page-header'
import { CARD_TITLE } from '@/components/ui/typography'
import { getStudySelection, getTodayReviews } from '@/lib/clients/release'
import { listTodayChecks } from '@/lib/clients/review'
import { listStudyThreads } from '@/lib/clients/study-threads'
import {
  NOW_PLAN_BUDGET_MINUTES,
  buildNowPlan,
  type NowPlan,
  type NowPlanFacts,
} from '@/lib/coach/now-plan'
import { openAgentAndFocus } from '@/lib/chrome/layout-preferences'
import { WORKSPACE_PATH } from '@/lib/routes'
import { listPaneIds, type WorkspaceLayout } from '@/lib/workspace/layout'
import { openContent } from '@/lib/workspace/open-content'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'

/**
 * `/coach/now`：一次坐下就能做完的教练界面。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2）：
 * - **不拥有任何学习事实**。到期卡归「FSRS 卡片」/release 投影，手动复查归
 *   「新复习会话」，线程的下一步归「学习线程域」；本页只读它们，经既有 client，
 *   不新建接口、不写库。
 * - **计划是纯派生**（`lib/coach/now-plan.ts`），本页只渲染它。
 * - **教练会话不在本页**：对话、草稿与 run 跟踪的唯一所有者是
 *   `lib/agent/session-store` 与 `AgentDock`。这里只给一个「问教练」入口去打开它，
 *   不复制第二套会话。
 * - **不复制 OpenUI 渲染器**：工作区里的卡片只由常驻的 `WorkspaceHost` 挂载一次。
 *   本页不渲染第二份 `ThreadOpenUICard`，否则同一个 `viewStateKey`、同一份提交
 *   状态会被两个适配器同时读写下，并多发一次「读取卡片」请求；它只给一个回工作区
 *   的入口，聚焦那张已经开着的标签。
 *
 * 读不到的来源被点名，而不是被当成「今天没有事项」：部分失败时计划只包含读到的
 * 那部分，并在页面上说明缺了哪一块。学习选择投影是一个**并列的只读来源**
 * （#1183）：它决定到期卡的先后与这一行的解释，读不到时计划就用各来源自己的
 * 顺序，不编一个「优先」。
 */
type FactsSource = 'due' | 'checks' | 'threads' | 'selection'

const SOURCE_LABELS: Record<FactsSource, string> = {
  due: '到期复查',
  checks: '今天的手动复查',
  threads: '学习线程',
  selection: '学习选择',
}

type FactsState =
  | { status: 'loading' }
  | { status: 'ready'; plan: NowPlan; missing: FactsSource[] }
  | { status: 'error'; message: string }

const DUE_REVIEW_LIMIT = 5
const TODAY_CHECK_LIMIT = 5
const THREAD_LIMIT = 5

function readOpenUiArtifact(layout: WorkspaceLayout): string | null {
  let found: string | null = null
  for (const paneId of listPaneIds(layout)) {
    for (const tab of layout.panes[paneId]?.tabs ?? []) {
      if (tab.content.kind === 'openui') found = tab.content.id
    }
  }
  return found
}

export function CoachNowPage() {
  const [state, setState] = useState<FactsState>({ status: 'loading' })
  const [reloadToken, setReloadToken] = useState(0)
  const navigate = useNavigate()
  const workspace = useWorkspaceState()
  const openUiArtifactId = useMemo(
    () => readOpenUiArtifact(workspace.layout),
    [workspace.layout],
  )

  const load = useCallback((signal: AbortSignal) => {
    const missing: FactsSource[] = []
    const facts: NowPlanFacts = { dueReviews: [], todayChecks: [], threads: [] }

    const due = getTodayReviews({ limit: DUE_REVIEW_LIMIT, signal }).then((today) => {
      facts.dueReviews = today.items.map((item) => ({
        cardId: item.cardId,
        unitTitle: item.unitTitle,
        dueAt: item.dueAt,
      }))
    })
    const checks = listTodayChecks({ limit: TODAY_CHECK_LIMIT, signal }).then((items) => {
      facts.todayChecks = items.map((item) => ({
        scheduleId: item.scheduleId,
        title: item.title,
        threadId: item.threadId,
      }))
    })
    const threads = listStudyThreads({ limit: THREAD_LIMIT, signal }).then((body) => {
      facts.threads = body.threads.map((thread) => ({
        id: thread.id,
        title: thread.title,
        problemStatement: thread.problemStatement,
        nextAction: thread.nextAction,
      }))
    })
    const selection = getStudySelection(signal).then((value) => {
      facts.selection = {
        status: value.status,
        mode: value.mode,
        choice: value.choice,
        reasonCodes: value.reasonCodes,
        cardIds: value.items.map((item) => item.cardId),
      }
    })

    return Promise.allSettled([
      due.catch(() => {
        missing.push('due')
      }),
      checks.catch(() => {
        missing.push('checks')
      }),
      threads.catch(() => {
        missing.push('threads')
      }),
      selection.catch(() => {
        missing.push('selection')
      }),
    ]).then(() => {
      if (signal.aborted) return
      if (missing.length === 4) {
        setState({ status: 'error', message: '读不到今天的学习事项，请稍后重试。' })
        return
      }
      setState({ status: 'ready', plan: buildNowPlan(facts), missing })
    })
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load, reloadToken])

  function retry() {
    // 重试是点击带来的状态变化，不放进 effect 里再触发一次渲染。
    setState({ status: 'loading' })
    setReloadToken((token) => token + 1)
  }

  function showCardInWorkspace() {
    // 只聚焦已有的标签，不新增第二个；打开内容仍归 `open-content` 这一处入口。
    if (openUiArtifactId) {
      openContent({ kind: 'openui', id: openUiArtifactId }, workspaceStore)
    }
    void navigate(WORKSPACE_PATH)
  }

  const plan = state.status === 'ready' ? state.plan : null
  const missing = state.status === 'ready' ? state.missing : []

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 px-1 py-2" data-testid="coach-now">
      <PageHeader
        title="现在"
        description={
          plan
            ? `${plan.totalMinutes} 分钟 · ${plan.actions.length} 个动作。按顺序做，做不完不用补。`
            : `把今天真实存在的事项排成一次 ${NOW_PLAN_BUDGET_MINUTES} 分钟的学习。`
        }
        actions={
          <Button
            type="button"
            variant="secondary"
            className="h-9 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
            onClick={openAgentAndFocus}
          >
            <Icon icon={Cpu} className="h-5 w-5" />
            问教练
          </Button>
        }
      />

      {state.status === 'loading' && (
        <p className="inline-flex items-center gap-2 py-6 text-sm text-[var(--secondary)]">
          <Icon icon={Loader2} className="h-5 w-5 animate-spin" />
          正在读今天的安排…
        </p>
      )}

      {state.status === 'error' && (
        <div
          role="alert"
          data-testid="coach-now-error"
          className="space-y-2 border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          <p>{state.message}</p>
          <Button
            type="button"
            variant="secondary"
            className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
            onClick={retry}
          >
            <Icon icon={RefreshCw} className="h-5 w-5" />
            重新读取
          </Button>
        </div>
      )}

      {missing.length > 0 && (
        <p
          role="status"
          data-testid="coach-now-partial"
          className="border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--warning-text)]"
        >
          这次没读到{missing.map((source) => SOURCE_LABELS[source]).join('、')}
          ，计划只包含读到的部分。
        </p>
      )}

      {plan?.selectionBasis && (
        <p
          data-testid="coach-now-selection-basis"
          className="border-l-2 border-[var(--border)] pl-3 text-xs leading-relaxed text-[var(--secondary)]"
        >
          优先依据：{plan.selectionBasis}
        </p>
      )}

      {plan && (
        <section aria-label={`${NOW_PLAN_BUDGET_MINUTES} 分钟计划`} className="space-y-3">
          <ol className="space-y-3" data-testid="coach-now-plan">
            {plan.actions.map((action, index) => (
              <li
                key={action.id}
                data-testid={`coach-now-action-${action.kind}`}
                className="rounded-card border border-[var(--border)] bg-[var(--panel-bg)] px-4 py-3"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="space-y-1">
                    <p className="flex items-center gap-2 text-sm font-medium text-[var(--ink)]">
                      <span className="text-xs font-semibold tabular-nums text-[var(--primary)]">
                        {index + 1}.
                      </span>
                      {action.title}
                    </p>
                    <p className="text-xs leading-relaxed text-[var(--secondary)]">{action.detail}</p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-control bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]">
                      <Icon icon={Clock} className="h-4 w-4" />
                      {action.minutes} 分钟
                    </span>
                    <Link
                      to={action.to}
                      // 每个动作的链接都叫「开始」：只按可访问名定位时会拿到页面上第一个。
                      // 带上动作标题后每条链接自己就是一个可分辨的锚点，屏幕阅读器也不用
                      // 靠上下文才能知道「开始」要做哪件事。
                      aria-label={`开始：${action.title}`}
                      className="inline-flex items-center gap-1 whitespace-nowrap rounded-control px-2 py-1 text-xs font-medium text-[var(--primary)] hover:bg-[var(--brand-blue-soft)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                    >
                      开始
                      <Icon icon={ArrowRight} className="h-4 w-4" />
                    </Link>
                  </div>
                </div>
              </li>
            ))}
          </ol>
        </section>
      )}

      <section aria-label="现在这张卡" className="space-y-2">
        <h2 className={CARD_TITLE}>现在这张卡</h2>
        {openUiArtifactId ? (
          <div
            data-testid="coach-now-card-pointer"
            className="flex flex-wrap items-center justify-between gap-2 rounded-card border border-[var(--brand-border)] bg-[var(--panel-bg)] px-4 py-3"
          >
            <p className="text-sm leading-relaxed text-[var(--secondary)]">
              工作区里开着一张交互卡。它只在那里挂载一次，本页不重复渲染。
            </p>
            <Button
              type="button"
              variant="secondary"
              className="h-9 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
              onClick={showCardInWorkspace}
            >
              去工作区看这张卡
              <Icon icon={ArrowRight} className="h-4 w-4" />
            </Button>
          </div>
        ) : (
          <p className="text-sm leading-relaxed text-[var(--secondary)]">
            还没有打开中的交互卡。让教练开一张，它会出现在工作区里。
          </p>
        )}
      </section>
    </div>
  )
}
