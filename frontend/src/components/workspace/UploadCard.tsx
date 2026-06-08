import { useRef, useState } from 'react'
import { FileText, Upload, CheckCircle2, XCircle, Loader2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { uploadDocument } from '@/lib/api'
import type { UploadDocumentResponse } from '@/lib/api-types'

type UploadStatus = 'idle' | 'uploading' | 'success' | 'error'

const MAX_FILE_SIZE = 10 * 1024 * 1024 // 10MB

type UploadCardProps = {
  onUploadSuccess?: (result: UploadDocumentResponse) => void
}

export function UploadCard({ onUploadSuccess }: UploadCardProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [status, setStatus] = useState<UploadStatus>('idle')
  const [result, setResult] = useState<UploadDocumentResponse | null>(null)
  const [errorMessage, setErrorMessage] = useState('')

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0] ?? null
    if (!file) return

    if (!file.name.toLowerCase().endsWith('.pdf')) {
      setStatus('error')
      setErrorMessage('只支持 PDF 文件')
      setSelectedFile(null)
      return
    }

    if (file.size > MAX_FILE_SIZE) {
      setStatus('error')
      setErrorMessage('文件过大，当前最大支持 10MB')
      setSelectedFile(null)
      return
    }

    setSelectedFile(file)
    setStatus('idle')
    setErrorMessage('')
    setResult(null)
  }

  async function handleUpload() {
    if (!selectedFile) return

    setStatus('uploading')
    setErrorMessage('')

    try {
      const response = await uploadDocument(selectedFile, title || undefined)
      setResult(response)
      setStatus('success')
      onUploadSuccess?.(response)
    } catch (err) {
      setStatus('error')
      setErrorMessage(err instanceof Error ? err.message : '上传失败，请稍后重试')
    }
  }

  function handleReset() {
    setSelectedFile(null)
    setTitle('')
    setStatus('idle')
    setResult(null)
    setErrorMessage('')
    if (fileInputRef.current) {
      fileInputRef.current.value = ''
    }
  }

  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
      <p className="text-lg font-semibold text-[var(--ink)]">上传 PDF</p>
      <p className="mt-2 text-sm text-[var(--secondary)]">
        选择本地 PDF 文件，上传后自动解析并建立索引。
      </p>

      <div className="mt-5 space-y-4">
        {/* 文件选择 */}
        <div>
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf"
            onChange={handleFileChange}
            className="block w-full text-sm text-[var(--secondary)]
              file:mr-4 file:rounded-full file:border-0 file:bg-[var(--surface-soft)] file:px-4 file:py-2 file:text-sm file:font-medium file:text-[var(--primary-dark)]
              hover:file:bg-[var(--border-green)]"
          />
        </div>

        {/* title 输入 */}
        <div>
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="文档标题（不填写则使用文件名）"
            className="w-full rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3 text-sm text-[var(--ink)] placeholder:text-[var(--muted)] focus:border-[var(--primary)] focus:outline-none"
          />
        </div>

        {/* 上传按钮 */}
        <div className="flex gap-3">
          <Button onClick={handleUpload} disabled={!selectedFile || status === 'uploading'}>
            {status === 'uploading' ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                上传中...
              </>
            ) : (
              <>
                <Upload className="mr-2 h-4 w-4" />
                上传
              </>
            )}
          </Button>
          {(status === 'success' || status === 'error') && (
            <Button variant="secondary" onClick={handleReset}>
              重新选择
            </Button>
          )}
        </div>
      </div>

      {/* 错误提示 */}
      {status === 'error' && errorMessage && (
        <div className="mt-5 flex items-start gap-3 rounded-2xl border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-4">
          <XCircle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--error-text)]" />
          <div>
            <p className="text-sm font-medium text-[var(--error-text)]">上传失败</p>
            <p className="mt-1 text-sm text-[var(--error-text)]">{errorMessage}</p>
          </div>
        </div>
      )}

      {/* 成功展示 */}
      {status === 'success' && result && (
        <div className="mt-5 rounded-2xl border border-[var(--success-border)] bg-[var(--success-bg)] px-5 py-4">
          <div className="flex items-center gap-3">
            <CheckCircle2 className="h-5 w-5 text-[var(--success-text)]" />
            <p className="text-sm font-medium text-[var(--success-text)]">上传成功</p>
          </div>

          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <InfoItem label="文档编号" value={result.documentId ?? '-'} />
            <InfoItem label="标题" value={result.title} />
            <InfoItem label="文件名" value={result.fileName} />
            <InfoItem label="状态" value={result.status === 'ready' ? '已完成' : result.status} />
            <InfoItem label="页数" value={String(result.pageCount)} />
            <InfoItem label="片段数" value={String(result.chunkCount)} />
          </div>
        </div>
      )}

      {/* 已选文件信息 */}
      {selectedFile && status === 'idle' && (
        <div className="mt-5 flex items-center gap-3 rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-3">
          <FileText className="h-5 w-5 text-[var(--primary)]" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-[var(--ink)]">{selectedFile.name}</p>
            <p className="text-xs text-[var(--muted)]">
              {(selectedFile.size / 1024 / 1024).toFixed(2)} MB
            </p>
          </div>
        </div>
      )}
    </section>
  )
}

function InfoItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline gap-2">
      <span className="shrink-0 text-xs text-[var(--muted)]">{label}</span>
      <span className="truncate text-sm font-medium text-[var(--ink)]">{value}</span>
    </div>
  )
}
