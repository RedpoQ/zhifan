import { useRef, useState } from 'react'
import { Loader2, Plus, Upload } from 'lucide-react'

import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { uploadDocument } from '@/lib/api'
import type { UploadDocumentResponse } from '@/lib/api-types'

const MAX_FILE_SIZE = 10 * 1024 * 1024

const ALLOWED_EXTENSIONS = ['.pdf', '.md', '.markdown', '.pptx', '.docx']

const ACCEPT_ATTRIBUTE = 'application/pdf,.pdf,.md,.markdown,application/vnd.openxmlformats-officedocument.presentationml.presentation,.pptx,application/vnd.openxmlformats-officedocument.wordprocessingml.document,.docx'

function isAllowedFile(file: File): { allowed: true } | { allowed: false; message: string } {
  const name = file.name.toLowerCase()

  if (name.endsWith('.ppt')) {
    return { allowed: false, message: '暂不支持旧版 .ppt 格式，请转换为 .pptx 后上传' }
  }

  if (name.endsWith('.doc')) {
    return { allowed: false, message: '暂不支持 .doc，请转换为 .docx 后上传' }
  }

  const ext = ALLOWED_EXTENSIONS.find((e) => name.endsWith(e))
  if (!ext) {
    return { allowed: false, message: '支持的格式：PDF / Markdown / PPTX / DOCX' }
  }

  return { allowed: true }
}

type UploadCardProps = {
  onUploadStart?: (payload: { fileName: string }) => void
  onUploadSuccess?: (result: UploadDocumentResponse) => void
  onUploadError?: (payload: { fileName?: string; message: string }) => void
}

type UploadStatus = 'idle' | 'uploading' | 'failed'

export function UploadCard({ onUploadStart, onUploadSuccess, onUploadError }: UploadCardProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const uploadInFlight = useRef(false)

  const [status, setStatus] = useState<UploadStatus>('idle')
  const [isDragActive, setIsDragActive] = useState(false)
  const [activeFileName, setActiveFileName] = useState('')
  const [errorMessage, setErrorMessage] = useState('')

  function openPicker() {
    if (status === 'uploading') return
    fileInputRef.current?.click()
  }

  function resetInput() {
    if (fileInputRef.current) {
      fileInputRef.current.value = ''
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

    const fileCheck = isAllowedFile(file)
    if (!fileCheck.allowed) {
      setStatus('failed')
      setActiveFileName(file.name)
      setErrorMessage(fileCheck.message)
      onUploadError?.({ fileName: file.name, message: fileCheck.message })
      resetInput()
      return
    }

    if (file.size > MAX_FILE_SIZE) {
      const message = '文件过大，当前最大支持 10MB'
      setStatus('failed')
      setActiveFileName(file.name)
      setErrorMessage(message)
      onUploadError?.({ fileName: file.name, message })
      resetInput()
      return
    }

    void startUpload(file)
  }

  function handleFileChange(event: React.ChangeEvent<HTMLInputElement>) {
    validateAndUpload(event.target.files?.[0] ?? null)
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
      const message = '每次仅支持上传一个文件，请逐份导入。'
      setStatus('failed')
      setErrorMessage(message)
      onUploadError?.({ message })
      return
    }
    validateAndUpload(event.dataTransfer.files?.[0] ?? null)
  }

  return (
    <Card>
      <CardContent className="p-5 sm:p-6">
        <div
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={[
            'flex flex-col items-center justify-center rounded-lg border-2 border-dashed px-4 py-8 text-center transition-colors',
            isDragActive ? 'border-primary bg-surface-container-low' : 'border-border bg-background',
          ].join(' ')}
          aria-busy={status === 'uploading'}
        >
          <Input
            ref={fileInputRef}
            aria-label="上传资料文件"
            type="file"
            tabIndex={-1}
            accept={ACCEPT_ATTRIBUTE}
            onChange={handleFileChange}
            className="hidden"
            disabled={status === 'uploading'}
          />
          <div className="mb-4 rounded-xl bg-surface-container-low p-3 text-primary" aria-hidden="true">
            {status === 'uploading' ? <Loader2 className="h-6 w-6 motion-safe:animate-spin" /> : <Upload className="h-6 w-6" />}
          </div>
          <h2 className="text-lg font-semibold text-foreground">导入一份学习资料</h2>
          <p className="mt-2 max-w-lg text-sm leading-6 text-muted-foreground">
            拖拽文件到这里，或选择本地文件。支持 PDF / Markdown / PPTX / DOCX，单个文件不超过 10MB。
          </p>
          <Button
            variant="primary"
            type="button"
            data-state={status}
            onClick={openPicker}
            disabled={status === 'uploading'}
            className="mt-5"
          >
            {status === 'uploading' ? <Loader2 className="h-4 w-4 motion-safe:animate-spin" /> : <Plus className="h-4 w-4" />}
            {status === 'uploading' ? '上传中' : '选择文件'}
          </Button>
          <p className="mt-3 text-xs text-muted-foreground">无需配置 AI 即可导入、阅读与主动回忆。</p>
        </div>
        {status === 'uploading' && (
          <p role="status" className="mt-4 break-words text-sm text-muted-foreground">
            正在上传 {activeFileName}，等待后端返回解析状态；暂无可验证的进度百分比。
          </p>
        )}
        {status === 'failed' && errorMessage && (
          <Alert variant="destructive" className="mt-4">
            <p className="mb-1 font-medium">上传未完成</p>
            <AlertDescription>{errorMessage}</AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  )
}
