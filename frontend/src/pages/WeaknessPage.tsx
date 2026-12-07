import { useEffect, useMemo, useState } from 'react'
import { BookOpen, FileQuestion, Info, Loader2, RefreshCcw } from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { getWeaknessItems } from '@/lib/api'
import { saveCurrentLearningUnit } from '@/lib/document-session'
import type { WeaknessItemResponse } from '@/lib/api-types'
import {
  releaseBadgeText,
  useUnitReleases,
  type BoundUnitReleaseRead,
} from '@/lib/study-thread/release-badge'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { useDocument } from '@/lib/use-document'
import { formatSourceRefs } from '@/lib/utils'

/**
 * R1-005 phase 1: this page lists WeaknessItems, not executable review tasks.
 *
 * The weakness queue is retired, so nothing here starts, completes, or validates
 * a task. `weakness_items.review_status` is not progress any more: it was frozen
 * at `pending` when the queue retired (#579), so the page no longer prints it.
 * The progress a learner can act on is the unit's release projection, which is
 * derived from the answer attempts themselves — `lib/study-thread/release-badge`
 * owns that read and its wording, and this page only places it.
 */
const LOADING_RELEASE: BoundUnitReleaseRead = { status: 'loading' }

/** 弱点行上的复习进度：只来自释放投影（作答事实），不是弱点行的历史列。 */
function weaknessReleaseLabel(read: BoundUnitReleaseRead): string {
  return releaseBadgeText(read) ?? '释放状态不可用'
}

function weaknessReleaseKey(read: BoundUnitReleaseRead): string {
  return read.status === 'ready' ? read.release.state : read.status
}

export function WeaknessPage() {
  const params = useParams()
  const navigate = useNavigate()
  // Same identity rule as the other document pages: the URL wins, the shared
  // context is the fallback, and the context subscribes to session writes.
  const fallbackDocumentId = useCurrentDocumentId()
  const documentId = params.documentId ?? fallbackDocumentId ?? null

  const [items, setItems] = useState<WeaknessItemResponse[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [itemsLoading, setItemsLoading] = useState(Boolean(documentId))
  const [itemsError, setItemsError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  // The list needs the document title; the read itself is owned by useDocument.
  const documentRead = useDocument(documentId, { fallbackErrorMessage: '加载弱点失败' })
  const document = documentRead.document

  useEffect(() => {
    if (!documentId) return
    let cancelled = false
    const id = documentId

    async function loadWeaknesses() {
      setItemsLoading(true)
      setItemsError(null)
      try {
        const response = await getWeaknessItems(id)
        if (cancelled) return
        setItems(response.items)
        setSelectedId((current) =>
          current && response.items.some((item) => item.id === current)
            ? current
            : response.items[0]?.id ?? null,
        )
      } catch (loadError) {
        if (!cancelled) {
          setItemsError(loadError instanceof Error ? loadError.message : '加载弱点失败')
        }
      } finally {
        if (!cancelled) setItemsLoading(false)
      }
    }

    void loadWeaknesses()
    return () => {
      cancelled = true
    }
  }, [documentId, reloadKey])

  const loading = documentRead.loading || itemsLoading
  const error = documentRead.error ?? itemsError

  const selectedItem = useMemo(
    () => items.find((item) => item.id === selectedId) ?? items[0] ?? null,
    [selectedId, items],
  )

  // Progress is the unit's release projection, derived from the answer attempts
  // themselves; `weakness_items.review_status` froze at `pending` and is not
  // progress any more (#579). One batch read for the whole list.
  const unitIds = useMemo(() => items.map((item) => item.learningUnitId), [items])
  const releases = useUnitReleases(unitIds)

  function releaseOf(item: WeaknessItemResponse): BoundUnitReleaseRead {
    return releases[item.learningUnitId] ?? LOADING_RELEASE
  }

  // A plain unit read: no reviewTaskId, so nothing is enqueued or written.
  function openUnit(item: WeaknessItemResponse) {
    saveCurrentLearningUnit(item.documentId, item.learningUnitId)
    navigate(`/study/${item.documentId}`, { state: { unitId: item.learningUnitId } })
  }

  if (!documentId) {
    return (
      <WeaknessMessage
        title="尚未选择学习资料"
        description="目前未指定要查看的资料；请先前往资料库上传或选择一份资料，再查看对应的未掌握点。"
        status="missing_context"
      />
    )
  }

  if (loading) {
    return (
      <div
        className="flex h-64 items-center justify-center text-sm text-[var(--secondary)]"
        data-weakness-list-status="loading"
      >
        <Loader2 className="mr-3 h-5 w-5 motion-safe:animate-spin" />
        正在从本地数据库恢复弱点...
      </div>
    )
  }

  if (error) {
    return (
      <WeaknessMessage title="弱点暂时不可用" description={error} status="error">
        <Button type="button" variant="secondary" onClick={() => { setReloadKey((value) => value + 1); documentRead.refresh() }}>
          <RefreshCcw className="mr-2 h-4 w-4" />
          重试
        </Button>
      </WeaknessMessage>
    )
  }

  return (
    <div className="space-y-6" data-weakness-list-status="ready">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-sm font-medium text-[var(--primary)]">弱点</p>
          <h1 className="mt-1 text-3xl font-semibold tracking-tight text-[var(--ink)]">
            {document?.title ?? '当前资料'} · 未掌握点
          </h1>
          <p className="mt-2 text-sm text-[var(--secondary)]">
            这里只记录答错留下的未掌握点。回看只会打开对应学习单元，不会生成复习任务，也不代表已经掌握。
          </p>
        </div>
        <Button asChild variant="secondary">
          <Link to={`/analysis/${documentId}`}>返回学习地图</Link>
        </Button>
      </header>

      {items.length === 0 ? (
        <WeaknessMessage
          title="暂无弱点"
          description="完成训练并答错后，未掌握点会出现在这里。"
          status="empty"
        />
      ) : (
        <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_360px]">
          <section className="space-y-3" aria-label="弱点列表">
            {items.map((item) => {
              const read = releaseOf(item)
              return (
                <article
                  key={item.id}
                  data-weakness-unit-release={weaknessReleaseKey(read)}
                  className={`rounded-2xl border bg-[var(--panel-bg)] p-5 shadow-sm ${
                    selectedItem?.id === item.id ? 'border-[var(--primary)] ring-1 ring-[var(--primary-fixed)]' : 'border-[var(--border)]'
                  }`}
                  onClick={() => setSelectedId(item.id)}
                >
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className="rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-2.5 py-1 text-xs font-semibold text-[var(--secondary)]"
                          title="复习进度取自该学习单元的作答事实（释放投影），不是弱点行上的历史状态。"
                        >
                          {weaknessReleaseLabel(read)}
                        </span>
                      </div>
                      <h2 className="mt-3 text-lg font-semibold text-[var(--ink)]">
                        {item.concept || '需要回看的内容'}
                      </h2>
                      <p
                        className="mt-2 text-sm text-[var(--secondary)]"
                        data-weakness-reason-source={item.missingPoint ? 'missing_point' : item.errorReason ? 'error_reason' : 'fallback'}
                      >
                        为什么记录：{item.missingPoint || item.errorReason || '本题存在未掌握记录'}
                      </p>
                      <p className="mt-2 text-sm text-[var(--secondary)]">
                        原文位置：{formatSourceRefs(item.sourceRefs)}
                      </p>
                    </div>

                    <Button
                      variant="secondary"
                      type="button"
                      onClick={(event) => {
                        event.stopPropagation()
                        openUnit(item)
                      }}
                    >
                      <BookOpen className="mr-2 h-4 w-4" />
                      回看对应单元
                    </Button>
                  </div>
                </article>
              )
            })}
          </section>

          {selectedItem ? (
            <aside
              className="h-fit rounded-2xl border border-[var(--border)] bg-[var(--panel-bg)] p-5 shadow-sm"
              data-weakness-unit-release={weaknessReleaseKey(releaseOf(selectedItem))}
            >
              <h2 className="font-semibold text-[var(--ink)]">弱点详情</h2>
              <dl className="mt-4 space-y-4 text-sm">
                <Detail label="未掌握内容" value={selectedItem.concept} />
                <Detail label="为什么记录" value={selectedItem.errorReason || selectedItem.missingPoint} />
                <Detail
                  label="复习进度（来自作答事实）"
                  value={weaknessReleaseLabel(releaseOf(selectedItem))}
                />
                <Detail label="原文位置" value={formatSourceRefs(selectedItem.sourceRefs)} />
              </dl>
              <Link
                className="mt-5 inline-flex text-sm font-medium text-[var(--primary)] hover:underline"
                to={`/weakness/detail/${selectedItem.id}`}
              >
                查看未掌握点详情
              </Link>
            </aside>
          ) : null}
        </div>
      )}
    </div>
  )
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-medium text-[var(--muted)]">{label}</dt>
      <dd className="mt-1 leading-6 text-[var(--secondary)]">{value || '暂无记录'}</dd>
    </div>
  )
}

function WeaknessMessage({
  title,
  description,
  status,
  children,
}: {
  title: string
  description: string
  status?: string
  children?: React.ReactNode
}) {
  return (
    <section className={`${SURFACE_SECTION} p-6 text-center`} data-weakness-list-status={status}>
      <FileQuestion className="mx-auto h-10 w-10 text-[var(--muted)]" />
      <h1 className="mt-4 text-3xl font-semibold tracking-tight text-[var(--ink)]">{title}</h1>
      <p className="mt-2 text-sm text-[var(--secondary)]">{description}</p>
      {children ? <div className="mt-5">{children}</div> : null}
      {!children ? (
        <div className="mt-5 flex justify-center">
          <Button asChild variant="secondary">
            <Link to="/upload">返回资料库</Link>
          </Button>
        </div>
      ) : null}
      <Info className="sr-only" />
    </section>
  )
}
