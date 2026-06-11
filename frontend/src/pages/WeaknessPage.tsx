import { useEffect, useState } from 'react'
import { ArrowRight, FileQuestion, Loader2, NotebookPen } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { getDocumentById, getWeaknessItems } from '@/lib/api'
import { getCurrentDocumentFromStorage } from '@/lib/document-session'
import type { DocumentDetailResponse, WeaknessItemResponse } from '@/lib/api-types'

export function WeaknessPage() {
  const params = useParams()
  const urlDocumentId = params.documentId ?? null

  // Resolve documentId synchronously: prefer URL param, fall back to localStorage
  const storedDocumentId = getCurrentDocumentFromStorage()?.id ?? null
  const documentId = urlDocumentId ?? storedDocumentId

  const [document, setDocument] = useState<DocumentDetailResponse | null>(null)
  const [docLoading, setDocLoading] = useState(!!urlDocumentId)
  const [docError, setDocError] = useState<string | null>(null)

  const [items, setItems] = useState<WeaknessItemResponse[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Fetch document metadata when the resolved document context changes.
  useEffect(() => {
    if (!documentId) return

    let cancelled = false
    const currentDocumentId = documentId

    async function loadDocument() {
      setDocLoading(true)
      setDocError(null)
      try {
        const doc = await getDocumentById(currentDocumentId)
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
    if (!documentId) return

    let cancelled = false

    async function loadWeakness() {
      setLoading(true)
      setError(null)
      try {
        const data = await getWeaknessItems(documentId!)
        if (!cancelled) {
          setItems(data.items)
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '加载未掌握点失败')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    void loadWeakness()

    return () => {
      cancelled = true
    }
  }, [documentId])

  const currentDocument = documentId && document?.id === documentId ? document : null
  const currentItems = documentId
    ? items.filter((item) => item.documentId === documentId)
    : []
  const pendingCount = currentItems.filter((item) => item.reviewStatus === 'pending').length

  // Document loading state
  if (docLoading || (documentId && document !== null && document.id !== documentId)) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">
          正在加载文档信息...
        </span>
      </div>
    )
  }

  if (docError) {
    return (
      <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{docError}</p>
        <Button asChild variant="secondary" className="mt-4">
          <Link to="/">返回资料库</Link>
        </Button>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <p className="text-sm font-medium text-[var(--primary-dark)]">复习队列</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">
          {currentDocument ? `${currentDocument.title} — 复习队列` : '集中处理当前资料的待复习内容'}
        </h1>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          这里集中处理由答题错误、遗漏点、跳过题生成的待复习内容，方便你按资料继续补回关键问题。
        </p>
      </section>

      {!documentId && (
        <section className="rounded-[28px] border border-[var(--border)] bg-white p-8 text-center shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
          <FileQuestion className="mx-auto h-10 w-10 text-[var(--secondary)]" />
          <p className="mt-4 text-base font-semibold text-[var(--ink)]">缺少文档上下文</p>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            请返回学习地图或重新上传资料，以查看对应的复习内容。
          </p>
          <div className="mt-5 flex justify-center gap-3">
            <Button asChild variant="secondary">
              <Link to="/">返回资料库</Link>
            </Button>
          </div>
        </section>
      )}

      {documentId && (
        <section className="grid gap-4 lg:grid-cols-3">
          {[
            ['待复习', `${pendingCount} 条`, '需要重新回看原文并补足遗漏点'],
            ['来源单元', `${new Set(currentItems.map((item) => item.learningUnitId)).size} 个`, '错题与学习单元保持关联'],
            ['原文依据', loading ? '加载中...' : currentItems.length > 0 ? '全部保留' : '暂无', '复习时可直接回看出处'],
          ].map(([title, value, description]) => (
            <article
              key={title}
              className="rounded-[24px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
            >
              <p className="text-sm font-medium text-[var(--primary-dark)]">{title}</p>
              <p className="mt-3 text-[1.35rem] font-semibold text-[var(--ink)]">{value}</p>
              <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{description}</p>
            </article>
          ))}
        </section>
      )}

      {documentId && loading && (
        <div className="flex items-center justify-center py-12">
          <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
          <span className="ml-3 text-sm text-[var(--secondary)]">
            正在加载未掌握点...
          </span>
        </div>
      )}

      {documentId && error && (
        <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
          <p className="text-sm text-[var(--error-text)]">{error}</p>
        </div>
      )}

      {documentId && !loading && !error && currentItems.length === 0 && (
        <div className="rounded-[28px] border border-[var(--border)] bg-white p-6 text-center">
          <p className="text-sm text-[var(--secondary)]">
            暂无未掌握点。完成检查题后，答错的内容会自动记录在这里。
          </p>
        </div>
      )}

      {documentId && !loading && !error && currentItems.length > 0 && (
        <section className="space-y-4">
          {currentItems.map((item) => (
            <article
              key={item.id}
              className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]"
            >
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <div className="flex items-center gap-3">
                    <NotebookPen className="h-5 w-5 text-[var(--error-text)]" />
                    <p className="text-base font-semibold text-[var(--ink)]">
                      {item.concept || '未掌握内容'}
                    </p>
                  </div>
                  <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">
                    {item.missingPoint}
                  </p>
                </div>
                <span className="rounded-full border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-1 text-xs text-[var(--error-text)]">
                  {item.reviewStatus === 'pending' ? '待复习' : item.reviewStatus}
                </span>
              </div>

              <div className="mt-5 grid gap-4 lg:grid-cols-2">
                <div className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4">
                  <p className="text-sm font-medium text-[var(--ink)]">遗漏点</p>
                  <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
                    {item.missingPoint || '暂无'}
                  </p>
                </div>
                <div className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4">
                  <p className="text-sm font-medium text-[var(--ink)]">错误原因</p>
                  <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
                    {item.errorReason || '暂无'}
                  </p>
                </div>
              </div>

              <div className="mt-5 flex justify-end">
                <Button asChild className="gap-2">
                  <Link
                    to={`/weakness/detail/${item.id}`}
                    state={documentId ? { documentId } : undefined}
                  >
                    查看复习详情
                    <ArrowRight className="h-4 w-4" />
                  </Link>
                </Button>
              </div>
            </article>
          ))}
        </section>
      )}
    </div>
  )
}
