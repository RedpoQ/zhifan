import { useRef, useState } from 'react'
import { FolderUp, Loader2, Plus, Upload } from 'lucide-react'

import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { Input } from '@/components/ui/input'
import {
  IMPORT_ACCEPT_ATTRIBUTE,
  importFolderMaterials,
  validateImportFile,
  type FolderImportOutcome,
} from '@/components/workspace/import-material'
import { uploadDocument } from '@/lib/api'
import type { UploadDocumentResponse } from '@/lib/api-types'

type UploadCardProps = {
  onUploadStart?: (payload: { fileName: string }) => void
  onUploadSuccess?: (result: UploadDocumentResponse) => void
  onUploadError?: (payload: { fileName?: string; message: string }) => void
  /** Fired whenever a folder/multi-file import settles, so the list can be re-read. */
  onBatchImportSettled?: (payload: { importedCount: number; failedCount: number }) => void
}

type UploadStatus = 'idle' | 'uploading' | 'failed'

type RejectedFile = { fileName: string; message: string }

type BatchState =
  | { status: 'idle' }
  | { status: 'importing'; total: number; prepared: number }
  | { status: 'done'; outcome: FolderImportOutcome; rejected: RejectedFile[] }
  | { status: 'failed'; total: number; message: string; rejected: RejectedFile[] }

/**
 * Directory input props. `webkitdirectory` is the browser-standard way to pick a
 * folder (and the desktop webview is a browser), so one entry serves both targets
 * with no separate native dialog command.
 */
const DIRECTORY_INPUT_PROPS: Record<string, string> = { webkitdirectory: '', directory: '' }

export function UploadCard({
  onUploadStart,
  onUploadSuccess,
  onUploadError,
  onBatchImportSettled,
}: UploadCardProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const folderInputRef = useRef<HTMLInputElement>(null)
  const uploadInFlight = useRef(false)
  const batchInFlight = useRef(false)

  const [status, setStatus] = useState<UploadStatus>('idle')
  const [isDragActive, setIsDragActive] = useState(false)
  const [activeFileName, setActiveFileName] = useState('')
  const [errorMessage, setErrorMessage] = useState('')
  const [batch, setBatch] = useState<BatchState>({ status: 'idle' })

  function openPicker() {
    if (status === 'uploading') return
    fileInputRef.current?.click()
  }

  function openFolderPicker() {
    if (batch.status === 'importing') return
    folderInputRef.current?.click()
  }

  function resetInput() {
    if (fileInputRef.current) {
      fileInputRef.current.value = ''
    }
  }

  function resetFolderInput() {
    if (folderInputRef.current) {
      folderInputRef.current.value = ''
    }
  }

  async function startUpload(file: File) {
    if (uploadInFlight.current) return
    uploadInFlight.current = true
    setStatus('uploading')
    setActiveFileName(file.name)
    setErrorMessage('')
    onUploadStart?.({ fileName: file.name })

    try {
      const response = await uploadDocument(file)
      setStatus('idle')
      setActiveFileName('')
      onUploadSuccess?.(response)
      resetInput()
    } catch (error) {
      const message = error instanceof Error ? error.message : '上传失败，请稍后重试'
      setStatus('failed')
      setErrorMessage(message)
      onUploadError?.({ fileName: file.name, message })
      resetInput()
    } finally {
      uploadInFlight.current = false
    }
  }

  function validateAndUpload(file: File | null) {
    // Cancelling the native picker is not an upload failure.
    if (!file || uploadInFlight.current) return

    const check = validateImportFile(file)
    if (!check.allowed) {
      setStatus('failed')
      setActiveFileName(file.name)
      setErrorMessage(check.message)
      onUploadError?.({ fileName: file.name, message: check.message })
      resetInput()
      return
    }

    void startUpload(file)
  }

  function handleFileChange(event: React.ChangeEvent<HTMLInputElement>) {
    validateAndUpload(event.target.files?.[0] ?? null)
  }

  async function startFolderImport(selected: File[]) {
    if (batchInFlight.current || selected.length === 0) return

    // The same per-file rule as the single picker, applied locally so an
    // unsupported file is reported before anything is uploaded.
    const accepted: File[] = []
    const rejected: RejectedFile[] = []
    for (const file of selected) {
      const check = validateImportFile(file)
      if (check.allowed) accepted.push(file)
      else rejected.push({ fileName: file.name, message: check.message })
    }
    if (accepted.length === 0) {
      setBatch({
        status: 'failed',
        total: selected.length,
        message: '选中的文件都不支持导入，没有发出请求。',
        rejected,
      })
      onBatchImportSettled?.({ importedCount: 0, failedCount: rejected.length })
      resetFolderInput()
      return
    }

    batchInFlight.current = true
    setBatch({ status: 'importing', total: accepted.length, prepared: 0 })
    try {
      const outcome = await importFolderMaterials(accepted, {
        onProgress: (prepared, total) => setBatch({ status: 'importing', total, prepared }),
      })
      setBatch({ status: 'done', outcome, rejected })
      onBatchImportSettled?.({
        importedCount: outcome.response.importedCount,
        failedCount: outcome.response.failedCount + rejected.length,
      })
    } catch (error) {
      const message = error instanceof Error ? error.message : '批量导入失败，请稍后重试'
      setBatch({ status: 'failed', total: accepted.length, message, rejected })
      onBatchImportSettled?.({ importedCount: 0, failedCount: accepted.length + rejected.length })
    } finally {
      batchInFlight.current = false
      resetFolderInput()
    }
  }

  function handleFolderChange(event: React.ChangeEvent<HTMLInputElement>) {
    void startFolderImport(Array.from(event.target.files ?? []))
  }

  function handleDragOver(event: React.DragEvent<HTMLDivElement>) {
    event.preventDefault()
    if (status === 'uploading') return
    setIsDragActive(true)
  }

  function handleDragLeave(event: React.DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setIsDragActive(false)
  }

  function handleDrop(event: React.DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setIsDragActive(false)
    if (uploadInFlight.current) return
    if (event.dataTransfer.files.length > 1) {
      const message = '每次仅支持上传一个文件；多个文件请用「导入文件夹」。'
      setStatus('failed')
      setErrorMessage(message)
      onUploadError?.({ message })
      return
    }
    validateAndUpload(event.dataTransfer.files?.[0] ?? null)
  }

  return (
    <div className="space-y-4">
      <div
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={[
          'flex flex-col items-center justify-center rounded-panel border border-dashed px-6 py-8 text-center transition-colors',
          isDragActive ? 'border-[var(--primary)] bg-[var(--surface-container-low)]' : 'border-[var(--border-strong)] bg-[var(--panel-bg)]',
        ].join(' ')}
        aria-busy={status === 'uploading' || batch.status === 'importing'}
        data-testid="upload-dropzone"
      >
        <Input
          ref={fileInputRef}
          aria-label="上传资料文件"
          type="file"
          tabIndex={-1}
          accept={IMPORT_ACCEPT_ATTRIBUTE}
          onChange={handleFileChange}
          className="hidden"
          disabled={status === 'uploading'}
        />
        <Input
          ref={folderInputRef}
          aria-label="导入资料文件夹"
          type="file"
          tabIndex={-1}
          multiple
          accept={IMPORT_ACCEPT_ATTRIBUTE}
          onChange={handleFolderChange}
          className="hidden"
          disabled={batch.status === 'importing'}
          {...DIRECTORY_INPUT_PROPS}
        />
        <Icon
          icon={status === 'uploading' || batch.status === 'importing' ? Loader2 : Upload}
          className="mb-3 text-[var(--primary)]"
          iconClassName={status === 'uploading' || batch.status === 'importing' ? 'motion-safe:animate-spin' : undefined}
        />
        <h2 className="text-lg font-semibold text-foreground">导入学习资料</h2>
        <p className="mt-2 max-w-[52ch] text-sm leading-relaxed text-muted-foreground">
          拖拽单个文件到这里，或选择一个文件夹批量导入（PDF / Markdown / PPTX / DOCX，单份上限 10MB）。
          一个 Markdown 文件就是一份资料。
        </p>
        <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
          <Button
            variant="primary"
            type="button"
            data-state={status}
            onClick={openPicker}
            disabled={status === 'uploading'}
          >
            <Icon
              icon={status === 'uploading' ? Loader2 : Plus}
              className="h-5 w-5"
              iconClassName={status === 'uploading' ? 'motion-safe:animate-spin' : undefined}
            />
            {status === 'uploading' ? '上传中' : '选择文件'}
          </Button>
          <Button
            variant="secondary"
            type="button"
            data-state={batch.status}
            onClick={openFolderPicker}
            disabled={batch.status === 'importing'}
          >
            <Icon
              icon={batch.status === 'importing' ? Loader2 : FolderUp}
              className="h-5 w-5"
              iconClassName={batch.status === 'importing' ? 'motion-safe:animate-spin' : undefined}
            />
            {batch.status === 'importing' ? '导入中' : '导入文件夹'}
          </Button>
        </div>
        <p className="mt-3 text-xs text-muted-foreground">无需配置 AI 即可导入、阅读与主动回忆。</p>
      </div>
      {status === 'uploading' && (
        <p role="status" className="break-words text-sm text-muted-foreground">
          正在上传 {activeFileName}，等待后端返回解析状态；暂无可验证的进度百分比。
        </p>
      )}
      {status === 'failed' && errorMessage && (
        <Alert variant="destructive">
          <p className="mb-1 font-medium">上传未完成</p>
          <AlertDescription>{errorMessage}</AlertDescription>
        </Alert>
      )}

      {batch.status === 'importing' && (
        <p role="status" className="break-words text-sm text-muted-foreground">
          已读取 {batch.prepared}/{batch.total} 份资料；读取完一次性提交，后端逐份返回结果。
        </p>
      )}

      {(batch.status === 'done' || batch.status === 'failed') && (
        <FolderImportReport batch={batch} />
      )}
    </div>
  )
}

function FolderImportReport({
  batch,
}: {
  batch: Extract<BatchState, { status: 'done' | 'failed' }>
}) {
  const rejected = batch.rejected
  const response = batch.status === 'done' ? batch.outcome.response : null
  const imported = response?.imported ?? []
  const failures = response?.failed ?? []
  const failedCount = failures.length + rejected.length

  return (
    <section
      className="space-y-3 rounded-panel border border-[var(--border-soft)] p-4"
      data-batch-status={batch.status}
      data-batch-imported={response?.importedCount ?? 0}
      data-batch-existing={response?.existingCount ?? 0}
      data-batch-failed={failedCount}
      data-batch-units={response?.unitCount ?? 0}
      aria-live="polite"
    >
      <p className="text-sm font-medium text-foreground">
        {batch.status === 'failed'
          ? '本次批量导入未完成'
          : `本次导入 ${response?.importedCount ?? 0} 份资料（新建 ${response?.createdCount ?? 0} · 已存在 ${response?.existingCount ?? 0} · 失败 ${failedCount}），共 ${response?.unitCount ?? 0} 个单元`}
      </p>
      {batch.status === 'failed' && (
        <p role="alert" className="text-sm text-[var(--error-text)]">
          {batch.message}（已选 {batch.total} 份，没有产生资料）
        </p>
      )}
      {batch.status === 'done' && response?.importedCount === 0 && (
        <p role="alert" className="text-sm text-[var(--error-text)]">
          没有资料被导入，请按下面的原因逐份处理后重试。
        </p>
      )}
      {batch.status === 'done' && batch.outcome.onDemand && imported.length > 0 && (
        <p className="text-xs text-muted-foreground">
          当前开关是「按需教学组织」：本次只产生可读资料，单元在你点「组织教学」后才生成。
        </p>
      )}
      {imported.length > 0 && (
        <ul className="space-y-1 text-xs text-muted-foreground">
          {imported.map((item) => (
            <li
              key={`${item.documentId}-${item.fileName}`}
              data-batch-item-status={item.status}
              data-batch-item-units={item.unitCount}
              data-material-id={item.documentId}
              className="break-words"
            >
              <span className="text-[var(--ink)]">{item.relativePath || item.fileName}</span>
              {' · '}
              {item.status === 'created' ? '新建资料' : '已存在，未产生副本'}
              {' · '}
              {item.unitCount} 个单元
              {item.organization.status === 'failed' && item.organization.message
                ? ` · 单元生成失败：${item.organization.message}`
                : ''}
            </li>
          ))}
        </ul>
      )}
      {failures.length > 0 && (
        <ul className="space-y-1 text-xs text-[var(--error-text)]">
          {failures.map((failure) => (
            <li key={`${failure.code}-${failure.fileName}`} data-batch-failure-code={failure.code} className="break-words">
              {failure.relativePath || failure.fileName} · {failure.message}（{failure.code}）
            </li>
          ))}
        </ul>
      )}
      {rejected.length > 0 && (
        <ul className="space-y-1 text-xs text-[var(--error-text)]">
          {rejected.map((file) => (
            <li key={`rejected-${file.fileName}`} data-batch-failure-code="CLIENT_REJECTED" className="break-words">
              {file.fileName} · {file.message}（CLIENT_REJECTED）
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
