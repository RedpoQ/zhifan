/**
 * Agent 就绪判定（这次能不能发一条请求，以及为什么不能）的唯一所有者。
 *
 * 为什么单独一个模块：面板（`AgentDock`）、设置页（`AgentProviderSettings`）、
 * 学习线程页（`StudyThreadPage`）此前各自从 `AgentCapability` 的布尔字段里重算
 * 一遍「能不能发」，三处会在同一条服务端事实上给出不同结论（D-30）。判据复制
 * 一次就多一处会分叉的地方，所以顺序只在这里写一遍。
 *
 * 事实顺序由服务端定：`reason` 来自 `settings_service.resolve_reason`（#571），
 * 它就是「一次运行能不能开始」的答案，比客户端拿三个布尔再推一遍更权威。只有
 * 服务端还没报 `reason`（旧后端）或报了本客户端不认识的值时，才按**同一顺序**
 * 用布尔事实回落。
 *
 * 文案不在这里：`lib/model-guidance.ts` 是「为什么不可用」的唯一文案所有者，
 * 本模块只把 blocker 翻成它的 reason。
 */

import type { AgentCapability, AgentCapabilityReason } from '@/lib/api-types'
import { modelGuidance, type ModelGuidance, type ModelUnavailableReason } from '@/lib/model-guidance'

/** 不可发送的五种原因。`runtime-loading` 是「再读一次就好」，不是失败。 */
export type AgentBlockerStatus =
  | 'runtime-loading'
  | 'no-runtime'
  | 'no-profile'
  | 'no-active-provider'
  | 'no-credential'

/**
 * 就绪判定的**唯一结果**：要么可发送，要么一个具体 blocker。
 * 不返回布尔：布尔无法携带原因，调用方只能各自再推一遍（这正是 D-30 的由来）。
 */
export type AgentReadiness = { status: 'ready' } | { status: AgentBlockerStatus }

/**
 * 就绪判定的**一条规则**：服务端 reason、客户端 blocker 与「旧后端回落读法」写在同一行。
 * 三者不许各自维护：它们本来就是同一件事的三种说法。
 */
export type AgentReadinessRule = {
  /** 服务端 `resolve_reason` 的码。 */
  reason: AgentCapabilityReason
  blocker: AgentBlockerStatus
  /** 旧后端没报 `reason` 时用**同一顺序**读的那一位布尔事实。 */
  missing: (capability: AgentCapability, options: AgentReadinessOptions) => boolean
}

/**
 * 「这次能不能跑」的**唯一顺序**。
 *
 * 服务端 `resolve_reason`（#571）就是按这个顺序判的。旧后端不带 `reason`、或报了一个
 * 本客户端还不认识的码时，客户端按同一张表回落——**顺序只在这张表里写一次**。
 * 想加一条 blocker 或改顺序：只改这里；两张映射表由它派生。
 */
export const AGENT_READINESS_RULES: readonly AgentReadinessRule[] = [
  { reason: 'no_runtime', blocker: 'no-runtime', missing: (c) => !c.runtime_ready },
  { reason: 'no_profile', blocker: 'no-profile', missing: (c) => !c.profile_ready },
  {
    reason: 'no_active_provider',
    blocker: 'no-active-provider',
    missing: (c) => c.selectionReady === false,
  },
  {
    reason: 'no_credential',
    blocker: 'no-credential',
    // 三份读法的优先级是固定的：服务端字段 → 能认证 → 旧端点 `configured` → 不猜。
    missing: (c, options) =>
      !(c.credential_configured ?? c.authentication_ready ?? options.credentialFallback ?? false),
  },
]

/** 服务端 reason 码 → blocker。由 `AGENT_READINESS_RULES` 派生，避免第二份顺序。 */
const REASON_BLOCKER = Object.fromEntries(
  AGENT_READINESS_RULES.map((rule) => [rule.reason, rule.blocker]),
) as Record<AgentCapabilityReason, AgentBlockerStatus>

/** blocker → 用户文案的 reason。同样从那一张表派生。 */
const BLOCKER_REASON = Object.fromEntries(
  AGENT_READINESS_RULES.map((rule) => [rule.blocker, rule.reason]),
) as Record<AgentBlockerStatus, ModelUnavailableReason>

export type AgentReadinessOptions = {
  /**
   * 旧服务端不带任何凭证字段时，用同一个判据的另一份读法
   * （`GET /desktop/config/status` 的 `configured`）。缺省为 `false`：
   * 读不到就按「不能发」处理，不猜。
   */
  credentialFallback?: boolean
}

/**
 * 从能力事实派生就绪判定。
 *
 * 顺序与服务端 `resolve_reason` 一致：运行时 → 模型路由 → 已选服务商 → 凭证。
 * `assembling` 优先于 `reason`：装配中的 `reason` 是 `no_runtime`，但那是「再读
 * 一次」而不是「配了也没用」，面板据此自己重读。
 */
export function agentReadiness(
  capability: AgentCapability,
  options: AgentReadinessOptions = {},
): AgentReadiness {
  if (capability.runtime_state === 'assembling') return { status: 'runtime-loading' }

  // 服务端已经给了顺序的答案：不拿布尔再算一遍。未知值（比本客户端新的服务端）
  // 落到下面的表驱动回落，不回落到 ready。
  const blocker: AgentBlockerStatus | undefined = capability.reason
    ? REASON_BLOCKER[capability.reason]
    : undefined
  if (blocker) return { status: blocker }

  // 旧后端 / 未知 reason：按同一张表的**同一条顺序**读布尔事实。
  const broken = AGENT_READINESS_RULES.find((rule) => rule.missing(capability, options))
  if (broken) return { status: broken.blocker }
  return { status: 'ready' }
}

/** 「这次能不能发」。调用方想知道结果时就问它，不要自己比 status 字面量。 */
export function isAgentSendable(readiness: AgentReadiness): boolean {
  return readiness.status === 'ready'
}

/**
 * blocker → 用户文案的 reason（`null` = 可发送）。
 *
 * 这是 blocker 与 `model-guidance` 之间的**唯一**一对多出口：页面上要一个
 * `data-state` 或要一条 warning 时用它，别自己再比 `runtime_ready`。
 */
export function agentBlockedReason(readiness: AgentReadiness): ModelUnavailableReason | null {
  if (readiness.status === 'ready') return null
  // 装配中不是服务端的四个 reason 之一：它只说「再读一次就好」。
  if (readiness.status === 'runtime-loading') return 'runtime_loading'
  return BLOCKER_REASON[readiness.status] ?? 'unknown'
}

/** blocker 的用户文案（`null` = 可发送，没有原因要说）。 */
export function agentBlockedGuidance(readiness: AgentReadiness): ModelGuidance | null {
  const reason = agentBlockedReason(readiness)
  if (reason === null) return null
  return modelGuidance(reason)
}

/**
 * 凭证侧的三份事实，各自独立。
 *
 * `authenticationReady` 说的是「这条路由能认证」（含免密本地模型、环回地址），
 * `credentialStored` 说的是「这一行真的存了凭证」。两者不要互相替代：免密模型
 * 存的是 false / true，缺密钥的托管服务商是 false / false。
 */
export type AgentCredentialFacts = {
  /** `null` = 服务端还没报这个字段。 */
  authenticationReady: boolean | null
  credentialStored: boolean | null
  credentialReadable: boolean | null
  /** 存了凭证却读不出来（文件丢了/坏了/不属于本机）：只有重填密钥能解决。 */
  unreadable: boolean
}

export function agentCredentialFacts(capability: AgentCapability): AgentCredentialFacts {
  return {
    authenticationReady: capability.authentication_ready ?? null,
    credentialStored: capability.credentialConfigured ?? null,
    credentialReadable: capability.credentialReadable ?? null,
    unreadable:
      capability.authStatus === 'credential_unreadable' ||
      (capability.credentialConfigured === true && capability.credentialReadable === false),
  }
}
