import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react'
import { Link, useParams } from 'react-router-dom'
import { ChevronDown, ChevronRight, PanelRightClose, PanelRightOpen } from 'lucide-react'

import { ConceptCandidateComposer } from '@/components/study-thread/concept-map/ConceptCandidateComposer'
import { ConceptMapCanvas, type ConceptMapSelection } from '@/components/study-thread/concept-map/ConceptMapCanvas'
import { ConceptMapDetail } from '@/components/study-thread/concept-map/ConceptMapDetail'
import { ConceptOverlaySummary } from '@/components/study-thread/concept-map/ConceptOverlaySummary'
import {
  FOCUS_NODE_LIMIT,
  filterConceptMap,
  focusViewOf,
  hasConfirmedSource,
  isDifficultyConcept,
} from '@/components/study-thread/concept-map/concept-map-focus'
import {
  ABSENT_STATE_NOTE,
  focusQuestionSourceLabel,
  relationTypeLabel,
  relationTypeTone,
} from '@/components/study-thread/concept-map/concept-map-labels'
import { Button } from '@/components/ui/button'
import { Collapse, Disclosure } from '@/components/ui/collapse'
import { Icon } from '@/components/ui/icon'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_BLOCK, SURFACE_FLAT, SURFACE_SECTION } from '@/components/ui/surface'
import {
  getLearningWorkspaceProjection,
  type ConceptCandidateProjection,
  type LearningWorkspaceProjection,
} from '@/lib/clients/study-threads'
import { studyThreadPath } from '@/lib/routes'

type FocusOverride =
  | { mode: 'title' }
  | { mode: 'custom'; text: string }
  | null

function readFocusQuestion(
  projection: LearningWorkspaceProjection,
  override: FocusOverride,
): { text: string; source: string } {
  const title = (projection.workspace.title ?? '').trim()
  if (override?.mode === 'custom') {
    return { text: override.text, source: '来自你的自定义视角' }
  }
  if (override?.mode === 'title' && title) {
    return { text: title, source: '来自学习空间标题' }
  }
  return {
    text: projection.focusQuestion.text,
    source: focusQuestionSourceLabel(projection.focusQuestion.source),
  }
}

function readIsNarrowViewport(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false
  }
  return window.matchMedia('(max-width: 1023px)').matches
}

function useIsNarrowMapViewport(): boolean {
  const [narrow, setNarrow] = useState<boolean>(readIsNarrowViewport)

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia('(max-width: 1023px)')
    const onChange = (event: MediaQueryListEvent) => setNarrow(event.matches)
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', onChange)
      return () => query.removeEventListener('change', onChange)
    }
    query.addListener(onChange)
    return () => query.removeListener(onChange)
  }, [])

  return narrow
}

function findSelectionElement(selection: ConceptMapSelection): HTMLElement | null {
  if (!selection || typeof document === 'undefined') return null
  const selector =
    selection.kind === 'concept'
      ? `[data-testid="concept-node"][data-concept-id="${CSS.escape(selection.id)}"]`
      : `[data-testid="concept-relation"][data-relation-id="${CSS.escape(selection.id)}"]`
  return document.querySelector<HTMLElement>(selector)
}

export function ConceptMapPage() {
  const { threadId } = useParams<{ threadId: string }>()
  const isNarrow = useIsNarrowMapViewport()
  const [projection, setProjection] = useState<LearningWorkspaceProjection | null>(null)
  const [previewProjection, setPreviewProjection] = useState<ConceptCandidateProjection | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reloadTick, setReloadTick] = useState(0)
  const [composerOpen, setComposerOpen] = useState(false)
  const [selection, setSelection] = useState<ConceptMapSelection>(null)
  const [focusConceptId, setFocusConceptId] = useState<string | null>(null)
  const [onlyDifficulty, setOnlyDifficulty] = useState(false)
  const [onlyConfirmedSource, setOnlyConfirmedSource] = useState(false)
  const [focusOverride, setFocusOverride] = useState<FocusOverride>(null)
  const [customFocusDraft, setCustomFocusDraft] = useState('')
  const [desktopDetailOpen, setDesktopDetailOpen] = useState(true)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [focusSectionOverride, setFocusSectionOverride] = useState<{ narrow: boolean; open: boolean } | null>(null)
  const focusSectionOpen =
    focusSectionOverride && focusSectionOverride.narrow === isNarrow
      ? focusSectionOverride.open
      : !isNarrow
  const effectiveDrawerOpen = isNarrow && drawerOpen

  const lastTriggerRef = useRef<HTMLElement | null>(null)
  const detailContainerRef = useRef<HTMLDivElement | null>(null)
  const drawerCloseRef = useRef<HTMLButtonElement | null>(null)
  const composerToggleRef = useRef<HTMLButtonElement | null>(null)
  const focusToggleRef = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    if (!threadId) return
    const controller = new AbortController()
    getLearningWorkspaceProjection(threadId, { signal: controller.signal })
      .then((loaded) => {
        if (controller.signal.aborted) return
        setProjection(loaded)
        setPreviewProjection(null)
        setSelection(null)
        setFocusConceptId(null)
        setDrawerOpen(false)
        setLoading(false)
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        setError(reason instanceof Error ? reason.message : '读取学习地图失败，请重试')
        setLoading(false)
      })
    return () => controller.abort()
  }, [threadId, reloadTick])

  useEffect(() => {
    if (effectiveDrawerOpen) {
      drawerCloseRef.current?.focus()
    }
  }, [effectiveDrawerOpen])

  const restoreTriggerFocus = useCallback((fallbackSelection?: ConceptMapSelection) => {
    const candidate =
      lastTriggerRef.current && lastTriggerRef.current.isConnected
        ? lastTriggerRef.current
        : findSelectionElement(fallbackSelection ?? null)
    candidate?.focus()
  }, [])

  const retryLoad = useCallback(() => {
    setLoading(true)
    setError(null)
    setReloadTick((tick) => tick + 1)
  }, [])

  const displayedProjection = useMemo<ConceptCandidateProjection | null>(() => {
    if (previewProjection) return previewProjection
    if (!projection) return null
    return {
      projectionVersion: projection.subProjections.conceptCandidates.projectionVersion,
      workspace: {
        id: projection.workspace.id,
        revision: projection.workspace.revision,
      },
      stamp: projection.stamp,
      readOnly: projection.readOnly,
      writesFormalFacts: projection.writesFormalFacts,
      limitations: projection.limitations,
      concepts: projection.concepts,
      relations: projection.relations,
    }
  }, [previewProjection, projection])

  const overlayByConcept = useMemo(() => {
    return new Map(
      (projection?.evidenceOverlays ?? []).map(
        (overlay) => [overlay.conceptId, overlay] as const,
      ),
    )
  }, [projection])

  const filteredMap = useMemo(() => {
    if (!displayedProjection) return { concepts: [], relations: [] }
    return filterConceptMap({
      concepts: displayedProjection.concepts,
      relations: displayedProjection.relations,
      filters: { onlyDifficulty, onlyConfirmedSource },
      overlayByConcept,
    })
  }, [displayedProjection, onlyDifficulty, onlyConfirmedSource, overlayByConcept])

  const focusView = useMemo(
    () =>
      focusConceptId
        ? focusViewOf({
            focusId: focusConceptId,
            concepts: filteredMap.concepts,
            relations: filteredMap.relations,
            nodeLimit: FOCUS_NODE_LIMIT,
          })
        : null,
    [focusConceptId, filteredMap],
  )

  const visibleConcepts = focusView ? focusView.concepts : filteredMap.concepts
  const visibleRelations = focusView ? focusView.relations : filteredMap.relations

  const difficultyCount = useMemo(
    () =>
      (displayedProjection?.concepts ?? []).filter((concept) =>
        isDifficultyConcept(concept, overlayByConcept),
      ).length,
    [displayedProjection, overlayByConcept],
  )
  const confirmedSourceCount = useMemo(
    () => (displayedProjection?.concepts ?? []).filter(hasConfirmedSource).length,
    [displayedProjection],
  )

  const focusedRelationTypes = useMemo(() => {
    const counts = new Map<string, number>()
    for (const relation of focusView?.relations ?? []) {
      counts.set(relation.relationType, (counts.get(relation.relationType) ?? 0) + 1)
    }
    return Array.from(counts, ([relationType, count]) => ({ relationType, count }))
  }, [focusView])

  const selectConceptMap = useCallback(
    (next: ConceptMapSelection, trigger?: HTMLElement | null) => {
      if (trigger) {
        lastTriggerRef.current = trigger
      }
      setSelection(next)
      if (!next) {
        setDrawerOpen(false)
        return
      }
      if (isNarrow) {
        setDrawerOpen(true)
      } else {
        setDesktopDetailOpen(true)
      }
    },
    [isNarrow],
  )

  const enterLocalFocus = useCallback((conceptId: string) => {
    setFocusConceptId(conceptId)
  }, [])

  const exitLocalFocus = useCallback(() => {
    const previousFocus = focusConceptId
    setFocusConceptId(null)
    if (previousFocus) {
      requestAnimationFrame(() => {
        restoreTriggerFocus({ kind: 'concept', id: previousFocus })
      })
    }
  }, [focusConceptId, restoreTriggerFocus])

  const closeDrawer = useCallback(() => {
    const prevSelection = selection
    setDrawerOpen(false)
    requestAnimationFrame(() => {
      restoreTriggerFocus(prevSelection)
    })
  }, [selection, restoreTriggerFocus])

  const toggleOnlyDifficulty = useCallback(() => {
    setOnlyDifficulty((value) => !value)
    setFocusConceptId(null)
    setSelection(null)
    setDrawerOpen(false)
  }, [])

  const toggleOnlyConfirmedSource = useCallback(() => {
    setOnlyConfirmedSource((value) => !value)
    setFocusConceptId(null)
    setSelection(null)
    setDrawerOpen(false)
  }, [])

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      const openDisclosureButton = detailContainerRef.current?.querySelector<HTMLButtonElement>(
        'button[aria-expanded="true"]',
      )
      if (openDisclosureButton) {
        event.preventDefault()
        openDisclosureButton.click()
        openDisclosureButton.focus()
        return
      }
      if (composerOpen) {
        event.preventDefault()
        setComposerOpen(false)
        composerToggleRef.current?.focus()
        return
      }
      if (effectiveDrawerOpen) {
        event.preventDefault()
        closeDrawer()
        return
      }
      if (focusConceptId) {
        event.preventDefault()
        exitLocalFocus()
        return
      }
      if (selection) {
        event.preventDefault()
        const prev = selection
        setSelection(null)
        requestAnimationFrame(() => {
          restoreTriggerFocus(prev)
        })
        return
      }
      if (isNarrow && focusSectionOpen) {
        event.preventDefault()
        setFocusSectionOverride({ narrow: isNarrow, open: false })
        focusToggleRef.current?.focus()
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [
    closeDrawer,
    composerOpen,
    effectiveDrawerOpen,
    exitLocalFocus,
    focusConceptId,
    focusSectionOpen,
    isNarrow,
    restoreTriggerFocus,
    selection,
  ])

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

  const focusQuestion = projection ? readFocusQuestion(projection, focusOverride) : null
  const workspaceProblem = projection?.workspace.problemStatement.trim() ?? ''
  const workspaceTitle = (projection?.workspace.title ?? '').trim()
  const hasMaterial = projection ? projection.workspace.sourceState.status !== 'none' : false
  const canEnterLocalFocus = Boolean(
    selectedConcept && focusConceptId !== selectedConcept.id,
  )
  const showDesktopSidePanel = !isNarrow && desktopDetailOpen

  function applyCustomFocus(event: FormEvent) {
    event.preventDefault()
    const text = customFocusDraft.trim()
    if (!text) return
    setFocusOverride({ mode: 'custom', text })
  }

  return (
    <div className="mx-auto w-full max-w-[1440px] space-y-4">
      <PageHeader
        title="学习地图"
        description="围绕聚焦问题查看概念与关系，只读呈现学习状态与来源，不判定掌握结论。"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {threadId ? (
              <Link
                to={studyThreadPath(threadId)}
                className="inline-flex min-h-8 items-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--ink)] transition-[background-color,border-color] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
              >
                返回学习工作台
              </Link>
            ) : null}
          </div>
        }
      />

      {!threadId ? (
        <div role="alert" className={`${SURFACE_BLOCK} p-4 text-sm text-[var(--error-text)]`}>
          缺少学习空间标识。
        </div>
      ) : null}

      {loading ? (
        <p role="status" className="text-sm text-[var(--secondary)]">
          正在读取学习地图…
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

      {projection && displayedProjection && focusQuestion ? (
        <>
          <section
            aria-label="聚焦问题"
            className={`${SURFACE_SECTION} p-4`}
            data-testid="concept-map-focus-section"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 flex-1 space-y-1">
                <button
                  ref={focusToggleRef}
                  type="button"
                  aria-expanded={focusSectionOpen}
                  data-testid="concept-map-focus-toggle"
                  onClick={() => setFocusSectionOverride({ narrow: isNarrow, open: !focusSectionOpen })}
                  className="flex w-full items-center gap-2 rounded-control text-left text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                >
                  <Icon
                    icon={focusSectionOpen ? ChevronDown : ChevronRight}
                    className="size-4 shrink-0 text-[var(--secondary)]"
                    iconClassName="size-4"
                  />
                  <span className="shrink-0 text-xs font-medium text-[var(--secondary)]">聚焦问题</span>
                  <span
                    data-testid="concept-map-focus-question"
                    className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--ink)]"
                  >
                    {focusQuestion.text}
                  </span>
                </button>
                <p data-testid="concept-map-focus-source" className="pl-6 text-xs text-[var(--secondary)]">
                  {focusQuestion.source}
                </p>
              </div>
              <Button
                ref={composerToggleRef}
                type="button"
                variant="secondary"
                className="min-h-8 shrink-0 px-3 text-xs"
                data-testid="concept-map-composer-toggle"
                onClick={() => setComposerOpen((open) => !open)}
              >
                {composerOpen ? '收起创建入口' : '新建候选'}
              </Button>
            </div>

            <Collapse open={focusSectionOpen}>
              <div className="mt-3 space-y-3 border-t border-[var(--border-soft)] pt-3">
                <div className="flex flex-wrap items-center gap-2">
                  {workspaceTitle && workspaceTitle !== workspaceProblem && focusOverride?.mode !== 'title' ? (
                    <Button
                      type="button"
                      variant="secondary"
                      className="min-h-8 px-3 text-xs"
                      onClick={() => setFocusOverride({ mode: 'title' })}
                    >
                      改用学习空间标题
                    </Button>
                  ) : null}
                  {focusOverride ? (
                    <Button
                      type="button"
                      variant="ghost"
                      className="min-h-8 px-3 text-xs"
                      onClick={() => setFocusOverride(null)}
                    >
                      恢复默认聚焦问题
                    </Button>
                  ) : null}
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
                </div>
                <form onSubmit={applyCustomFocus} className="flex flex-wrap items-end gap-2">
                  <label className="min-w-[200px] flex-1 space-y-1 text-xs text-[var(--secondary)]">
                    <span>自定义聚焦问题（仅调整当前视角，不写入正式记录）</span>
                    <input
                      aria-label="自定义聚焦问题"
                      value={customFocusDraft}
                      onChange={(event) => setCustomFocusDraft(event.target.value)}
                      placeholder="输入要聚焦的问题"
                      className="min-h-8 w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 py-1 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                    />
                  </label>
                  <Button type="submit" variant="secondary" className="min-h-8 px-3 text-xs">
                    应用聚焦问题
                  </Button>
                </form>
              </div>
            </Collapse>
          </section>

          {previewProjection ? (
            <p
              data-testid="concept-map-preview-badge"
              className={`${SURFACE_FLAT} border-l-2 border-[var(--warning-text)] px-4 py-2 text-xs font-medium text-[var(--ink)]`}
            >
              当前为预览视图，不会保存为正式学习记录。
            </p>
          ) : null}

          {!hasMaterial ? (
            <p
              data-testid="concept-map-no-material"
              className={`${SURFACE_FLAT} px-4 py-3 text-xs leading-relaxed text-[var(--secondary)]`}
            >
              这个学习空间还没有绑定资料；没有资料时仍然可以围绕当前问题建立候选概念与关系。
            </p>
          ) : null}

          {composerOpen && threadId ? (
            <ConceptCandidateComposer
              threadId={threadId}
              existingLabels={displayedProjection.concepts.map((concept) => concept.label)}
              onPreview={(nextProjection) => {
                setPreviewProjection(nextProjection)
                setSelection(null)
                setFocusConceptId(null)
                setDrawerOpen(false)
                setComposerOpen(false)
              }}
              onCancel={() => {
                setComposerOpen(false)
                composerToggleRef.current?.focus()
              }}
            />
          ) : null}

          {displayedProjection.concepts.length === 0 && displayedProjection.relations.length === 0 ? (
            <section
              aria-label="学习地图空态"
              data-testid="concept-map-empty"
              className={`${SURFACE_SECTION} space-y-3 p-6 text-center`}
            >
              <h2 className="text-base font-semibold text-[var(--ink)]">还没有概念候选</h2>
              <p className="mx-auto max-w-xl text-xs leading-relaxed text-[var(--secondary)]">
                可以从这个学习空间的聚焦问题创建候选概念与关系；没有资料来源的候选也可以先建立。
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
            <div
              data-testid="concept-map-workspace"
              data-viewport-mode={isNarrow ? 'narrow' : 'desktop'}
              className={
                showDesktopSidePanel
                  ? 'grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_320px] xl:grid-cols-[minmax(0,1fr)_360px]'
                  : 'grid items-start gap-4'
              }
            >
              <section
                aria-label="概念与关系画布"
                className={`${SURFACE_SECTION} min-w-0 space-y-3 p-4`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--secondary)]">
                  <div className="flex flex-wrap items-center gap-2">
                    <span data-testid="concept-map-counts" className="font-medium text-[var(--ink)]">
                      {displayedProjection.concepts.length} 个概念 · {displayedProjection.relations.length} 条关系
                    </span>
                    <span data-testid="concept-map-absent-state-note">
                      {ABSENT_STATE_NOTE}
                    </span>
                  </div>
                  {!isNarrow && !desktopDetailOpen ? (
                    <Button
                      type="button"
                      variant="secondary"
                      className="min-h-8 px-3 text-xs"
                      data-testid="concept-map-detail-expand"
                      onClick={() => setDesktopDetailOpen(true)}
                    >
                      <Icon icon={PanelRightOpen} iconClassName="size-4" />
                      <span>展开详情</span>
                    </Button>
                  ) : null}
                </div>

                <div data-testid="concept-map-filters" className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant={onlyDifficulty ? 'secondary' : 'ghost'}
                      aria-pressed={onlyDifficulty}
                      data-testid="concept-map-filter-difficulty"
                      className={`min-h-8 border px-3 text-xs ${
                        onlyDifficulty
                          ? 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                          : 'border-[var(--border)]'
                      }`}
                      onClick={toggleOnlyDifficulty}
                    >
                      只看有困难信号（{difficultyCount}）
                    </Button>
                    <Button
                      type="button"
                      variant={onlyConfirmedSource ? 'secondary' : 'ghost'}
                      aria-pressed={onlyConfirmedSource}
                      data-testid="concept-map-filter-confirmed-source"
                      className={`min-h-8 border px-3 text-xs ${
                        onlyConfirmedSource
                          ? 'border-[var(--primary)] bg-[var(--primary-fixed)] text-[var(--on-primary-fixed)]'
                          : 'border-[var(--border)]'
                      }`}
                      onClick={toggleOnlyConfirmedSource}
                    >
                      只看已确认来源（{confirmedSourceCount}）
                    </Button>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {canEnterLocalFocus && selectedConcept ? (
                      <Button
                        type="button"
                        variant="secondary"
                        className="min-h-8 px-3 text-xs"
                        data-testid="concept-map-focus-enter"
                        onClick={() => enterLocalFocus(selectedConcept.id)}
                      >
                        局部聚焦
                      </Button>
                    ) : null}
                    {focusView ? (
                      <Button
                        type="button"
                        variant="secondary"
                        className="min-h-8 px-3 text-xs"
                        data-testid="concept-map-focus-clear"
                        onClick={exitLocalFocus}
                      >
                        返回全图
                      </Button>
                    ) : null}
                  </div>
                </div>

                {focusView ? (
                  <div
                    data-testid="concept-map-focus-view"
                    data-focus-concept-id={focusView.focusId}
                    className={`${SURFACE_FLAT} space-y-2 px-3 py-2 text-xs text-[var(--secondary)]`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span data-testid="concept-map-focus-summary" className="text-[var(--ink)]">
                        局部聚焦「{focusView.concepts[0]?.label ?? ''}」：{focusView.concepts.length} 个概念 ·{' '}
                        {focusView.relations.length} 条关系
                      </span>
                      {focusView.hiddenNeighbourCount > 0 ? (
                        <span data-testid="concept-map-focus-limit-note">
                          另有 {focusView.hiddenNeighbourCount} 个相邻概念未在局部视图中显示，可返回全图查看。
                        </span>
                      ) : null}
                    </div>
                    {focusedRelationTypes.length > 0 ? (
                      <ul
                        data-testid="concept-map-relation-type-legend"
                        aria-label="关系类型图例"
                        className="flex flex-wrap items-center gap-2"
                      >
                        {focusedRelationTypes.map(({ relationType, count }) => {
                          const tone = relationTypeTone(relationType)
                          return (
                            <li
                              key={relationType}
                              data-testid="concept-map-relation-type-legend-item"
                              data-relation-type={relationType}
                              data-relation-type-tone={tone}
                              className={`concept-map-relation-type-chip concept-map-relation-type-chip--${tone}`}
                            >
                              {relationTypeLabel(relationType)} · {count} 条
                            </li>
                          )
                        })}
                      </ul>
                    ) : null}
                  </div>
                ) : null}

                {visibleConcepts.length === 0 ? (
                  <p data-testid="concept-map-filter-empty" className="py-6 text-center text-xs text-[var(--secondary)]">
                    当前筛选下没有匹配的概念；取消筛选后可查看全部内容。
                  </p>
                ) : (
                  <ConceptMapCanvas
                    concepts={visibleConcepts}
                    relations={visibleRelations}
                    selection={selection}
                    onSelect={selectConceptMap}
                    overlayByConcept={overlayByConcept}
                    focusConceptId={focusView?.focusId ?? null}
                  />
                )}

                <ConceptOverlaySummary
                  objective={projection.objective}
                  concepts={projection.evidenceOverlays}
                  totalConceptCount={displayedProjection.concepts.length}
                  limitations={projection.overlayLimitations}
                  stamp={projection.subProjections.conceptOverlays.stamp}
                />
              </section>

              {showDesktopSidePanel ? (
                <div ref={detailContainerRef} className="min-w-0 space-y-2">
                  <div className="flex justify-end">
                    <Button
                      type="button"
                      variant="ghost"
                      className="min-h-8 px-2 text-xs text-[var(--secondary)]"
                      data-testid="concept-map-detail-collapse"
                      onClick={() => setDesktopDetailOpen(false)}
                    >
                      <Icon icon={PanelRightClose} iconClassName="size-4" />
                      <span>收起详情</span>
                    </Button>
                  </div>
                  <ConceptMapDetail
                    key={selectedConcept?.id ?? selectedRelation?.id ?? 'empty'}
                    concept={selectedConcept}
                    relation={selectedRelation}
                    overlay={selectedOverlay}
                    threadId={threadId}
                    mounts={projection.workspace.mounts.learningUnits}
                    focused={Boolean(selectedConcept && focusConceptId === selectedConcept.id)}
                    onEnterLocalFocus={
                      selectedConcept && focusConceptId !== selectedConcept.id
                        ? () => enterLocalFocus(selectedConcept.id)
                        : undefined
                    }
                    onExitLocalFocus={focusConceptId ? exitLocalFocus : undefined}
                  />
                </div>
              ) : null}
            </div>
          )}

          {effectiveDrawerOpen ? (
            <div
              className="concept-map-drawer-backdrop"
              data-testid="concept-map-drawer-backdrop"
              onClick={(event) => {
                if (event.target === event.currentTarget) {
                  closeDrawer()
                }
              }}
            >
              <div
                ref={detailContainerRef}
                role="dialog"
                aria-modal="true"
                aria-label="概念详情抽屉"
                data-testid="concept-map-drawer"
                className="concept-map-drawer-panel"
              >
                <ConceptMapDetail
                  key={selectedConcept?.id ?? selectedRelation?.id ?? 'empty-drawer'}
                  concept={selectedConcept}
                  relation={selectedRelation}
                  overlay={selectedOverlay}
                  threadId={threadId}
                  mounts={projection.workspace.mounts.learningUnits}
                  focused={Boolean(selectedConcept && focusConceptId === selectedConcept.id)}
                  onEnterLocalFocus={
                    selectedConcept && focusConceptId !== selectedConcept.id
                      ? () => enterLocalFocus(selectedConcept.id)
                      : undefined
                  }
                  onExitLocalFocus={focusConceptId ? exitLocalFocus : undefined}
                  onClose={closeDrawer}
                  closeButtonRef={drawerCloseRef}
                  closeLabel="关闭详情抽屉"
                />
              </div>
            </div>
          ) : null}

          <section
            aria-label="投影技术信息"
            data-testid="concept-map-projection-info"
            className={`${SURFACE_FLAT} px-4 py-3 text-xs text-[var(--secondary)]`}
          >
            <Disclosure
              title="查看地图技术信息（只读投影，不写入正式记录）"
              data-testid="concept-map-page-tech-details"
              summaryClassName="text-xs text-[var(--secondary)]"
              contentClassName="space-y-2 pt-2 text-xs text-[var(--secondary)]"
            >
              <p>只读候选投影，不写入正式事实。</p>
              <p data-testid="concept-map-workspace-revision">
                工作区修订：{displayedProjection.workspace.revision}
              </p>
              <p data-testid="concept-map-stamp">投影印章：{displayedProjection.stamp}</p>
              {displayedProjection.limitations.length > 0 ? (
                <ul data-testid="concept-map-limitations" className="list-disc space-y-1 pl-4">
                  {displayedProjection.limitations.map((limitation) => (
                    <li key={limitation}>{limitation}</li>
                  ))}
                </ul>
              ) : null}
            </Disclosure>
          </section>
        </>
      ) : null}
    </div>
  )
}
