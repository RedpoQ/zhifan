import { useId, useState } from 'react'

import { setAgentActiveProvider } from '@/lib/api'
import type { AgentProvider } from '@/lib/api-types'
import { providerDomain } from './provider-form'

/**
 * 「Agent 当前使用」的唯一选择控件。
 *
 * 事实源只有一个：后端 `agent_settings.active_provider_id`，由
 * `GET /api/agent/providers` 的 `activeProviderId` 报告；写入只有一个入口：
 * `PUT /api/agent/active-provider`。这里**不**在 provider 上加 `isActive`，
 * 也不从列表顺序推断选择——删除后剩下一个 Provider 时也不替用户勾上
 * （后端会直接使用唯一候选，但「已保存的选择」仍然是空的）。
 *
 * 用原生 select 收起候选列表，避免与下方编辑列表同时铺开同一批名称和域名。
 * 写入仍然只走 choose，编辑选择与当前使用保持独立。
 */
interface ActiveProviderSelectorProps {
  providers: AgentProvider[]
  /** 后端报告的已存选择；`null` = 用户还没有选。 */
  activeProviderId: string | null
  /** 写入成功后回传**后端确认**的 id；本组件不自行推断新选择。 */
  onSelected: (activeProviderId: string) => void
}

export function ActiveProviderSelector({
  providers,
  activeProviderId,
  onSelected,
}: ActiveProviderSelectorProps) {
  const fieldId = useId()
  const [savingId, setSavingId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const active = providers.find((provider) => provider.providerId === activeProviderId) ?? null

  async function choose(providerId: string) {
    if (savingId !== null || providerId === activeProviderId) return
    setSavingId(providerId)
    setError(null)
    try {
      const result = await setAgentActiveProvider(providerId)
      // 只回传后端返回的 activeProviderId。响应里没有明确值时保持原状，
      // 不在前端猜一个“应该选中的”。
      if (typeof result?.activeProviderId === 'string') {
        onSelected(result.activeProviderId)
      }
    } catch (reason) {
      setError(
        reason instanceof Error && reason.message
          ? reason.message
          : '设置 Agent 使用的 Provider 失败，请稍后重试',
      )
    } finally {
      setSavingId(null)
    }
  }

  return (
    <div
      data-testid="agent-active-provider"
      className="border-y border-[var(--border)] py-3 text-sm leading-6"
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <label htmlFor={fieldId} className="font-medium text-[var(--ink)]">Agent 当前使用</label>
        <select
          id={fieldId}
          value={active?.providerId ?? ''}
          disabled={savingId !== null}
          onChange={(event) => void choose(event.target.value)}
          className="min-h-10 min-w-0 max-w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:opacity-60"
        >
          <option value="" disabled>未选择</option>
          {providers.map((provider) => (
            <option key={provider.providerId} value={provider.providerId}>
              {provider.name} · {providerDomain(provider.baseUrl)}
            </option>
          ))}
        </select>
      </div>
      <p data-testid="agent-active-provider-status" className="mt-2 text-[var(--secondary)]">
        {active ? '切换后用于后续对话。' : '还没有选择 Agent 使用的提供商。'}
        {!active && providers.length === 1
          ? '只有一个 Provider 时 Agent 会直接使用它；选择一个可以把它固定下来。'
          : null}
        {!active && providers.length > 1
          ? '有多个 Provider 时 Agent 不会自动替你选一个。'
          : null}
      </p>
      {savingId !== null ? (
        <p role="status" className="mt-1 text-[var(--secondary)]">
          正在切换 Agent 使用的 Provider…
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="mt-1 text-[var(--error-text)]">
          {error}
        </p>
      ) : null}
    </div>
  )
}
