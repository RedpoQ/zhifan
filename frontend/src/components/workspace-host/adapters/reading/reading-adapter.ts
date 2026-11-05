/**
 * 阅读视图的 ViewAdapter。
 *
 * 职责（W3-05）：
 * - 经 `lib/api.ts` 的 `getLearningUnitReading` 取数（不新增 fetch/invoke 站点）；
 * - 持有可恢复状态：定位到的 chunk（引用跳转）与滚动位置；
 * - 通过 `readContext()` 报告真实 revision，供 ContextEnvelope 冻结目标。
 *
 * 分两个通道，避免滚动时重渲染整篇正文：
 * - `subscribe`/`getSnapshot` 只覆盖会改变**渲染结果**的状态（status/reading/error/chunkId）；
 * - `scrollTop` 只进 `serializeState()`/`getScrollTop()`，不进快照。
 */

import { getLearningUnitReading } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'
import type { ContentRef, ReadingContentRef } from '@/lib/workspace/content-ref'
import type { ViewTarget } from '@/lib/workspace/context-envelope'
import type { ViewAdapter, ViewAdapterInit } from '@/lib/workspace/view-adapter'

export type ReadingSnapshot = {
  status: 'idle' | 'loading' | 'ready' | 'error'
  reading: ReadingResponse | null
  error: string | null
  /** 当前定位到的 chunk（引用跳转目标）。 */
  chunkId: string | null
}

export type ReadingViewState = {
  chunkId: string | null
  scrollTop: number
}

export type ReadingViewModel = {
  subscribe(listener: () => void): () => void
  getSnapshot(): ReadingSnapshot
  getScrollTop(): number
  setScrollTop(value: number): void
  setChunkId(chunkId: string | null): void
}

export type ReadingAdapter = ViewAdapter & {
  readonly readingModel: ReadingViewModel
}

export function isReadingAdapter(adapter: ViewAdapter | null | undefined): adapter is ReadingAdapter {
  if (!adapter) return false
  return typeof (adapter as { readingModel?: unknown }).readingModel === 'object'
}

export function createReadingAdapter(init: ViewAdapterInit): ReadingAdapter {
  const listeners = new Set<() => void>()
  let snapshot: ReadingSnapshot = { status: 'idle', reading: null, error: null, chunkId: null }
  let scrollTop = 0
  let loadedRef: ReadingContentRef | null = null
  // 每次 load/release 递增；过期请求的结果直接丢弃（快速切换 / 释放后 resolve）。
  let requestId = 0

  function emit() {
    for (const listener of [...listeners]) listener()
  }

  function update(next: Partial<ReadingSnapshot>) {
    snapshot = { ...snapshot, ...next }
    emit()
  }

  const readingModel: ReadingViewModel = {
    subscribe(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    getSnapshot() {
      return snapshot
    },
    getScrollTop() {
      return scrollTop
    },
    setScrollTop(value) {
      // 不通知：滚动位置不改变渲染结果，只在序列化时读取。
      if (Number.isFinite(value) && value >= 0) scrollTop = value
    },
    setChunkId(chunkId) {
      if (snapshot.chunkId === chunkId) return
      update({ chunkId })
    },
  }

  return {
    rendererKey: 'reading',
    readingModel,

    async load(ref: ContentRef) {
      if (ref.kind !== 'reading') {
        loadedRef = null
        update({ status: 'error', reading: null, error: '阅读视图只接受 reading 引用' })
        return
      }

      loadedRef = ref
      requestId += 1
      const currentRequest = requestId
      update({ status: 'loading', error: null })

      try {
        const reading = await getLearningUnitReading(ref.documentId, ref.unitId)
        if (currentRequest !== requestId) return
        update({ status: 'ready', reading, error: null })
      } catch (reason) {
        if (currentRequest !== requestId) return
        update({
          status: 'error',
          reading: null,
          error: reason instanceof Error && reason.message ? reason.message : '读取正文失败',
        })
      }
    },

    readContext(): ViewTarget | null {
      if (!loadedRef || snapshot.status !== 'ready') return null
      const reading = snapshot.reading
      const resource: ReadingContentRef = {
        kind: 'reading',
        documentId: loadedRef.documentId,
        unitId: loadedRef.unitId,
        ...(reading?.contentRevisionId ? { contentRevisionId: reading.contentRevisionId } : {}),
      }
      // reading 的版本是 contentRevisionId（字符串），不是整数 expectedRevision；
      // revision 变化由 `contentRefsEqual` 的 resource-changed 覆盖。
      return { paneId: init.paneId, tabId: init.tabId, resource }
    },

    serializeState(): ReadingViewState {
      return { chunkId: snapshot.chunkId, scrollTop }
    },

    restoreState(state: unknown) {
      if (typeof state !== 'object' || state === null) return
      const record = state as Record<string, unknown>

      if (record.chunkId === null || typeof record.chunkId === 'string') {
        snapshot = { ...snapshot, chunkId: record.chunkId }
      }
      if (typeof record.scrollTop === 'number' && Number.isFinite(record.scrollTop) && record.scrollTop >= 0) {
        scrollTop = record.scrollTop
      }
      emit()
    },

    isDirty() {
      // 只读视图：没有未保存的正文。
      return false
    },

    release() {
      // 取消在途请求；保留已加载内容（StrictMode 下同一实例会再次 load）。
      requestId += 1
    },
  }
}
