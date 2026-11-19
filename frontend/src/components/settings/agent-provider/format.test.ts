import { describe, expect, it } from 'vitest'

import {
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
  it('reports reachable with status, latency and model count', () => {
    expect(
      describeConnectionTest({
        reachable: true,
        httpStatus: 200,
        latencyMs: 321,
        modelIds: ['a', 'b'],
        message: '',
      }),
    ).toBe('可达 · HTTP 200 · 321ms · 返回 2 个模型')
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
