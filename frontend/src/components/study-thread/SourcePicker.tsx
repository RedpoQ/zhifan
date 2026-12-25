import { useCallback, useEffect, useId, useRef, useState, type ChangeEvent } from 'react'

import { Button } from '@/components/ui/button'
import { IMPORT_ACCEPT_ATTRIBUTE, validateImportFile } from '@/components/workspace/import-material'
import {
  generateLearningUnits,
  getDocumentById,
  getDocuments,
  getLearningUnits,
  uploadDocument,
} from '@/lib/api'
import type { DocumentListItem, LearningUnitResponse } from '@/lib/api-types'
import type { StudyThreadSourceRef } from '@/lib/clients/study-threads'

const PROCESSING_POLL_INTERVAL_MS = 1500
const PROCESSING_POLL_MAX_ATTEMPTS = 15

function delay(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    function onAbort() {
      window.clearTimeout(timer)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

async function pollDocumentUntilReady(documentId: string, signal?: AbortSignal): Promise<string> {
  for (let attempt = 0; attempt < PROCESSING_POLL_MAX_ATTEMPTS; attempt += 1) {
    await delay(PROCESSING_POLL_INTERVAL_MS, signal)
    const detail = await getDocumentById(documentId)
    if (detail.status === 'ready' || detail.status === 'failed') {
      return detail.status
    }
    if (detail.status !== 'processing') {
      return 'failed'
    }
  }
  return 'processing'
}

type SourcePickerProps = {
  initialSource?: StudyThreadSourceRef | null
  saving?: boolean
  submitLabel?: string
  confirmVariant?: 'primary' | 'secondary'
  onConfirm: (sourceRef: StudyThreadSourceRef | null) => void | Promise<void>
  onCancel?: () => void
}

export function SourcePicker({
  initialSource = null,
  saving = false,
  submitLabel = '确认绑定资料',
  confirmVariant = 'secondary',
  onConfirm,
  onCancel,
}: SourcePickerProps) {
  const docSelectId = useId()
  const unitSelectId = useId()
  const chunkSelectId = useId()
  const confirmHintId = useId()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const pollAbortRef = useRef<AbortController | null>(null)
  const mountedRef = useRef(true)
  const unitsRequestSeqRef = useRef(0)

  const [documents, setDocuments] = useState<DocumentListItem[]>([])
  const [docsLoading, setDocsLoading] = useState(true)
  const [docsError, setDocsError] = useState<string | null>(null)
  const [docsReloadTick, setDocsReloadTick] = useState(0)

  const [documentId, setDocumentId] = useState(initialSource?.documentId ?? '')
  const [units, setUnits] = useState<LearningUnitResponse[]>([])
  const [unitsLoading, setUnitsLoading] = useState(Boolean(initialSource?.documentId))
  const [unitsError, setUnitsError] = useState<string | null>(null)
  const [unitsLoadedForDoc, setUnitsLoadedForDoc] = useState<string | null>(null)
  const [unitsReloadTick, setUnitsReloadTick] = useState(0)

  const [learningUnitId, setLearningUnitId] = useState(initialSource?.learningUnitId ?? '')
  const [chunkId, setChunkId] = useState(initialSource?.chunkId ?? '')

  const [uploadPhase, setUploadPhase] = useState<'idle' | 'uploading' | 'processing' | 'error'>('idle')
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [uploadNotice, setUploadNotice] = useState<string | null>(null)

  const [organizingUnits, setOrganizingUnits] = useState(false)
  const [organizeError, setOrganizeError] = useState<string | null>(null)
  const [organizeNotice, setOrganizeNotice] = useState<string | null>(null)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      pollAbortRef.current?.abort()
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    getDocuments()
      .then((res) => {
        if (cancelled) return
        setDocuments(res.documents)
        setDocsError(null)
        setDocsLoading(false)
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setDocsError(reason instanceof Error ? reason.message : '读取资料列表失败')
        setDocsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [docsReloadTick])

  const selectedDoc = documents.find((doc) => doc.id === documentId) ?? null
  const selectedDocStatus = selectedDoc?.status ?? null
  const docProcessing = selectedDocStatus === 'processing'
  const docFailed = selectedDocStatus === 'failed'
  const uploadBusy = uploadPhase === 'uploading' || uploadPhase === 'processing'

  useEffect(() => {
    if (!documentId || docProcessing || docFailed) {
      return
    }
    const seq = (unitsRequestSeqRef.current += 1)
    let cancelled = false
    getLearningUnits(documentId)
      .then((res) => {
        if (cancelled || unitsRequestSeqRef.current !== seq) return
        setUnits(res.units)
        setUnitsError(null)
        setUnitsLoadedForDoc(documentId)
        setUnitsLoading(false)
      })
      .catch((reason: unknown) => {
        if (cancelled || unitsRequestSeqRef.current !== seq) return
        setUnits([])
        setUnitsError(reason instanceof Error ? reason.message : '读取学习单元失败')
        setUnitsLoadedForDoc(documentId)
        setUnitsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [documentId, docProcessing, docFailed, unitsReloadTick])

  const selectedUnit = units.find((u) => u.id === learningUnitId) ?? null
  const chunks = selectedUnit?.sourceRefs ?? []
  const selectedChunk = chunks.find((ref) => ref.chunkId === chunkId) ?? null
  const unitsResolvedForCurrent =
    Boolean(documentId) &&
    !docProcessing &&
    !docFailed &&
    !unitsLoading &&
    !unitsError &&
    unitsLoadedForDoc === documentId
  const hasNoUnits = unitsResolvedForCurrent && units.length === 0
  const canConfirm = Boolean(documentId && learningUnitId && !docProcessing && !docFailed)

  const handleSelectDocument = useCallback((nextDocId: string, nextDocStatus?: string | null) => {
    setDocumentId(nextDocId)
    setLearningUnitId('')
    setChunkId('')
    setUnits([])
    setUnitsError(null)
    setUnitsLoadedForDoc(null)
    setOrganizeError(null)
    setOrganizeNotice(null)
    const blocked = nextDocStatus === 'processing' || nextDocStatus === 'failed'
    setUnitsLoading(Boolean(nextDocId) && !blocked)
  }, [])

  function handleRetryLoadDocuments() {
    setDocsError(null)
    setDocsLoading(true)
    setDocsReloadTick((tick) => tick + 1)
  }

  function handleRefreshDocumentStatus() {
    setDocsError(null)
    setDocsLoading(true)
    setDocsReloadTick((tick) => tick + 1)
    if (documentId) {
      setUnitsError(null)
      setUnitsLoadedForDoc(null)
      setUnitsLoading(true)
      setUnitsReloadTick((tick) => tick + 1)
    }
  }

  function handleTriggerUpload() {
    if (uploadBusy || saving || organizingUnits) return
    fileInputRef.current?.click()
  }

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return

    setUploadError(null)
    setUploadNotice(null)
    setOrganizeError(null)
    setOrganizeNotice(null)

    const validation = validateImportFile(file)
    if (!validation.allowed) {
      setUploadPhase('error')
      setUploadError(validation.message)
      return
    }

    pollAbortRef.current?.abort()
    const controller = new AbortController()
    pollAbortRef.current = controller
    setUploadPhase('uploading')

    try {
      const uploaded = await uploadDocument(file)
      if (!mountedRef.current || controller.signal.aborted) return
      if (!uploaded.documentId) {
        throw new Error('上传成功但未返回资料 ID')
      }

      let finalStatus = uploaded.status
      if (finalStatus === 'processing') {
        setUploadPhase('processing')
        finalStatus = await pollDocumentUntilReady(uploaded.documentId, controller.signal)
        if (!mountedRef.current || controller.signal.aborted) return
      }

      if (finalStatus === 'failed') {
        throw new Error(uploaded.errorMessage || '资料解析失败，请检查文件后重试或取消返回继续学习。')
      }

      const fallbackDoc: DocumentListItem = {
        id: uploaded.documentId,
        title: uploaded.title || file.name,
        fileName: uploaded.fileName || file.name,
        pageCount: uploaded.pageCount,
        chunkCount: uploaded.chunkCount,
        status: finalStatus,
        createdAt: '',
      }

      const refreshed = await getDocuments().catch(() => null)
      if (!mountedRef.current || controller.signal.aborted) return
      if (refreshed) {
        const exists = refreshed.documents.some((doc) => doc.id === uploaded.documentId)
        setDocuments(exists ? refreshed.documents : [fallbackDoc, ...refreshed.documents])
      } else {
        setDocuments((prev) => {
          const exists = prev.some((doc) => doc.id === uploaded.documentId)
          return exists
            ? prev.map((doc) => (doc.id === uploaded.documentId ? fallbackDoc : doc))
            : [fallbackDoc, ...prev]
        })
      }
      setDocsError(null)
      setDocsLoading(false)
      handleSelectDocument(uploaded.documentId, finalStatus)
      if (finalStatus === 'ready') {
        setUnitsReloadTick((tick) => tick + 1)
        setUploadNotice(`已上传「${fallbackDoc.title}」，请继续选择学习单元。`)
      } else {
        setUploadNotice(`已上传「${fallbackDoc.title}」，资料仍在解析中，可稍后刷新状态。`)
      }
      setUploadPhase('idle')
    } catch (reason: unknown) {
      if (!mountedRef.current || controller.signal.aborted) return
      if (reason instanceof DOMException && reason.name === 'AbortError') return
      setUploadPhase('error')
      setUploadError(
        reason instanceof Error ? reason.message : '上传资料失败，可重试或取消返回继续学习。',
      )
    }
  }

  async function handleOrganizeUnits() {
    if (!documentId || docProcessing || docFailed || organizingUnits || uploadBusy || saving) return
    setOrganizingUnits(true)
    setOrganizeError(null)
    setOrganizeNotice(null)
    try {
      await generateLearningUnits(documentId)
      if (!mountedRef.current) return
      const refreshed = await getLearningUnits(documentId)
      if (!mountedRef.current) return
      const nextUnits = refreshed.units
      setUnits(nextUnits)
      setUnitsError(null)
      setUnitsLoadedForDoc(documentId)
      setUnitsLoading(false)
      const firstUnit =
        nextUnits.find((unit) => unit.status !== 'hidden' && unit.status !== 'merged') ??
        nextUnits[0] ??
        null
      if (firstUnit) {
        setLearningUnitId(firstUnit.id)
        setChunkId('')
        setOrganizeNotice(
          `已生成 ${nextUnits.length} 个学习单元，并默认选中「${firstUnit.title}」，点击确认即可绑定。`,
        )
      } else {
        setOrganizeError('已执行组织教学，但未生成可用学习单元。你可以更换其他资料，或取消返回继续学习。')
      }
    } catch (reason: unknown) {
      if (!mountedRef.current) return
      setOrganizeError(
        reason instanceof Error ? reason.message : '组织教学失败，可重试或取消返回继续学习。',
      )
    } finally {
      if (mountedRef.current) {
        setOrganizingUnits(false)
      }
    }
  }

  function handleConfirm() {
    if (!canConfirm) return
    void onConfirm({
      documentId,
      learningUnitId,
      ...(chunkId ? { chunkId } : {}),
    })
  }

  function handleCancelClick() {
    pollAbortRef.current?.abort()
    onCancel?.()
  }

  let selectionSummary: string
  if (!documentId) {
    selectionSummary = '未选择资料文档：请先选择已有资料或上传新资料。'
  } else if (docProcessing) {
    selectionSummary = '已选资料仍在解析中，暂时无法确认绑定。'
  } else if (docFailed) {
    selectionSummary = '已选资料解析失败，请重新上传或改选其他资料。'
  } else if (unitsLoading) {
    selectionSummary = '正在读取该资料的学习单元…'
  } else if (unitsError) {
    selectionSummary = '读取学习单元失败，暂时无法确认绑定。'
  } else if (hasNoUnits) {
    selectionSummary = '已选资料尚无学习单元，请先点击「组织教学并生成单元」。'
  } else if (!learningUnitId) {
    selectionSummary = '已选资料，请选择一个学习单元后再确认绑定。'
  } else {
    const docLabel = selectedDoc?.title || selectedDoc?.fileName || documentId
    const unitLabel = selectedUnit?.title || learningUnitId
    const chunkLabel = selectedChunk ? `P.${selectedChunk.page}` : '整节单元'
    selectionSummary = `已选择：「${docLabel}」 · 「${unitLabel}」 · ${chunkLabel}，可确认绑定。`
  }

  return (
    <div className="space-y-3 rounded-card bg-[var(--surface)] p-4 text-sm text-[var(--ink)]">
      <input
        ref={fileInputRef}
        type="file"
        accept={IMPORT_ACCEPT_ATTRIBUTE}
        aria-label="选择要上传的资料文件"
        data-testid="source-picker-file-input"
        className="sr-only"
        onChange={(event) => {
          void handleFileChange(event)
        }}
      />

      {docsLoading && documents.length === 0 ? (
        <p className="text-xs text-[var(--muted)]">正在加载资料列表…</p>
      ) : docsError && documents.length === 0 ? (
        <div className="space-y-2">
          <p role="alert" className="text-xs text-[var(--error-text)]">
            {docsError}
          </p>
          <Button
            type="button"
            variant="secondary"
            className="h-8 min-h-0 px-3 text-xs"
            onClick={handleRetryLoadDocuments}
          >
            重试读取
          </Button>
        </div>
      ) : documents.length === 0 ? (
        <div className="space-y-2">
          <p className="text-xs text-[var(--muted)]">
            暂无已上传资料，可在此直接上传资料，或先取消返回继续无资料学习。
          </p>
          <p className="text-xs text-[var(--muted)]">
            支持格式：PDF / Markdown / PPTX / DOCX（最大 10MB）。
          </p>
          <Button
            type="button"
            variant={confirmVariant}
            className="h-8 min-h-0 px-3 text-xs"
            disabled={uploadBusy || saving || organizingUnits}
            onClick={handleTriggerUpload}
          >
            {uploadPhase === 'uploading'
              ? '正在上传资料…'
              : uploadPhase === 'processing'
                ? '正在解析资料…'
                : '上传资料'}
          </Button>
        </div>
      ) : (
        <>
          <div className="space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor={docSelectId} className="block text-xs font-medium text-[var(--secondary)]">
                资料文档
              </label>
              <Button
                type="button"
                variant="secondary"
                className="h-7 min-h-0 px-2 text-xs"
                disabled={uploadBusy || saving || organizingUnits}
                onClick={handleTriggerUpload}
              >
                {uploadPhase === 'uploading'
                  ? '正在上传…'
                  : uploadPhase === 'processing'
                    ? '正在解析…'
                    : '上传新资料'}
              </Button>
            </div>
            <select
              id={docSelectId}
              value={documentId}
              disabled={uploadBusy || saving || organizingUnits}
              onChange={(event) => {
                const nextDocId = event.target.value
                const nextDoc = documents.find((doc) => doc.id === nextDocId)
                handleSelectDocument(nextDocId, nextDoc?.status ?? null)
              }}
              className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            >
              <option value="">不绑定资料</option>
              {documents.map((doc) => (
                <option key={doc.id} value={doc.id}>
                  {doc.title || doc.fileName}
                  {doc.status === 'processing'
                    ? '（解析中）'
                    : doc.status === 'failed'
                      ? '（解析失败）'
                      : ''}
                </option>
              ))}
            </select>
          </div>

          {documentId && (
            <div className="space-y-2">
              <label htmlFor={unitSelectId} className="block text-xs font-medium text-[var(--secondary)]">
                学习单元
              </label>
              {docProcessing ? (
                <div
                  role="status"
                  data-testid="source-picker-doc-processing"
                  className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3 text-xs text-[var(--secondary)]"
                >
                  <p>该资料仍在解析中，暂时无法选择学习单元；可稍后刷新状态，或取消返回继续学习。</p>
                  <Button
                    type="button"
                    variant="secondary"
                    className="h-7 min-h-0 px-2 text-xs"
                    disabled={docsLoading || uploadBusy || saving}
                    onClick={handleRefreshDocumentStatus}
                  >
                    {docsLoading ? '刷新中…' : '刷新状态'}
                  </Button>
                </div>
              ) : docFailed ? (
                <p
                  role="alert"
                  data-testid="source-picker-doc-failed"
                  className="rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] p-3 text-xs text-[var(--error-text)]"
                >
                  该资料解析失败，无法生成学习单元。你可以重新上传文件、改选其他资料，或取消返回继续学习。
                </p>
              ) : unitsLoading ? (
                <p className="text-xs text-[var(--muted)]">正在读取学习单元…</p>
              ) : unitsError ? (
                <p role="alert" className="text-xs text-[var(--error-text)]">
                  {unitsError}
                </p>
              ) : hasNoUnits ? (
                <div
                  data-testid="source-picker-no-units"
                  className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3 text-xs text-[var(--secondary)]"
                >
                  <p>这份资料还没有组织学习单元。组织后会按资料结构拆出学习单元，完成后即可确认绑定。</p>
                  <Button
                    type="button"
                    variant="secondary"
                    className="h-8 min-h-0 px-3 text-xs"
                    disabled={organizingUnits || uploadBusy || saving}
                    onClick={() => {
                      void handleOrganizeUnits()
                    }}
                  >
                    {organizingUnits ? '正在组织教学…' : '组织教学并生成单元'}
                  </Button>
                </div>
              ) : (
                <select
                  id={unitSelectId}
                  value={learningUnitId}
                  disabled={uploadBusy || saving || organizingUnits}
                  onChange={(event) => {
                    setLearningUnitId(event.target.value)
                    setChunkId('')
                  }}
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                >
                  <option value="">请选择学习单元</option>
                  {units.map((unit) => (
                    <option key={unit.id} value={unit.id}>
                      {unit.title}
                    </option>
                  ))}
                </select>
              )}
              {organizeError && (
                <p role="alert" data-testid="source-picker-organize-error" className="text-xs text-[var(--error-text)]">
                  {organizeError}
                </p>
              )}
              {organizeNotice && (
                <p role="status" data-testid="source-picker-organize-notice" className="text-xs text-[var(--success-text)]">
                  {organizeNotice}
                </p>
              )}
            </div>
          )}

          {learningUnitId && chunks.length > 0 && (
            <div className="space-y-1">
              <label htmlFor={chunkSelectId} className="block text-xs font-medium text-[var(--secondary)]">
                定位段落（可选）
              </label>
              <select
                id={chunkSelectId}
                value={chunkId}
                disabled={uploadBusy || saving || organizingUnits}
                onChange={(event) => setChunkId(event.target.value)}
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              >
                <option value="">整节单元</option>
                {chunks.map((ref) => (
                  <option key={ref.chunkId} value={ref.chunkId}>
                    P.{ref.page} · {ref.excerpt.slice(0, 36)}
                  </option>
                ))}
              </select>
            </div>
          )}

          <p id={confirmHintId} data-testid="source-picker-selection-status" className="text-xs text-[var(--secondary)]">
            {selectionSummary}
          </p>
        </>
      )}

      {uploadPhase === 'uploading' && (
        <p role="status" data-testid="source-picker-upload-status" className="text-xs text-[var(--secondary)]">
          正在上传资料，请稍候…
        </p>
      )}
      {uploadPhase === 'processing' && (
        <p role="status" data-testid="source-picker-upload-status" className="text-xs text-[var(--secondary)]">
          资料已上传，正在解析内容…
        </p>
      )}
      {uploadNotice && uploadPhase === 'idle' && (
        <p role="status" data-testid="source-picker-upload-notice" className="text-xs text-[var(--secondary)]">
          {uploadNotice}
        </p>
      )}
      {uploadError && (
        <p role="alert" data-testid="source-picker-upload-error" className="text-xs text-[var(--error-text)]">
          {uploadError}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        {documents.length > 0 && (
          <Button
            type="button"
            variant={confirmVariant}
            disabled={saving || uploadBusy || organizingUnits || !canConfirm}
            aria-describedby={confirmHintId}
            onClick={handleConfirm}
          >
            {saving ? '保存中…' : submitLabel}
          </Button>
        )}
        {initialSource && (
          <Button
            type="button"
            variant="ghost"
            disabled={saving || uploadBusy || organizingUnits}
            onClick={() => void onConfirm(null)}
          >
            解除绑定
          </Button>
        )}
        {onCancel && (
          <Button type="button" variant="ghost" disabled={saving} onClick={handleCancelClick}>
            取消
          </Button>
        )}
      </div>
    </div>
  )
}
