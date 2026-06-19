import { useEffect, useMemo, useState } from 'react'
import { ChevronDown, FileQuestion, Folder, Info, Loader2, ScrollText } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { getDocumentById, getLearningUnits, getWeaknessItems } from '@/lib/api'
import { getCurrentDocumentFromStorage, saveCurrentDocument } from '@/lib/document-session'
import { formatSourceRefs, isTextCorrupted, getCorruptedTextMessage } from '@/lib/utils'
import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  WeaknessItemResponse,
} from '@/lib/api-types'

// ---------------------------------------------------------------------------
// P1 front-end labels derived from existing WeaknessItemResponse fields
// ---------------------------------------------------------------------------

type TaskType = '缺少关键点' | '理解偏差' | '回看概念' | '重新练习' | '稍后回顾'
type Priority = '基础排序提示' | '普通显示'

type TaskView = {
  item: WeaknessItemResponse
  taskType: TaskType
  priority: Priority
  buttonLabel: string
  priorityScore: number
}

function inferTaskType(item: WeaknessItemResponse): TaskType {
  if (item.reviewStatus !== 'pending') return '稍后回顾'
  if (item.errorReason && item.missingPoint) return '缺少关键点'
  if (item.errorReason) return '理解偏差'
  if (item.missingPoint) return '回看概念'
  return '重新练习'
}

function inferPriority(item: WeaknessItemResponse): Priority {
  if (item.reviewStatus !== 'pending') return '普通显示'
  if (item.errorReason || item.missingPoint) return '基础排序提示'
  return '普通显示'
}

const BUTTON_LABELS: Record<TaskType, string> = {
  缺少关键点: '查看详情',
  理解偏差: '继续练习',
  回看概念: '回看依据',
  重新练习: '继续练习',
  稍后回顾: '查看详情',
}

const TAG_STYLES: Record<TaskType, string> = {
  缺少关键点: 'bg-orange-100 text-orange-700 border border-orange-300',
  理解偏差: 'bg-red-100 text-red-700 border border-red-300',
  回看概念: 'bg-blue-100 text-blue-700 border border-blue-300',
  重新练习: 'bg-indigo-100 text-indigo-700 border border-indigo-300',
  稍后回顾: 'bg-emerald-100 text-emerald-700 border border-emerald-300',
}

const PRIORITY_STYLES: Record<Priority, string> = {
  基础排序提示: 'bg-orange-100 text-orange-700 border border-orange-300',
  普通显示: 'bg-gray-100 text-gray-600 border border-gray-300',
}

type FilterKey = 'all' | 'priority' | TaskType

const FILTER_TABS: { key: FilterKey; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'priority', label: '基础排序提示' },
  { key: '缺少关键点', label: '缺少关键点' },
  { key: '理解偏差', label: '理解偏差' },
  { key: '重新练习', label: '重新练习' },
  { key: '稍后回顾', label: '稍后回顾' },
]

const MAX_INITIAL_ITEMS = 5

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function WeaknessPage() {
  const params = useParams()
  const urlDocumentId = params.documentId ?? null
  const storedDocumentId = getCurrentDocumentFromStorage()?.id ?? null
  const documentId = urlDocumentId ?? storedDocumentId

  const [document, setDocument] = useState<DocumentDetailResponse | null>(null)
  const [docLoading, setDocLoading] = useState(!!urlDocumentId)
  const [docError, setDocError] = useState<string | null>(null)

  const [items, setItems] = useState<WeaknessItemResponse[]>([])
  const [units, setUnits] = useState<LearningUnitResponse[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // -- Fetch document metadata --
  useEffect(() => {
    if (!documentId) return
    let cancelled = false
    const id = documentId

    async function loadDocument() {
      setDocLoading(true)
      setDocError(null)
      try {
        const doc = await getDocumentById(id)
        if (!cancelled) {
          setDocument(doc)
          saveCurrentDocument({
            id: doc.id,
            title: doc.title,
            fileName: doc.fileName,
            totalPages: doc.pageCount,
            parsedPages: doc.pageCount,
            chunkCount: doc.chunkCount,
            status: doc.status === 'ready' ? 'ready' : 'processing',
          })
        }
      } catch (err) {
        if (!cancelled) setDocError(err instanceof Error ? err.message : '加载文档信息失败')
      } finally {
        if (!cancelled) setDocLoading(false)
      }
    }
    void loadDocument()
    return () => { cancelled = true }
  }, [documentId])

  useEffect(() => {
    if (!documentId) return
    let cancelled = false
    const id = documentId

    async function loadUnits() {
      try {
        const data = await getLearningUnits(id)
        if (!cancelled) setUnits(data.units)
      } catch {
        if (!cancelled) setUnits([])
      }
    }

    void loadUnits()
    return () => { cancelled = true }
  }, [documentId])

  // -- Fetch weakness items --
  useEffect(() => {
    if (!documentId) return
    let cancelled = false
    const id = documentId

    async function loadWeakness() {
      setLoading(true)
      setError(null)
      try {
        const data = await getWeaknessItems(id)
        if (!cancelled) setItems(data.items)
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : '加载未掌握点失败')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void loadWeakness()
    return () => { cancelled = true }
  }, [documentId])

  // -- Derive task view models --
  const currentItems = useMemo(
    () => (documentId ? items.filter((item) => item.documentId === documentId) : []),
    [items, documentId],
  )

  const unitNames = useMemo(() => {
    const map = new Map<string, string>()
    for (const unit of units) {
      map.set(unit.id, unit.title)
    }
    return map
  }, [units])

  const tasks: TaskView[] = useMemo(() => {
    return currentItems
      .map((item) => {
        const taskType = inferTaskType(item)
        const priority = inferPriority(item)
        const priorityScore = priority === '基础排序提示' ? 2 : 1
        return {
          item,
          taskType,
          priority,
          buttonLabel: BUTTON_LABELS[taskType],
          priorityScore,
        }
      })
      .sort((a, b) => b.priorityScore - a.priorityScore)
  }, [currentItems])

  // -- UI state --
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [activeFilter, setActiveFilter] = useState<FilterKey>('all')
  const [showAll, setShowAll] = useState(false)

  // -- Filter tasks --
  const filteredTasks = useMemo(() => {
    if (activeFilter === 'all') return tasks
    if (activeFilter === 'priority') return tasks.filter((t) => t.priority === '基础排序提示')
    return tasks.filter((t) => t.taskType === activeFilter)
  }, [tasks, activeFilter])

  // Derive effective selectedId: keep if still in filteredTasks, else fall back to first
  const effectiveSelectedId = useMemo(() => {
    if (filteredTasks.length === 0) return null
    if (selectedId && filteredTasks.some((t) => t.item.id === selectedId)) return selectedId
    return filteredTasks[0].item.id
  }, [filteredTasks, selectedId])

  // Derive selectedTask from filteredTasks
  const selectedTask = useMemo(() => {
    if (filteredTasks.length === 0) return null
    if (effectiveSelectedId) {
      const found = filteredTasks.find((t) => t.item.id === effectiveSelectedId)
      if (found) return found
    }
    return filteredTasks[0]
  }, [filteredTasks, effectiveSelectedId])

  const priorityTasks = filteredTasks.filter((t) => t.priority === '基础排序提示')
  const laterTasks = filteredTasks.filter((t) => t.priority !== '基础排序提示')
  const visibleTasks = showAll ? filteredTasks : filteredTasks.slice(0, MAX_INITIAL_ITEMS)
  const hasMore = filteredTasks.length > MAX_INITIAL_ITEMS && !showAll

  // -- Filter counts --
  const filterCounts = useMemo(() => {
    const counts: Record<FilterKey, number> = {
      all: tasks.length,
      priority: tasks.filter((t) => t.priority === '基础排序提示').length,
      缺少关键点: 0,
      理解偏差: 0,
      回看概念: 0,
      重新练习: 0,
      稍后回顾: 0,
    }
    for (const t of tasks) {
      counts[t.taskType]++
    }
    return counts
  }, [tasks])

  // -- Loading state --
  if (docLoading || (documentId && document !== null && document.id !== documentId)) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-gray-500">正在加载文档信息...</span>
      </div>
    )
  }

  // -- Error state --
  if (docError) {
    return (
      <div className="rounded-2xl border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{docError}</p>
        <Button asChild variant="secondary" className="mt-4">
          <Link to="/">返回资料中心</Link>
        </Button>
      </div>
    )
  }

  // -- No document context --
  if (!documentId) {
    return (
      <div className="space-y-6">
        <div className="mb-6">
          <h2 className="flex items-center gap-2 text-2xl font-bold text-gray-900">
            复习队列
            <Info className="h-5 w-5 cursor-help text-gray-400" />
          </h2>
          <p className="mt-2 text-sm text-gray-500">
            根据当前未掌握点的基础信息做基础字段排序，仅供 P1 复习入口使用。
          </p>
        </div>
        <section className="rounded-2xl border border-gray-200 bg-white p-8 text-center">
          <FileQuestion className="mx-auto h-10 w-10 text-gray-400" />
          <p className="mt-4 text-base font-semibold text-gray-900">缺少文档上下文</p>
          <p className="mt-2 text-sm text-gray-500">
            请先上传资料并从学习地图进入，以查看复习队列。
          </p>
          <div className="mt-5 flex justify-center gap-3">
            <Button asChild variant="secondary">
              <Link to="/">返回资料中心</Link>
            </Button>
          </div>
        </section>
      </div>
    )
  }

  // -- Loading items --
  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-gray-500">正在加载未掌握点...</span>
      </div>
    )
  }

  // -- Load error --
  if (error) {
    return (
      <div className="rounded-2xl border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{error}</p>
      </div>
    )
  }

  // -- Empty state --
  if (tasks.length === 0) {
    return (
      <div className="space-y-6">
        <div className="mb-6">
          <h2 className="flex items-center gap-2 text-2xl font-bold text-gray-900">
            复习队列
            <Info className="h-5 w-5 cursor-help text-gray-400" />
          </h2>
          <p className="mt-2 text-sm text-gray-500">
            根据当前未掌握点的基础信息做基础字段排序，仅供 P1 复习入口使用。
          </p>
        </div>
        <section className="rounded-2xl border border-gray-200 bg-white p-6 text-center">
          <p className="text-sm text-gray-500">
            暂无未掌握点。完成学习工作台练习后，这里会显示需要回顾的内容。
          </p>
        </section>
      </div>
    )
  }

  // -- Helper: render task card --
  function renderTaskCard(task: TaskView, index: number) {
    const isSelected = selectedTask?.item.id === task.item.id
    const unitName = unitNames.get(task.item.learningUnitId) ?? null
    const sourceInfo = formatSourceRefs(task.item.sourceRefs)

    return (
      <div
        key={task.item.id}
        role="button"
        tabIndex={0}
        onClick={() => setSelectedId(task.item.id)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            setSelectedId(task.item.id)
          }
        }}
        className={[
          'rounded-2xl bg-white p-4 relative cursor-pointer transition-all',
          'flex items-start gap-4',
          isSelected
            ? 'border-2 border-[var(--brand-blue)] shadow-[0_0_0_1px_var(--color-brand-blue),0_4px_12px_rgba(15,60,201,0.08)]'
            : 'border border-gray-200 hover:border-[var(--brand-border)] hover:shadow-md',
        ].join(' ')}
      >
        {/* Sequence number */}
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gray-100 text-base font-bold text-gray-700">
          {String(index + 1).padStart(2, '0')}
        </div>

        {/* Main content */}
        <div className="min-w-0 flex-1">
          {/* Tags */}
          <div className="mb-1.5 flex flex-wrap items-center gap-2">
            <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${TAG_STYLES[task.taskType]}`}>
              {task.taskType}
            </span>
          </div>

          {/* Title */}
          <h4 className="mb-2 text-base font-semibold text-gray-900">
            {task.item.concept || '未掌握内容'}
          </h4>

          {/* Source info grid */}
          <div className="mb-3 grid grid-cols-[70px_1fr] gap-y-1 text-sm">
            {unitName ? (
              <>
                <div className="text-gray-400">来源单元：</div>
                <div className="text-gray-500">{unitName}</div>
              </>
            ) : null}
            <div className="text-gray-400">来源位置：</div>
            <div className="text-gray-500">{sourceInfo}</div>
          </div>

          {/* Meta tags */}
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <span className="rounded-md bg-gray-100 px-2.5 py-1 text-xs text-gray-600 border border-gray-200">
              难度层级：待评估
            </span>
            <span className="rounded-md bg-gray-100 px-2.5 py-1 text-xs text-gray-600 border border-gray-200">
              错误类型：未分类
            </span>
          </div>

          {/* Recommended action */}
          {task.item.missingPoint && (
            <div className="flex items-center gap-2 rounded-lg border border-blue-100 bg-blue-50 px-3 py-2 text-sm text-gray-700">
              <Info className="h-4 w-4 shrink-0 text-[var(--brand-blue)]" />
              <span className="line-clamp-1">{task.item.missingPoint}</span>
            </div>
          )}
        </div>

        {/* Right side: priority + action */}
        <div className="flex w-[120px] shrink-0 flex-col items-end justify-between self-stretch">
          <div className="flex w-full flex-col items-end gap-1.5">
            <div className="flex items-center gap-1.5 text-xs">
              <span className="text-gray-400">排序提示：</span>
              <span className={`rounded px-2 py-0.5 font-medium ${PRIORITY_STYLES[task.priority]}`}>
                {task.priority}
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              // P1: just selects the task, action is in the right panel
              setSelectedId(task.item.id)
            }}
            className={[
              'mt-4 w-full rounded-lg py-2 text-sm font-semibold transition-colors',
              task.priority === '基础排序提示'
                ? 'bg-[var(--brand-blue)] text-white hover:bg-[var(--brand-blue-hover)]'
                : 'border border-[var(--brand-border)] bg-white text-[var(--brand-blue)] hover:bg-[var(--brand-blue-soft)]',
            ].join(' ')}
          >
            {task.buttonLabel}
          </button>
        </div>
      </div>
    )
  }

  // -- Main render --
  return (
    <div className="flex h-[calc(100vh-64px)]">
      {/* ================================================================
          Center: Task Queue
          ================================================================ */}
      <div className="flex-1 overflow-y-auto px-10 py-8">
        {/* Page header */}
        <div className="mb-6">
          <h2 className="flex items-center gap-2 text-[28px] font-bold text-gray-900">
            复习队列
            <Info className="h-5 w-5 cursor-help text-gray-400" />
          </h2>
          <p className="mt-2 text-sm text-gray-500">
            根据当前未掌握点的基础信息做基础字段排序，仅供 P1 复习入口使用。
          </p>
        </div>

        {/* Filters + sort */}
        <div className="mb-6 flex items-center justify-between">
          <div className="flex flex-wrap items-center gap-2">
            {FILTER_TABS.map((tab) => {
              const count = filterCounts[tab.key]
              if (count === 0 && tab.key !== 'all') return null
              const isActive = activeFilter === tab.key
              return (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setActiveFilter(tab.key)}
                  className={[
                    'flex items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-medium transition-colors',
                    isActive
                      ? 'bg-[var(--brand-blue)] text-white shadow-sm'
                      : 'bg-gray-100 text-gray-700 border border-transparent hover:bg-gray-200',
                  ].join(' ')}
                >
                  {tab.label}
                  <span
                    className={[
                      'rounded-full px-1.5 py-0.5 text-[11px] leading-none',
                      isActive
                        ? 'bg-white/20 text-white'
                        : 'bg-gray-200 text-gray-600',
                    ].join(' ')}
                  >
                    {count}
                  </span>
                </button>
              )
            })}
          </div>
          <div className="flex shrink-0 items-center gap-2 text-sm text-gray-500 whitespace-nowrap">
            <span>排序：</span>
            <button type="button" className="flex items-center gap-1 hover:text-gray-900">
              基础字段排序
              <ChevronDown className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Empty filter state */}
        {filteredTasks.length === 0 && (
          <div className="rounded-2xl border border-gray-200 bg-white p-8 text-center">
            <FileQuestion className="mx-auto h-10 w-10 text-gray-400" />
            <p className="mt-4 text-base font-semibold text-gray-900">当前筛选条件下暂无复习任务</p>
            <p className="mt-2 text-sm text-gray-500">可切换筛选条件查看其他任务</p>
          </div>
        )}

        {/* Priority group */}
        {priorityTasks.length > 0 && (
          <div className="mb-6">
            <h3 className="mb-3 flex items-center gap-2 text-base font-semibold text-gray-900">
              基础排序提示
            </h3>
            <div className="flex flex-col gap-3">
              {visibleTasks
                .filter((t) => t.priority === '基础排序提示')
                .map((task, i) => renderTaskCard(task, i))}
            </div>
          </div>
        )}

        {/* Later group */}
        {laterTasks.length > 0 && (
          <div className="mb-6 opacity-80">
            <h3 className="mb-3 flex items-center gap-2 text-base font-semibold text-gray-900">
              其余条目
            </h3>
            <div className="flex flex-col gap-3">
              {visibleTasks
                .filter((t) => t.priority !== '基础排序提示')
                .map((task, i) => renderTaskCard(task, priorityTasks.length + i))}
            </div>
          </div>
        )}

        {/* Show all toggle */}
        {hasMore && (
          <div className="mt-2 mb-10 flex justify-center">
            <button
              type="button"
              onClick={() => setShowAll(true)}
              className="flex items-center gap-1 text-sm font-medium text-[var(--brand-blue)] hover:text-[var(--brand-blue-hover)]"
            >
              查看全部 {filteredTasks.length} 项任务
              <ChevronDown className="h-[18px] w-[18px]" />
            </button>
          </div>
        )}
      </div>

      {/* ================================================================
          Right: Detail Panel
          ================================================================ */}
      <div className="w-[360px] shrink-0 border-l border-gray-200 bg-white flex flex-col overflow-y-auto">
        {/* Panel header */}
        <div className="border-b border-gray-100 px-6 pb-4 pt-6">
          <h3 className="text-lg font-semibold text-gray-900">当前选中任务</h3>
        </div>

        {selectedTask ? (
          <>
            <div className="flex flex-1 flex-col gap-6 p-6">
              {/* Task header */}
              <div>
                <div className="mb-3 flex items-center gap-3">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gray-100 text-sm font-bold text-gray-700">
                    {String(filteredTasks.indexOf(selectedTask) + 1).padStart(2, '0')}
                  </div>
                  <div className="flex gap-2">
                    <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${TAG_STYLES[selectedTask.taskType]}`}>
                      {selectedTask.taskType}
                    </span>
                  </div>
                </div>
                <h4 className="text-lg font-bold leading-snug text-gray-900">
                  {selectedTask.item.concept || '未掌握内容'}
                </h4>
              </div>

              {/* Why priority */}
              <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-sm">
                <h5 className="mb-2 text-sm font-semibold text-gray-900">处理提示</h5>
                <p className="mb-3 text-sm leading-relaxed text-gray-500">
                  {selectedTask.item.errorReason
                    ? `当前条目根据错误原因与未掌握点做基础提示：${selectedTask.item.errorReason}。这不是模型推荐。`
                    : '当前条目根据已有基础字段组合展示处理提示，不代表真实排序结果。'}
                </p>
                <ul className="flex flex-col gap-2">
                  {selectedTask.item.missingPoint && (
                    <li className="flex items-start gap-2 text-sm text-orange-700">
                      <Info className="mt-0.5 h-4 w-4 shrink-0" />
                      缺少关键点：{selectedTask.item.missingPoint}
                    </li>
                  )}
                  {selectedTask.item.errorReason && (
                    <li className="flex items-start gap-2 text-sm text-red-700">
                      <Info className="mt-0.5 h-4 w-4 shrink-0" />
                      存在需要回看的错误原因
                    </li>
                  )}
                  <li className="flex items-start gap-2 text-sm text-gray-500">
                    <Info className="mt-0.5 h-4 w-4 shrink-0 text-gray-400" />
                    属于前端标签：{selectedTask.taskType}
                  </li>
                </ul>
              </div>

              {/* Task info grid */}
              <div className="grid grid-cols-1 gap-y-4">
                <h5 className="text-sm font-semibold text-gray-900">任务信息</h5>
                {unitNames.get(selectedTask.item.learningUnitId) ? (
                  <InfoRow icon={<Folder className="h-4 w-4" />} label="所属单元">
                    {unitNames.get(selectedTask.item.learningUnitId)}
                  </InfoRow>
                ) : null}
                <InfoRow icon={<ScrollText className="h-4 w-4" />} label="来源位置">
                  {formatSourceRefs(selectedTask.item.sourceRefs)}
                </InfoRow>
                <InfoRow icon={<Info className="h-4 w-4" />} label="难度层级">
                  待评估
                </InfoRow>
                <InfoRow icon={<Info className="h-4 w-4" />} label="错误类型">
                  未分类
                </InfoRow>
                <InfoRow icon={<Info className="h-4 w-4" />} label="缺失点摘要">
                  {selectedTask.item.missingPoint || '暂未标注'}
                </InfoRow>
              </div>

              {/* Source excerpt */}
              {selectedTask.item.sourceRefs.length > 0 && (
                <div>
                  <h5 className="mb-2 text-sm font-semibold text-gray-900">原文依据</h5>
                  <div className="relative rounded-xl border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] p-4">
                    <p className="relative z-10 text-sm font-medium leading-relaxed text-gray-700">
                      {isTextCorrupted(selectedTask.item.sourceRefs[0].excerpt)
                        ? getCorruptedTextMessage()
                        : `"${selectedTask.item.sourceRefs[0].excerpt}"`}
                    </p>
                  </div>
                  <Link
                    to={`/weakness/detail/${selectedTask.item.id}`}
                    state={documentId ? { documentId } : undefined}
                    className="mt-2 inline-flex items-center gap-1 text-sm text-[var(--brand-blue)] hover:underline"
                  >
                    查看原文 (第 {selectedTask.item.sourceRefs[0].page} 页)
                  </Link>
                </div>
              )}

              {/* Next steps */}
              <div>
                <h5 className="mb-2 text-sm font-semibold text-gray-900">处理入口</h5>
                <ol className="ml-1 list-decimal space-y-1.5 pl-4 text-sm text-gray-500">
                  {selectedTask.item.missingPoint && (
                    <li>回顾"{selectedTask.item.missingPoint}"相关内容</li>
                  )}
                  {selectedTask.item.errorReason && (
                    <li>理解错误原因：{selectedTask.item.errorReason}</li>
                  )}
                  <li>返回本单元继续训练</li>
                </ol>
              </div>
            </div>

            {/* Action area */}
            <div className="sticky bottom-0 border-t border-gray-200 bg-white p-6">
              <Link
                to={`/weakness/detail/${selectedTask.item.id}`}
                state={documentId ? { documentId } : undefined}
                className="flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--brand-blue)] py-3 text-sm font-semibold text-white transition-colors hover:bg-[var(--brand-blue-hover)]"
              >
                {selectedTask.buttonLabel}
              </Link>
            </div>
          </>
        ) : (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
            <Info className="h-5 w-5 text-gray-300" />
            <p className="text-sm text-gray-400">
              {filteredTasks.length === 0
                ? '当前筛选条件下暂无任务'
                : '点击左侧任务查看详情'}
            </p>
          </div>
        )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Sub-components
// ---------------------------------------------------------------------------

function InfoRow({
  icon,
  label,
  children,
}: {
  icon: React.ReactNode
  label: string
  children: React.ReactNode
}) {
  return (
    <div>
      <div className="mb-1 text-xs font-medium text-gray-400">{label}</div>
      <div className="flex items-center gap-1.5 text-sm text-gray-900">
        <span className="text-gray-500">{icon}</span>
        {children}
      </div>
    </div>
  )
}
