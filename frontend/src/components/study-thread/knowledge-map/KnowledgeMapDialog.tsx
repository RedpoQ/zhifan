import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { getLearningUnits } from '@/lib/api'
import type { LearningUnitResponse } from '@/lib/api-types'
import { getLearningUnitRelease, type UnitRelease } from '@/lib/clients/release'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'
import { KnowledgeMapCanvas } from './KnowledgeMapCanvas'
import { layoutKnowledgeMap } from './map-layout'

const RELEASE_READ_CONCURRENCY = 4

export function KnowledgeMapDialog({ documentId, currentUnitId, onClose, onOpenThread }: {
  documentId: string | null
  currentUnitId: string | null
  onClose: () => void
  onOpenThread: (threadId: string) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const opening = useRef<AbortController | null>(null)
  const titleId = useId()
  const [units, setUnits] = useState<LearningUnitResponse[] | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [releases, setReleases] = useState(new Map<string, UnitRelease | null>())
  const [pageIndex, setPageIndex] = useState(0)
  const [busy, setBusy] = useState(false)
  const [openFailed, setOpenFailed] = useState(false)
  const pages = useMemo(() => units ? layoutKnowledgeMap(units) : [], [units])
  const page = pages[pageIndex]

  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
    return () => opening.current?.abort()
  }, [])

  useEffect(() => {
    if (!documentId) return
    let active = true
    void getLearningUnits(documentId).then(
      ({ units }) => { if (active) setUnits(units) },
      () => { if (active) setLoadFailed(true) },
    )
    return () => { active = false }
  }, [documentId])

  useEffect(() => {
    if (!page) return
    const controller = new AbortController()
    const { signal } = controller
    const ids = page.branches.map(({ parent }) => parent.unit.id)
    async function readReleases() {
      for (let start = 0; start < ids.length && !signal.aborted; start += RELEASE_READ_CONCURRENCY) {
        const results = await Promise.all(ids.slice(start, start + RELEASE_READ_CONCURRENCY).map(async (id) => {
          const release = await getLearningUnitRelease(id, signal).catch(() => null)
          return [id, release?.learningUnitId === id ? release : null] as const
        }))
        if (!signal.aborted) setReleases((current) => new Map([...current, ...results]))
      }
    }
    void readReleases()
    return () => controller.abort()
  }, [page])

  const close = useCallback(() => {
    opening.current?.abort()
    dialog.current?.close()
    onClose()
  }, [onClose])

  const openUnit = useCallback(async (unit: LearningUnitResponse) => {
    if (opening.current) return
    if (unit.id === currentUnitId) {
      close()
      return
    }
    const controller = new AbortController()
    opening.current = controller
    setBusy(true)
    setOpenFailed(false)
    try {
      const threadId = await findOrCreateUnitThread(unit, controller.signal)
      if (!controller.signal.aborted) {
        close()
        onOpenThread(threadId)
      }
    } catch {
      if (!controller.signal.aborted) setOpenFailed(true)
    } finally {
      if (!controller.signal.aborted) {
        opening.current = null
        setBusy(false)
      }
    }
  }, [close, currentUnitId, onOpenThread])

  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      className="knowledge-map-dialog"
      onCancel={(event) => { event.preventDefault(); close() }}
    >
      <div className="flex h-full min-h-0 flex-col">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-2">
          <h2 id={titleId} className="text-lg font-semibold">项目知识导图</h2>
          <Button variant="ghost" onClick={close}>关闭导图</Button>
        </header>
        {!documentId ? (
          <p
            role="status"
            data-testid="knowledge-map-no-document"
            className="p-4 text-sm text-[var(--secondary)]"
          >
            当前还没有绑定资料，绑定后可以查看项目知识导图。
          </p>
        ) : loadFailed ? (
          <p
            role="alert"
            data-testid="knowledge-map-load-failed"
            className="p-4 text-sm text-[var(--error-text)]"
          >
            读取学习单元失败，请重试。
          </p>
        ) : !units ? (
          <p role="status" className="p-4 text-sm text-[var(--secondary)]">正在读取项目单元…</p>
        ) : !page ? (
          <p
            role="status"
            data-testid="knowledge-map-no-units"
            className="p-4 text-sm text-[var(--secondary)]"
          >
            这份资料还没有可显示的学习单元。
          </p>
        ) : (
          <>
            <p className="px-4 pt-2 text-sm text-[var(--secondary)]">
              滚轮缩放，拖动画布移动。节点上显示各单元的学习进度。
            </p>
            <KnowledgeMapCanvas key={pageIndex} page={page} releases={releases} busy={busy} onOpen={openUnit} />
            {pages.length > 1 && (
              <div className="flex items-center justify-center gap-2 border-t border-[var(--border)] px-4 py-2">
                <Button variant="ghost" disabled={busy} aria-disabled={pageIndex === 0} onClick={() => setPageIndex((index) => Math.max(0, index - 1))}>上一页</Button>
                <span aria-live="polite" className="text-sm tabular-nums">第 {pageIndex + 1} / {pages.length} 页</span>
                <Button variant="ghost" disabled={busy} aria-disabled={pageIndex === pages.length - 1} onClick={() => setPageIndex((index) => Math.min(pages.length - 1, index + 1))}>下一页</Button>
              </div>
            )}
          </>
        )}
        {busy && <p role="status" className="px-4 py-2 text-sm">正在打开单元工作台…</p>}
        {openFailed && <p role="alert" className="px-4 py-2 text-sm text-[var(--error-text)]">无法打开单元工作台，请重试。</p>}
      </div>
    </dialog>
  )
}
