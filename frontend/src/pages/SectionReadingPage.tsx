import { readingStatusLabel } from '@/lib/reading-status-labels'
import { useCallback, useEffect, useState } from 'react'
import { Link, Navigate, useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft, BookOpen } from 'lucide-react'

import {
  LearnHereAction,
  ReadingBlocks,
  ReadingErrorAlert,
  ReadingSkeleton,
  ReadingSourcePanel,
  ReadingUnlocatableAlert,
} from '@/components/reading'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { getDocumentSectionReading } from '@/lib/api'
import type { SectionReadingResponse } from '@/lib/api-types'
import { learnHereFromSection } from '@/lib/study-thread/learn-here'

/**
 * 资料自己那一段的正文：`/read/:documentId?section=<锚点>`（Issue #387）。
 *
 * 这是「导入后还没组织教学」时的阅读落点：身份是资料结构与它的区间锚点，不是
 * 学习单元——读取不创建单元、线程或题目，也不调用模型。锚点由大纲显示（所有者是
 * 后端 `teaching_organization` 的 sections），页面只负责按它取正文，不重算章节。
 *
 * 学习单元阅读仍是 `ReadingPage`（`/read/:documentId/:unitId`），两条路径各自独立：
 * 旧链接、历史定位与「在工作区阅读」都不经过这里。
 *
 * 「在此处学习」（#1185）是这个页面上唯一的写入动作：用户点了才组织当前资料一次，
 * 再从组织结果里找回这一章的单元，落到它的学习线程。打开、滚动、切章节都不写库。
 */
export function SectionReadingPage() {
  const { documentId } = useParams()
  const [params] = useSearchParams()
  const sectionKey = params.get('section')

  const [loaded, setReading] = useState<SectionReadingResponse | null>(null)
  const reading =
    loaded?.documentId === documentId && loaded?.sectionKey === sectionKey ? loaded : null

  const [failure, setError] = useState<{
    documentId: string
    sectionKey: string
    message: string
  } | null>(null)
  const error =
    failure && failure.documentId === documentId && failure.sectionKey === sectionKey
      ? failure.message
      : ''

  const fetchReading = useCallback(() => {
    let cancelled = false
    if (documentId && sectionKey) {
      getDocumentSectionReading(documentId, sectionKey)
        .then((data) => {
          if (!cancelled) {
            setReading(data)
            setError(null)
          }
        })
        .catch((reason: unknown) => {
          if (!cancelled) {
            setReading(null)
            setError({
              documentId,
              sectionKey,
              message: reason instanceof Error ? reason.message : '读取失败',
            })
          }
        })
    }
    return () => {
      cancelled = true
    }
  }, [documentId, sectionKey])

  useEffect(() => fetchReading(), [fetchReading])

  // 没有锚点就是旧链接：资料级入口是学习地图，不在这里显示空正文。
  if (!documentId || !sectionKey) {
    return <Navigate to={documentId ? `/analysis/${encodeURIComponent(documentId)}` : '/analysis'} replace />
  }

  return (
    <section
      className="@container mx-auto max-w-6xl space-y-6 p-4 text-[var(--ink)] sm:p-6"
      data-testid="section-reading"
    >
      <header className="min-w-0 space-y-4">
        <nav
          aria-label="资料结构阅读导航"
          className="flex flex-wrap items-center gap-2 border-b border-[var(--border)] pb-4"
        >
          <Button variant="ghost" asChild className="gap-1.5 text-[var(--secondary)] hover:text-[var(--ink)]">
            <Link to={`/analysis/${documentId}`}>
              <ArrowLeft className="h-4 w-4" />
              返回学习地图
            </Link>
          </Button>
          <Button variant="ghost" asChild className="gap-1.5 text-[var(--secondary)] hover:text-[var(--ink)]">
            <Link to={`/history/${documentId}`}>
              <BookOpen className="h-4 w-4" />
              资料学习历史
            </Link>
          </Button>
          {reading && reading.status !== 'UNLOCATABLE' && (
            <span className="ms-auto">
              <LearnHereAction
                busyLabel="正在组织教学…"
                onActivate={(signal) => learnHereFromSection({ documentId, sectionKey }, signal)}
              />
            </span>
          )}
        </nav>

        <div className="min-w-0 space-y-1">
          <h1 className="break-words break-all [overflow-wrap:anywhere] text-3xl font-semibold tracking-tight text-[var(--ink)]">
            {reading?.documentTitle ?? '资料阅读'}
          </h1>
          {reading && (
            <div className="flex flex-wrap items-center gap-3 pt-1">
              <h2 className="break-words break-all [overflow-wrap:anywhere] text-xl font-semibold text-[var(--ink)]">
                {reading.sectionTitle}
              </h2>
              <Badge variant="outline" data-state={reading.status} className="text-xs">
                {readingStatusLabel(reading.status)}
              </Badge>
              <span className="text-xs text-[var(--secondary)]">尚未组织教学，读的是资料原文</span>
            </div>
          )}
        </div>

        {reading && (
          <div className="min-w-0 space-y-1.5">
            <p className="break-words break-all [overflow-wrap:anywhere] text-xs text-[var(--secondary)]">
              内容修订：{reading.contentRevisionId ?? '未知'} · {readingStatusLabel(reading.status)}
            </p>
            {reading.limitations.map((text) => (
              <p
                key={text}
                className="break-words break-all [overflow-wrap:anywhere] text-sm text-[var(--secondary)]"
              >
                {text}
              </p>
            ))}
          </div>
        )}
      </header>

      {error ? (
        <ReadingErrorAlert error={error} documentId={documentId} onRetry={fetchReading} />
      ) : !reading ? (
        <ReadingSkeleton />
      ) : reading.status === 'UNLOCATABLE' ? (
        <ReadingUnlocatableAlert documentId={documentId} />
      ) : (
        <div className="grid min-w-0 grid-cols-1 items-start gap-6 @[920px]:grid-cols-[minmax(0,1fr)_20rem]">
          <ReadingBlocks reading={reading} chunkId={null} />
          <ReadingSourcePanel reading={reading} />
        </div>
      )}
    </section>
  )
}
