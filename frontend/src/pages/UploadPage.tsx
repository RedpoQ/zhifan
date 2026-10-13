import { useEffect, useState } from 'react'
import {
  ArrowRight,
  BookOpen,
  CircleAlert,
  FileText,
  HelpCircle,
  Info,
  Loader2,
  Map,
  Play,
  RefreshCcw,
  ScanSearch,
} from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { UploadCard } from '@/components/workspace/UploadCard'
import { getDocumentById, getDocuments } from '@/lib/api'
import type { CurrentDocumentResponse, DocumentListItem, UploadDocumentResponse } from '@/lib/api-types'
import { mapUploadToCurrentDocument, saveCurrentDocument, saveCurrentDocumentId } from '@/lib/document-session'

type UploadFlowState =
  | { phase: 'idle' }
  | { phase: 'uploading'; fileName: string }
  | { phase: 'processing'; document: CurrentDocumentResponse }
  | { phase: 'ready'; document: CurrentDocumentResponse }
  | { phase: 'failed'; fileName?: string; message: string; unknownStatus?: boolean }

type RecentDocumentEntry =
  | { kind: 'persisted'; item: DocumentListItem }
  | { kind: 'uploading'; fileName: string }
  | { kind: 'failed'; fileName?: string; message: string; unknownStatus?: boolean }

const emptyUploadState: UploadFlowState = { phase: 'idle' }

function formatDate(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value

  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(date)
}

function formatDocumentMeta(item: DocumentListItem) {
  const unitText = item.chunkCount > 0 ? `${item.chunkCount} 个 chunks` : '待生成 chunks'
  return `${unitText} • ${item.pageCount} 页 • ${formatDate(item.createdAt)}`
}

function mapDocumentStatus(status: string) {
  if (status === 'ready') {
    return {
      label: '已解析',
      chipClassName: 'bg-[#dcf1e3] text-[#166534]',
      iconWrapClassName: 'bg-[#ecfdf5] text-[#16a34a]',
      progress: false,
    }
  }

  if (status === 'processing') {
    return {
      label: '解析中',
      chipClassName: 'bg-[#dbe2fa] text-[#5d6478]',
      iconWrapClassName: 'bg-[#dce1ff] text-[#0037b0]',
      progress: true,
    }
  }

  return {
    label: status === 'failed' ? '解析失败' : `状态未知（${status || '未返回'}）`,
    chipClassName: 'bg-[#ffdad6] text-[#93000a]',
    iconWrapClassName: 'bg-[#ffede9] text-[#ba1a1a]',
    progress: false,
  }
}

export function UploadPage() {
  const navigate = useNavigate()
  const [uploadState, setUploadState] = useState<UploadFlowState>(emptyUploadState)
  const [recentDocuments, setRecentDocuments] = useState<DocumentListItem[]>([])
  const [documentsError, setDocumentsError] = useState('')
  const [isLoadingDocuments, setIsLoadingDocuments] = useState(true)

  async function loadRecentDocuments() {
    try {
      const response = await getDocuments()
      setRecentDocuments(response.documents)
      setDocumentsError('')
    } catch (error) {
      setDocumentsError(error instanceof Error ? error.message : '获取最近资料失败')
    } finally {
      setIsLoadingDocuments(false)
    }
  }

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadRecentDocuments()
    }, 0)

    return () => window.clearTimeout(timer)
  }, [])

  useEffect(() => {
    if (uploadState.phase !== 'processing') return undefined

    let cancelled = false
    let attempts = 0

    const poll = window.setInterval(async () => {
      attempts += 1

      try {
        const document = await getDocumentById(uploadState.document.id)
        if (cancelled) return

        if (document.status === 'ready') {
          const nextDocument: CurrentDocumentResponse = {
            id: document.id,
            title: document.title,
            fileName: document.fileName,
            totalPages: document.pageCount,
            parsedPages: document.pageCount,
            chunkCount: document.chunkCount,
            status: 'ready',
          }
          saveCurrentDocument(nextDocument)
          setUploadState({ phase: 'ready', document: nextDocument })
          setIsLoadingDocuments(true)
          void loadRecentDocuments()
          window.clearInterval(poll)
        } else if (document.status !== 'processing') {
          setUploadState({
            phase: 'failed',
            fileName: uploadState.document.fileName,
            unknownStatus: document.status !== 'failed',
            message: document.status === 'failed' ? '资料解析失败，请更换文件后重试。' : `解析状态未知（${document.status || '未返回'}），请查看资料列表。`,
          })
          window.clearInterval(poll)
        } else if (attempts >= 15) {
          window.clearInterval(poll)
        }
      } catch (error) {
        if (cancelled) return
        if (error instanceof Error && error.message.includes('无法连接本地后端服务')) {
          setUploadState({
            phase: 'failed',
            fileName: uploadState.document.fileName,
            message: error.message,
          })
          window.clearInterval(poll)
          return
        }
        if (attempts >= 15) {
          window.clearInterval(poll)
        }
      }
    }, 2000)

    return () => {
      cancelled = true
      window.clearInterval(poll)
    }
  }, [uploadState])

  function handleUploadStart(payload: { fileName: string }) {
    setUploadState({ phase: 'uploading', fileName: payload.fileName })
  }

  function handleUploadSuccess(result: UploadDocumentResponse) {
    if (!result.documentId) {
      setUploadState({
        phase: 'failed',
        fileName: result.fileName,
        message: '后端返回成功响应，但缺少 documentId',
      })
      return
    }

    if (result.status !== 'ready' && result.status !== 'processing') {
      setUploadState({ phase: 'failed', fileName: result.fileName, unknownStatus: result.status !== 'failed', message: result.status === 'failed' ? '资料解析失败。' : `解析状态未知（${result.status || '未返回'}），请查看资料列表。` })
      void loadRecentDocuments()
      return
    }

    const nextDocument = mapUploadToCurrentDocument(result)
    saveCurrentDocument(nextDocument)

    if (nextDocument.status === 'ready') {
      setUploadState({ phase: 'ready', document: nextDocument })
    } else {
      setUploadState({ phase: 'processing', document: nextDocument })
    }

    setIsLoadingDocuments(true)
    void loadRecentDocuments()
  }

  function handleUploadError(payload: { fileName?: string; message: string }) {
    setUploadState({ phase: 'failed', fileName: payload.fileName, message: payload.message })
  }

  function prepareAnalysisNavigation(documentId: string) {
    saveCurrentDocumentId(documentId)
  }

  function openStudy(documentId: string) {
    saveCurrentDocumentId(documentId)
    navigate(`/analysis/${documentId}`)
  }

  const currentDocumentId =
    uploadState.phase === 'ready' || uploadState.phase === 'processing'
      ? uploadState.document.id
      : null

  const recentEntries: RecentDocumentEntry[] = []

  if (uploadState.phase === 'uploading') {
    recentEntries.push({ kind: 'uploading', fileName: uploadState.fileName })
  }

  if (uploadState.phase === 'failed') {
    recentEntries.push({
      kind: 'failed',
      fileName: uploadState.fileName,
      message: uploadState.message,
      unknownStatus: uploadState.unknownStatus,
    })
  }

  recentEntries.push(
    ...recentDocuments
      .filter((item) => item.id !== currentDocumentId)
      .map((item) => ({ kind: 'persisted' as const, item })),
  )

  if (uploadState.phase === 'ready' || uploadState.phase === 'processing') {
    recentEntries.unshift({
      kind: 'persisted',
      item: {
        id: uploadState.document.id,
        title: uploadState.document.title,
        fileName: uploadState.document.fileName ?? uploadState.document.title,
        pageCount: uploadState.document.totalPages,
        chunkCount: uploadState.document.chunkCount,
        status: uploadState.document.status,
        createdAt: new Date().toISOString(),
      },
    })
  }

  return (
    <div className="grid w-full max-w-[2048px] gap-6 xl:grid-cols-[minmax(0,1fr)_320px] 2xl:grid-cols-[minmax(0,1fr)_360px]">
      <section className="space-y-6">
        <div className="space-y-2">
          <h1 className="text-[2rem] font-semibold tracking-[-0.02em] text-[#1a1b23]">资料中心</h1>
          <p className="max-w-3xl text-sm leading-7 text-[#434655]">
            上传 PDF、Markdown、PPTX 或 DOCX 资料，系统会将内容拆分为学习单元，用于后续出题、答题和复习。
          </p>
        </div>

        <UploadCard
          onUploadStart={handleUploadStart}
          onUploadSuccess={handleUploadSuccess}
          onUploadError={handleUploadError}
        />

        <section className="space-y-4">
          <div className="flex items-center justify-between gap-4">
            <h2 className="text-[1.4rem] font-semibold tracking-[-0.01em] text-[#1a1b23]">最近资料</h2>
            <p className="inline-flex items-center gap-2 text-sm font-medium text-[#0037b0]">
              {isLoadingDocuments ? '正在更新' : `共 ${recentEntries.length} 项`}
              <ArrowRight className="h-4 w-4" />
            </p>
          </div>

          {documentsError ? (
            <div className="rounded-xl border border-[#f2b8a6] bg-[#ffdad6] px-4 py-3 text-sm text-[#93000a]">
              最近资料加载失败：{documentsError}
            </div>
          ) : null}

          {recentEntries.length === 0 && !isLoadingDocuments ? (
            <div className="rounded-xl border border-[#e2e8f0] bg-white px-5 py-8 text-sm text-[#5d6478] shadow-[0_4px_12px_rgba(0,0,0,0.03)]">
              当前还没有真实资料。上传首个 PDF / Markdown / PPTX / DOCX 文件后，会在这里显示解析状态与后续入口。
            </div>
          ) : null}

          <div className="space-y-4">
            {recentEntries.map((entry, index) => {
              if (entry.kind === 'uploading') {
                return (
                  <article
                    key={`uploading-${entry.fileName}-${index}`}
                    className="rounded-xl border border-[#e2e8f0] bg-white p-4 shadow-[0_4px_12px_rgba(0,0,0,0.03)]"
                  >
                    <div className="flex items-center justify-between gap-4">
                      <div className="flex items-center gap-4">
                        <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[#dce1ff] text-[#0037b0]">
                          <Loader2 className="h-5 w-5 animate-spin" />
                        </div>
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <p className="text-base font-semibold text-[#1a1b23]">{entry.fileName}</p>
                            <span className="rounded-full bg-[#dbe2fa] px-2 py-0.5 text-[10px] font-bold text-[#5d6478]">
                              上传中
                            </span>
                          </div>
                          <p className="mt-1 text-xs leading-6 text-[#5d6478]">
                            正在调用上传接口并等待解析结果。
                          </p>
                        </div>
                      </div>
                      <span className="text-sm font-semibold text-[#0037b0]">处理中</span>
                    </div>
                    <div className="mt-4 h-1 overflow-hidden rounded-full bg-[#e2e8f0]">
                      <div className="h-full w-1/2 animate-pulse rounded-full bg-[#0037b0]" />
                    </div>
                  </article>
                )
              }

              if (entry.kind === 'failed') {
                return (
                  <article
                    key={`failed-${entry.fileName ?? 'unknown'}-${index}`}
                    className="rounded-xl border border-[#f2b8a6] bg-white p-4 shadow-[0_4px_12px_rgba(0,0,0,0.03)]"
                  >
                    <div className="flex items-start justify-between gap-4">
                      <div className="flex items-start gap-4">
                        <div className="mt-1 flex h-10 w-10 items-center justify-center rounded-lg bg-[#ffdad6] text-[#ba1a1a]">
                          <CircleAlert className="h-5 w-5" />
                        </div>
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <p className="text-base font-semibold text-[#1a1b23]">
                              {entry.fileName || '本次上传'}
                            </p>
                            <span className="rounded-full bg-[#ffdad6] px-2 py-0.5 text-[10px] font-bold text-[#93000a]">
                              {entry.unknownStatus ? '状态未知' : '解析失败'}
                            </span>
                          </div>
                          <p className="mt-1 text-sm leading-6 text-[#93000a]">{entry.message}</p>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}
                        className="rounded-lg border border-[#0037b0] px-4 py-2 text-sm font-medium text-[#0037b0] transition-colors hover:bg-[#f3f2fe]"
                      >
                        重新上传
                      </button>
                    </div>
                  </article>
                )
              }

              const item = entry.item
              const statusMeta = mapDocumentStatus(item.status)

              return (
                <article
                  key={item.id}
                  className="rounded-xl border border-[#e2e8f0] bg-white p-4 shadow-[0_4px_12px_rgba(0,0,0,0.03)]"
                >
                  <div className="flex flex-col gap-4 2xl:flex-row 2xl:items-center 2xl:justify-between">
                    <div className="flex items-center gap-4">
                      <div
                        className={[
                          'flex h-10 w-10 items-center justify-center rounded-lg',
                          statusMeta.iconWrapClassName,
                        ].join(' ')}
                      >
                        {statusMeta.progress ? (
                          <RefreshCcw className="h-5 w-5 animate-spin" />
                        ) : (
                          <FileText className="h-5 w-5" />
                        )}
                      </div>
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="text-base font-semibold text-[#1a1b23]">{item.title}</p>
                          <span className={['rounded-full px-2 py-0.5 text-[10px] font-bold', statusMeta.chipClassName].join(' ')}>
                            {statusMeta.label}
                          </span>
                        </div>
                        <p className="mt-1 text-xs leading-6 text-[#5d6478]">{formatDocumentMeta(item)}</p>
                        {item.status === 'processing' ? (
                          <p className="mt-1 text-xs leading-6 text-[#5d6478]">
                            正在提取文本并生成学习单元。
                          </p>
                        ) : null}
                      </div>
                    </div>

                    {item.status === 'ready' ? (
                      <div className="flex flex-wrap items-center gap-2">
                        <Link
                          to={`/analysis/${item.id}`}
                          onClick={() => prepareAnalysisNavigation(item.id)}
                          className="inline-flex items-center gap-2 rounded-lg bg-[#0037b0] px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90"
                        >
                          <Map className="h-4 w-4" />
                          查看学习地图
                        </Link>
                        <button
                          type="button"
                          onClick={() => void openStudy(item.id)}
                          className="rounded-lg border border-[#0037b0] px-4 py-2 text-sm font-medium text-[#0037b0] transition-colors hover:bg-[#f3f2fe]"
                        >
                          开始学习
                        </button>
                      </div>
                    ) : (
                      <span className="text-sm font-semibold text-[#0037b0]">{statusMeta.label}</span>
                    )}
                  </div>

                  {statusMeta.progress ? (
                    <div className="mt-4 h-1 overflow-hidden rounded-full bg-[#e2e8f0]">
                      <div className="h-full w-1/2 animate-pulse rounded-full bg-[#0037b0]" />
                    </div>
                  ) : null}
                </article>
              )
            })}
          </div>
        </section>
      </section>

      <aside className="space-y-6">
        <section className="rounded-xl border border-[#e2e8f0] bg-white p-6 shadow-[0_4px_12px_rgba(0,0,0,0.03)]">
          <h2 className="flex items-center gap-2 text-[1.4rem] font-semibold tracking-[-0.01em] text-[#1a1b23]">
            <Info className="h-5 w-5 text-[#0037b0]" />
            上传后会发生什么
          </h2>
          <ol className="mt-5 space-y-3 text-sm leading-7 text-[#434655]">
            <li className="flex gap-3">
              <span className="font-semibold text-[#0037b0]">1.</span>
              <span>提取文档文本</span>
            </li>
            <li className="flex gap-3">
              <span className="font-semibold text-[#0037b0]">2.</span>
              <span>拆分为学习单元</span>
            </li>
            <li className="flex gap-3">
              <span className="font-semibold text-[#0037b0]">3.</span>
              <span>生成基础回忆题</span>
            </li>
            <li className="flex gap-3">
              <span className="font-semibold text-[#0037b0]">4.</span>
              <span>进入学习地图与学习工作台</span>
            </li>
          </ol>
        </section>

        <section className="rounded-xl border border-[#e2e8f0] bg-white p-6 shadow-[0_4px_12px_rgba(0,0,0,0.03)]">
          <h2 className="flex items-center gap-2 text-[1.4rem] font-semibold tracking-[-0.01em] text-[#1a1b23]">
            <ScanSearch className="h-5 w-5 text-[#7f2500]" />
            当前限制
          </h2>
          <div className="mt-5 space-y-3 text-sm leading-7 text-[#5d6478]">
            <div className="flex items-center gap-3">
              <BookOpen className="h-4 w-4 text-[#747686]" />
              <span>支持：PDF / Markdown / PPTX / DOCX</span>
            </div>
            <div className="flex items-center gap-3 opacity-75">
              <CircleAlert className="h-4 w-4 text-[#747686]" />
              <span>暂不支持：扫描版 PDF / 旧版 .ppt / .doc / OCR</span>
            </div>
            <div className="flex items-center gap-3 opacity-75">
              <CircleAlert className="h-4 w-4 text-[#747686]" />
              <span>不做：多文档合并 / AI 总结</span>
            </div>
          </div>
        </section>

        <section className="rounded-xl border border-[#e2e8f0] bg-white p-6 shadow-[0_4px_12px_rgba(0,0,0,0.03)]">
          <h2 className="flex items-center gap-2 text-[1.4rem] font-semibold tracking-[-0.01em] text-[#1a1b23]">
            <HelpCircle className="h-5 w-5 text-[#0037b0]" />
            学习说明
          </h2>
          <p className="mt-5 text-sm leading-8 text-[#434655]">
            解析后选择学习单元，可阅读完整正文、直接主动回忆或选择 AI 任务。自主核对与活动记录不表示掌握；已有复习记录可从历史访问。
          </p>

          {uploadState.phase === 'ready' ? (
            <div className="mt-5 rounded-xl border border-[#e2e8f0] bg-[#f8fafc] p-4">
              <p className="text-sm font-semibold text-[#1a1b23]">{uploadState.document.title}</p>
              <p className="mt-1 text-xs leading-6 text-[#5d6478]">
                已解析完成，可直接进入学习地图或开始学习。
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                <Link
                  to={`/analysis/${uploadState.document.id}`}
                  onClick={() => prepareAnalysisNavigation(uploadState.document.id)}
                  className="inline-flex items-center gap-2 rounded-lg bg-[#0037b0] px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90"
                >
                  <Map className="h-4 w-4" />
                  查看学习地图
                </Link>
                <button
                  type="button"
                  onClick={() => void openStudy(uploadState.document.id)}
                  className="inline-flex items-center gap-2 rounded-lg border border-[#0037b0] px-4 py-2 text-sm font-medium text-[#0037b0] transition-colors hover:bg-[#f3f2fe]"
                >
                  <Play className="h-4 w-4" />
                  开始学习
                </button>
              </div>
            </div>
          ) : null}
        </section>
      </aside>
    </div>
  )
}
