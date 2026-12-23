import { useCallback, useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { listAgentProviders, setAgentActiveProvider } from '@/lib/api'
import type { AgentCapability, AgentProvider } from '@/lib/api-types'
import { suggestProviderSwitch } from '@/lib/provider-selection'

/**
 * 「默认服务商缺凭据，但另一个已经能用」的就地切换入口。
 *
 * 场景：用户给 OpenCode Go 填好密钥，却没有改默认服务商，于是 Agent 面板仍报
 * 「缺少可用的 API Key」。这里点名当前默认服务商，并把切换动作放在同一处，
 * 不用再回设置页翻一遍。
 *
 * 只在确实有可切换候选时渲染；读不到服务商列表时静默不显示，避免把一次读取
 * 失败包装成一个新的错误。
 */
export function ProviderSwitchHint({
  capability,
  onSwitched,
  className,
}: {
  capability: AgentCapability | null
  /**
   * 切换成功后让调用方重新读取能力（本组件不改调用方的状态）。
   *
   * **共享读取（`lib/use-model-readiness.ts`）的调用方不要传**：`setAgentActiveProvider`
   * 自己已经发过配置变更通知，共享状态会跟着重读一次；再传一个刷新回调就是让同一份
   * 事实连读两轮（#1227）。只在调用方持有自己的局部状态、不订阅那个通知时才需要。
   */
  onSwitched?: () => void
  className?: string
}) {
  const [providers, setProviders] = useState<AgentProvider[]>([])
  const [switching, setSwitching] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!capability) return
    const controller = new AbortController()
    let cancelled = false
    listAgentProviders()
      .then((response) => {
        if (!cancelled) setProviders(response.providers)
      })
      .catch(() => {
        // 列表读不到就不提建议：这不是用户此刻要解决的问题。
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [capability])

  const suggestion = suggestProviderSwitch(capability, providers)

  const switchTo = useCallback(async (providerId: string) => {
    setSwitching(true)
    setError(null)
    try {
      await setAgentActiveProvider(providerId)
      onSwitched?.()
    } catch (reason) {
      setError(reason instanceof Error && reason.message ? reason.message : '切换失败，请重试')
    } finally {
      setSwitching(false)
    }
  }, [onSwitched])

  if (!suggestion) return null

  return (
    <div className={className ?? 'space-y-2'} data-testid="provider-switch-hint">
      <p data-testid="provider-switch-current">
        当前默认服务商是「{suggestion.activeName}」，它没有可用密钥；已保存密钥的「
        {suggestion.candidate.name}」可以直接启用。
      </p>
      <Button
        type="button"
        variant="secondary"
        disabled={switching}
        onClick={() => void switchTo(suggestion.candidate.providerId)}
      >
        {switching ? '正在切换…' : `切换到「${suggestion.candidate.name}」`}
      </Button>
      {error ? (
        <p role="alert" className="text-[var(--error-text)]">
          {error}
        </p>
      ) : null}
    </div>
  )
}
