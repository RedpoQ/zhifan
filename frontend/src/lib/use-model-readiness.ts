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

/**
 * 快速预算用尽后的低频探测间隔。
 *
 * 「正在准备」是一个**会有结局**的过渡态（后端装配完就是 ready 或一个确定原因），
 * 所以不能像失败那样停手：
 * 预算只在「用户正在看、且每一秒都在等」时合理，过了它就该换成一种几乎不花钱的
 * 问法。文案那边（`lib/model-guidance.ts`）对这个状态明确不给任何动作，用户唯一能做的
 * 就是等，所以必须有人替他等。取 15 s：与启动门自己的等待上限同量级，装配通常几秒完成，
 * 漏掉的概率很低，而单个窗口的开销是每分钟 4 次只读请求。
 */
export const MODEL_ASSEMBLING_SLOW_PROBE_MS = 15_000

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
/**
 * 从上一次读到结论到现在，是否出现过「一个消费者都没有」的空档。
 *
 * 这是「用户可能在别处改了配置」的唯一可观测代理：去设置页时线程页与面板会一起
 * 卸载（#943/#946），回来就是一次带空档的重挂载；而同一页面内换视图、条件渲染
 * 造成的是不带空档的重挂载，这时把上一份结论直接复用才是正确的。
 */
let hadSubscriberGap = false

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
 * `assembling` 是「再读一次就好」，不是失败：先按 {@link MODEL_ASSEMBLING_RETRY_DELAYS_MS}
 * 快速重读，预算用尽后换成 {@link MODEL_ASSEMBLING_SLOW_PROBE_MS} 的低频探测，一直问到
 * 出现 ready 或其他可靠运行时信号为止——「正在准备」是过渡态，用户能做的只有等。
 * 只有还有人订阅时才排计时器：没人看的时候不排，也不会继续打接口。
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
  const delay =
    attempt < MODEL_ASSEMBLING_RETRY_DELAYS_MS.length
      ? MODEL_ASSEMBLING_RETRY_DELAYS_MS[attempt]
      : MODEL_ASSEMBLING_SLOW_PROBE_MS
  retryTimer = window.setTimeout(() => {
    retryTimer = null
    // 只推进快速预算的计数：后面的慢探测不再累积，否则数字会无界增长。
    retryAttempt = attempt < MODEL_ASSEMBLING_RETRY_DELAYS_MS.length ? attempt + 1 : attempt
    void load(true)
  }, delay)
}

function load(force: boolean): Promise<void> {
  if (!force && inFlight) return inFlight
  const seq = ++requestSeq
  const promise = getAgentCapability().then(
    async (capability): Promise<{
      capability: AgentCapability
      capabilityError: null
      config: ConfigStatus | null
      configError: string | null
    }> => {
      // `GET /agent/capability` now carries the desktop-config status itself
      // (`desktopConfig`), so a page that needs both facts reads it once (#1226).
      // The separate read survives only for a backend that predates the block:
      // then there is no second answer to carry, and the panel still has to be
      // able to say the local configuration was unreadable.
      const carried = capability.desktopConfig
      if (carried) {
        return { capability, capabilityError: null, config: carried, configError: null }
      }
      try {
        return {
          capability,
          capabilityError: null,
          config: await getConfigStatus(),
          configError: null,
        }
      } catch (reason: unknown) {
        return {
          capability,
          capabilityError: null,
          config: null,
          configError: describeError(reason, '读取本机模型配置失败'),
        }
      }
    },
    (reason: unknown) => ({
      capability: null,
      capabilityError: describeError(reason, '读取模型能力失败'),
      config: null,
      configError: null,
    }),
  ).then((result) => {
    if (seq !== requestSeq) return
    inFlight = null
    revision += 1
    // 结论落地后重新计时：此后若出现空档，才说明用户离开过这处界面。
    hadSubscriberGap = false
    if (result.capability === null) {
      resetRetry()
      facts = {
        status: 'error',
        capability: null,
        credentialFallback: undefined,
        capabilityError: result.capabilityError,
        configError: result.configError,
        revision,
      }
      emit()
      return
    }
    facts = {
      status: 'ready',
      capability: result.capability,
      credentialFallback: result.config?.configured,
      capabilityError: null,
      configError: result.configError,
      revision,
    }
    emit()
    scheduleAssemblingRetry()
  })
  inFlight = promise
  return promise
}

/**
 * Whether the capability answer already carries the credential fact.
 *
 * A backend that reports neither field is the only case that still needs the
 * desktop config read, which is why that read is no longer unconditional.
 */
/**
 * 挂载时要不要读。
 *
 * 「同一应用生命周期内不重复请求相同能力状态」只在**读到可用结论**、或这次重挂载
 * 没有离开过界面（`hadSubscriberGap === false`，例如同一页里换视图、条件渲染）时
 * 成立：那时缓存就是答案，直接复用。
 *
 * 读到不可用结论并且中间出现过空档时再问一次——用户可能刚从设置里改完配置回来，
 * 把一份不可用结论一直缓存住会让界面停在「没有模型」（#943/#946）。读取失败
 * （`loading` / `error`）也不复用。同时挂载的多个消费者仍然只发一次请求：先到的那次
 * 已经 `inFlight`。
 */
function ensureLoaded(): void {
  if (inFlight) return
  if (facts.status === 'ready' && facts.capability && (isUsable(facts) || !hadSubscriberGap)) {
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

/**
 * 回到前台要不要重读。
 *
 * 「同一应用生命周期内不重复请求相同能力状态」意味着**同一份已就绪配置**不该因为
 * 切一次窗口就再打一遍接口；但用户刚在设置里改完配置再切回来时，界面必须重新问一次，
 * 否则会一直停在上一轮的「没有模型」（#943/#946）。两者的分界不是「有没有触发 focus」，
 * 而是**当前这份事实还够不够用**：
 * - 读取失败（`error`）：没有可用结论，重读；
 * - 本机配置读不到（`configError`）：少了凭证回落读法，重读；
 * - 结论是「用不了」：用户可能刚补好配置，重读；
 * - 装配中：退避轮询（{@link scheduleAssemblingRetry}）负责，焦点不插手，免得把预算打散；
 * - 已就绪且可用：缓存就是答案，不请求。
 */
function needsForegroundRefresh(): boolean {
  if (facts.status === 'error') return true
  if (facts.status === 'loading') return false
  if (facts.configError) return true
  if (assembling()) return false
  return !isUsable(facts)
}

function handleFocus(): void {
  if (!needsForegroundRefresh()) return
  void refreshModelReadiness()
}

function handleVisibility(): void {
  if (document.visibilityState !== 'visible') return
  if (!needsForegroundRefresh()) return
  void refreshModelReadiness()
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
      hadSubscriberGap = true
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
  hadSubscriberGap = false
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
