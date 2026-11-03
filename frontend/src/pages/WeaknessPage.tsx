import { useEffect, useMemo, useState } from 'react'
import { BookOpen, CheckCircle2, FileQuestion, Info, Loader2, Play, RefreshCcw } from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { getReviewTasks, startReviewTask } from '@/lib/api'
import { saveCurrentLearningUnit } from '@/lib/document-session'
import type { ReviewTaskResponse, ReviewTaskStatus } from '@/lib/api-types'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { useDocument } from '@/lib/use-document'
import { formatLearningUnitTitle, formatSourceRefs } from '@/lib/utils'

const STATUS_LABELS: Record<ReviewTaskStatus, string> = {
  pending: '待开始',
  in_progress: '复习中',
  awaiting_validation: '等待再次验证',
  validated: '本轮验证通过',
}

const STATUS_STYLES: Record<ReviewTaskStatus, string> = {
  pending: 'border-blue-200 bg-blue-50 text-blue-700',
  in_progress: 'border-amber-200 bg-amber-50 text-amber-700',
  awaiting_validation: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  validated: 'border-teal-200 bg-teal-50 text-teal-700',
}

function actionLabel(task: ReviewTaskResponse) {
  if (task.status === 'pending') return '开始复习'
  if (task.status === 'in_progress') return '继续复习'
  if (task.status === 'awaiting_validation') return '开始验证'
  return '本轮验证通过'
}

export function WeaknessPage() {
  const params = useParams()
  const navigate = useNavigate()
  // Same identity rule as the other document pages: the URL wins, the shared
  // context is the fallback, and the context subscribes to session writes.
  const fallbackDocumentId = useCurrentDocumentId()
  const documentId = params.documentId ?? fallbackDocumentId ?? null

  const [tasks, setTasks] = useState<ReviewTaskResponse[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [tasksLoading, setTasksLoading] = useState(Boolean(documentId))
  const [tasksError, setTasksError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [startingId, setStartingId] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  // The queue needs the document title; the read itself is owned by useDocument.
  const documentRead = useDocument(documentId, { fallbackErrorMessage: '加载复习队列失败' })
  const document = documentRead.document

  useEffect(() => {
    if (!documentId) return
    let cancelled = false
    const id = documentId

    async function loadQueue() {
      setTasksLoading(true)
      setTasksError(null)
      try {
        const response = await getReviewTasks(id)
        if (cancelled) return
        setTasks(response.tasks)
        setSelectedId((current) =>
          current && response.tasks.some((task) => task.id === current)
            ? current
            : response.tasks[0]?.id ?? null,
        )
      } catch (loadError) {
        if (!cancelled) {
          setTasksError(loadError instanceof Error ? loadError.message : '加载复习队列失败')
        }
      } finally {
        if (!cancelled) setTasksLoading(false)
      }
    }

    void loadQueue()
    return () => {
      cancelled = true
    }
  }, [documentId, reloadKey])

  const loading = documentRead.loading || tasksLoading
  const error = documentRead.error ?? tasksError

  const selectedTask = useMemo(
    () => tasks.find((task) => task.id === selectedId) ?? tasks[0] ?? null,
    [selectedId, tasks],
  )

  function openReview(task: ReviewTaskResponse) {
    saveCurrentLearningUnit(task.documentId, task.learningUnitId)
    navigate(`/study/${task.documentId}?reviewTaskId=${encodeURIComponent(task.id)}`, {
      state: { unitId: task.learningUnitId },
    })
  }

  function openValidation(task: ReviewTaskResponse) {
    saveCurrentLearningUnit(task.documentId, task.learningUnitId)
    navigate(`/study/${task.documentId}?reviewTaskId=${encodeURIComponent(task.id)}&mode=validation`)
  }

  async function handlePrimaryAction(task: ReviewTaskResponse) {
    if (task.status === 'validated' || startingId) return
    if (task.status === 'awaiting_validation') {
      openValidation(task)
      return
    }
    setActionError(null)
    setStartingId(task.id)
    try {
      const current = task.status === 'pending' ? await startReviewTask(task.id) : task
      setTasks((items) => items.map((item) => (item.id === current.id ? current : item)))
      openReview(current)
    } catch (actionFailure) {
      setActionError(
        actionFailure instanceof Error ? actionFailure.message : '开始复习失败',
      )
    } finally {
      setStartingId(null)
    }
  }

  if (!documentId) {
    return (
      <QueueMessage
        title="缺少资料上下文"
        description="请先从资料中心上传资料，再进入复习队列。"
      />
    )
  }

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-gray-500">
        <Loader2 className="mr-3 h-5 w-5 animate-spin" />
        正在从本地数据库恢复复习任务...
      </div>
    )
  }

  if (error) {
    return (
      <QueueMessage title="复习队列暂时不可用" description={error}>
        <Button type="button" variant="secondary" onClick={() => { setReloadKey((value) => value + 1); documentRead.refresh() }}>
          <RefreshCcw className="mr-2 h-4 w-4" />
          重试
        </Button>
      </QueueMessage>
    )
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-sm font-medium text-[var(--primary)]">复习队列</p>
          <h1 className="mt-1 text-2xl font-semibold text-gray-900">
            {document?.title ?? '当前资料'} · 可执行复习任务
          </h1>
          <p className="mt-2 text-sm text-gray-500">
            回看动作完成后只会进入等待再次验证，不会直接标记为已掌握。
          </p>
        </div>
        <Button asChild variant="secondary">
          <Link to={`/analysis/${documentId}`}>返回学习地图</Link>
        </Button>
      </header>

      {actionError ? (
        <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {actionError}
        </div>
      ) : null}

      {tasks.length === 0 ? (
        <QueueMessage
          title="暂无复习任务"
          description="完成训练并产生未掌握点后，这里会自动创建对应的回看任务。"
        />
      ) : (
        <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_360px]">
          <section className="space-y-3" aria-label="复习任务列表">
            {tasks.map((task) => (
              <article
                key={task.id}
                className={`rounded-2xl border bg-white p-5 shadow-sm ${
                  selectedTask?.id === task.id ? 'border-blue-500 ring-1 ring-blue-100' : 'border-gray-200'
                }`}
                onClick={() => setSelectedId(task.id)}
              >
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`rounded-full border px-2.5 py-1 text-xs font-semibold ${STATUS_STYLES[task.status]}`}>
                        {STATUS_LABELS[task.status]}
                      </span>
                      <span className="rounded-full border border-gray-200 bg-gray-50 px-2.5 py-1 text-xs text-gray-600">
                        动作：回看学习单元
                      </span>
                    </div>
                    <h2 className="mt-3 text-lg font-semibold text-gray-900">
                      {task.concept || task.questionStem || '需要回看的内容'}
                    </h2>
                    <p className="mt-2 text-sm text-gray-600">
                      为什么复习：{task.missingPoint || task.errorReason || '本题存在未掌握记录'}
                    </p>
                    <p className="mt-2 text-sm text-gray-500">
                      关联学习单元：{formatLearningUnitTitle(task.learningUnitTitle)}
                    </p>
                  </div>

                  <Button
                    type="button"
                    disabled={task.status === 'validated' || startingId === task.id}
                    onClick={(event) => {
                      event.stopPropagation()
                      void handlePrimaryAction(task)
                    }}
                  >
                    {task.status === 'pending' ? <Play className="mr-2 h-4 w-4" /> : <BookOpen className="mr-2 h-4 w-4" />}
                    {startingId === task.id ? '正在开始...' : actionLabel(task)}
                  </Button>
                </div>

                {task.status === 'awaiting_validation' ? (
                  <div className="mt-4 flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">
                    <CheckCircle2 className="h-4 w-4" />
                    需要重新回答相关问题，以确认本轮复习效果
                  </div>
                ) : null}

                {task.status === 'validated' ? (
                  <div className="mt-4 rounded-xl border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-700">
                    <p className="font-medium">本轮验证通过</p>
                    <p className="mt-1">验证时间：{task.validatedAt ? new Date(task.validatedAt).toLocaleString('zh-CN') : '已记录'}</p>
                    <p className="mt-1 text-xs">仅代表本轮验证结果，不等于永久掌握。</p>
                  </div>
                ) : null}

                {task.status === 'pending' && task.validationResult && task.validationResult !== 'correct' ? (
                  <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-700">
                    <p>上轮验证未通过，仍需复习；可重新开始下一轮回看。</p>
                    <p className="mt-1 text-xs">
                      已记录 {task.validationCount} 次验证
                      {task.validatedAt ? ` · 最近验证：${new Date(task.validatedAt).toLocaleString('zh-CN')}` : ''}
                    </p>
                  </div>
                ) : null}

                {task.status === 'pending' && task.validationResult === 'correct' ? (
                  <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-700">
                    <p>最近一轮验证曾通过，但此后出现新的错误；当前仍需复习。</p>
                    <p className="mt-1 text-xs">
                      已记录 {task.validationCount} 次验证
                      {task.validatedAt ? ` · 上次通过：${new Date(task.validatedAt).toLocaleString('zh-CN')}` : ''}
                    </p>
                  </div>
                ) : null}
              </article>
            ))}
          </section>

          {selectedTask ? (
            <aside className="h-fit rounded-2xl border border-gray-200 bg-white p-5 shadow-sm">
              <h2 className="font-semibold text-gray-900">任务详情</h2>
              <dl className="mt-4 space-y-4 text-sm">
                <Detail label="复习什么" value={selectedTask.concept || selectedTask.questionStem} />
                <Detail label="为什么复习" value={selectedTask.errorReason || selectedTask.missingPoint} />
                <Detail label="执行动作" value="回看对应学习单元" />
                <Detail label="当前状态" value={STATUS_LABELS[selectedTask.status]} />
                <Detail label="关联学习单元" value={formatLearningUnitTitle(selectedTask.learningUnitTitle)} />
                <Detail label="原文位置" value={formatSourceRefs(selectedTask.sourceRefs)} />
              </dl>
              <Link
                className="mt-5 inline-flex text-sm font-medium text-blue-700 hover:underline"
                to={`/weakness/detail/${selectedTask.weaknessItemId}`}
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
      <dt className="text-xs font-medium text-gray-400">{label}</dt>
      <dd className="mt-1 leading-6 text-gray-700">{value || '暂无记录'}</dd>
    </div>
  )
}

function QueueMessage({
  title,
  description,
  children,
}: {
  title: string
  description: string
  children?: React.ReactNode
}) {
  return (
    <section className="rounded-2xl border border-gray-200 bg-white p-8 text-center">
      <FileQuestion className="mx-auto h-10 w-10 text-gray-400" />
      <h1 className="mt-4 text-lg font-semibold text-gray-900">{title}</h1>
      <p className="mt-2 text-sm text-gray-500">{description}</p>
      {children ? <div className="mt-5">{children}</div> : null}
      {!children ? (
        <div className="mt-5 flex justify-center">
          <Button asChild variant="secondary">
            <Link to="/">返回资料中心</Link>
          </Button>
        </div>
      ) : null}
      <Info className="sr-only" />
    </section>
  )
}
