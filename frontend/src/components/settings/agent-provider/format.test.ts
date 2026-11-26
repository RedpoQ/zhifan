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
  it('shows a missing measurement as 未测量 and a measured zero as 0', () => {
    expect(formatTokens(null)).toBe('未测量')
    expect(formatTokens(0)).toBe('0')
    expect(formatTokens(12345)).toBe('12,345')
  })
})

describe('formatCost', () => {
  it('separates no calls, no measurement, no price and a real zero', () => {
    expect(formatCost({ ...baseTotals, calls: 0, measuredCalls: 0, unpricedCalls: 0, cost: null, costCurrency: null })).toBe('暂无调用')
    expect(formatCost({ ...baseTotals, cost: null, costCurrency: null, unpricedCalls: 3 })).toBe('未配置价格')
    expect(formatCost({ ...baseTotals, cost: null, costCurrency: null, unpricedCalls: 0 })).toBe('未测量')
    expect(formatCost({ ...baseTotals, cost: 0, costCurrency: 'CNY' })).toBe('CNY 0.00')
  })

  it('never rounds a tiny cost down to zero', () => {
    expect(formatAmount(0.0000001)).toBe('<0.000001')
    expect(formatAmount(0.000123)).toBe('0.000123')
  })
})

describe('formatCoverage', () => {
  it('names the calls that make the sum partial', () => {
    expect(formatCoverage({ ...baseTotals, calls: 4, measuredCalls: 2, unknownCalls: 1, partialCalls: 1 })).toBe(
      '4 次调用 · 2 次已测量 · 1 次未测量 · 1 次字段不全',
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
    ).toBe('已就绪 · 对话 HTTP 200 · 321ms · 返回 2 个模型')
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
    expect(text).toBe('模型列表可读，但对话被拒（HTTP 401） · 88ms · 返回 1 个模型')
    expect(text).not.toContain('已就绪')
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
    ).toBe('模型列表可读，未验证对话 · 返回 0 个模型')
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
    ).toBe('可达（未验证对话） · HTTP 200 · 321ms · 返回 2 个模型')
  })

  it('distinguishes an auth refusal from a network failure', () => {
    expect(
      describeConnectionTest({ reachable: false, httpStatus: 401, latencyMs: null, modelIds: [], message: '' }),
    ).toBe('鉴权失败（HTTP 401）')
    expect(
      describeConnectionTest({ reachable: false, httpStatus: null, latencyMs: null, modelIds: [], message: '' }),
    ).toContain('网络不通')
    expect(
      describeConnectionTest({ reachable: false, httpStatus: 500, latencyMs: null, modelIds: [], message: '' }),
    ).toBe('Provider 返回 HTTP 500')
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
