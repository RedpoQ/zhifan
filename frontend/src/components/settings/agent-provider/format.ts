import type { AgentProviderConnectionTest, AgentUsageTotals } from '@/lib/api-types'

/**
 * 用量与金额格式化的唯一出口（本区块内）。
 *
 * 两条规则写在类型里也写在文案里：
 * - `null` 是「未返回用量」，不是 0。后端在「没有返回」时给 `null`，在「真实为 0」
 *   时给 `0`；这里把两者显示成不同的字，任何调用点都不许自己补 0。
 * - 费用不带币种就不显示数字。币种不同不合并（后端已经因为多币种给 `null`）。
 */

const tokenFormatter = new Intl.NumberFormat('zh-CN')

const amountFormatter = new Intl.NumberFormat('zh-CN', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 6,
})

/** `null` → 「未返回」；真实 0 → 「0」。 */
export function formatTokens(value: number | null): string {
  if (value === null) return '未返回'
  return tokenFormatter.format(value)
}

/** 金额本身：低于可显示精度时明说「<0.000001」，不四舍五入成 0.00。 */
export function formatAmount(value: number): string {
  const text = amountFormatter.format(value)
  if (value > 0 && /^0?\.0+$/.test(text)) return '<0.000001'
  return text
}

type CostFacts = Pick<
  AgentUsageTotals,
  'cost' | 'costCurrency' | 'calls' | 'measuredCalls' | 'unpricedCalls'
>

/**
 * 费用一句话。三种「不是 0」的状态必须分开：
 * 没有调用 / 有调用但没返回用量 / 有用量但未设单价。
 */
export function formatCost(facts: CostFacts): string {
  if (facts.calls === 0) return '暂无调用'
  if (facts.cost !== null && facts.costCurrency) {
    return `${facts.costCurrency} ${formatAmount(facts.cost)}`
  }
  if (facts.cost !== null) return formatAmount(facts.cost)
  if (facts.unpricedCalls > 0) return '未设单价'
  return '无法估算'
}

/** 覆盖度一行：让「部分未返回」不会被当成完整的合计。 */
export function formatCoverage(
  facts: Pick<AgentUsageTotals, 'calls' | 'measuredCalls' | 'unknownCalls' | 'partialCalls'>,
): string {
  if (facts.calls === 0) return '暂无调用'
  if (facts.unknownCalls === 0 && facts.partialCalls === 0) {
    return `${facts.calls} 次调用`
  }
  const parts = [`${facts.calls} 次调用`, `${facts.measuredCalls} 次含用量`]
  if (facts.unknownCalls > 0) parts.push(`${facts.unknownCalls} 次未返回用量`)
  if (facts.partialCalls > 0) parts.push(`${facts.partialCalls} 次用量不完整`)
  return parts.join(' · ')
}

/** 每百万词元的单价（价格编辑器与列表共用一种写法）。 */
export function formatPricePerMtok(value: number, currency: string): string {
  return `${currency} ${formatAmount(value)} / 百万词元`
}

/**
 * 「测试连接」的一句话结论：
 *
 * - 不可达时优先呈现服务端返回的诊断上下文（不含密钥），仅在无详情时按状态码给谨慎提示，
 *   不将 403/404 武断归因为密钥无效；
 * - 列表可达且 `chatVerified === true` 时显示「已就绪」；
 * - 列表可达但对话未验证或被拒时，明确区分为「模型列表可访问 / 对话失败」并附带诊断信息。
 */
function probeDiagnosticContext(test: AgentProviderConnectionTest): string {
  const parts: string[] = []
  const provider = test.providerName?.trim() || test.providerId?.trim()
  if (provider) parts.push(`Provider: ${provider}`)
  if (test.modelId?.trim()) parts.push(`Model: ${test.modelId.trim()}`)
  if (test.endpoint?.trim()) parts.push(`Endpoint: ${test.endpoint.trim()}`)
  // 两个实际请求地址各自列出：探测打的是哪个地址，就等于验证了哪个地址。
  if (test.modelsEndpoint?.trim()) parts.push(`Models: ${test.modelsEndpoint.trim()}`)
  if (test.chatEndpoint?.trim()) parts.push(`Chat: ${test.chatEndpoint.trim()}`)
  return parts.length > 0 ? `（${parts.join(' · ')}）` : ''
}

/**
 * 密钥是否随请求发出。`missing` / `mismatch` 时服务端回 401 不代表密钥被拒：
 * 那次请求根本没带密钥（地址变了或没填），用户要做的动作是重填（#75/#153）。
 */
export function describeAuthDelivery(test: AgentProviderConnectionTest): string | null {
  switch (test.authDelivery) {
    case 'mismatch':
      return '未发送密钥（已保存的密钥属于另一个服务地址）'
    case 'missing':
      return '未发送密钥（没有可用密钥）'
    case 'sent':
      return null
    default:
      return null
  }
}

export function describeConnectionTest(test: AgentProviderConnectionTest): string {
  const ctx = probeDiagnosticContext(test)
  const delivery = describeAuthDelivery(test)
  if (test.reachable) {
    const parts: string[] = []
    if (delivery) parts.push(delivery)
    if (test.chatVerified === true) {
      parts.push('已就绪')
      if (test.chatHttpStatus != null) parts.push(`对话 HTTP ${test.chatHttpStatus}`)
    } else if (test.chatVerified === false) {
      parts.push(test.chatMessage?.trim() || '模型列表可读，未验证对话')
    } else {
      parts.push('连接正常（未验证对话）')
      if (test.httpStatus !== null) parts.push(`HTTP ${test.httpStatus}`)
    }
    if (test.chatLatencyMs != null) {
      parts.push(`对话耗时 ${test.chatLatencyMs}ms`)
      if (test.latencyMs !== null) parts.push(`列表 ${test.latencyMs}ms`)
    } else if (test.latencyMs !== null) {
      parts.push(`耗时 ${test.latencyMs}ms`)
    }
    parts.push(`获取到 ${test.modelIds.length} 个模型`)
    const summary = parts.join(' · ')
    return test.chatVerified === false && test.chatErrorCode && ctx ? `${summary}${ctx}` : summary
  }
  const backendMessage = test.message?.trim()
  if (backendMessage) {
    if (delivery && !backendMessage.includes(delivery)) {
      return `${backendMessage}${ctx} · ${delivery}`
    }
    return backendMessage.includes('endpoint=') || !ctx
      ? backendMessage
      : `${backendMessage}${ctx}`
  }
  if (test.httpStatus === 401) {
    return `密钥验证未通过（状态码 401）${ctx}`
  }
  if (test.httpStatus === 403) {
    return `请求被服务拒绝（状态码 403，可能是权限、配额或模型限制）${ctx}`
  }
  if (test.httpStatus === 404) {
    return `未找到对应接口（状态码 404，请核对服务地址）${ctx}`
  }
  if (test.httpStatus === null) {
    return `无法连接到该地址，请检查网络或服务地址${ctx}`
  }
  return `服务返回异常（状态码 ${test.httpStatus}）${ctx}`
}

/**
 * 测试结果的语气，供样式分支使用：同一份三态结论，颜色不能比字更乐观。
 * 「列表可读、对话被拒」不是成功色，否则用户只会看颜色。
 */
export type ConnectionTone = 'ok' | 'warn' | 'error'

export function connectionTone(test: AgentProviderConnectionTest): ConnectionTone {
  if (!test.reachable) return 'error'
  return test.chatVerified === false ? 'warn' : 'ok'
}
