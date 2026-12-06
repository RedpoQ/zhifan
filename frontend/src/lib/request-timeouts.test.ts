import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createRun } from '@/lib/clients/agent'
import { generateUnitExplanation } from '@/lib/clients/artifacts'
import { generatePracticePack } from '@/lib/clients/study-threads'
import { generateQuestions } from '@/lib/api'
import {
  AGENT_RUN_START_TIMEOUT_MS,
  EXPLAINER_GENERATION_TIMEOUT_MS,
  PRACTICE_PACK_TIMEOUT_MS,
  QUESTION_GENERATION_TIMEOUT_MS,
  REQUEST_BUDGET_MARGIN_MS,
} from '@/lib/request-timeouts'

/**
 * #149 R-02：慢路由必须自己声明等待上限。
 *
 * 传输层默认值只覆盖「没有声明的调用」。这些请求的后端预算比默认值长，若跟着默认
 * 值走，前端就会先判死、后端还在跑（「响应超时，请重试」+ 后台照旧提交/计费）。
 * 断言的是「调用点真的把上限发出去了」，不是常量本身。
 */

const transport = vi.hoisted(() => ({ send: vi.fn(), kind: 'http' as const }))

vi.mock('@/lib/transport', () => ({ getTransport: () => transport }))

function respond(body: unknown) {
  return { status: 200, contentType: 'application/json', text: JSON.stringify(body) }
}

function sentTimeout(): number | undefined {
  const [request] = transport.send.mock.calls.at(-1) as [{ timeoutMs?: number }]
  return request.timeoutMs
}

beforeEach(() => {
  transport.send.mockReset()
  transport.send.mockResolvedValue(respond({}))
})

describe('慢路由的等待上限', () => {
  it('解释器生成等满后端预算（120 s）再加余量', async () => {
    await generateUnitExplanation({ learningUnitId: 'unit-1' })
    expect(sentTimeout()).toBe(EXPLAINER_GENERATION_TIMEOUT_MS)
    expect(EXPLAINER_GENERATION_TIMEOUT_MS).toBeGreaterThan(120_000)
  })

  it('练习包生成覆盖两次模型调用（2 × 120 s）再加余量', async () => {
    await generatePracticePack('thread-1')
    expect(sentTimeout()).toBe(PRACTICE_PACK_TIMEOUT_MS)
    expect(PRACTICE_PACK_TIMEOUT_MS).toBeGreaterThan(240_000)
  })

  it('新建 run 等满 launch 握手（30 s）再加余量', async () => {
    await createRun({ conversationId: 'conv-1', input: '你好' })
    expect(sentTimeout()).toBe(AGENT_RUN_START_TIMEOUT_MS)
    expect(AGENT_RUN_START_TIMEOUT_MS).toBeGreaterThan(30_000)
  })

  it('出题等满一次模型调用（120 s）再加余量', async () => {
    await generateQuestions('unit-1')
    expect(sentTimeout()).toBe(QUESTION_GENERATION_TIMEOUT_MS)
    expect(QUESTION_GENERATION_TIMEOUT_MS).toBeGreaterThan(120_000)
  })

  it('余量是一个固定值，不是每处各写一个数', () => {
    expect(EXPLAINER_GENERATION_TIMEOUT_MS - 120_000).toBe(REQUEST_BUDGET_MARGIN_MS)
    expect(PRACTICE_PACK_TIMEOUT_MS - 240_000).toBe(REQUEST_BUDGET_MARGIN_MS)
    expect(AGENT_RUN_START_TIMEOUT_MS - 30_000).toBe(REQUEST_BUDGET_MARGIN_MS)
    expect(QUESTION_GENERATION_TIMEOUT_MS - 120_000).toBe(REQUEST_BUDGET_MARGIN_MS)
  })
})
