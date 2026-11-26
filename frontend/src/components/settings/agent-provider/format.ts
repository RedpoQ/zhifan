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
 * 「测试连接」的一句话结论。四件事必须分得开：
 *
 * - 没探测到（`httpStatus` 为 null 且不可达）= 网络或地址不通；
 * - 探测到但被拒绝（401/403）= 密钥验证未通过；
 * - 列表可达、对话也通（`chatVerified`）= 已就绪；
 * - 列表可达、对话没验或被拒（`chatVerified` 为 false）= 别写成「已就绪」。
 *
 * `chatVerified` 缺失（旧后端）时按「未验证对话」显示：不把没测过的事说成好，
 * 也不制造一个它答不了的错误。
 *
 * 结果只用于这一次显示，不写库（后端 `.../test` 本身也不写）。
 */
export function describeConnectionTest(test: AgentProviderConnectionTest): string {
  if (test.reachable) {
    const parts: string[] = []
    if (test.chatVerified === true) {
      parts.push('已就绪')
      if (test.chatHttpStatus != null) parts.push(`对话 HTTP ${test.chatHttpStatus}`)
    } else if (test.chatVerified === false) {
      parts.push(test.chatMessage?.trim() || '模型列表可读，未验证对话')
    } else {
      parts.push('连接正常（未验证对话）')
      if (test.httpStatus !== null) parts.push(`HTTP ${test.httpStatus}`)
    }
    if (test.latencyMs !== null) parts.push(`耗时 ${test.latencyMs}ms`)
    parts.push(`获取到 ${test.modelIds.length} 个模型`)
    return parts.join(' · ')
  }
  if (test.httpStatus === 401 || test.httpStatus === 403) {
    return `密钥验证未通过（状态码 ${test.httpStatus}）`
  }
  if (test.httpStatus === null) {
    return '无法连接到该地址，请检查网络或服务地址'
  }
  return `服务返回异常（状态码 ${test.httpStatus}）`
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
