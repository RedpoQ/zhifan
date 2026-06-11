import { useEffect, useState } from 'react'
import { ArrowRight, BookOpenText, FileStack, Loader2, ScanText } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { generateLearningUnits, getDocumentById, getLearningUnits } from '@/lib/api'
import type { DocumentDetailResponse, LearningUnitResponse } from '@/lib/api-types'

export function AnalysisPage() {
  const params = useParams()
  const documentId = params.documentId ?? ''

  const [document, setDocument] = useState<DocumentDetailResponse | null>(null)
  const [docLoading, setDocLoading] = useState(!!documentId)
  const [docError, setDocError] = useState<string | null>(
    documentId ? null : '缺少文档 ID，请从资料库进入。',
  )

  const [units, setUnits] = useState<LearningUnitResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [retryCount, setRetryCount] = useState(0)

  // Load document metadata from backend
  useEffect(() => {
    if (!documentId) return

    let cancelled = false

    async function loadDocument() {
      setDocLoading(true)
      setDocError(null)
      try {
        const doc = await getDocumentById(documentId)
        if (!cancelled) {
          setDocument(doc)
        }
      } catch (err) {
        if (!cancelled) {
          setDocError(err instanceof Error ? err.message : '加载文档信息失败')
        }
      } finally {
        if (!cancelled) {
          setDocLoading(false)
        }
      }
    }

    void loadDocument()

    return () => {
      cancelled = true
    }
  }, [documentId])

  useEffect(() => {
    let cancelled = false

    async function loadUnits() {
      setLoading(true)
      setError(null)
      try {
        const data = await getLearningUnits(documentId)
        if (cancelled) return
        if (data.units.length > 0) {
          setUnits(data.units)
        } else {
          // 没有学习单元，尝试自动生成
          const generated = await generateLearningUnits(documentId)
          if (cancelled) return
          setUnits(generated.units)
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '加载学习单元失败')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    void loadUnits()

    return () => {
      cancelled = true
    }
  }, [documentId, retryCount])

  // Document loading / error states
  if (docLoading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">
          正在加载文档信息...
        </span>
      </div>
    )
  }

  if (docError || !document) {
    return (
      <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{docError ?? '文档不存在'}</p>
        <Button asChild variant="secondary" className="mt-4">
          <Link to="/">返回资料库</Link>
        </Button>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-[var(--primary-dark)]">资料分析结果</p>
            <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">
              {document.title}
            </h1>
            <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
              当前页面展示文档结构、学习单元概览、重点与难点。点击"进入学习工作台"开始训练。
            </p>
          </div>
          <Button
            asChild={units.length > 0}
            className="gap-2"
            disabled={loading || units.length === 0}
            title={loading ? '正在加载学习单元...' : units.length === 0 ? '暂无学习单元' : undefined}
          >
            {units.length > 0 ? (
              <Link to={`/study/${documentId}`}>
                进入学习工作台
                <ArrowRight className="h-4 w-4" />
              </Link>
            ) : (
              <>
                进入学习工作台
                <ArrowRight className="h-4 w-4" />
              </>
            )}
          </Button>
        </div>
      </section>

      <section className="grid gap-4 lg:grid-cols-3">
        {[
          {
            icon: ScanText,
            title: '文档结构',
            value: `${document.pageCount} 页`,
            note: '已完成文本解析',
          },
          {
            icon: BookOpenText,
            title: '学习单元',
            value: loading
              ? '生成中...'
              : `${units.length} 个学习单元`,
            note: loading ? '正在加载' : error ? '加载失败' : '已生成并附原文依据',
          },
          {
            icon: FileStack,
            title: '引用片段',
            value: `${document.chunkCount} 个片段`,
            note: '用于判定和复习',
          },
        ].map((item) => {
          const Icon = item.icon
          return (
            <article
              key={item.title}
              className="rounded-[24px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
            >
              <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
                <Icon className="h-5 w-5" />
              </div>
              <p className="mt-4 text-base font-semibold text-[var(--ink)]">{item.title}</p>
              <p className="mt-2 text-sm font-medium text-[var(--primary-dark)]">{item.value}</p>
              <p className="mt-1 text-sm text-[var(--secondary)]">{item.note}</p>
            </article>
          )
        })}
      </section>

      {loading && (
        <div className="flex items-center justify-center py-12">
          <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
          <span className="ml-3 text-sm text-[var(--secondary)]">
            正在加载学习单元...
          </span>
        </div>
      )}

      {error && (
        <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
          <p className="text-sm text-[var(--error-text)]">{error}</p>
          <Button
            variant="secondary"
            className="mt-4"
            onClick={() => setRetryCount((c) => c + 1)}
          >
            重试
          </Button>
        </div>
      )}

      {!loading && !error && units.length > 0 && (
        <div className="grid gap-6 xl:grid-cols-[0.9fr_1.1fr]">
          <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-lg font-semibold text-[var(--ink)]">文档结构概览</p>
            <div className="mt-5 space-y-3">
              {units.map((unit, index) => (
                <div
                  key={unit.id}
                  className="flex items-start gap-3 rounded-[20px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4"
                >
                  <span className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-white text-sm font-semibold text-[var(--primary-dark)]">
                    {index + 1}
                  </span>
                  <div>
                    <p className="text-sm font-medium text-[var(--ink)]">{unit.title}</p>
                    <p className="mt-1 text-sm text-[var(--secondary)] line-clamp-2">
                      {unit.summary}
                    </p>
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <div className="flex items-center justify-between gap-3">
              <p className="text-lg font-semibold text-[var(--ink)]">学习单元概览</p>
              <span className="rounded-full border border-[var(--border-green)] bg-[var(--success-bg)] px-3 py-1 text-xs text-[var(--primary-dark)]">
                准备进入训练
              </span>
            </div>
            <div className="mt-5 space-y-4">
              {units.map((unit) => (
                <article
                  key={unit.id}
                  className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <p className="text-base font-semibold text-[var(--ink)]">{unit.title}</p>
                  </div>
                  <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
                    {unit.summary}
                  </p>
                  <div className="mt-4 grid gap-4 lg:grid-cols-2">
                    <div>
                      <p className="text-sm font-medium text-[var(--ink)]">重点</p>
                      <ul className="mt-2 space-y-2 text-sm text-[var(--secondary)]">
                        {unit.keyPoints.slice(0, 2).map((point) => (
                          <li key={point}>• {point}</li>
                        ))}
                      </ul>
                    </div>
                    <div>
                      <p className="text-sm font-medium text-[var(--ink)]">难点</p>
                      <ul className="mt-2 space-y-2 text-sm text-[var(--secondary)]">
                        {unit.difficulties.length > 0 ? (
                          unit.difficulties.map((point) => (
                            <li key={point}>• {point}</li>
                          ))
                        ) : (
                          <li className="text-[var(--muted)]">暂无难点</li>
                        )}
                      </ul>
                    </div>
                  </div>
                  {unit.sourceRefs.length > 0 && (
                    <div className="mt-4 rounded-[18px] border border-[var(--border)] bg-white px-4 py-4">
                      <p className="text-sm font-medium text-[var(--primary-dark)]">
                        原文引用摘要
                      </p>
                      <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
                        第 {unit.sourceRefs[0].page} 页 · {unit.sourceRefs[0].excerpt}
                      </p>
                    </div>
                  )}
                </article>
              ))}
            </div>
          </section>
        </div>
      )}
    </div>
  )
}
