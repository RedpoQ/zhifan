import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { AlertTriangle, BookOpen, GitBranch, RotateCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { getLearningUnits } from '@/lib/api'
import type { LearningUnitResponse } from '@/lib/api-types'
import { getLearningUnitRelease, type UnitRelease } from '@/lib/clients/release'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'
import { THREAD_SOURCE_COPY } from '@/lib/study-thread/thread-source-state'
import { KnowledgeMapCanvas } from './KnowledgeMapCanvas'
import { layoutKnowledgeMap } from './map-layout'
import './knowledge-map.css'

const RELEASE_READ_CONCURRENCY = 4

export function KnowledgeMapDialog({ documentId, currentUnitId, onClose, onOpenThread, onBindMaterial }: {
  documentId: string | null
  currentUnitId: string | null
  onClose: () => void
  onOpenThread: (threadId: string) => void
  onBindMaterial?: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const opening = useRef<AbortController | null>(null)
  const titleId = useId()
  const [units, setUnits] = useState<LearningUnitResponse[] | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [loadNonce, setLoadNonce] = useState(0)
  const [releases, setReleases] = useState(new Map<string, UnitRelease | null>())
  const [pageIndex, setPageIndex] = useState(0)
  const [onlyBlindSpots, setOnlyBlindSpots] = useState(false)
  const [busy, setBusy] = useState(false)
  const [openFailed, setOpenFailed] = useState(false)
  const pages = useMemo(() => units ? layoutKnowledgeMap(units) : [], [units])
  const page = pages[pageIndex]

  const pageBlindSpotCount = useMemo(() => {
    if (!page) return 0
    return page.branches.filter(({ parent }) => Boolean(releases.get(parent.unit.id)?.isBlindSpot)).length
  }, [page, releases])

  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
    return () => opening.current?.abort()
  }, [])

  useEffect(() => {
    if (!documentId) return
    let active = true
    void getLearningUnits(documentId).then(
      ({ units }) => {
        if (!active) return
        setLoadFailed(false)
        setUnits(units)
      },
      () => {
        if (active) setLoadFailed(true)
      },
    )
    return () => { active = false }
  }, [documentId, loadNonce])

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

  const retryLoad = useCallback(() => {
    setLoadFailed(false)
    setUnits(null)
    setLoadNonce((nonce) => nonce + 1)
  }, [])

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
      onClick={(event) => {
        if (event.target === dialog.current) close()
      }}
    >
      <div
        className="motion-dialog-enter flex h-[min(calc(100dvh-48px),780px)] w-[min(calc(100vw-48px),1040px)] flex-col overflow-hidden rounded-panel border border-[var(--border-strong,var(--border))] bg-[var(--panel-bg)] text-[var(--ink)] shadow-panel"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <Icon icon={GitBranch} className="size-4 text-[var(--primary)]" iconClassName="size-4" />
            <h2 id={titleId} className="text-base font-semibold text-[var(--ink)]">
              {THREAD_SOURCE_COPY.knowledgeMapTitle}
            </h2>
            {units && units.length > 0 && (
              <span className="rounded-control bg-[var(--surface-soft)] px-2 py-1 text-xs font-medium tabular-nums text-[var(--secondary)]">
                共 {units.length} 个单元
              </span>
            )}
            {(onlyBlindSpots || pageBlindSpotCount > 0) && (
              <Button
                type="button"
                variant={onlyBlindSpots ? 'primary' : 'secondary'}
                aria-pressed={onlyBlindSpots}
                className="min-h-7 px-3 text-xs"
                onClick={() => setOnlyBlindSpots((prev) => !prev)}
              >
                <Icon icon={AlertTriangle} className="size-3.5" iconClassName="size-3.5" />
                仅看盲区（{pageBlindSpotCount}）
              </Button>
            )}
          </div>
          <Button variant="secondary" className="min-h-8 px-3 text-xs" onClick={close}>关闭导图</Button>
        </header>
        {!documentId ? (
          <div className="flex flex-1 items-center justify-center p-6">
            <div className="max-w-md space-y-3 rounded-card border border-[var(--border-soft)] bg-[var(--surface)] p-5 text-center">
              <Icon icon={BookOpen} className="mx-auto size-6 text-[var(--secondary)]" iconClassName="size-6" />
              <p
                role="status"
                data-testid="knowledge-map-no-document"
                className="text-sm font-medium text-[var(--ink)]"
              >
                {THREAD_SOURCE_COPY.knowledgeMapNoDocument}
              </p>
              <p className="text-xs leading-relaxed text-[var(--secondary)]">
                {THREAD_SOURCE_COPY.knowledgeMapNoDocumentDetail}
              </p>
              {onBindMaterial && (
                <div className="flex justify-center pt-1">
                  <Button
                    type="button"
                    variant="primary"
                    className="min-h-8 px-3 text-xs"
                    onClick={() => {
                      close()
                      onBindMaterial()
                    }}
                  >
                    {THREAD_SOURCE_COPY.bindAction}
                  </Button>
                </div>
              )}
            </div>
          </div>
        ) : loadFailed ? (
          <div className="flex flex-1 items-center justify-center p-6">
            <div className="max-w-md space-y-3 rounded-card border border-[var(--error-border)] bg-[var(--error-bg)] p-5 text-center">
              <p
                role="alert"
                data-testid="knowledge-map-load-failed"
                className="text-sm font-medium text-[var(--error-text)]"
              >
                读取学习单元失败，请重试。
              </p>
              <Button type="button" variant="secondary" className="min-h-8 px-3 text-xs" onClick={retryLoad}>
                <Icon icon={RotateCw} className="size-3.5" iconClassName="size-3.5" />
                重试读取
              </Button>
            </div>
          </div>
        ) : !units ? (
          <div className="flex flex-1 items-center justify-center p-6">
            <p role="status" className="text-sm text-[var(--secondary)]">正在读取项目单元…</p>
          </div>
        ) : !page ? (
          <div className="flex flex-1 items-center justify-center p-6">
            <div className="max-w-md space-y-2 rounded-card border border-[var(--border-soft)] bg-[var(--surface)] p-5 text-center">
              <p
                role="status"
                data-testid="knowledge-map-no-units"
                className="text-sm font-medium text-[var(--ink)]"
              >
                这份资料还没有可显示的学习单元。
              </p>
              <p className="text-xs leading-relaxed text-[var(--secondary)]">
                请先在资料的学习地图页完成「组织教学」，单元和核心要点就会出现在这里。
              </p>
            </div>
          </div>
        ) : (
          <>
            <p
              data-testid="knowledge-map-scope-hint"
              className="border-b border-[var(--border-soft)] bg-[var(--panel-bg)] px-4 py-2 text-xs text-[var(--secondary)]"
            >
              {THREAD_SOURCE_COPY.knowledgeMapScopeHint} 滚轮缩放或拖动空白处平移，点击或按 Enter 打开对应单元工作台；当前单元点击直接返回。
            </p>
            <KnowledgeMapCanvas
              key={pageIndex}
              page={page}
              releases={releases}
              currentUnitId={currentUnitId}
              onlyBlindSpots={onlyBlindSpots}
              busy={busy}
              onOpen={openUnit}
            />
            {pages.length > 1 && (
              <div className="flex items-center justify-center gap-2 border-t border-[var(--border)] bg-[var(--panel-bg)] px-4 py-2">
                <Button variant="secondary" className="min-h-8 px-3 text-xs" disabled={busy} aria-disabled={pageIndex === 0} onClick={() => setPageIndex((index) => Math.max(0, index - 1))}>上一页</Button>
                <span aria-live="polite" className="text-xs font-medium tabular-nums text-[var(--secondary)]">第 {pageIndex + 1} / {pages.length} 页</span>
                <Button variant="secondary" className="min-h-8 px-3 text-xs" disabled={busy} aria-disabled={pageIndex === pages.length - 1} onClick={() => setPageIndex((index) => Math.min(pages.length - 1, index + 1))}>下一页</Button>
              </div>
            )}
          </>
        )}
        {busy && <p role="status" className="border-t border-[var(--border-soft)] px-4 py-2 text-xs text-[var(--secondary)]">正在打开单元工作台…</p>}
        {openFailed && <p role="alert" className="border-t border-[var(--error-border)] bg-[var(--error-bg)] px-4 py-2 text-xs text-[var(--error-text)]">无法打开单元工作台，请重试。</p>}
      </div>
    </dialog>
  )
}
