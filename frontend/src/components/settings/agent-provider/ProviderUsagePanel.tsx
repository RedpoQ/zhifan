import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK } from '@/components/ui/surface'
import { getAgentUsageByModel, getAgentUsageDaily } from '@/lib/api'
import type {
  AgentUsageByModelReport,
  AgentUsageDailyReport,
  AgentUsageTotals,
} from '@/lib/api-types'
import { formatCost, formatCoverage, formatTokens } from './format'

/**
 * 用量：按天与按模型两种视图，数字全部来自后端聚合。
 *
 * 两条展示纪律：
 * - 未测量（`null`）显示「未测量」，真实 0 显示「0」；
 * - 没有价格显示「未配置价格」，不把未知费用写成 0。
 *
 * 一次读取 request 两个端点，各自成败：按天失败不冒充按模型也没数据。
 */

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; report: T }
  | { status: 'error'; message: string }

function describeError(reason: unknown): string {
  return reason instanceof Error ? reason.message : '读取用量失败，请稍后重试'
}

function TotalsLine({ totals }: { totals: AgentUsageTotals }) {
  return (
    <p className="text-sm leading-6 text-[var(--secondary)]">
      {formatCoverage(totals)} · 输入 {formatTokens(totals.promptTokens)} · 输出{' '}
      {formatTokens(totals.completionTokens)} · 合计 {formatTokens(totals.totalTokens)}
    </p>
  )
}

function CostLine({ totals }: { totals: AgentUsageTotals }) {
  return (
    <p className="text-sm leading-6 text-[var(--ink)]" data-testid="bucket-cost">
      费用：{formatCost(totals)}
      {totals.costSource === 'estimated' ? '（估算）' : ''}
    </p>
  )
}

function loadingOrError(state: Loaded<unknown>) {
  if (state.status === 'loading') {
    return <p className="text-sm text-[var(--secondary)]">正在读取用量…</p>
  }
  if (state.status === 'error') {
    return (
      <p role="alert" className="rounded-card bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]">
        {state.message}
      </p>
    )
  }
  return null
}

/**
 * 请求编号跟着结果一起存：读取中 =「还没有这个编号的结果」。这样刷新时不用在
 * effect 里同步 setState（React 19 lint），也不会把旧结果当成新一轮的答案。
 */
type Requested<T> = { request: number; state: Loaded<T> }

export function ProviderUsagePanel() {
  const [request, setRequest] = useState(0)
  const [daily, setDaily] = useState<Requested<AgentUsageDailyReport> | null>(null)
  const [byModel, setByModel] = useState<Requested<AgentUsageByModelReport> | null>(null)

  useEffect(() => {
    const current = request
    let cancelled = false
    getAgentUsageDaily()
      .then((report) => {
        if (!cancelled) setDaily({ request: current, state: { status: 'ready', report } })
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setDaily({ request: current, state: { status: 'error', message: describeError(reason) } })
        }
      })
    getAgentUsageByModel()
      .then((report) => {
        if (!cancelled) setByModel({ request: current, state: { status: 'ready', report } })
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setByModel({ request: current, state: { status: 'error', message: describeError(reason) } })
        }
      })
    return () => {
      cancelled = true
    }
  }, [request])

  const dailyState: Loaded<AgentUsageDailyReport> =
    daily?.request === request ? daily.state : { status: 'loading' }
  const byModelState: Loaded<AgentUsageByModelReport> =
    byModel?.request === request ? byModel.state : { status: 'loading' }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm leading-6 text-[var(--secondary)]">
          最近 7 天的真实调用记录。「未测量」是 Provider 没回报用量，「未配置价格」是没有价格表：
          两者都不显示成 0。
        </p>
        <Button type="button" variant="secondary" onClick={() => setRequest((value) => value + 1)}>
          刷新用量
        </Button>
      </div>

      <section aria-labelledby="agent-usage-daily-heading" className="space-y-3">
        <h3 id="agent-usage-daily-heading" className="text-sm font-semibold text-[var(--ink)]">
          按天
        </h3>
        {loadingOrError(dailyState)}
        {dailyState.status === 'ready' ? (
          <div data-testid="usage-daily" className={`${SURFACE_BLOCK} divide-y divide-[var(--border)]`}>
            <div className="px-4 py-3">
              <p className="text-sm font-medium text-[var(--ink)]">合计</p>
              <TotalsLine totals={dailyState.report.totals} />
              <CostLine totals={dailyState.report.totals} />
            </div>
            {dailyState.report.buckets.length === 0 ? (
              <p className="px-4 py-3 text-sm text-[var(--secondary)]">这段时间还没有调用记录。</p>
            ) : (
              dailyState.report.buckets.map((bucket) => (
                <div key={bucket.day} className="space-y-1 px-4 py-3">
                  <p className="text-sm font-medium text-[var(--ink)]">{bucket.day}</p>
                  <TotalsLine totals={bucket} />
                  <CostLine totals={bucket} />
                </div>
              ))
            )}
          </div>
        ) : null}
      </section>

      <section aria-labelledby="agent-usage-model-heading" className="space-y-3">
        <h3 id="agent-usage-model-heading" className="text-sm font-semibold text-[var(--ink)]">
          按模型
        </h3>
        {loadingOrError(byModelState)}
        {byModelState.status === 'ready' ? (
          <div data-testid="usage-by-model" className={`${SURFACE_BLOCK} divide-y divide-[var(--border)]`}>
            {byModelState.report.buckets.length === 0 ? (
              <p className="px-4 py-3 text-sm text-[var(--secondary)]">这段时间还没有调用记录。</p>
            ) : (
              byModelState.report.buckets.map((bucket) => (
                <div
                  key={`${bucket.providerProfileId}:${bucket.provider}:${bucket.modelId}`}
                  className="space-y-1 px-4 py-3"
                >
                  <p className="break-words text-sm font-medium text-[var(--ink)]">
                    {bucket.provider} · <span className="font-mono">{bucket.modelId}</span>
                  </p>
                  <TotalsLine totals={bucket} />
                  <CostLine totals={bucket} />
                </div>
              ))
            )}
          </div>
        ) : null}
      </section>
    </div>
  )
}
