import { describe, expect, it } from 'vitest'

import {
  connectionTone,
  describeConnectionTest,
  formatAmount,
  formatCost,
  formatCoverage,
  formatTokens,
} from './format'

const baseTotals = {
  calls: 3,
  measuredCalls: 3,
  unknownCalls: 0,
  partialCalls: 0,
  partial: false,
  usageSource: 'provider' as const,
  promptTokens: 120,
  completionTokens: 30,
  totalTokens: 150,
  pricedCalls: 3,
  unpricedCalls: 0,
  cost: 0.000123,
  costCurrency: 'CNY',
  priceVersion: 'v1',
  costSource: 'estimated' as const,
}

describe('formatTokens', () => {
  it('shows a missing measurement as 未返回 and a measured zero as 0', () => {
    expect(formatTokens(null)).toBe('未返回')
    expect(formatTokens(0)).toBe('0')
    expect(formatTokens(12345)).toBe('12,345')
  })
})

describe('formatCost', () => {
  it('separates no calls, no measurement, no price and a real zero', () => {
    expect(formatCost({ ...baseTotals, calls: 0, measuredCalls: 0, unpricedCalls: 0, cost: null, costCurrency: null })).toBe('暂无调用')
    expect(formatCost({ ...baseTotals, cost: null, costCurrency: null, unpricedCalls: 3 })).toBe('未设单价')
    expect(formatCost({ ...baseTotals, cost: null, costCurrency: null, unpricedCalls: 0 })).toBe('无法估算')
    expect(formatCost({ ...baseTotals, cost: 0, costCurrency: 'CNY' })).toBe('CNY 0.00')
  })

  it('never rounds a tiny cost down to zero', () => {
    expect(formatAmount(0.0000001)).toBe('<0.000001')
    expect(formatAmount(0.000123)).toBe('0.000123')
  })
})

describe('formatCoverage', () => {
  it('names the calls that make the sum partial and simplifies full coverage', () => {
    expect(formatCoverage({ ...baseTotals, calls: 3, measuredCalls: 3, unknownCalls: 0, partialCalls: 0 })).toBe(
      '3 次调用',
    )
    expect(formatCoverage({ ...baseTotals, calls: 4, measuredCalls: 2, unknownCalls: 1, partialCalls: 1 })).toBe(
      '4 次调用 · 2 次含用量 · 1 次未返回用量 · 1 次用量不完整',
    )
  })
})

describe('describeConnectionTest', () => {
  it('says 已就绪 only when a real chat completion came back', () => {
    expect(
      describeConnectionTest({
        reachable: true,
        httpStatus: 200,
        latencyMs: 321,
        modelIds: ['a', 'b'],
        message: '',
        chatVerified: true,
        chatHttpStatus: 200,
        chatMessage: 'HTTP 200，对话可用',
      }),
    ).toBe('已就绪 · 对话 HTTP 200 · 耗时 321ms · 获取到 2 个模型')
  })

  it('shows separate chat latency instead of misreporting /models latency', () => {
    expect(
      describeConnectionTest({
        reachable: true,
        httpStatus: 200,
        latencyMs: 5,
        chatLatencyMs: 3710,
        modelIds: ['a', 'b'],
        message: '',
        chatVerified: true,
        chatHttpStatus: 200,
        chatMessage: 'HTTP 200，对话可用',
      }),
    ).toBe('已就绪 · 对话 HTTP 200 · 对话耗时 3710ms · 列表 5ms · 获取到 2 个模型')
  })

  it('does not call a readable list but refused chat "ready"', () => {
    const text = describeConnectionTest({
      reachable: true,
      httpStatus: 200,
      latencyMs: 88,
      modelIds: ['mimo'],
      message: '模型列表可读，但对话被拒（HTTP 401）',
      chatVerified: false,
      chatHttpStatus: 401,
      chatMessage: '模型列表可读，但对话被拒（HTTP 401）',
      chatErrorCode: 'AUTH_INVALID',
    })
    expect(text).toBe('模型列表可读，但对话被拒（HTTP 401） · 耗时 88ms · 获取到 1 个模型')
    expect(text).not.toContain('已就绪')
  })

  it('says a 401 that carried no key is not a refused key (#75/#153)', () => {
    // 地址变更后旧密钥不会发到新地址：服务端回 401，但错不在密钥。
    const mismatch = describeConnectionTest({
      reachable: true,
      httpStatus: 200,
      latencyMs: 12,
      modelIds: ['a'],
      message: '',
      chatVerified: false,
      chatHttpStatus: null,
      chatMessage: '模型列表可读，未验证对话：已保存的密钥属于另一个服务地址，请重新填写 Key',
      authDelivery: 'mismatch',
    })
    expect(mismatch).toContain('未发送密钥（已保存的密钥属于另一个服务地址）')
    expect(mismatch).not.toContain('已就绪')

    const sent = describeConnectionTest({
      reachable: true,
      httpStatus: 200,
      latencyMs: 12,
      modelIds: ['a'],
      message: '',
      chatVerified: true,
      chatHttpStatus: 200,
      authDelivery: 'sent',
    })
    expect(sent).not.toContain('未发送密钥')
  })

  it('lists the two URLs the probe actually called', () => {
    const text = describeConnectionTest({
      reachable: false,
      httpStatus: 403,
      latencyMs: null,
      modelIds: [],
      message: '',
      providerName: 'DeepSeek',
      modelId: 'deepseek-chat',
      endpoint: 'api.deepseek.com/v1',
      modelsEndpoint: 'api.deepseek.com/v1/models',
      authDelivery: 'sent',
    })
    expect(text).toContain('Models: api.deepseek.com/v1/models')
    expect(text).not.toContain('Chat:')
    expect(text).not.toContain('未发送密钥')
  })

  it('falls back to a plain sentence when the server gave no chat message', () => {
    expect(
      describeConnectionTest({
        reachable: true,
        httpStatus: 200,
        latencyMs: null,
        modelIds: [],
        message: '',
        chatVerified: false,
        chatMessage: '',
      }),
    ).toBe('模型列表可读，未验证对话 · 获取到 0 个模型')
  })

  it('keeps the old wording for a server that predates chatVerified', () => {
    expect(
      describeConnectionTest({
        reachable: true,
        httpStatus: 200,
        latencyMs: 321,
        modelIds: ['a', 'b'],
        message: '',
      }),
    ).toBe('连接正常（未验证对话） · HTTP 200 · 耗时 321ms · 获取到 2 个模型')
  })

  it('distinguishes an auth refusal from a network failure', () => {
    expect(
      describeConnectionTest({ reachable: false, httpStatus: 401, latencyMs: null, modelIds: [], message: '' }),
    ).toBe('密钥验证未通过（状态码 401）')
    expect(
      describeConnectionTest({ reachable: false, httpStatus: null, latencyMs: null, modelIds: [], message: '' }),
    ).toContain('无法连接到该地址')
    expect(
      describeConnectionTest({ reachable: false, httpStatus: 500, latencyMs: null, modelIds: [], message: '' }),
    ).toBe('服务返回异常（状态码 500）')
  })

  it('does not blame the API key on HTTP 403 and includes sanitized provider/model/endpoint context', () => {
    const empty403 = describeConnectionTest({
      reachable: false,
      httpStatus: 403,
      latencyMs: null,
      modelIds: [],
      message: '',
      providerName: 'MiMo',
      modelId: 'mimo-v2.5-pro',
      endpoint: 'api.xiaomimimo.com/v1',
    })
    expect(empty403).not.toContain('密钥验证未通过')
    expect(empty403).toContain('403')
    expect(empty403).toContain('MiMo')
    expect(empty403).toContain('mimo-v2.5-pro')
    expect(empty403).toContain('api.xiaomimimo.com/v1')

    const detailed403 = describeConnectionTest({
      reachable: false,
      httpStatus: 403,
      latencyMs: null,
      modelIds: [],
      message: 'HTTP 403: IP not allowed',
      providerName: 'MiMo',
      modelId: 'mimo-v2.5-pro',
      endpoint: 'api.xiaomimimo.com/v1',
    })
    expect(detailed403).toContain('IP not allowed')
    expect(detailed403).not.toContain('密钥验证未通过')
  })
})

describe('connectionTone', () => {
  it('never paints a refused chat green', () => {
    expect(
      connectionTone({ reachable: true, chatVerified: false, httpStatus: 200, latencyMs: 9, modelIds: [], message: '' }),
    ).toBe('warn')
    expect(
      connectionTone({ reachable: true, chatVerified: true, httpStatus: 200, latencyMs: 9, modelIds: [], message: '' }),
    ).toBe('ok')
    expect(
      connectionTone({ reachable: false, httpStatus: 401, latencyMs: null, modelIds: [], message: '' }),
    ).toBe('error')
  })
})
