import { useEffect, useMemo, useState } from 'react'
import { ChevronDown, FileQuestion, Folder, Info, Loader2, ScrollText } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { getDocumentById, getWeaknessItems } from '@/lib/api'
import { getCurrentDocumentFromStorage } from '@/lib/document-session'
import type { DocumentDetailResponse, WeaknessItemResponse } from '@/lib/api-types'

// ---------------------------------------------------------------------------
// Task type inference from existing WeaknessItemResponse fields
// ---------------------------------------------------------------------------

type TaskType = '补前置' | '纠正误区' | '重学概念' | '重新练习' | '间隔复习'
type Priority = '高' | '中' | '低'

type TaskView = {
  item: WeaknessItemResponse
  taskType: TaskType
  priority: Priority
  buttonLabel: string
  priorityScore: number
}

function inferTaskType(item: WeaknessItemResponse): TaskType {
  if (item.reviewStatus !== 'pending') return '间隔复习'
  if (item.errorReason && item.missingPoint) return '补前置'
  if (item.errorReason) return '纠正误区'
  if (item.missingPoint) return '重学概念'
  return '重新练习'
}

function inferPriority(item: WeaknessItemResponse): Priority {
  if (item.reviewStatus !== 'pending') return '低'
  if (item.errorReason && item.missingPoint) return '高'
  if (item.errorReason) return '高'
  if (item.missingPoint) return '中'
  return '中'
}

const BUTTON_LABELS: Record<TaskType, string> = {
  补前置: '开始补前置',
  纠正误区: '重新练习',
  重学概念: '开始学习',
  重新练习: '继续练习',
  间隔复习: '安排复习',
}

const TAG_STYLES: Record<TaskType, string> = {
  补前置: 'bg-orange-100 text-orange-700 border border-orange-300',
  纠正误区: 'bg-red-100 text-red-700 border border-red-300',
  重学概念: 'bg-blue-100 text-blue-700 border border-blue-300',
  重新练习: 'bg-indigo-100 text-indigo-700 border border-indigo-300',
  间隔复习: 'bg-emerald-100 text-emerald-700 border border-emerald-300',
}

const PRIORITY_STYLES: Record<Priority, string> = {
  高: 'bg-red-100 text-red-700 border border-red-300',
  中: 'bg-gray-100 text-gray-600 border border-gray-300',
  低: 'bg-emerald-100 text-emerald-700 border border-emerald-300',
}

type FilterKey = 'all' | 'priority' | TaskType

const FILTER_TABS: { key: FilterKey; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'priority', label: '优先处理' },
  { key: '补前置', label: '补前置' },
  { key: '纠正误区', label: '纠正误区' },
  { key: '重新练习', label: '重新练习' },
  { key: '间隔复习', label: '间隔复习' },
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
        if (!cancelled) setDocument(doc)
      } catch (err) {
        if (!cancelled) setDocError(err instanceof Error ? err.message : '加载文档信息失败')
      } finally {
        if (!cancelled) setDocLoading(false)
      }
    }
    void loadDocument()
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
    let idx = 1
    for (const item of currentItems) {
      if (!map.has(item.learningUnitId)) {
        map.set(item.learningUnitId, `单元 ${idx}`)
        idx++
      }
    }
    return map
  }, [currentItems])

  const tasks: TaskView[] = useMemo(() => {
    return currentItems
      .map((item) => {
        const taskType = inferTaskType(item)
        const priority = inferPriority(item)
        const priorityScore = priority === '高' ? 3 : priority === '中' ? 2 : 1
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

  // Derive selectedTask: prefer user selection, fall back to first task
  const selectedTask = useMemo(() => {
    if (tasks.length === 0) return null
    if (selectedId) {
      const found = tasks.find((t) => t.item.id === selectedId)
      if (found) return found
    }
    return tasks[0]
  }, [tasks, selectedId])

  // -- Filter tasks --
  const filteredTasks = useMemo(() => {
    if (activeFilter === 'all') return tasks
    if (activeFilter === 'priority') return tasks.filter((t) => t.priority === '高')
    return tasks.filter((t) => t.taskType === activeFilter)
  }, [tasks, activeFilter])

  const priorityTasks = filteredTasks.filter((t) => t.priority === '高')
  const laterTasks = filteredTasks.filter((t) => t.priority !== '高')
  const visibleTasks = showAll ? filteredTasks : filteredTasks.slice(0, MAX_INITIAL_ITEMS)
  const hasMore = filteredTasks.length > MAX_INITIAL_ITEMS && !showAll

  // -- Filter counts --
  const filterCounts = useMemo(() => {
    const counts: Record<FilterKey, number> = {
      all: tasks.length,
      priority: tasks.filter((t) => t.priority === '高').length,
      补前置: 0,
      纠正误区: 0,
      重学概念: 0,
      重新练习: 0,
      间隔复习: 0,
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
          <Link to="/">返回资料库</Link>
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
            根据难度、前置条件和遗忘规律，为你安排最值得处理的学习任务。
          </p>
        </div>
        <section className="rounded-2xl border border-gray-200 bg-white p-8 text-center">
          <FileQuestion className="mx-auto h-10 w-10 text-gray-400" />
          <p className="mt-4 text-base font-semibold text-gray-900">缺少文档上下文</p>
          <p className="mt-2 text-sm text-gray-500">
            请先上传资料或从学习地图进入，以查看复习队列。
          </p>
          <div className="mt-5 flex justify-center gap-3">
            <Button asChild variant="secondary">
              <Link to="/">返回资料库</Link>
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
            根据难度、前置条件和遗忘规律，为你安排最值得处理的学习任务。
          </p>
        </div>
        <section className="rounded-2xl border border-gray-200 bg-white p-6 text-center">
          <p className="text-sm text-gray-500">
            暂无未掌握点。完成检查题后，答错的内容会自动记录在这里。
          </p>
        </section>
      </div>
    )
  }

  // -- Helper: render task card --
  function renderTaskCard(task: TaskView, index: number) {
    const isSelected = selectedTask?.item.id === task.item.id
    const unitName = unitNames.get(task.item.learningUnitId) ?? '未知单元'
    const sourceInfo = task.item.sourceRefs.length > 0
      ? `第 ${task.item.sourceRefs[0].page} 页 / ${task.item.sourceRefs[0].chunkId}`
      : '暂无来源'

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
            {task.priority === '高' && task.taskType === '补前置' && (
              <span className="rounded-full bg-orange-100 px-2.5 py-0.5 text-xs font-semibold text-orange-700 border border-orange-300">
                阻塞后续
              </span>
            )}
          </div>

          {/* Title */}
          <h4 className="mb-2 text-base font-semibold text-gray-900">
            {task.item.concept || '未掌握内容'}
          </h4>

          {/* Source info grid */}
          <div className="mb-3 grid grid-cols-[70px_1fr] gap-y-1 text-sm">
            <div className="text-gray-400">来源单元：</div>
            <div className="text-gray-500">{unitName}</div>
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
              <span className="text-gray-400">优先级：</span>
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
              task.priority === '高'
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
            根据难度、前置条件和遗忘规律，为你安排最值得处理的学习任务。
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
              推荐优先
              <ChevronDown className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Priority group */}
        {priorityTasks.length > 0 && (
          <div className="mb-6">
            <h3 className="mb-3 flex items-center gap-2 text-base font-semibold text-gray-900">
              优先处理
            </h3>
            <div className="flex flex-col gap-3">
              {visibleTasks
                .filter((t) => t.priority === '高')
                .map((task, i) => renderTaskCard(task, i))}
            </div>
          </div>
        )}

        {/* Later group */}
        {laterTasks.length > 0 && (
          <div className="mb-6 opacity-80">
            <h3 className="mb-3 flex items-center gap-2 text-base font-semibold text-gray-900">
              稍后复习
            </h3>
            <div className="flex flex-col gap-3">
              {visibleTasks
                .filter((t) => t.priority !== '高')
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
                    {String(tasks.indexOf(selectedTask) + 1).padStart(2, '0')}
                  </div>
                  <div className="flex gap-2">
                    <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${TAG_STYLES[selectedTask.taskType]}`}>
                      {selectedTask.taskType}
                    </span>
                    {selectedTask.priority === '高' && selectedTask.taskType === '补前置' && (
                      <span className="rounded-full bg-orange-100 px-2 py-0.5 text-[11px] font-semibold text-orange-700 border border-orange-300">
                        阻塞后续
                      </span>
                    )}
                  </div>
                </div>
                <h4 className="text-lg font-bold leading-snug text-gray-900">
                  {selectedTask.item.concept || '未掌握内容'}
                </h4>
              </div>

              {/* Why priority */}
              <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-sm">
                <h5 className="mb-2 text-sm font-semibold text-gray-900">推荐原因</h5>
                <p className="mb-3 text-sm leading-relaxed text-gray-500">
                  {selectedTask.item.errorReason
                    ? `该任务的错误原因是：${selectedTask.item.errorReason}。如果不处理，可能影响后续学习。`
                    : '该任务需要复习以巩固理解。'}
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
                      答题存在误区
                    </li>
                  )}
                  <li className="flex items-start gap-2 text-sm text-gray-500">
                    <Info className="mt-0.5 h-4 w-4 shrink-0 text-gray-400" />
                    属于{selectedTask.taskType}类型任务
                  </li>
                </ul>
              </div>

              {/* Task info grid */}
              <div className="grid grid-cols-1 gap-y-4">
                <h5 className="text-sm font-semibold text-gray-900">任务信息</h5>
                <InfoRow icon={<Folder className="h-4 w-4" />} label="所属单元">
                  {unitNames.get(selectedTask.item.learningUnitId) ?? '未知单元'}
                </InfoRow>
                <InfoRow icon={<ScrollText className="h-4 w-4" />} label="来源位置">
                  {selectedTask.item.sourceRefs.length > 0
                    ? `第 ${selectedTask.item.sourceRefs[0].page} 页 / ${selectedTask.item.sourceRefs[0].chunkId}`
                    : '暂无来源'}
                </InfoRow>
                <InfoRow icon={<Info className="h-4 w-4" />} label="难度层级">
                  待评估
                </InfoRow>
                <InfoRow icon={<Info className="h-4 w-4" />} label="错误类型">
                  未分类
                </InfoRow>
                <InfoRow icon={<Info className="h-4 w-4" />} label="缺失的前置知识">
                  {selectedTask.item.missingPoint || '暂未标注'}
                </InfoRow>
              </div>

              {/* Source excerpt */}
              {selectedTask.item.sourceRefs.length > 0 && (
                <div>
                  <h5 className="mb-2 text-sm font-semibold text-gray-900">原文依据</h5>
                  <div className="relative rounded-xl border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] p-4">
                    <p className="relative z-10 text-sm font-medium leading-relaxed text-gray-700">
                      "{selectedTask.item.sourceRefs[0].excerpt}"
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
                <h5 className="mb-2 text-sm font-semibold text-gray-900">下一步动作</h5>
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
          <div className="flex flex-1 items-center justify-center p-6">
            <p className="text-sm text-gray-400">点击左侧任务查看详情</p>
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
