import { useEffect, useState } from 'react'
import { ArrowRight, BookOpen, FileText, Loader2, RefreshCcw } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader } from '@/components/ui/card'
import { PageHeader } from '@/components/ui/page-header'
import { Skeleton } from '@/components/ui/skeleton'
import { UploadCard } from '@/components/workspace/UploadCard'
import { generateLearningUnits, getDocuments } from '@/lib/api'
import type { CurrentDocumentResponse, DocumentListItem, UploadDocumentResponse } from '@/lib/api-types'
import { mapUploadToCurrentDocument, saveCurrentDocument, saveCurrentDocumentId } from '@/lib/document-session'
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
      await generateLearningUnits(documentId)
      saveCurrentDocumentId(documentId)
      navigate(`/?documentId=${encodeURIComponent(documentId)}`)
    } catch (reason: unknown) {
      const message = reason instanceof Error ? reason.message : '请检查资料状态后重试'
      setError(`无法准备学习单元：${message}。请重试，或打开学习单元检查资料。`)
    } finally {
      setPreparing(false)
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="secondary"
          disabled={preparing}
          aria-busy={preparing}
          onClick={() => void handleStartLearning()}
        >
          {preparing ? (
            <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
          ) : (
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          )}
          {preparing ? '正在准备学习单元…' : '用这份资料开始学习'}
        </Button>
        <Button variant="ghost" asChild>
          <Link to={`/analysis/${documentId}`} onClick={() => saveCurrentDocumentId(documentId)}>
            <BookOpen className="h-4 w-4" aria-hidden="true" />打开学习单元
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
  const [uploadState, setUploadState] = useState<UploadFlowState>({ phase: 'idle' })
  const [documents, setDocuments] = useState<DocumentListItem[]>([])
  const [documentsError, setDocumentsError] = useState('')
  const [isLoadingDocuments, setIsLoadingDocuments] = useState(true)
  const [listRevision, setListRevision] = useState(0)
  const [pollMessage, setPollMessage] = useState('')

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
    if (!result.documentId || (result.status !== 'ready' && result.status !== 'processing')) {
      setUploadState({ phase: 'issue', fileName: result.fileName, label: result.documentId ? statusLabel(result.status) : '上传结果未知', message: !result.documentId ? '响应缺少资料身份，无法确认保存结果；请刷新列表确认。' : '请按资料列表中的实际状态检查或重试。' })
      return
    }
    const document = mapUploadToCurrentDocument(result)
    saveCurrentDocument(document)
    setUploadState({ phase: document.status === 'ready' ? 'ready' : 'processing', document })
  }

  const activeDocument = uploadState.phase === 'ready' || uploadState.phase === 'processing' ? uploadState.document : null
  const showActiveDocument = activeDocument && !documents.some((item) => item.id === activeDocument.id && item.status === activeDocument.status)

  return (
    <div
      className="mx-auto w-full max-w-6xl space-y-6 text-foreground"
      data-upload-status={uploadState.phase}
      data-upload-issue-status={uploadState.phase === 'issue' ? (uploadState.label === '上传结果未知' ? 'unknown' : 'error') : 'none'}
      data-materials-status={isLoadingDocuments ? 'loading' : documentsError ? 'error' : documents.length === 0 ? 'empty' : 'ready'}
      data-material-count={documents.length}
      data-poll-status={pollMessage ? (pollMessage.includes('已停止自动查询') ? 'exhausted' : 'unconfirmed') : 'none'}
    >
      <PageHeader
        title="资料中心"
        description="导入本地资料后，可直接用这份资料开始学习线程，或按学习单元阅读与回忆。"
      />
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_280px]">
        {/* 壳只留一个 `main` landmark（UX 审计 F6）：这里是页面内的一块内容。 */}
        <section className="min-w-0 space-y-6">
          <UploadCard
            onUploadStart={({ fileName }) => { setPollMessage(''); setUploadState({ phase: 'uploading', fileName }) }}
            onUploadSuccess={handleUploadSuccess}
            onUploadError={({ fileName, message }) => setUploadState({ phase: 'issue', fileName, message, label: '上传未完成' })}
          />
          {uploadState.phase === 'uploading' && <p role="status" className="break-words text-sm text-muted-foreground">正在上传 {uploadState.fileName}；尚未确认保存结果。</p>}
          {uploadState.phase === 'issue' && (
            <Alert variant={uploadState.label.includes('失败') ? 'destructive' : 'default'}>
              <p className="mb-1 break-words font-medium">{uploadState.fileName || '本次上传'} · {uploadState.label}</p>
              <AlertDescription>{uploadState.message}</AlertDescription>
            </Alert>
          )}
          {showActiveDocument && (
            <Card>
              <CardHeader data-upload-result-status="confirmed">
                <p className="text-xs text-muted-foreground">本次上传 · 后端已返回</p>
                <h2 className="break-words text-base font-semibold">{activeDocument.title}</h2>
                <Badge variant="outline" className="w-fit">{statusLabel(activeDocument.status)}</Badge>
              </CardHeader>
              <CardContent>
                {activeDocument.status === 'ready' ? <MaterialActions documentId={activeDocument.id} /> : <p role="status" className="text-sm text-muted-foreground">正在等待解析结果，没有可验证的进度百分比。</p>}
              </CardContent>
            </Card>
          )}
          {pollMessage && (
            <Alert role="status" aria-live="polite" data-poll-alert-status="present">
              <AlertDescription>{pollMessage}</AlertDescription>
            </Alert>
          )}
          <section aria-labelledby="materials-heading" className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 id="materials-heading" className="text-xl font-semibold">已保存的资料</h2>
                <p
                  className="mt-1 text-xs text-muted-foreground"
                  data-material-count-status={isLoadingDocuments ? 'loading' : documentsError ? 'unavailable' : 'ready'}
                >
                  {isLoadingDocuments ? '正在确认资料列表…' : documentsError ? '资料数量暂不可用' : `共 ${documents.length} 份资料`}
                </p>
              </div>
              <Button variant="ghost" onClick={refresh} disabled={isLoadingDocuments}>
                <RefreshCcw className="h-4 w-4" aria-hidden="true" />刷新资料
              </Button>
            </div>
            {documentsError && <Alert variant="destructive"><p className="mb-1 font-medium">资料列表加载失败</p><AlertDescription>{documentsError}。下方如有资料，仅为上次加载结果。</AlertDescription></Alert>}
            {isLoadingDocuments && <div role="status" className="space-y-3"><span className="text-sm text-muted-foreground">正在加载已保存的资料…</span><Skeleton className="h-24 w-full" /><Skeleton className="h-24 w-full" /></div>}
            {!isLoadingDocuments && !documentsError && documents.length === 0 && (
              <Card><CardContent className="py-8 text-center"><FileText className="mx-auto mb-3 h-6 w-6 text-muted-foreground" aria-hidden="true" /><h3 className="font-medium">还没有已保存的资料</h3><p className="mt-2 text-sm text-muted-foreground">导入完成后的资料会列在这里，你可以直接用资料开始学习线程，或打开学习单元阅读。</p></CardContent></Card>
            )}
            <div className="space-y-3" aria-busy={isLoadingDocuments}>
              {documents.map((item) => (
                <Card key={item.id}>
                  <CardContent
                    className="flex flex-col gap-4 p-5 xl:flex-row xl:items-center xl:justify-between"
                    data-material-status={item.status}
                    data-material-id={item.id}
                    data-material-location-status={item.pageCount > 0 ? 'present' : 'empty'}
                    data-material-format={item.fileName.split('.').pop()?.toLowerCase() ?? 'unknown'}
                    data-material-pages={item.pageCount}
                    data-material-created-status={item.createdAt ? 'present' : 'empty'}
                  >
                    <div className="min-w-0 space-y-2">
                      <div className="flex flex-wrap items-center gap-2"><h3 className="min-w-0 break-words font-semibold">{item.title}</h3><Badge variant={item.status === 'failed' ? 'destructive' : item.status === 'ready' ? 'secondary' : 'outline'}>{statusLabel(item.status)}</Badge></div>
                      <p className="break-all text-xs text-muted-foreground">{item.fileName}</p>
                      <p className="text-xs text-muted-foreground">{locationCount(item)} · {item.chunkCount} 个文本块 · 导入于 {formatDate(item.createdAt)}</p>
                      {item.status === 'processing' && <p className="inline-flex items-center gap-2 text-xs text-muted-foreground"><Loader2 className="h-3 w-3 motion-safe:animate-spin" aria-hidden="true" />最后确认的状态为解析中，刷新可查看最新状态。</p>}
                    </div>
                    {item.status === 'ready' ? <MaterialActions documentId={item.id} /> : <Button asChild variant="link"><Link to={`/history/${item.id}`}>查看已有历史</Link></Button>}
                  </CardContent>
                </Card>
              ))}
            </div>
          </section>
        </section>
        <aside className="space-y-4">
          <Card>
            <CardHeader><h2 className="font-semibold">导入之后</h2><CardDescription>资料解析不等于学会，也不会自动生成 AI 任务。</CardDescription></CardHeader>
            <CardContent><ol className="space-y-4 text-sm leading-6 text-muted-foreground"><li><span className="font-medium text-foreground">1. 用这份资料开始学习</span><br />在已解析资料上点击「用这份资料开始学习」，关联资料进入学习线程。</li><li><span className="font-medium text-foreground">2. 按单元阅读或回忆</span><br />也可打开学习单元阅读完整正文，或直接主动回忆（无需配置 AI）。</li><li><span className="font-medium text-foreground">3. 回看历史记录</span><br />从「学习历史」访问保存过的作答与冻结参考。</li></ol></CardContent>
          </Card>
          <Card><CardHeader><h2 className="font-semibold">当前边界</h2></CardHeader><CardContent className="space-y-3 text-sm leading-6 text-muted-foreground"><p>暂不支持扫描版 PDF / OCR、旧版 .ppt / .doc 或多文档合并。</p><p>PDF 页码、PPTX 幻灯片、DOCX 逻辑位置各有不同；阅读页会说明来源与提取限制。</p><p>自主核对是你的主观记录，不是系统评分或掌握证明。</p></CardContent></Card>
        </aside>
      </div>
    </div>
  )
}
