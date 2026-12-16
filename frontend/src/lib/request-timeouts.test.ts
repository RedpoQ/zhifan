import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createRun } from '@/lib/clients/agent'
import { generateUnitExplanation } from '@/lib/clients/artifacts'
import { createBackup, restoreBackup } from '@/lib/clients/backups'
import { generatePracticePack } from '@/lib/clients/study-threads'
import { generateLearningUnits, generateQuestions, reprocessDocument } from '@/lib/api'
import { MODEL_ACTION_BUDGETS } from '@/lib/model-budgets.generated'
import {
  AGENT_RUN_START_TIMEOUT_MS,
  BACKUP_CREATE_TIMEOUT_MS,
  BACKUP_RESTORE_TIMEOUT_MS,
  DOCUMENT_REPROCESS_TIMEOUT_MS,
  EXPLAINER_GENERATION_TIMEOUT_MS,
  LEARNING_UNIT_GENERATION_TIMEOUT_MS,
  PRACTICE_PACK_TIMEOUT_MS,
  QUESTION_GENERATION_TIMEOUT_MS,
  REQUEST_BUDGET_MARGIN_MS,
  requestWindowMs,
} from '@/lib/request-timeouts'
import { HTTP_DEFAULT_TIMEOUT_MS } from '@/lib/transport'

/**
 * #149 R-02：慢路由必须自己声明等待上限。
 *
 * 传输层默认值只覆盖「没有声明的调用」。这些请求的后端预算比默认值长，若跟着默认
 * 值走，前端就会先判死、后端还在跑（「响应超时，请重试」+ 后台照旧提交/计费）。
 * 断言的是「调用点真的把上限发出去了」，以及「上限确实由登记表推导」——不是常量本身
 * 各写一份数字（#527）。
 */

const transport = vi.hoisted(() => ({ send: vi.fn(), kind: 'http' as const }))

// 只替掉 `getTransport`：`HTTP_DEFAULT_TIMEOUT_MS` 这类真实导出要保持原值，才能断言
// 「声明的窗口不低于兜底」（#538）。
vi.mock('@/lib/transport', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/transport')>()),
  getTransport: () => transport,
}))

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

/**
 * #538：不调用模型的本地长活（重解析 / 生成学习单元 / 建备份 / #713 恢复备份）原先都在吃
 * 60 s 传输兜底——前端先判死，后端还在写。这里钉两件事：调用点真的把窗口发出去了，以及
 * 窗口不低于兜底、备份/恢复窗口覆盖「整库复制」所以比另两条大。
 */
describe('非模型长活的等待上限', () => {
  it('重新解析资料带上自己的窗口', async () => {
    await reprocessDocument('doc-1')
    expect(sentTimeout()).toBe(DOCUMENT_REPROCESS_TIMEOUT_MS)
  })

  it('生成学习单元带上自己的窗口', async () => {
    await generateLearningUnits('doc-1')
    expect(sentTimeout()).toBe(LEARNING_UNIT_GENERATION_TIMEOUT_MS)
  })

  it('创建备份带上自己的窗口', async () => {
    // 建备份的响应要能解出 snapshotId，否则 client 在拿到窗口前就抛解析错误。
    transport.send.mockResolvedValue(respond({ snapshotId: 'snap-1' }))
    await createBackup()
    expect(sentTimeout()).toBe(BACKUP_CREATE_TIMEOUT_MS)
  })

  it('恢复备份带上自己的窗口', async () => {
    // 恢复的响应同样要能解出 snapshotId，并显式确认覆盖当前数据。
    transport.send.mockResolvedValue(respond({ snapshotId: 'snap-1' }))
    await restoreBackup('snap-1')
    expect(sentTimeout()).toBe(BACKUP_RESTORE_TIMEOUT_MS)
  })

  it('三个窗口都不低于 60 s 兜底，备份窗口比另两条大', () => {
    expect(DOCUMENT_REPROCESS_TIMEOUT_MS).toBeGreaterThanOrEqual(HTTP_DEFAULT_TIMEOUT_MS)
    expect(LEARNING_UNIT_GENERATION_TIMEOUT_MS).toBeGreaterThanOrEqual(HTTP_DEFAULT_TIMEOUT_MS)
    expect(BACKUP_CREATE_TIMEOUT_MS).toBeGreaterThanOrEqual(HTTP_DEFAULT_TIMEOUT_MS)
    expect(BACKUP_RESTORE_TIMEOUT_MS).toBeGreaterThanOrEqual(HTTP_DEFAULT_TIMEOUT_MS)
    // 备份/恢复复制的是整个数据根，不是一份资料：窗口必须比另两条都大（#538）。
    expect(BACKUP_CREATE_TIMEOUT_MS).toBeGreaterThan(DOCUMENT_REPROCESS_TIMEOUT_MS)
    expect(BACKUP_CREATE_TIMEOUT_MS).toBeGreaterThan(LEARNING_UNIT_GENERATION_TIMEOUT_MS)
    expect(BACKUP_RESTORE_TIMEOUT_MS).toBeGreaterThan(DOCUMENT_REPROCESS_TIMEOUT_MS)
    expect(BACKUP_RESTORE_TIMEOUT_MS).toBeGreaterThan(LEARNING_UNIT_GENERATION_TIMEOUT_MS)
  })
})
