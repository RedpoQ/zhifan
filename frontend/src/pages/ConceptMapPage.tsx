import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'

import { ConceptCandidateComposer } from '@/components/study-thread/concept-map/ConceptCandidateComposer'
import { ConceptMapCanvas, type ConceptMapSelection } from '@/components/study-thread/concept-map/ConceptMapCanvas'
import { ConceptMapDetail } from '@/components/study-thread/concept-map/ConceptMapDetail'
import { ConceptOverlaySummary } from '@/components/study-thread/concept-map/ConceptOverlaySummary'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import {
  getConceptCandidates,
  getConceptMapOverlays,
  getStudyThreadBundle,
  type ConceptCandidateProjection,
  type ConceptMapOverlays,
  type StudyThreadBundle,
} from '@/lib/clients/study-threads'
import { studyThreadPath } from '@/lib/routes'

type FocusOverride =
  | { mode: 'title' }
  | { mode: 'custom'; text: string }
  | null

function readFocusQuestion(
  bundle: StudyThreadBundle,
  override: FocusOverride,
): { text: string; source: string } {
  const problem = bundle.thread.problemStatement.trim()
  const title = (bundle.thread.title ?? '').trim()
  if (override?.mode === 'custom') {
    return { text: override.text, source: '用户自定义 Focus Question' }
  }
  if (override?.mode === 'title' && title) {
    return { text: title, source: '来自学习工作区 · 标题' }
  }
  if (problem) {
    return { text: problem, source: '来自学习工作区 · 核心问题' }
  }
  if (title) {
    return { text: title, source: '来自学习工作区 · 标题' }
  }
  return { text: '尚未设置聚焦问题', source: '来源未指定' }
}

export function ConceptMapPage() {
  const { threadId } = useParams<{ threadId: string }>()
  const [bundle, setBundle] = useState<StudyThreadBundle | null>(null)
  const [projection, setProjection] = useState<ConceptCandidateProjection | null>(null)
  const [overlays, setOverlays] = useState<ConceptMapOverlays | null>(null)
  const [overlayError, setOverlayError] = useState<string | null>(null)
  const [previewProjection, setPreviewProjection] = useState<ConceptCandidateProjection | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reloadTick, setReloadTick] = useState(0)
  const [composerOpen, setComposerOpen] = useState(false)
  const [selection, setSelection] = useState<ConceptMapSelection>(null)
  const [focusOverride, setFocusOverride] = useState<FocusOverride>(null)
  const [customFocusDraft, setCustomFocusDraft] = useState('')

  useEffect(() => {
    if (!threadId) return
    const controller = new AbortController()
    Promise.all([
      getStudyThreadBundle(threadId, { signal: controller.signal }),
      getConceptCandidates(threadId, controller.signal),
      getConceptMapOverlays(threadId, controller.signal)
        .then((value) => ({ value, error: null }))
        .catch((reason: unknown) => ({
          value: null,
          error: reason instanceof Error ? reason.message : '读取学习覆盖层失败',
        })),
    ])
      .then(([loadedBundle, loadedProjection, loadedOverlays]) => {
        if (controller.signal.aborted) return
        setBundle(loadedBundle)
        setProjection(loadedProjection)
        setOverlays(loadedOverlays.value)
        setOverlayError(loadedOverlays.error)
        setPreviewProjection(null)
        setSelection(null)
        setLoading(false)
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        setError(reason instanceof Error ? reason.message : '读取概念候选失败，请重试')
        setLoading(false)
      })
    return () => controller.abort()
  }, [threadId, reloadTick])

  const retryLoad = useCallback(() => {
    setLoading(true)
    setError(null)
    setReloadTick((tick) => tick + 1)
  }, [])

  const displayedProjection = previewProjection ?? projection
  const overlayByConcept = useMemo(() => {
    const entries = new Map(
      (overlays?.concepts ?? []).map((overlay) => [overlay.conceptId, overlay] as const),
    )
    return entries
  }, [overlays])

  const selectedConcept = useMemo(() => {
    if (!displayedProjection || selection?.kind !== 'concept') return null
    return displayedProjection.concepts.find((concept) => concept.id === selection.id) ?? null
  }, [displayedProjection, selection])

  const selectedRelation = useMemo(() => {
    if (!displayedProjection || selection?.kind !== 'relation') return null
    return displayedProjection.relations.find((relation) => relation.id === selection.id) ?? null
  }, [displayedProjection, selection])

  const selectedOverlay = useMemo(() => {
    if (!selectedConcept) return null
    return overlayByConcept.get(selectedConcept.id) ?? null
  }, [overlayByConcept, selectedConcept])

  const focusQuestion = bundle ? readFocusQuestion(bundle, focusOverride) : null
  const workspaceProblem = bundle?.thread.problemStatement.trim() ?? ''
  const workspaceTitle = (bundle?.thread.title ?? '').trim()
  const hasMaterial = bundle ? bundle.sourceState.status !== 'none' : false

  function applyCustomFocus(event: FormEvent) {
    event.preventDefault()
    const text = customFocusDraft.trim()
    if (!text) return
    setFocusOverride({ mode: 'custom', text })
  }

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6">
      <PageHeader
        title="概念地图"
        description="围绕 Focus Question 查看跨来源的 Concept 与 Relation 候选；只读投影，所有候选保持未确认，不写入正式事实。"
        actions={
          threadId ? (
            <Link
              to={studyThreadPath(threadId)}
              className="inline-flex min-h-8 items-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--ink)]"
            >
              返回学习工作台
            </Link>
          ) : null
        }
      />

      {!threadId ? (
        <div role="alert" className={`${SURFACE_BLOCK} p-4 text-sm text-[var(--error-text)]`}>
          缺少学习空间标识。
        </div>
      ) : null}

      {loading ? (
        <p role="status" className="text-sm text-[var(--secondary)]">
          正在读取概念候选…
        </p>
      ) : null}

      {error ? (
        <div role="alert" className={`${SURFACE_BLOCK} space-y-3 p-4`} data-testid="concept-map-load-failed">
          <p className="text-sm font-medium text-[var(--error-text)]">{error}</p>
          <Button type="button" variant="secondary" className="min-h-8 px-3 text-xs" onClick={retryLoad}>
            重试读取
          </Button>
        </div>
      ) : null}

      {bundle && displayedProjection && focusQuestion ? (
        <>
          <section
            aria-label="Focus Question"
            className={`${SURFACE_SECTION} space-y-3 p-4`}
            data-testid="concept-map-focus-section"
          >
            <div className="space-y-1">
              <p className="text-xs font-medium uppercase tracking-wide text-[var(--secondary)]">
                Focus Question
              </p>
              <h2
                data-testid="concept-map-focus-question"
                className="text-lg font-semibold leading-snug text-[var(--ink)]"
              >
                {focusQuestion.text}
              </h2>
              <p data-testid="concept-map-focus-source" className="text-xs text-[var(--secondary)]">
                {focusQuestion.source}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {workspaceTitle && workspaceTitle !== workspaceProblem && focusOverride?.mode !== 'title' ? (
                <Button
                  type="button"
                  variant="secondary"
                  className="min-h-8 px-3 text-xs"
                  onClick={() => setFocusOverride({ mode: 'title' })}
                >
                  改用工作区标题
                </Button>
              ) : null}
              {focusOverride ? (
                <Button
                  type="button"
                  variant="ghost"
                  className="min-h-8 px-3 text-xs"
                  onClick={() => setFocusOverride(null)}
                >
                  恢复工作区问题
                </Button>
              ) : null}
            </div>
            <form onSubmit={applyCustomFocus} className="flex flex-wrap items-end gap-2">
              <label className="min-w-[220px] flex-1 space-y-1 text-xs text-[var(--secondary)]">
                <span>自定义 Focus Question</span>
                <input
                  aria-label="自定义 Focus Question"
                  value={customFocusDraft}
                  onChange={(event) => setCustomFocusDraft(event.target.value)}
                  placeholder="输入要聚焦的问题"
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2 py-1 text-sm text-[var(--ink)]"
                />
              </label>
              <Button type="submit" variant="secondary" className="min-h-8 px-3 text-xs">
                应用自定义 Focus Question
              </Button>
            </form>
          </section>

          {!hasMaterial ? (
            <p
              data-testid="concept-map-no-material"
              className={`${SURFACE_BLOCK} px-4 py-3 text-xs leading-relaxed text-[var(--secondary)]`}
            >
              这个学习空间还没有绑定资料；没有资料时仍然可以围绕当前问题建立候选概念与关系。
            </p>
          ) : null}

          <section
            aria-label="候选投影信息"
            className={`${SURFACE_BLOCK} flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs text-[var(--secondary)]`}
            data-testid="concept-map-projection-info"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full border border-[var(--border)] px-2 py-1 font-medium text-[var(--ink)]">
                只读候选投影
              </span>
              <span>不写入正式事实</span>
              <span data-testid="concept-map-workspace-revision">
                工作区 revision {displayedProjection.workspace.revision}
              </span>
              <span data-testid="concept-map-stamp">印章 {displayedProjection.stamp}</span>
              {previewProjection ? (
                <span
                  data-testid="concept-map-preview-badge"
                  className="rounded-full border border-[var(--warning-text,var(--border))] px-2 py-1 font-medium text-[var(--warning-text,var(--ink))]"
                >
                  预览（未保存为正式事实）
                </span>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {previewProjection ? (
                <Button
                  type="button"
                  variant="ghost"
                  className="min-h-8 px-3 text-xs"
                  onClick={() => {
                    setPreviewProjection(null)
                    setSelection(null)
                  }}
                >
                  返回当前投影
                </Button>
              ) : null}
              <Button
                type="button"
                variant="secondary"
                className="min-h-8 px-3 text-xs"
                onClick={() => setComposerOpen((open) => !open)}
              >
                {composerOpen ? '收起创建入口' : '新建候选'}
              </Button>
            </div>
          </section>

          {overlayError ? (
            <div
              role="alert"
              data-testid="concept-map-overlay-failed"
              className={`${SURFACE_BLOCK} px-4 py-3 text-xs text-[var(--secondary)]`}
            >
              学习覆盖层读取失败：{overlayError}
            </div>
          ) : null}

          {overlays ? <ConceptOverlaySummary overlays={overlays} /> : null}

          {composerOpen && threadId ? (
            <ConceptCandidateComposer
              threadId={threadId}
              existingLabels={displayedProjection.concepts.map((concept) => concept.label)}
              onPreview={(nextProjection) => {
                setPreviewProjection(nextProjection)
                setSelection(null)
                setComposerOpen(false)
              }}
              onCancel={() => setComposerOpen(false)}
            />
          ) : null}

          {displayedProjection.concepts.length === 0 && displayedProjection.relations.length === 0 ? (
            <section
              aria-label="概念地图空态"
              data-testid="concept-map-empty"
              className={`${SURFACE_SECTION} space-y-3 p-6 text-center`}
            >
              <h2 className="text-base font-semibold text-[var(--ink)]">还没有概念候选</h2>
              <p className="mx-auto max-w-xl text-xs leading-relaxed text-[var(--secondary)]">
                可以从这个学习空间的当前问题创建候选概念与关系；没有资料来源的候选也可以先建立。
              </p>
              <div className="flex justify-center">
                <Button
                  type="button"
                  variant="primary"
                  className="min-h-8 px-3 text-xs"
                  onClick={() => setComposerOpen(true)}
                >
                  创建概念候选
                </Button>
              </div>
            </section>
          ) : (
            <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
              <section
                aria-label="概念与关系图"
                className={`${SURFACE_SECTION} space-y-2 p-4`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--secondary)]">
                  <span data-testid="concept-map-counts">
                    {displayedProjection.concepts.length} 个 Concept · {displayedProjection.relations.length} 条 Relation
                  </span>
                  <span>节点来自 Concept 候选；Activity / 挑战 / 题包不画成 Concept。</span>
                </div>
                <ConceptMapCanvas
                  concepts={displayedProjection.concepts}
                  relations={displayedProjection.relations}
                  selection={selection}
                  onSelect={setSelection}
                  overlayByConcept={overlayByConcept}
                />
              </section>
              <ConceptMapDetail
                concept={selectedConcept}
                relation={selectedRelation}
                overlay={selectedOverlay}
                threadId={threadId}
              />
            </div>
          )}

          {displayedProjection.limitations.length > 0 ? (
            <section aria-label="投影限制" data-testid="concept-map-limitations" className={`${SURFACE_BLOCK} p-4`}>
              <h2 className="text-xs font-medium text-[var(--ink)]">投影限制</h2>
              <ul className="mt-1 list-disc space-y-1 pl-5 text-xs text-[var(--secondary)]">
                {displayedProjection.limitations.map((limitation) => (
                  <li key={limitation}>{limitation}</li>
                ))}
              </ul>
            </section>
          ) : null}
        </>
      ) : null}
    </div>
  )
}
