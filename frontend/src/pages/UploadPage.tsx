import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, BookOpen, Loader2, RefreshCcw } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { PageHeader } from '@/components/ui/page-header'
import { Skeleton } from '@/components/ui/skeleton'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE } from '@/components/ui/typography'
import { UploadCard } from '@/components/workspace/UploadCard'
import { enterFirstUnitWorkbench } from '@/components/workspace/import-material'
import { getDocuments } from '@/lib/api'
import type { CurrentDocumentResponse, DocumentListItem, UploadDocumentResponse } from '@/lib/api-types'
import { mapUploadToCurrentDocument, saveCurrentDocument, saveCurrentDocumentId } from '@/lib/document-session'
import { pageTitleForPath } from '@/lib/routes'
import { toCurrentDocumentRecord, useDocument } from '@/lib/use-document'

type UploadFlowState =
  | { phase: 'idle' }
  | { phase: 'uploading'; fileName: string }
  | { phase: 'processing' | 'ready'; document: CurrentDocumentResponse }
  | { phase: 'issue'; fileName?: string; message: string; label: string }

function statusLabel(status: string) {
  return status === 'ready' ? '已解析' : status === 'processing' ? '解析中' : status === 'failed' ? '解析失败' : `状态未知（${status || '未返回'}）`
}

function formatDate(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(date)
}

function locationCount(item: DocumentListItem) {
  const extension = item.fileName.split('.').pop()?.toLowerCase()
  if (extension === 'pdf') return `${item.pageCount} 页 PDF`
  if (extension === 'pptx') return `${item.pageCount} 张幻灯片`
  if (extension === 'docx' || extension === 'md' || extension === 'markdown') return `${item.pageCount} 个逻辑页（非排版页码）`
  return `${item.pageCount} 个位置（格式未确认）`
}

function MaterialActions({ documentId }: { documentId: string }) {
  const navigate = useNavigate()
  const [preparing, setPreparing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function handleStartLearning() {
    if (preparing) return
    setPreparing(true)
    setError(null)
    try {
      const target = await enterFirstUnitWorkbench(documentId, { reuseExistingThread: true })
      navigate(target.path)
    } catch (reason: unknown) {
      const message = reason instanceof Error ? reason.message : '请检查资料状态后重试'
      setError(`无法打开这份资料的学习位置：${message}。请重试，或打开学习单元检查资料。`)
    } finally {
      setPreparing(false)
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="ghost"
          disabled={preparing}
          aria-busy={preparing}
          onClick={() => void handleStartLearning()}
        >
          <Icon
            icon={preparing ? Loader2 : ArrowRight}
            className="h-5 w-5"
            iconClassName={preparing ? 'motion-safe:animate-spin' : undefined}
          />
          {preparing ? '正在打开…' : '用这份资料开始学习'}
        </Button>
        <Button variant="ghost" asChild>
          <Link to={`/analysis/${documentId}`} onClick={() => saveCurrentDocumentId(documentId)}>
            <Icon icon={BookOpen} className="h-5 w-5" />
            打开学习单元
          </Link>
        </Button>
        <Button asChild variant="link">
          <Link to={`/history/${documentId}`}>学习历史</Link>
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-xs text-[var(--error-text)]">
          {error}
        </p>
      )}
    </div>
  )
}

export function UploadPage() {
  const navigate = useNavigate()
  const mountedRef = useRef(true)
  const [uploadState, setUploadState] = useState<UploadFlowState>({ phase: 'idle' })
  const [documents, setDocuments] = useState<DocumentListItem[]>([])
  const [documentsError, setDocumentsError] = useState('')
  const [isLoadingDocuments, setIsLoadingDocuments] = useState(true)
  const [listRevision, setListRevision] = useState(0)
  const [pollMessage, setPollMessage] = useState('')
  const [enteringDocId, setEnteringDocId] = useState<string | null>(null)
  const [enterError, setEnterError] = useState<string | null>(null)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const enterWorkbenchAfterReady = useCallback(
    async (documentId: string) => {
      setEnteringDocId(documentId)
      setEnterError(null)
      try {
        const target = await enterFirstUnitWorkbench(documentId)
        if (!mountedRef.current) return
        navigate(target.path)
      } catch (reason: unknown) {
        if (!mountedRef.current) return
        const message = reason instanceof Error ? reason.message : '请检查资料状态后重试'
        setEnterError(`无法准备学习单元：${message}。请重试，或打开学习单元检查资料。`)
      } finally {
        if (mountedRef.current) {
          setEnteringDocId((current) => (current === documentId ? null : current))
        }
      }
    },
    [navigate],
  )

  useEffect(() => {
    let cancelled = false
    async function load() {
      setIsLoadingDocuments(true)
      setDocumentsError('')
      try {
        const response = await getDocuments()
        if (!cancelled) setDocuments(response.documents)
      } catch (error) {
        if (!cancelled) setDocumentsError(error instanceof Error ? error.message : '获取资料失败')
      } finally {
        if (!cancelled) setIsLoadingDocuments(false)
      }
    }
    void load()
    return () => { cancelled = true }
  }, [listRevision])

  // The upload flow owns its phase machine; the read and its bounded polling are
  // owned by useDocument, so this page carries no polling loop of its own.
  const pollRead = useDocument(
    uploadState.phase === 'processing' ? uploadState.document.id : null,
    {
      enabled: uploadState.phase === 'processing',
      poll: {
        continueWhile: (document) => document.status === 'processing',
        onSettled: (document) => {
          if (document.status === 'ready') {
            const ready = toCurrentDocumentRecord(document)
            if (!ready) return
            setPollMessage('')
            setUploadState({ phase: 'ready', document: ready })
            setListRevision((count) => count + 1)
            void enterWorkbenchAfterReady(ready.id)
            return
          }
          setListRevision((count) => count + 1)
          setUploadState({
            phase: 'issue',
            fileName: document.fileName,
            label: statusLabel(document.status),
            message: document.status === 'failed'
              ? '后端报告解析失败，请检查文件后重新上传。'
              : '后端未返回可识别的解析状态，请刷新资料列表确认。',
          })
        },
        onExhausted: () => setPollMessage('最后确认的状态为解析中；已停止自动查询，请刷新确认最新状态。'),
        onError: (message) => setPollMessage(`最新解析状态暂未确认：${message}。请刷新确认，不代表解析失败。`),
      },
    },
  )

  function refresh() {
    setListRevision((count) => count + 1)
    pollRead.refresh()
    setPollMessage('')
  }

  function handleUploadSuccess(result: UploadDocumentResponse) {
    setListRevision((count) => count + 1)
    // 只有 `ready`/`processing` 能变成会话记录；其余状态没有诚实的记录可写，
    // 直接进入 issue 分支，而不是把它当成 `processing` 继续轮询。
    const document = result.documentId ? mapUploadToCurrentDocument(result) : null
    if (!document) {
      setUploadState({ phase: 'issue', fileName: result.fileName, label: result.documentId ? statusLabel(result.status) : '上传结果未知', message: !result.documentId ? '响应缺少资料身份，无法确认保存结果；请刷新列表确认。' : '请按资料列表中的实际状态检查或重试。' })
      return
    }
    saveCurrentDocument(document)
    setUploadState({ phase: document.status === 'ready' ? 'ready' : 'processing', document })
    if (document.status === 'ready') {
      void enterWorkbenchAfterReady(document.id)
    }
  }

  const activeDocument = uploadState.phase === 'ready' || uploadState.phase === 'processing' ? uploadState.document : null
  const showActiveDocument = activeDocument && (Boolean(enterError) || !documents.some((item) => item.id === activeDocument.id && item.status === activeDocument.status))

  return (
    <div
      className="mx-auto w-full max-w-4xl space-y-8 text-[var(--ink)]"
      data-upload-status={uploadState.phase}
      data-upload-issue-status={uploadState.phase === 'issue' ? (uploadState.label === '上传结果未知' ? 'unknown' : 'error') : 'none'}
      data-materials-status={isLoadingDocuments ? 'loading' : documentsError ? 'error' : documents.length === 0 ? 'empty' : 'ready'}
      data-material-count={documents.length}
      data-poll-status={pollMessage ? (pollMessage.includes('已停止自动查询') ? 'exhausted' : 'unconfirmed') : 'none'}
    >
      <PageHeader title={pageTitleForPath('/upload')} />

      <UploadCard
        onUploadStart={({ fileName }) => { setPollMessage(''); setEnterError(null); setUploadState({ phase: 'uploading', fileName }) }}
        onUploadSuccess={handleUploadSuccess}
        onUploadError={({ fileName, message }) => setUploadState({ phase: 'issue', fileName, message, label: '上传未完成' })}
        onBatchImportSettled={() => {
          // Any settled batch re-reads the list, so the materials that did land
          // stay visible even when other files in the same request failed.
          setListRevision((count) => count + 1)
        }}
      />

      {uploadState.phase === 'uploading' && (
        <p role="status" className="break-words text-sm text-[var(--secondary)]">
          正在上传 {uploadState.fileName}；尚未确认保存结果。
        </p>
      )}

      {uploadState.phase === 'issue' && (
        <Alert variant={uploadState.label.includes('失败') ? 'destructive' : 'default'}>
          <p className="mb-1 break-words font-medium">{uploadState.fileName || '本次上传'} · {uploadState.label}</p>
          <AlertDescription>{uploadState.message}</AlertDescription>
        </Alert>
      )}

      {showActiveDocument && (
        <section className={`${SURFACE_SECTION} space-y-3 p-6`} data-upload-result-status="confirmed">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="text-xs text-[var(--secondary)]">本次上传 · 后端已返回</p>
              <h2 className="break-words text-base font-semibold">{activeDocument.title}</h2>
            </div>
            <Badge variant="outline" className="w-fit">{statusLabel(activeDocument.status)}</Badge>
          </div>
          {activeDocument.status === 'ready' ? (
            enteringDocId === activeDocument.id ? (
              <p role="status" className="inline-flex items-center gap-2 text-sm text-[var(--secondary)]">
                <Icon icon={Loader2} className="h-5 w-5" iconClassName="motion-safe:animate-spin" />
                正在完成导入并打开这份资料…
              </p>
            ) : (
              <div className="space-y-2">
                {enterError && (
                  <p role="alert" className="text-xs text-[var(--error-text)]">
                    {enterError}
                  </p>
                )}
                <MaterialActions documentId={activeDocument.id} />
              </div>
            )
          ) : (
            <p role="status" className="text-sm text-[var(--secondary)]">正在等待解析结果，没有可验证的进度百分比。</p>
          )}
        </section>
      )}

      {pollMessage && (
        <Alert role="status" aria-live="polite" data-poll-alert-status="present">
          <AlertDescription>{pollMessage}</AlertDescription>
        </Alert>
      )}

      <section aria-labelledby="materials-heading" className={`${SURFACE_SECTION} space-y-6 p-6 sm:p-8`}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="materials-heading" className={CARD_TITLE}>已保存的资料</h2>
            <p
              className="mt-1 text-xs text-[var(--secondary)]"
              data-material-count-status={isLoadingDocuments ? 'loading' : documentsError ? 'unavailable' : 'ready'}
            >
              {isLoadingDocuments ? '正在确认资料列表…' : documentsError ? '资料数量暂不可用' : `共 ${documents.length} 份资料`}
            </p>
          </div>
          <Button variant="ghost" onClick={refresh} disabled={isLoadingDocuments}>
            <Icon icon={RefreshCcw} className="h-5 w-5" />
            刷新资料
          </Button>
        </div>

        {documentsError && (
          <Alert variant="destructive">
            <p className="mb-1 font-medium">资料列表加载失败</p>
            <AlertDescription>{documentsError}。下方如有资料，仅为上次加载结果。</AlertDescription>
          </Alert>
        )}

        {isLoadingDocuments && (
          <div role="status" className="space-y-3">
            <span className="text-sm text-[var(--secondary)]">正在加载已保存的资料…</span>
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-24 w-full" />
          </div>
        )}

        {!isLoadingDocuments && !documentsError && documents.length === 0 && (
          <p className="py-4 text-sm text-[var(--secondary)]">还没有已保存的资料</p>
        )}

        {documents.length > 0 && (
          <ul className="divide-y divide-[var(--border-soft)]" aria-busy={isLoadingDocuments}>
            {documents.map((item) => (
              <li
                key={item.id}
                className="flex flex-col gap-3 py-4 first:pt-0 last:pb-0"
                data-material-status={item.status}
                data-material-id={item.id}
                data-material-location-status={item.pageCount > 0 ? 'present' : 'empty'}
                data-material-format={item.fileName.split('.').pop()?.toLowerCase() ?? 'unknown'}
                data-material-pages={item.pageCount}
                data-material-created-status={item.createdAt ? 'present' : 'empty'}
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="min-w-0 break-words font-semibold text-[var(--ink)]">{item.title}</h3>
                    <Badge variant={item.status === 'failed' ? 'destructive' : item.status === 'ready' ? 'secondary' : 'outline'}>
                      {statusLabel(item.status)}
                    </Badge>
                  </div>
                  <p className="break-all text-xs text-[var(--muted)]">{item.fileName}</p>
                  <p className="text-xs text-[var(--secondary)]">
                    {locationCount(item)} · {item.chunkCount} 个文本块 · 导入于 {formatDate(item.createdAt)}
                  </p>
                  {item.status === 'processing' && (
                    <p className="inline-flex items-center gap-2 text-xs text-[var(--secondary)]">
                      <Icon icon={Loader2} className="h-5 w-5" iconClassName="motion-safe:animate-spin" />
                      最后确认的状态为解析中，刷新可查看最新状态。
                    </p>
                  )}
                </div>
                {item.status === 'ready' ? (
                  <MaterialActions documentId={item.id} />
                ) : (
                  <div>
                    <Button asChild variant="link">
                      <Link to={`/history/${item.id}`}>查看已有历史</Link>
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <p className="text-xs text-[var(--muted)]">
        暂不支持扫描版 PDF / OCR、旧版 .ppt / .doc；自主核对仅为主观自检。
      </p>
    </div>
  )
}
