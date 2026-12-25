import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { BookOpen, ChevronDown, ChevronRight, GitMerge, Map as MapIcon, Trash2 } from 'lucide-react'

import { Icon } from '@/components/ui/icon'
import {
  generateLearningUnits,
  getDocuments,
  getLearningUnits,
  getTeachingOutline,
  hideLearningUnit,
  mergeLearningUnits,
} from '@/lib/api'
import type {
  DocumentListResponse,
  LearningUnitResponse,
  TeachingCoverageSection,
} from '@/lib/api-types'
import {
  listStudyThreads,
  subscribeStudyThreadsChanged,
  type StudyThreadSummary,
} from '@/lib/clients/study-threads'
import { WORKSPACE_PATH, documentSectionReadingPath, studyThreadPath } from '@/lib/routes'
import { isDueThread, publishRecentThreads } from '@/lib/chrome/palette-recent-cache'
import {
  readSidebarMapExpansion,
  writeSidebarMapExpansion,
} from '@/lib/sidebar-map-preferences'
import {
  releaseStatePresentation,
  subscribeUnitReleaseChanged,
  useUnitReleases,
  type BoundUnitReleaseRead,
  type UnitReleaseReads,
} from '@/lib/study-thread/release-badge'
import { useSlidingIndicator } from '@/lib/use-sliding-indicator'

import { SidebarWorkspaceSummary } from '@/components/layout/SidebarWorkspaceSummary'
import { openContent } from '@/lib/workspace/open-content'

export type SidebarThreadsSectionProps = {
  collapsed: boolean
  onNavigate?: () => void
  refreshNonce?: number
  /**
   * 是否列出不挂在资料章节下的自由提问。资料页另有「自由课题」分组，
   * 那里的章节树只展示已导入资料的章节结构，不再重复列同一条线程。
   */
  showStandalone?: boolean
}

type ChapterFilter = 'all' | 'due'

type DocumentNodeItem = DocumentListResponse['documents'][number]

interface CourseNode {
  document: DocumentNodeItem
  units: LearningUnitResponse[]
  /**
   * 资料自身的结构。只在还没有任何章节时读取：它由 chunks 得到，所以「有资料但
   * 还没有教学分组」也有东西可显示，而不是一个空章节列表。
   */
  sections: TeachingCoverageSection[]
}

function unitReleaseText(read: BoundUnitReleaseRead): string {
  if (read.status === 'error') return '释放状态不可用'
  if (read.status === 'loading') return '释放状态读取中…'
  const presentation = releaseStatePresentation(read.release.state)
  return `${presentation.symbol} ${presentation.label}`
}

function projectReleaseText(units: LearningUnitResponse[], reads: UnitReleaseReads): string {
  if (units.length === 0) return ''
  const unitReads = units.map((unit) => reads[unit.id] ?? { status: 'loading' as const })
  if (unitReads.some((read) => read.status === 'error')) return '释放状态不可用'
  if (unitReads.some((read) => read.status !== 'ready')) return '释放状态读取中…'
  const released = unitReads.filter(
    (read) => read.status === 'ready' && read.release.state === 'released',
  ).length
  return `已释放 ${released}/${units.length}`
}

function isDueUnit(unit: LearningUnitResponse, linkedThread: StudyThreadSummary | undefined): boolean {
  if ((unit.dueCount ?? 0) > 0) return true
  if (unit.nextDueAt) {
    const ts = Date.parse(unit.nextDueAt)
    if (!Number.isNaN(ts) && ts <= Date.now()) return true
  }
  return isDueThread(linkedThread)
}

export function SidebarThreadsSection({ collapsed, ...props }: SidebarThreadsSectionProps) {
  return collapsed ? null : <ThreadsFanout {...props} />
}

function ThreadsFanout({
  onNavigate,
  refreshNonce = 0,
  showStandalone = true,
}: Omit<SidebarThreadsSectionProps, 'collapsed'>) {
  const navigate = useNavigate()
  const location = useLocation()
  const [filter, setFilter] = useState<ChapterFilter>('all')
  const [courses, setCourses] = useState<CourseNode[]>([])
  const [threads, setThreads] = useState<StudyThreadSummary[]>([])
  const [expandedDocs, setExpandedDocs] = useState<Record<string, boolean>>(readSidebarMapExpansion)
  const [organizingDocId, setOrganizingDocId] = useState<string | null>(null)
  const [organizeError, setOrganizeError] = useState<string | null>(null)
  const [busyUnitId, setBusyUnitId] = useState<string | null>(null)
  const [confirmingHideUnitId, setConfirmingHideUnitId] = useState<string | null>(null)
  const [hideError, setHideError] = useState<{ unitId: string; message: string } | null>(null)
  const [loaded, setLoaded] = useState(false)
  const {
    containerRef: filterTablistRef,
    indicatorRef: filterIndicatorRef,
    ready: filterIndicatorReady,
    indicatorStyle: filterIndicatorStyle,
  } = useSlidingIndicator({ activeKey: filter })
  const unitIds = useMemo(() => courses.flatMap((course) => course.units.map((unit) => unit.id)), [courses])
  const releaseReads = useUnitReleases(unitIds)

  useEffect(() => {
    writeSidebarMapExpansion(expandedDocs)
  }, [expandedDocs])

  const refresh = useCallback(async (cancelledRef?: { cancelled: boolean }) => {
    try {
      const [docsRes, threadsRes] = await Promise.all([
        getDocuments().catch(() => ({ documents: [] as DocumentNodeItem[], total: 0 })),
        listStudyThreads({ limit: 40 }).catch(() => ({ threads: [] as StudyThreadSummary[], nextCursor: null })),
      ])
      if (cancelledRef?.cancelled) return

      const docs = docsRes.documents.slice(0, 12)
      const unitResults = await Promise.all(
        docs.map(async (doc) => {
          try {
            const lu = await getLearningUnits(doc.id)
            const units = lu.units.filter(
              (u) => u.status !== 'hidden' && u.status !== 'merged',
            )
            // 空章节列表没有信息量：此时列出资料自身的结构，并给出显式的组织入口。
            const sections =
              units.length > 0 ? [] : (await getTeachingOutline(doc.id)).sections
            return { document: doc, units, sections }
          } catch {
            return {
              document: doc,
              units: [] as LearningUnitResponse[],
              sections: [] as TeachingCoverageSection[],
            }
          }
        }),
      )
      if (cancelledRef?.cancelled) return

      setCourses(unitResults)
      setThreads(threadsRes.threads)
      publishRecentThreads(threadsRes.threads)
      setExpandedDocs((prev) => {
        const next = { ...prev }
        for (const c of unitResults) {
          if (next[c.document.id] === undefined) next[c.document.id] = c.units.length <= 20
        }
        return next
      })
      setLoaded(true)
    } catch {
      if (!cancelledRef?.cancelled) setLoaded(true)
    }
  }, [])

  useEffect(() => {
    const ref = { cancelled: false }
    const timer = window.setTimeout(() => {
      void refresh(ref)
    }, 0)
    const unsubscribe = subscribeStudyThreadsChanged(() => {
      void refresh(ref)
    })
    return () => {
      window.clearTimeout(timer)
      ref.cancelled = true
      unsubscribe()
    }
  }, [refresh, refreshNonce])

  // 到期数来自章节列表。作答后只重读对应资料，保留独立的线程排期和其余章节。
  useEffect(() => subscribeUnitReleaseChanged((unitId) => {
    const course = courses.find((item) => item.units.some((unit) => unit.id === unitId))
    if (!course) return
    void getLearningUnits(course.document.id).then(({ units }) => {
      const updated = units.find((unit) => unit.id === unitId)
      if (!updated) return
      setCourses((current) => current.map((item) => item.document.id === course.document.id
        ? { ...item, units: item.units.map((unit) => unit.id === unitId ? updated : unit) }
        : item))
    }).catch(() => {
      // 刷新失败时保留最近一次读数，不能据此清空待复查提示。
    })
  }), [courses])

  useEffect(() => {
    if (!confirmingHideUnitId) return
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape') return
      if (document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]')) return
      event.preventDefault()
      event.stopPropagation()
      setConfirmingHideUnitId(null)
      setHideError(null)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [confirmingHideUnitId])

  const threadByUnitId = useMemo(() => {
    const map = new Map<string, StudyThreadSummary>()
    for (const thread of threads) {
      if (thread.sourceRef?.learningUnitId) {
        map.set(thread.sourceRef.learningUnitId, thread)
      }
    }
    return map
  }, [threads])

  const dueUnitCount = useMemo(
    () =>
      courses.reduce(
        (sum, c) => sum + c.units.filter((u) => isDueUnit(u, threadByUnitId.get(u.id))).length,
        0,
      ),
    [courses, threadByUnitId],
  )

  const mappedUnitIds = useMemo(() => {
    const ids = new Set<string>()
    for (const c of courses) {
      for (const u of c.units) ids.add(u.id)
    }
    return ids
  }, [courses])

  const standaloneThreads = useMemo(() => {
    if (!showStandalone) return []
    return threads.filter((t) => !t.sourceRef?.learningUnitId || !mappedUnitIds.has(t.sourceRef.learningUnitId))
  }, [mappedUnitIds, showStandalone, threads])

  const summaryThreads = useMemo(
    () => (showStandalone
      ? threads
      : threads.filter((t) => Boolean(t.sourceRef?.learningUnitId && mappedUnitIds.has(t.sourceRef.learningUnitId)))),
    [mappedUnitIds, showStandalone, threads],
  )

  const hasAnyItem =
    courses.some((c) => c.units.length > 0 || c.sections.length > 0) ||
    standaloneThreads.length > 0

  /**
   * 点章节只打开阅读视图（Issue #287 P3）。
   *
   * 阅读是确定性的只读能力：不生成教学单元、不创建学习线程。线程只由显式学习动作
   * 创建（#288），所以这里没有任何写调用。
   */
  function handleOpenChapter(doc: DocumentNodeItem, unit: LearningUnitResponse) {
    openContent({ kind: 'reading', documentId: doc.id, unitId: unit.id })
    navigate(WORKSPACE_PATH)
    onNavigate?.()
  }

  /**
   * 未组织时打开大纲中的一段正文。
   *
   * 只是导航：不写库、不建单元或线程，也不触发模型——大纲节点本身的锚点已经是
   * 够用的读取入口（#387）。
   */
  function handleOpenSection(doc: DocumentNodeItem, section: TeachingCoverageSection) {
    navigate(documentSectionReadingPath(doc.id, section.key))
    onNavigate?.()
  }

  /** 显式组织教学：用户点按钮才写库，之后按服务端返回的单元重新读取侧栏。 */
  async function handleOrganizeTeaching(doc: DocumentNodeItem) {
    if (organizingDocId) return
    setOrganizingDocId(doc.id)
    setOrganizeError(null)
    try {
      await generateLearningUnits(doc.id)
      await refresh()
    } catch {
      setOrganizeError('组织教学失败，请稍后重试')
    } finally {
      setOrganizingDocId(null)
    }
  }

  function changeFilter(next: ChapterFilter) {
    setFilter(next)
    setConfirmingHideUnitId(null)
    setHideError(null)
  }

  function handleRequestHideUnit(event: React.MouseEvent, unitId: string) {
    event.stopPropagation()
    if (busyUnitId) return
    setHideError(null)
    setConfirmingHideUnitId((current) => (current === unitId ? null : unitId))
  }

  async function handleConfirmHideUnit(event: React.MouseEvent, unitId: string) {
    event.stopPropagation()
    if (busyUnitId) return
    setBusyUnitId(unitId)
    setHideError(null)
    try {
      await hideLearningUnit(unitId)
      setCourses((prev) =>
        prev.map((c) => ({
          ...c,
          units: c.units.filter((u) => u.id !== unitId),
        })),
      )
      setConfirmingHideUnitId(null)
    } catch {
      setHideError({ unitId, message: '移除章节失败，请稍后重试' })
    } finally {
      setBusyUnitId(null)
    }
  }

  async function handleMergeUnit(
    event: React.MouseEvent,
    targetUnitId: string,
    sourceUnitId: string,
  ) {
    event.stopPropagation()
    if (busyUnitId) return
    setBusyUnitId(sourceUnitId)
    try {
      const res = await mergeLearningUnits(targetUnitId, sourceUnitId)
      setCourses((prev) =>
        prev.map((c) => ({
          ...c,
          units: c.units
            .filter((u) => u.id !== sourceUnitId)
            .map((u) => (u.id === targetUnitId ? res.target : u)),
        })),
      )
    } finally {
      setBusyUnitId(null)
    }
  }

  const visibleCourses = courses
    .map((course) => {
      const units =
        filter === 'due'
          ? course.units.filter((u) => isDueUnit(u, threadByUnitId.get(u.id)))
          : course.units
      return { ...course, units }
    })
    .filter(
      (course) =>
        course.units.length > 0 || (filter === 'all' && course.sections.length > 0),
    )

  const visibleStandalone =
    filter === 'due' ? standaloneThreads.filter((t) => isDueThread(t)) : standaloneThreads

  return (
    <section
      aria-label="我的学习"
      className="mt-2 border-t border-[var(--border-soft)] pt-2"
    >
      <SidebarWorkspaceSummary threads={summaryThreads} onNavigate={onNavigate} />

      <div
        ref={(node) => {
          filterTablistRef.current = node
        }}
        className="relative mb-2 flex items-center gap-1 rounded-control bg-[var(--surface-soft)] p-1"
        role="tablist"
        aria-label="我的学习筛选"
      >
        {filterIndicatorReady ? (
          <span
            ref={filterIndicatorRef}
            aria-hidden="true"
            data-motion-indicator="sidebar-filter"
            className="pointer-events-none absolute rounded-control bg-[var(--panel-bg)] shadow-card"
            style={filterIndicatorStyle}
          />
        ) : null}
        <button
          type="button"
          role="tab"
          aria-selected={filter === 'all'}
          data-motion-active={filter === 'all' ? 'true' : undefined}
          onClick={() => changeFilter('all')}
          className={`relative z-10 flex min-h-9 flex-1 items-center justify-center rounded-control px-2 py-1 text-xs font-medium whitespace-nowrap transition-colors ${
            filter === 'all'
              ? `${filterIndicatorReady ? 'bg-transparent' : 'bg-[var(--panel-bg)] shadow-card'} text-[var(--ink)]`
              : 'text-[var(--secondary)] hover:text-[var(--ink)]'
          }`}
        >
          我的学习
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={filter === 'due'}
          data-motion-active={filter === 'due' ? 'true' : undefined}
          onClick={() => changeFilter('due')}
          className={`relative z-10 flex min-h-9 flex-1 items-center justify-center gap-1 rounded-control px-2 py-1 text-xs font-medium whitespace-nowrap transition-colors ${
            filter === 'due'
              ? `${filterIndicatorReady ? 'bg-transparent' : 'bg-[var(--panel-bg)] shadow-card'} text-[var(--ink)]`
              : 'text-[var(--secondary)] hover:text-[var(--ink)]'
          }`}
        >
          <span>待复查</span>
          {dueUnitCount > 0 && (
            <span
              data-testid="sidebar-due-count"
              className="rounded-full bg-[var(--warning-bg)] px-2 text-xs font-semibold tabular-nums text-[var(--warning-text)]"
            >
              {dueUnitCount}
            </span>
          )}
        </button>
      </div>

      <div className="space-y-2">
        {visibleCourses.map((course) => {
          const isExpanded = expandedDocs[course.document.id] ?? true
          const docLabel = course.document.title || course.document.fileName
          const releaseSummary = projectReleaseText(course.units, releaseReads)
          return (
            <div key={course.document.id}>
              <div className="group flex items-center gap-1">
                <button
                  type="button"
                  aria-expanded={isExpanded}
                  onClick={() => {
                    if (
                      isExpanded &&
                      confirmingHideUnitId &&
                      course.units.some((u) => u.id === confirmingHideUnitId)
                    ) {
                      setConfirmingHideUnitId(null)
                      setHideError(null)
                    }
                    setExpandedDocs((prev) => ({
                      ...prev,
                      [course.document.id]: !isExpanded,
                    }))
                  }}
                  className="flex min-h-9 min-w-0 flex-1 items-center gap-1 rounded-control px-2 py-1 text-left text-xs font-semibold text-[var(--ink)] hover:bg-[var(--state-hover)]"
                >
                  <Icon
                    icon={isExpanded ? ChevronDown : ChevronRight}
                    className="h-5 w-5 text-[var(--secondary)]"
                  />
                  <span className="min-w-0 flex-1 truncate">{docLabel}</span>
                  {releaseSummary ? (
                    <span className="shrink-0 text-xs font-normal tabular-nums text-[var(--muted)]">
                      {releaseSummary}
                    </span>
                  ) : null}
                </button>
                <Link
                  to={`/analysis/${course.document.id}`}
                  onClick={onNavigate}
                  aria-label={`打开 ${docLabel} 学习地图`}
                  title="学习地图"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-control text-[var(--secondary)] opacity-0 transition-opacity duration-[var(--duration-micro)] ease-[var(--ease-desktop)] group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                >
                  <Icon icon={MapIcon} className="h-5 w-5" />
                </Link>
              </div>

              {isExpanded && course.units.length === 0 && course.sections.length > 0 && (
                <div
                  className="mt-1 ml-3 space-y-1 border-l border-[var(--border)] pl-2"
                  data-testid={`document-outline-${course.document.id}`}
                >
                  <p className="px-2 py-1 text-xs text-[var(--secondary)]">
                    资料结构（尚未组织教学）
                  </p>
                  <ul className="space-y-1">
                    {course.sections.map((section) => (
                      <li key={section.key} className="flex">
                        {/* 未组织时大纲已有锚点，所以它已经是可读入口：点它读这一段正文，
                            不组织教学、不建线程、不调模型（#387）。 */}
                        <button
                          type="button"
                          aria-label={section.title}
                          data-outline-section-key={section.key}
                          onClick={() => handleOpenSection(course.document, section)}
                          className="flex min-h-9 w-full min-w-0 items-center gap-2 rounded-control px-2 py-1 text-left text-xs text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
                        >
                          <span className="min-w-0 flex-1 truncate">{section.title}</span>
                          <span className="shrink-0 text-xs text-[var(--secondary)] tabular-nums">
                            {section.charCount} 字 · {section.chunkIds.length} 段
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                  {organizeError && (
                    <p role="alert" className="px-2 text-xs text-[var(--error-text)]">
                      {organizeError}
                    </p>
                  )}
                  <button
                    type="button"
                    disabled={organizingDocId === course.document.id}
                    onClick={() => void handleOrganizeTeaching(course.document)}
                    className="mt-1 min-h-9 w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs font-medium text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)] disabled:opacity-60"
                  >
                    {organizingDocId === course.document.id ? '正在组织教学…' : '组织教学'}
                  </button>
                </div>
              )}

              {isExpanded && (
                <ul className="mt-1 ml-3 space-y-1 border-l border-[var(--border)] pl-2">
                  {course.units.map((unit, idx) => {
                    const linked = threadByUnitId.get(unit.id)
                    const active = linked ? location.pathname === studyThreadPath(linked.id) : false
                    const due = isDueUnit(unit, linked)
                    const prevUnit = idx > 0 ? course.units[idx - 1] : null
                    const isConfirming = confirmingHideUnitId === unit.id
                    const releaseRead = releaseReads[unit.id] ?? { status: 'loading' as const }
                    const releaseText = unitReleaseText(releaseRead)
                    return (
                      <li key={unit.id} className="group flex flex-col">
                        <div className="flex min-h-9 items-center gap-1">
                          <button
                            type="button"
                            onClick={() => handleOpenChapter(course.document, unit)}
                            className={`flex min-h-9 min-w-0 flex-1 items-center gap-2 rounded-control px-2 py-1 text-left text-xs transition-colors ${
                              active
                                ? 'bg-[var(--surface-container)] font-semibold text-[var(--primary-dark)]'
                                : 'text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]'
                            }`}
                          >
                            {due && (
                              <span
                                aria-label="待复查"
                                className="h-2 w-2 shrink-0 rounded-full bg-[var(--warning-text)]"
                              />
                            )}
                            <span className="min-w-0 flex-1 truncate">{unit.title}</span>
                            <span
                              data-testid={`unit-release-${unit.id}`}
                              data-release-status={releaseRead.status}
                              title={releaseText}
                              className="shrink-0 text-xs font-normal text-[var(--muted)]"
                            >
                              {releaseRead.status === 'ready' ? (
                                <>
                                  {releaseStatePresentation(releaseRead.release.state).symbol}
                                  <span className="sr-only">
                                    {' '}
                                    {releaseStatePresentation(releaseRead.release.state).label}
                                  </span>
                                </>
                              ) : (
                                <>
                                  <span aria-hidden="true">
                                    {releaseRead.status === 'error' ? '!' : '·'}
                                  </span>
                                  <span className="sr-only">{releaseText}</span>
                                </>
                              )}
                            </span>
                          </button>

                          <div className="flex shrink-0 items-center gap-1">
                            {/* 管理类动作（合并 / 移除）放在左侧，避免 hover 展开时把右侧固定位置的阅读按钮推偏 */}
                            <div
                              data-testid="chapter-manage-actions"
                              className={`flex items-center gap-1 transition-opacity duration-[var(--duration-micro)] ease-[var(--ease-desktop)] ${
                                isConfirming
                                  ? 'w-auto overflow-visible opacity-100'
                                  : 'pointer-events-none w-0 overflow-hidden opacity-0 group-hover:pointer-events-auto group-hover:w-auto group-hover:overflow-visible group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:w-auto group-focus-within:overflow-visible group-focus-within:opacity-100'
                              }`}
                            >
                              {prevUnit && (
                                <button
                                  type="button"
                                  title="合并到上一章"
                                  aria-label={`合并 ${unit.title} 到上一章`}
                                  disabled={busyUnitId === unit.id}
                                  onClick={(e) => void handleMergeUnit(e, prevUnit.id, unit.id)}
                                  className="flex h-8 w-8 items-center justify-center rounded-control text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
                                >
                                  <Icon icon={GitMerge} className="h-5 w-5" />
                                </button>
                              )}
                              <button
                                type="button"
                                title="移除章节"
                                aria-label={`移除章节 ${unit.title}`}
                                aria-expanded={isConfirming}
                                disabled={busyUnitId === unit.id}
                                onClick={(e) => handleRequestHideUnit(e, unit.id)}
                                className="flex h-8 w-8 items-center justify-center rounded-control text-[var(--secondary)] transition-colors hover:bg-[var(--error-bg)] hover:text-[var(--error-text)]"
                              >
                                <Icon icon={Trash2} className="h-5 w-5" />
                              </button>
                            </div>

                            {/* 核心学习动作（在工作区阅读）：固定在最右侧不随 hover 位移 */}
                            <button
                              type="button"
                              title="在工作区阅读"
                              aria-label={`在工作区阅读 ${unit.title}`}
                              onClick={(e) => {
                                e.stopPropagation()
                                openContent({ kind: 'reading', documentId: course.document.id, unitId: unit.id })
                                navigate(WORKSPACE_PATH)
                                onNavigate?.()
                              }}
                              className="flex h-8 w-8 items-center justify-center rounded-control text-[var(--muted)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
                            >
                              <Icon icon={BookOpen} className="h-5 w-5" />
                            </button>
                          </div>
                        </div>
                        {isConfirming && (
                          <div
                            role="group"
                            aria-label={`确认移除章节 ${unit.title}`}
                            data-testid={`confirm-hide-unit-${unit.id}`}
                            onClick={(e) => e.stopPropagation()}
                            onKeyDown={(e) => {
                              if (e.key === 'Escape') {
                                e.stopPropagation()
                                setConfirmingHideUnitId(null)
                                setHideError(null)
                              }
                            }}
                            className="mt-1 space-y-2 rounded-control border border-[var(--error-border)] bg-[var(--error-bg)]/40 p-2 text-xs"
                          >
                            <p className="leading-snug text-[var(--ink)]">
                              确定移除章节「<span className="font-medium">{unit.title}</span>」？
                            </p>
                            {hideError?.unitId === unit.id && (
                              <p role="alert" className="text-xs text-[var(--error-text)]">
                                {hideError.message}
                              </p>
                            )}
                            <div className="flex items-center justify-end gap-2">
                              <button
                                type="button"
                                disabled={busyUnitId === unit.id}
                                onClick={(e) => {
                                  e.stopPropagation()
                                  setConfirmingHideUnitId(null)
                                  setHideError(null)
                                }}
                                className="min-h-8 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs font-medium text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)]"
                              >
                                取消
                              </button>
                              <button
                                type="button"
                                disabled={busyUnitId === unit.id}
                                onClick={(e) => void handleConfirmHideUnit(e, unit.id)}
                                className="min-h-8 rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-2 py-1 text-xs font-semibold text-[var(--error-text)] transition-opacity hover:opacity-90"
                              >
                                {busyUnitId === unit.id ? '移除中…' : '确认移除'}
                              </button>
                            </div>
                          </div>
                        )}
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>
          )
        })}

        {visibleStandalone.length > 0 && (
          <div className="pt-1">
            <p className="px-2 py-1 text-xs font-semibold text-[var(--secondary)]">
              自由提问与片段
            </p>
            <ul className="mt-1 ml-3 space-y-1 border-l border-[var(--border)] pl-2">
              {visibleStandalone.map((thread) => {
                const label = (thread.title && thread.title.trim()) || thread.problemStatement
                const due = isDueThread(thread)
                return (
                  <li key={thread.id}>
                    <NavLink
                      to={studyThreadPath(thread.id)}
                      onClick={onNavigate}
                      className={({ isActive }) =>
                        `flex min-h-9 items-center gap-2 rounded-control px-2 py-1 text-xs transition-colors ${
                          isActive
                            ? 'bg-[var(--surface-container)] font-semibold text-[var(--primary-dark)]'
                            : 'text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]'
                        }`
                      }
                    >
                      {due && (
                        <span
                          aria-label="待复查"
                          className="h-2 w-2 shrink-0 rounded-full bg-[var(--warning-text)]"
                        />
                      )}
                      <span className="truncate">{label}</span>
                    </NavLink>
                  </li>
                )
              })}
            </ul>
          </div>
        )}

        {loaded && !hasAnyItem && (
          <p className="px-2 py-3 text-xs leading-relaxed text-[var(--secondary)]">
            还没有任何学习内容，点击上方「导入资料」开始学习。
          </p>
        )}

        {hasAnyItem && visibleCourses.length === 0 && visibleStandalone.length === 0 && filter === 'due' && (
          <p className="px-2 py-2 text-xs text-[var(--secondary)]">
            没有到期需要复查的学习
          </p>
        )}
      </div>
    </section>
  )
}
