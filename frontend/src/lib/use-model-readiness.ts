/**
 * 共享的模型可用性读取：能力接口 + 本机配置 → 阻塞原因与 loading。
 *
 * 单一派生规则在 `lib/agent-status.ts`；本 hook 只负责读取、聚焦/可见刷新与
 * 装配中（`assembling`）的有界退避重试，供线程页与工作区标签共用。
 */
import { useCallback, useEffect, useRef, useState } from 'react'

import { agentBlockedReason, agentCredentialFacts, agentReadiness } from '@/lib/agent-status'
import type { AgentCapability } from '@/lib/api-types'
import { getAgentCapability } from '@/lib/clients/agent'
import { getConfigStatus } from '@/lib/desktop-config-api'
import type { ModelUnavailableReason } from '@/lib/model-guidance'

export const MODEL_ASSEMBLING_RETRY_DELAYS_MS = [400, 800, 1600, 3200, 5000] as const

type ModelCapabilityState =
  | { status: 'loading' }
  | { status: 'ready'; capability: AgentCapability; credentialFallback?: boolean }
  | { status: 'error' }

export function modelBlockedReasonOf(
  capability: AgentCapability,
  credentialFallback?: boolean,
): ModelUnavailableReason | null {
  const reason = agentBlockedReason(agentReadiness(capability, { credentialFallback }))
  return reason === 'no_credential' && agentCredentialFacts(capability).unreadable
    ? 'credential_unreadable'
    : reason
}

export function useModelReadiness(options: {
  onLoaded?: () => void
  retryDelaysMs?: readonly number[]
} = {}): {
  blockedReason: ModelUnavailableReason | null
  loading: boolean
  refresh: () => void
} {
  const retryDelays = options.retryDelaysMs ?? MODEL_ASSEMBLING_RETRY_DELAYS_MS
  const onLoadedRef = useRef(options.onLoaded)
  useEffect(() => {
    onLoadedRef.current = options.onLoaded
  })

  const mountedRef = useRef(true)
  const requestRef = useRef(0)
  const retryAttemptRef = useRef(0)
  const [state, setState] = useState<ModelCapabilityState>({ status: 'loading' })

  const load = useCallback(() => {
    const seq = ++requestRef.current
    Promise.all([getAgentCapability(), getConfigStatus().catch(() => null)])
      .then(([capability, config]) => {
        if (!mountedRef.current || seq !== requestRef.current) return
        setState({
          status: 'ready',
          capability,
          credentialFallback: config?.configured,
        })
        onLoadedRef.current?.()
      })
      .catch(() => {
        if (!mountedRef.current || seq !== requestRef.current) return
        setState({ status: 'error' })
      })
  }, [])

  const refresh = useCallback(() => {
    retryAttemptRef.current = 0
    load()
  }, [load])

  useEffect(() => {
    mountedRef.current = true
    refresh()
    const onFocus = () => refresh()
    const onVisibility = () => {
      if (document.visibilityState === 'visible') refresh()
    }
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      mountedRef.current = false
      requestRef.current += 1
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [refresh])

  useEffect(() => {
    if (state.status !== 'ready' || state.capability.runtime_state !== 'assembling') {
      retryAttemptRef.current = 0
      return
    }
    const attempt = retryAttemptRef.current
    if (attempt >= retryDelays.length) return
    const timer = window.setTimeout(() => {
      retryAttemptRef.current = attempt + 1
      load()
    }, retryDelays[attempt])
    return () => window.clearTimeout(timer)
  }, [state, load, retryDelays])

  return {
    blockedReason:
      state.status === 'ready'
        ? modelBlockedReasonOf(state.capability, state.credentialFallback)
        : null,
    loading: state.status === 'loading',
    refresh,
  }
}
