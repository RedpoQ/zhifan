import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'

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
  relationTypeLabel,
  relationTypeTone,
} from '@/components/study-thread/concept-map/concept-map-labels'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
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
    return { text: override.text, source: '用户自定义 Focus Question' }
  }
  if (override?.mode === 'title' && title) {
    return { text: title, source: '来自学习工作区 · 标题' }
  }
  return {
    text: projection.focusQuestion.text,
    source: projection.focusQuestion.source,
  }
}

export function ConceptMapPage() {
  const { threadId } = useParams<{ threadId: string }>()
  const [projection, setProjection] = useState<LearningWorkspaceProjection | null>(null)
  const [previewProjection, setPreviewProjection] = useState<ConceptCandidateProjection | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reloadTick, setReloadTick] = useState(0)
  const [composerOpen, setComposerOpen] = useState(false)
  const [selection, setSelection] = useState<ConceptMapSelection>(null)
  const [focusConceptId, setFocusConceptId] = useState<string | null>(null)
  const [focusNodeLimit, setFocusNodeLimit] = useState(FOCUS_NODE_LIMIT)
  const [onlyDifficulty, setOnlyDifficulty] = useState(false)
  const [onlyConfirmedSource, setOnlyConfirmedSource] = useState(false)
  const [focusOverride, setFocusOverride] = useState<FocusOverride>(null)
  const [customFocusDraft, setCustomFocusDraft] = useState('')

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
        setFocusNodeLimit(FOCUS_NODE_LIMIT)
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
    const entries = new Map(
      (projection?.evidenceOverlays ?? []).map(
        (overlay) => [overlay.conceptId, overlay] as const,
      ),
    )
    return entries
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
            nodeLimit: focusNodeLimit,
          })
        : null,
    [focusConceptId, filteredMap, focusNodeLimit],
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

  const selectConceptMap = useCallback((next: ConceptMapSelection) => {
    setSelection(next)
    if (next?.kind === 'concept') {
      setFocusConceptId(next.id)
      setFocusNodeLimit(FOCUS_NODE_LIMIT)
    }
  }, [])

  const clearFocus = useCallback(() => {
    setFocusConceptId(null)
    setFocusNodeLimit(FOCUS_NODE_LIMIT)
  }, [])

  const toggleOnlyDifficulty = useCallback(() => {
    setOnlyDifficulty((value) => !value)
    clearFocus()
    setSelection(null)
  }, [clearFocus])

  const toggleOnlyConfirmedSource = useCallback(() => {
    setOnlyConfirmedSource((value) => !value)
    clearFocus()
    setSelection(null)
  }, [clearFocus])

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

      {projection && displayedProjection && focusQuestion ? (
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

          <ConceptOverlaySummary
            objective={projection.objective}
            concepts={projection.evidenceOverlays}
            limitations={projection.overlayLimitations}
            stamp={projection.subProjections.conceptOverlays.stamp}
          />

          {composerOpen && threadId ? (
            <ConceptCandidateComposer
              threadId={threadId}
              existingLabels={displayedProjection.concepts.map((concept) => concept.label)}
              onPreview={(nextProjection) => {
                setPreviewProjection(nextProjection)
                setSelection(null)
                setFocusConceptId(null)
                setFocusNodeLimit(FOCUS_NODE_LIMIT)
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
                <div data-testid="concept-map-filters" className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant={onlyDifficulty ? 'primary' : 'secondary'}
                    aria-pressed={onlyDifficulty}
                    data-testid="concept-map-filter-difficulty"
                    className="min-h-8 px-3 text-xs"
                    onClick={toggleOnlyDifficulty}
                  >
                    只看困难（{difficultyCount}）
                  </Button>
                  <Button
                    type="button"
                    variant={onlyConfirmedSource ? 'primary' : 'secondary'}
                    aria-pressed={onlyConfirmedSource}
                    data-testid="concept-map-filter-confirmed-source"
                    className="min-h-8 px-3 text-xs"
                    onClick={toggleOnlyConfirmedSource}
                  >
                    只看已确认来源（{confirmedSourceCount}）
                  </Button>
                </div>
                <p data-testid="concept-map-absent-state-note" className="text-xs text-[var(--secondary)]">
                  {ABSENT_STATE_NOTE}
                </p>
                {focusView ? (
                  <div
                    data-testid="concept-map-focus-view"
                    data-focus-concept-id={focusView.focusId}
                    className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-2 text-xs text-[var(--secondary)]"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span data-testid="concept-map-focus-summary">
                        聚焦「{focusView.concepts[0]?.label ?? ''}」：{focusView.concepts.length} 个 Concept ·{' '}
                        {focusView.relations.length} 条 1-hop 关系 · 相邻 Concept{' '}
                        {focusView.neighbourTotal} 个
                      </span>
                      <div className="flex flex-wrap items-center gap-2">
                        {focusView.hiddenNeighbourCount > 0 ? (
                          <Button
                            type="button"
                            variant="secondary"
                            className="min-h-8 px-3 text-xs"
                            data-testid="concept-map-focus-expand"
                            onClick={() => setFocusNodeLimit((limit) => limit + FOCUS_NODE_LIMIT)}
                          >
                            继续展开（还有 {focusView.hiddenNeighbourCount} 个相邻 Concept）
                          </Button>
                        ) : null}
                        <Button
                          type="button"
                          variant="ghost"
                          className="min-h-8 px-3 text-xs"
                          data-testid="concept-map-focus-clear"
                          onClick={clearFocus}
                        >
                          返回全图
                        </Button>
                      </div>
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
                              {relationTypeLabel(relationType)}（{relationType}）· {count} 条
                            </li>
                          )
                        })}
                      </ul>
                    ) : null}
                    <p>
                      1-hop 视图最多 {FOCUS_NODE_LIMIT} 个 Concept；继续展开与返回全图都不改变候选或确认状态。
                    </p>
                  </div>
                ) : null}
                {visibleConcepts.length === 0 ? (
                  <p data-testid="concept-map-filter-empty" className="text-xs text-[var(--secondary)]">
                    当前筛选下没有匹配的 Concept；清除筛选后可以看到全部候选。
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
              </section>
              <ConceptMapDetail
                key={selectedConcept?.id ?? selectedRelation?.id ?? 'empty'}
                concept={selectedConcept}
                relation={selectedRelation}
                overlay={selectedOverlay}
                threadId={threadId}
                mounts={projection.workspace.mounts.learningUnits}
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
