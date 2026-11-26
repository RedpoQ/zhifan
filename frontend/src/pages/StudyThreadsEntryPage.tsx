import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowRight, BookOpen, Calendar, Plus } from 'lucide-react'

import { SourcePicker } from '@/components/study-thread/SourcePicker'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE } from '@/components/ui/typography'
import {
  createStudyThread,
  listStudyThreads,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
  subscribeStudyThreadsChanged,
  type StudyThreadSourceRef,
  type StudyThreadSummary,
} from '@/lib/clients/study-threads'
import { studyThreadPath } from '@/lib/routes'

function formatDue(iso: string | null): string | null {
  if (!iso) return null
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(
    date.getDate(),
  ).padStart(2, '0')}`
}

export function StudyThreadsEntryPage() {
  const [searchParams] = useSearchParams()
  const urlDocumentId = searchParams.get('documentId')?.trim() || ''
  return <StudyThreadsEntryView key={urlDocumentId || 'default'} urlDocumentId={urlDocumentId} />
}

function StudyThreadsEntryView({ urlDocumentId }: { urlDocumentId: string }) {
  const navigate = useNavigate()

  const [problemStatement, setProblemStatement] = useState('')
  const [title, setTitle] = useState('')
  const [preselectedDocumentId, setPreselectedDocumentId] = useState(urlDocumentId)
  const [showSourcePicker, setShowSourcePicker] = useState(Boolean(urlDocumentId))
  const [sourceRef, setSourceRef] = useState<StudyThreadSourceRef | null>(null)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)

  const [threads, setThreads] = useState<StudyThreadSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reloadTick, setReloadTick] = useState(0)

  const handleRefresh = useCallback(() => {
    setLoading(true)
    setLoadError(null)
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    return subscribeStudyThreadsChanged(() => {
      setReloadTick((t) => t + 1)
    })
  }, [])

  useEffect(() => {
    let cancelled = false
    listStudyThreads({ limit: 30 })
      .then((res) => {
        if (cancelled) return
        setThreads(res.threads)
        setLoadError(null)
        setLoading(false)
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setLoadError(reason instanceof Error ? reason.message : '读取学习线程失败')
        setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [reloadTick])

  async function handleCreate(event: React.FormEvent) {
    event.preventDefault()
    if (!problemStatement.trim() || creating) return
    setCreating(true)
    setCreateError(null)
    try {
      const res = await createStudyThread({
        idempotencyKey: nextIdempotencyKey('create-thread'),
        problemStatement: problemStatement.trim(),
        ...(title.trim() ? { title: title.trim() } : {}),
        ...(sourceRef ? { sourceRef } : {}),
      })
      notifyStudyThreadsChanged()
      navigate(studyThreadPath(res.bundle.thread.id))
    } catch (reason: unknown) {
      setCreateError(reason instanceof Error ? reason.message : '创建学习线程失败，请重试')
    } finally {
      setCreating(false)
    }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-4 sm:p-6">
      <PageHeader
        title="正在做的事 · 学习线程"
        description="从眼前要解决的问题出发，把参考资料、你的草稿、教练讨论和课后练习放在同一处持续推进。"
      />

      <section className={`${SURFACE_SECTION} p-5 sm:p-6`} aria-label="开始新学习线程">
        <form onSubmit={handleCreate} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="new-thread-problem" className="block text-sm font-medium text-[var(--ink)]">
              我现在卡在哪件事 / 这轮想解决什么问题？
            </label>
            <textarea
              id="new-thread-problem"
              rows={3}
              required
              value={problemStatement}
              onChange={(event) => setProblemStatement(event.target.value)}
              placeholder="例如：周五实验报告要向同事讲清楚图 2 的相关性结论和它的证据边界…"
              className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-3 text-sm text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            />
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
            <div className="space-y-1.5">
              <label htmlFor="new-thread-title" className="block text-xs font-medium text-[var(--secondary)]">
                简短标题（可选，留空会自动从问题提取）
              </label>
              <input
                id="new-thread-title"
                type="text"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="例如：周五实验报告汇报"
                className="h-10 w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 text-sm text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              />
            </div>

            <div className="space-y-1.5">
              <span className="block text-xs font-medium text-[var(--secondary)]">参考资料（可选）</span>
              <Button
                type="button"
                variant="secondary"
                aria-expanded={showSourcePicker}
                className="h-10 w-full justify-center whitespace-nowrap sm:w-auto"
                onClick={() => setShowSourcePicker((prev) => !prev)}
              >
                <BookOpen className="h-4 w-4 shrink-0 text-[var(--secondary)]" aria-hidden="true" />
                <span>
                  {sourceRef
                    ? '已关联参考资料（点击修改）'
                    : preselectedDocumentId
                      ? '已预选资料（请选择学习单元）'
                      : '选择参考资料'}
                </span>
              </Button>
            </div>
          </div>

          {showSourcePicker && (
            <SourcePicker
              key={sourceRef?.documentId ?? (preselectedDocumentId || 'none')}
              initialSource={
                sourceRef ??
                (preselectedDocumentId ? { documentId: preselectedDocumentId, learningUnitId: '' } : null)
              }
              submitLabel="使用该资料位置"
              onConfirm={(next) => {
                setSourceRef(next)
                if (!next) setPreselectedDocumentId('')
                setShowSourcePicker(false)
              }}
              onCancel={() => setShowSourcePicker(false)}
            />
          )}

          {createError && (
            <p role="alert" className="text-xs text-[var(--error-text)]">
              {createError}
            </p>
          )}

          {(() => {
            const problemEmpty = !problemStatement.trim()
            return (
              <div className="flex flex-col gap-2.5 pt-1 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
                <span
                  id="new-thread-submit-hint"
                  data-testid={problemEmpty ? 'new-thread-empty-hint' : undefined}
                  className="text-xs leading-relaxed text-[var(--muted)]"
                >
                  {problemEmpty
                    ? '请先在上方填写想解决的问题后再开始；创建后会自动建立专属作品草稿与教练对话，不覆盖已有笔记。'
                    : '会自动创建专属作品草稿笔记与教练对话，不覆盖已有笔记。'}
                </span>
                <Button
                  type="submit"
                  variant="primary"
                  disabled={creating || problemEmpty}
                  aria-describedby="new-thread-submit-hint"
                  className="w-full shrink-0 whitespace-nowrap sm:w-auto"
                >
                  <Plus className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{creating ? '创建中…' : '开始这个学习线程'}</span>
                </Button>
              </div>
            )
          })()}
        </form>
      </section>

      <section className={`${SURFACE_SECTION} space-y-4 p-5 sm:p-6`} aria-label="最近的学习线程">
        <div className="flex items-center justify-between gap-2">
          <h2 className={CARD_TITLE}>进行中的学习线程</h2>
        </div>

        {loading ? (
          <p className="text-sm text-[var(--muted)]">正在读取学习线程…</p>
        ) : loadError ? (
          <div className="space-y-2.5 rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-3.5 text-sm">
            <p role="alert" className="text-[var(--error-text)]">
              {loadError}
            </p>
            <p className="text-xs text-[var(--secondary)]">
              若在浏览器单独预览前端，请先确认本地后端服务已启动，或前往设置检查连接与运行日志。
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Button type="button" variant="secondary" onClick={handleRefresh}>
                重试
              </Button>
              <Button asChild variant="link">
                <Link to="/settings?tab=settings-service">检查服务状态</Link>
              </Button>
            </div>
          </div>
        ) : threads.length === 0 ? (
          <p className="text-sm text-[var(--secondary)]">
            还没有创建过学习线程。在上方写下你当前最想搞定的一件事即可开始。
          </p>
        ) : (
          <ul className="space-y-2.5">
            {threads.map((item) => {
              const due = formatDue(item.schedule?.dueAt ?? null)
              return (
                <li key={item.id}>
                  <Link
                    to={studyThreadPath(item.id)}
                    className={`${SURFACE_BLOCK} flex flex-wrap items-center justify-between gap-3 p-3.5 transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]`}
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <p className="truncate font-medium text-[var(--ink)]">
                        {item.title || item.problemStatement}
                      </p>
                      <p className="line-clamp-1 text-xs text-[var(--secondary)]">
                        {item.checkpointSummary
                          ? `上次进展：${item.checkpointSummary}`
                          : item.problemStatement}
                        {item.nextAction ? ` · 下一步：${item.nextAction}` : ''}
                      </p>
                    </div>
                    <div className="flex items-center gap-3 text-xs text-[var(--muted)]">
                      {due && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-[var(--surface-soft)] px-2.5 py-0.5 text-[var(--secondary)]">
                          <Calendar className="h-3 w-3" />
                          {due}
                        </span>
                      )}
                      <ArrowRight className="h-4 w-4 text-[var(--primary)]" />
                    </div>
                  </Link>
                </li>
              )
            })}
          </ul>
        )}
      </section>
    </div>
  )
}
