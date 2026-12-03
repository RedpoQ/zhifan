import type { LearningUnitResponse } from '@/lib/api-types'
import { nextIdempotencyKey, notifyStudyThreadsChanged, openUnitThread } from '@/lib/clients/study-threads'

type UnitSource = Pick<LearningUnitResponse, 'id' | 'documentId' | 'title' | 'summary'>

/**
 * 打开一个资料单元的学习线程，没有才新建。
 *
 * 「这个单元是否已经有线程」由服务端在同一次写事务里裁决（Issue #389）。
 * 客户端先列后建不是原子的：两个标签同时点「开始学习」都读到空列表、都去创建，
 * 一个单元就得到两条线程、两篇作品和两段教练对话。
 *
 * 这里的幂等键只覆盖单次请求的重试，不是正确性的来源；值随每次调用变化，
 * 换掉它也不会让同一个单元多出一条线程。
 */
export async function findOrCreateUnitThread(unit: UnitSource, signal: AbortSignal): Promise<string> {
  const opened = await openUnitThread(
    {
      idempotencyKey: nextIdempotencyKey('open-unit'),
      title: unit.title,
      problemStatement: unit.summary || unit.title,
      sourceRef: { documentId: unit.documentId, learningUnitId: unit.id },
    },
    signal,
  )
  if (opened.status === 'applied') {
    // Only a thread this call started is news to the thread lists.
    notifyStudyThreadsChanged()
  }
  return opened.bundle.thread.id
}
