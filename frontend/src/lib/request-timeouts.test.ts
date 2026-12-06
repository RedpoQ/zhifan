import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createRun } from '@/lib/clients/agent'
import { generateUnitExplanation } from '@/lib/clients/artifacts'
import { generatePracticePack } from '@/lib/clients/study-threads'
import { generateQuestions } from '@/lib/api'
import { MODEL_ACTION_BUDGETS } from '@/lib/model-budgets.generated'
import {
  AGENT_RUN_START_TIMEOUT_MS,
  EXPLAINER_GENERATION_TIMEOUT_MS,
  PRACTICE_PACK_TIMEOUT_MS,
  QUESTION_GENERATION_TIMEOUT_MS,
  REQUEST_BUDGET_MARGIN_MS,
  requestWindowMs,
} from '@/lib/request-timeouts'

/**
 * #149 R-02：慢路由必须自己声明等待上限。
 *
 * 传输层默认值只覆盖「没有声明的调用」。这些请求的后端预算比默认值长，若跟着默认
 * 值走，前端就会先判死、后端还在跑（「响应超时，请重试」+ 后台照旧提交/计费）。
 * 断言的是「调用点真的把上限发出去了」，以及「上限确实由登记表推导」——不是常量本身
 * 各写一份数字（#527）。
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
  it('解释器等满「后端预算 × 尝试次数」再加余量', async () => {
    await generateUnitExplanation({ learningUnitId: 'unit-1' })
    expect(sentTimeout()).toBe(EXPLAINER_GENERATION_TIMEOUT_MS)
    expect(EXPLAINER_GENERATION_TIMEOUT_MS).toBe(
      requestWindowMs('explainer'),
    )
  })

  it('练习包覆盖两次模型调用再加余量', async () => {
    await generatePracticePack('thread-1')
    expect(sentTimeout()).toBe(PRACTICE_PACK_TIMEOUT_MS)
    expect(MODEL_ACTION_BUDGETS.practice_pack.attempts).toBe(2)
    expect(PRACTICE_PACK_TIMEOUT_MS).toBe(
      MODEL_ACTION_BUDGETS.practice_pack.timeoutSeconds * 2 * 1000 + REQUEST_BUDGET_MARGIN_MS,
    )
  })

  it('新建 run 等满 launch 握手（30 s）再加余量', async () => {
    await createRun({ conversationId: 'conv-1', input: '你好' })
    expect(sentTimeout()).toBe(AGENT_RUN_START_TIMEOUT_MS)
    expect(AGENT_RUN_START_TIMEOUT_MS).toBe(30_000 + REQUEST_BUDGET_MARGIN_MS)
  })

  it('出题等满一次模型调用再加余量', async () => {
    await generateQuestions('unit-1')
    expect(sentTimeout()).toBe(QUESTION_GENERATION_TIMEOUT_MS)
    expect(QUESTION_GENERATION_TIMEOUT_MS).toBe(
      requestWindowMs('question_generation'),
    )
  })

  it('每个窗口都是「登记表 × 尝试次数 + 同一个余量」', () => {
    // 独立算一遍，不借用 requestWindowMs：窗口必须能从后端登记表直接推出来。
    const fromRow = (row: { timeoutSeconds: number; attempts: number }) =>
      row.timeoutSeconds * 1000 * row.attempts + REQUEST_BUDGET_MARGIN_MS

    expect(EXPLAINER_GENERATION_TIMEOUT_MS).toBe(fromRow(MODEL_ACTION_BUDGETS.explainer))
    expect(PRACTICE_PACK_TIMEOUT_MS).toBe(fromRow(MODEL_ACTION_BUDGETS.practice_pack))
    expect(QUESTION_GENERATION_TIMEOUT_MS).toBe(
      fromRow(MODEL_ACTION_BUDGETS.question_generation),
    )
    expect(AGENT_RUN_START_TIMEOUT_MS - 30_000).toBe(REQUEST_BUDGET_MARGIN_MS)
  })

  it('窗口严格大于后端预算：前端不得先判死', () => {
    for (const [action, row] of Object.entries(MODEL_ACTION_BUDGETS)) {
      expect(requestWindowMs(action as keyof typeof MODEL_ACTION_BUDGETS)).toBeGreaterThan(
        row.timeoutSeconds * 1000 * row.attempts,
      )
    }
  })

  it('练习包的窗口必须容下 2 × 120 s 的后端预算', () => {
    expect(PRACTICE_PACK_TIMEOUT_MS).toBeGreaterThan(240_000)
  })
})
