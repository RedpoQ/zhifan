/**
 * 共享的模型能力事实读取：能力接口 + 本机配置 → 一次应用级读取、多消费者共享。
 *
 * 单一派生规则在 `lib/agent-status.ts`（「能不能发、为什么不能」），本模块只负责
 * **读**：同一份能力/配置事实在应用生命周期内只取一次，只有用户 `refresh`、配置
 * 变化通知（`lib/model-config-events.ts`）或 `assembling` 的退避轮询才重新请求；
 * 卸载再挂载复用缓存；旧请求的晚到响应按请求代次丢弃，不会覆盖新结果。
 *
 * 两处消费者读同一份事实、但**展示语义各自保留**：
 * - 线程页与工作区标签用 {@link useModelReadiness}：只关心阻塞原因与 loading；
 * - Agent 面板用 {@link useModelCapabilityFacts}：还要面板自己的「读不到配置」错误
 *   文案，所以快照把能力读取失败与本机配置读取失败分别保留，由它自己决定怎么说。
 */
import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react'

import {
  agentBlockedReason,
  agentCredentialFacts,
  agentReadiness,
  isAgentSendable,
} from '@/lib/agent-status'
import type { AgentCapability } from '@/lib/api-types'
import { getAgentCapability } from '@/lib/clients/agent'
import { getConfigStatus, type ConfigStatus } from '@/lib/desktop-config-api'
import {
  notifyModelConfigChanged,
  subscribeModelConfigChanged,
} from '@/lib/model-config-events'
import { registerModelReadinessReset } from '@/lib/model-readiness-reset'
import type { ModelUnavailableReason } from '@/lib/model-guidance'

export const MODEL_ASSEMBLING_RETRY_DELAYS_MS = [400, 800, 1600, 3200, 5000] as const

export { notifyModelConfigChanged, subscribeModelConfigChanged }

/**
 * 一次读取得到的全部事实。`status` 只说「这次读有没有拿到能力事实」：
 * 能力读取失败是 `error`，本机配置读取失败只是少了一份凭证回落读法（`ready` +
 * `configError`），因为能力端点自己已经报了凭证事实。
 */
export type ModelCapabilityFacts = {
  status: 'loading' | 'ready' | 'error'
  capability: AgentCapability | null
  /** 旧后端不带凭证字段时，`GET /desktop/config/status` 的 `configured`。 */
  credentialFallback: boolean | undefined
  /** 能力端点读取失败的原因（面向面板的错误文案）；`null` = 读到了。 */
  capabilityError: string | null
  /** 本机配置读取失败的原因；`null` = 读到了或不需要。 */
  configError: string | null
  /** 每次成功/失败的读取都自增：`onLoaded` 靠它区分「同一份结果」与「又读了一次」。 */
  revision: number
}

const INITIAL_FACTS: ModelCapabilityFacts = {
  status: 'loading',
  capability: null,
  credentialFallback: undefined,
  capabilityError: null,
  configError: null,
  revision: 0,
}

let facts: ModelCapabilityFacts = INITIAL_FACTS
const listeners = new Set<() => void>()
let inFlight: Promise<void> | null = null
let requestSeq = 0
let revision = 0
let retryAttempt = 0
let retryTimer: number | null = null
let globalListenersAttached = false

function describeError(reason: unknown, fallback: string): string {
  return reason instanceof Error && reason.message ? reason.message : fallback
}

function emit(): void {
  for (const listener of listeners) listener()
}

function clearRetryTimer(): void {
  if (retryTimer !== null) {
    window.clearTimeout(retryTimer)
    retryTimer = null
  }
}

function resetRetry(): void {
  clearRetryTimer()
  retryAttempt = 0
}

function assembling(): boolean {
  return facts.status === 'ready' && facts.capability?.runtime_state === 'assembling'
}

/**
 * `assembling` 是「再读一次就好」，不是失败：按固定退避序列重读，次数到顶就停。
 * 只有还有人订阅时才排计时器——没人看的时候不该继续打接口。
 */
function scheduleAssemblingRetry(): void {
  if (!assembling()) {
    resetRetry()
    return
  }
  if (listeners.size === 0) {
    clearRetryTimer()
    return
  }
  if (retryTimer !== null) return
  const attempt = retryAttempt
  if (attempt >= MODEL_ASSEMBLING_RETRY_DELAYS_MS.length) return
  retryTimer = window.setTimeout(() => {
    retryTimer = null
    retryAttempt = attempt + 1
    void load(true)
  }, MODEL_ASSEMBLING_RETRY_DELAYS_MS[attempt])
}

function load(force: boolean): Promise<void> {
  if (!force && inFlight) return inFlight
  const seq = ++requestSeq
  const promise = Promise.all([
    getAgentCapability().then(
      (value) => ({ ok: true as const, value, error: null }),
      (reason: unknown) => ({
        ok: false as const,
        value: null,
        error: describeError(reason, '读取模型能力失败'),
      }),
    ),
    getConfigStatus().then(
      // 该端点没有内容时宿主可以给出 `null`（旧后端/无配置）：不是失败，只是没有回落读法。
      (value: ConfigStatus | null) => ({ ok: true as const, value, error: null }),
      (reason: unknown) => ({
        ok: false as const,
        value: null,
        error: describeError(reason, '读取本机模型配置失败'),
      }),
    ),
  ]).then(([capabilityResult, configResult]) => {
    if (seq !== requestSeq) return
    inFlight = null
    revision += 1
    if (!capabilityResult.ok) {
      resetRetry()
      facts = {
        status: 'error',
        capability: null,
        credentialFallback: undefined,
        capabilityError: capabilityResult.error,
        configError: configResult.ok ? null : configResult.error,
        revision,
      }
      emit()
      return
    }
    facts = {
      status: 'ready',
      capability: capabilityResult.value,
      credentialFallback: configResult.value?.configured,
      capabilityError: null,
      configError: configResult.ok ? null : configResult.error,
      revision,
    }
    emit()
    scheduleAssemblingRetry()
  })
  inFlight = promise
  return promise
}

/**
 * 挂载时要不要读。
 *
 * 「同一应用生命周期内不重复请求相同能力状态」只在**读到可用结论**时成立：那时
 * 缓存就是答案，重新挂载直接复用。读不完整（`loading` / `error`）或结论是「用不了」
 * 时不复用——用户很可能刚从设置里改完配置回来，把一份不可用结论缓存住会让界面
 * 一直说「没有模型」。同时挂载的多个消费者仍然只发一次请求：先到的那次已经 `inFlight`。
 */
function ensureLoaded(): void {
  if (inFlight) return
  if (facts.status === 'ready' && facts.capability && isUsable(facts)) {
    if (assembling()) scheduleAssemblingRetry()
    return
  }
  void load(false)
}

function isUsable(current: ModelCapabilityFacts): boolean {
  if (current.status !== 'ready' || !current.capability) return false
  return isAgentSendable(
    agentReadiness(current.capability, { credentialFallback: current.credentialFallback }),
  )
}

/**
 * 重读一次并重置 `assembling` 退避计数（用户主动刷新、回到前台、配置变化）。
 *
 * 刷新**不**复用已经在飞的那一次：它的答案可能就是用户刚改掉的那份配置。新请求
 * 取代旧请求（`requestSeq` 守卫），旧响应晚到会被丢弃，不会覆盖新结论。
 */
function refreshModelReadiness(): Promise<void> {
  resetRetry()
  return load(true)
}

function handleFocus(): void {
  void refreshModelReadiness()
}

function handleVisibility(): void {
  if (document.visibilityState === 'visible') void refreshModelReadiness()
}

function attachGlobalListeners(): void {
  if (globalListenersAttached) return
  window.addEventListener('focus', handleFocus)
  document.addEventListener('visibilitychange', handleVisibility)
  globalListenersAttached = true
}

function detachGlobalListeners(): void {
  if (!globalListenersAttached) return
  window.removeEventListener('focus', handleFocus)
  document.removeEventListener('visibilitychange', handleVisibility)
  globalListenersAttached = false
}

function handleModelConfigChanged(): void {
  requestSeq += 1
  inFlight = null
  resetRetry()
  if (listeners.size === 0) {
    // 没人订阅时不留过期事实：下次挂载重新读，而不是把旧配置结果发给新界面。
    facts = INITIAL_FACTS
    return
  }
  void load(true)
}

subscribeModelConfigChanged(handleModelConfigChanged)

function subscribeModelReadiness(listener: () => void): () => void {
  listeners.add(listener)
  attachGlobalListeners()
  ensureLoaded()
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      detachGlobalListeners()
      resetRetry()
    }
  }
}

function getModelCapabilityFacts(): ModelCapabilityFacts {
  return facts
}

export function resetModelReadinessForTests(): void {
  requestSeq += 1
  inFlight = null
  resetRetry()
  revision = 0
  facts = INITIAL_FACTS
  detachGlobalListeners()
  listeners.clear()
}

registerModelReadinessReset(resetModelReadinessForTests)

export function modelBlockedReasonOf(
  capability: AgentCapability,
  credentialFallback?: boolean,
): ModelUnavailableReason | null {
  const reason = agentBlockedReason(agentReadiness(capability, { credentialFallback }))
  return reason === 'no_credential' && agentCredentialFacts(capability).unreadable
    ? 'credential_unreadable'
    : reason
}

export function useModelCapabilityFacts(): ModelCapabilityFacts & { refresh: () => void } {
  const current = useSyncExternalStore(
    subscribeModelReadiness,
    getModelCapabilityFacts,
    getModelCapabilityFacts,
  )
  const refresh = useCallback(() => {
    void refreshModelReadiness()
  }, [])
  return { ...current, refresh }
}

export function useModelReadiness(options: { onLoaded?: () => void } = {}): {
  blockedReason: ModelUnavailableReason | null
  loading: boolean
  refresh: () => void
} {
  const onLoadedRef = useRef(options.onLoaded)
  useEffect(() => {
    onLoadedRef.current = options.onLoaded
  })

  const current = useModelCapabilityFacts()

  // 每读到一份新结果通报一次：调用方据此清掉上一轮「模型不可用」的失败记录。
  const lastNotifiedRevision = useRef(0)
  useEffect(() => {
    if (current.status !== 'ready' || lastNotifiedRevision.current === current.revision) return
    lastNotifiedRevision.current = current.revision
    onLoadedRef.current?.()
  }, [current.status, current.revision])

  return {
    blockedReason:
      current.status === 'ready' && current.capability
        ? modelBlockedReasonOf(current.capability, current.credentialFallback)
        : null,
    loading: current.status === 'loading',
    refresh: current.refresh,
  }
}
