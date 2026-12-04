import type { AgentCapability, AgentProvider } from '@/lib/api-types'

/**
 * 「当前默认服务商没有可用凭据，但另一个已经配好」这一事实的唯一判定。
 *
 * 为什么需要它：能力端点只说 `no_credential`，不说**是谁**缺凭据。用户刚给
 * OpenCode Go 填好密钥后，默认服务商仍然是 DeepSeek，界面只说「选中的提供商
 * 缺少可用的 API Key」，读起来像是刚填的那条没生效。面板和设置页必须能点名
 * 当前默认服务商，并在有可切换目标时直接给出那一步。
 *
 * 判据顺序：后端 `reason` / `authStatus` 是权威事实；`credentialReadable` 是同一
 * 事实的布尔形态（旧后端不带时不影响）。**不要**用 `credentialConfigured`：
 * 一条指向已丢失密钥的 provider 行会同时是「configured=true、readable=false」，
 * 拿它判断会把「密钥不可读」误报成「已就绪」。
 */

/** 服务商是否真的能发起请求（密钥可读，或本地免密已就绪）。 */
export function providerUsable(provider: AgentProvider): boolean {
  if (provider.credentialReadable === true) return true
  return provider.authStatus === 'ready' || provider.authStatus === 'ready_keyless_local'
}

/** 当前默认服务商缺少可用凭据。 */
export function activeCredentialUnusable(capability: AgentCapability | null | undefined): boolean {
  if (!capability) return false
  if (capability.reason === 'no_credential') return true
  if (capability.authStatus === 'credential_unreadable') return true
  return capability.credentialReadable === false
}

export type ProviderSwitchSuggestion = {
  /** 当前默认服务商的 id；用户从未选择过时为 `null`。 */
  activeProviderId: string | null
  /** 用于点名的一句话（找不到名字时回落到 id）。 */
  activeName: string
  /** 已经配好、可以直接切过去的服务商。 */
  candidate: AgentProvider
  /** 为甚么要看这条建议：缺凭据，还是启动了但连不通。 */
  reason: ProviderSwitchReason
}

/**
 * 当前默认服务商不可用的两种原因。文案不同，因为用户要做的动作不同：
 * `no-credential` 是填错了字段，`unreachable` 是请求被拒（键失效、地址变了、服务挂了）。
 */
export type ProviderSwitchReason = 'no-credential' | 'unreachable'

/**
 * 启动探测说「问了，被拒了」——并且这个结论确实是当前默认服务商的。
 *
 * `providerConnectivity.providerId` 是**被探测的那个**服务商，不是当前选中
 * 的那个：用户切换后，旧结论不得当成新服务商的状态（#413）。
 */
export function activeProviderUnreachable(
  capability: AgentCapability | null | undefined,
): boolean {
  const connectivity = capability?.providerConnectivity
  if (!connectivity || connectivity.status !== 'unreachable') return false
  if (!connectivity.providerId) return true
  return connectivity.providerId === (capability?.activeProviderId ?? null)
}

/**
 * 默认服务商不可用、且存在可用的其它服务商时，给出建议目标；否则 `null`。
 *
 * 只在**确实有别的服务商可用**时返回：没有候选时不制造一个点了也没用的按钮，
 * 仍由设置页的填写流程负责。
 */
export function suggestProviderSwitch(
  capability: AgentCapability | null | undefined,
  providers: readonly AgentProvider[],
): ProviderSwitchSuggestion | null {
  const reason: ProviderSwitchReason | null = activeCredentialUnusable(capability)
    ? 'no-credential'
    : activeProviderUnreachable(capability)
      ? 'unreachable'
      : null
  if (reason === null) return null
  const activeProviderId = capability?.activeProviderId ?? null
  const candidate = providers.find(
    (provider) => provider.providerId !== activeProviderId && providerUsable(provider),
  )
  if (!candidate) return null
  const activeName =
    providers.find((provider) => provider.providerId === activeProviderId)?.name ??
    capability?.providerConnectivity?.providerName?.trim() ??
    activeProviderId ??
    '当前默认服务商'
  return { activeProviderId, activeName, candidate, reason }
}

/**
 * 一次失败运行属于哪个服务商。
 *
 * 运行错误信息已经带着 `[provider=<名称>/<id>, model=…, endpoint=…]`（后端
 * `provider_failures.with_provider_context`），那是唯一在场证据。`null` = 消息没有
 * 写明归属（旧记录或上游原话），调用方不得因此把它当成当前服务商的失败。
 */
export function failedRunProvider(message: string | null | undefined): {
  providerId: string
  providerName: string | null
} | null {
  if (!message) return null
  const match = /provider=([^,\]]+)/.exec(message)
  if (!match) return null
  const who = match[1].trim()
  if (!who) return null
  const slash = who.lastIndexOf('/')
  if (slash === -1) return { providerId: who, providerName: null }
  const providerName = who.slice(0, slash).trim()
  const providerId = who.slice(slash + 1).trim()
  if (!providerId) return null
  return {
    providerId,
    providerName: providerName && providerName !== providerId ? providerName : null,
  }
}
