import { useRef, useState } from 'react'
import { Loader2, Plus, Upload, XCircle } from 'lucide-react'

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
    }
  }

  function validateAndUpload(file: File | null) {
    if (!file) {
      const message = '未选择文件'
      setStatus('failed')
      setErrorMessage(message)
      onUploadError?.({ message })
      return
    }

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
    if (status === 'uploading') return
    validateAndUpload(event.dataTransfer.files?.[0] ?? null)
  }

  return (
    <section className="rounded-xl border border-[#e2e8f0] bg-white p-6 shadow-[0_4px_12px_rgba(0,0,0,0.03)]">
      <div
        role="button"
        tabIndex={0}
        onClick={openPicker}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            openPicker()
          }
        }}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={[
          'flex min-h-[308px] cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-10 text-center transition-colors',
          status === 'uploading'
            ? 'border-[#cbd5e1] bg-[#f8fafc]'
            : isDragActive
              ? 'border-[#1d4ed8] bg-[#dce1ff]/30'
              : 'border-[#cbd5e1] bg-white hover:border-[#1d4ed8]',
        ].join(' ')}
        aria-disabled={status === 'uploading'}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPT_ATTRIBUTE}
          onChange={handleFileChange}
          className="hidden"
          disabled={status === 'uploading'}
        />

        <div className="flex h-16 w-16 items-center justify-center rounded-full bg-[#dce1ff] text-[#0037b0]">
          {status === 'uploading' ? (
            <Loader2 className="h-8 w-8 animate-spin" />
          ) : (
            <Upload className="h-8 w-8" />
          )}
        </div>

        <div className="mt-8">
          <p className="text-[1.75rem] font-semibold tracking-[-0.01em] text-[#1a1b23] sm:text-[2rem]">
            {status === 'uploading'
              ? '正在上传并解析资料'
              : '拖拽 PDF / Markdown / PPTX / DOCX 到这里，或点击选择文件'}
          </p>
          <p className="mt-3 text-sm leading-7 text-[#434655]">
            {status === 'uploading'
              ? `${activeFileName || '当前文件'} 上传后会立即进入现有文档解析链路。`
              : '支持 PDF、Markdown、PPTX、DOCX 格式的单个文件上传，暂不支持扫描版 PDF 或多文档合并。'}
          </p>
        </div>

        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation()
            openPicker()
          }}
          disabled={status === 'uploading'}
          className="mt-8 inline-flex items-center gap-2 rounded-lg bg-[#0037b0] px-6 py-3 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {status === 'uploading' ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              上传中
            </>
          ) : (
            <>
              <Plus className="h-4 w-4" />
              选择文件
            </>
          )}
        </button>
      </div>

      {status === 'uploading' && (
        <div className="mt-4 rounded-xl border border-[#e2e8f0] bg-[#f8fafc] px-4 py-3">
          <p className="text-sm font-medium text-[#1a1b23]">{activeFileName}</p>
          <p className="mt-1 text-xs text-[#5d6478]">正在调用现有上传接口，请稍候。</p>
        </div>
      )}

      {status === 'failed' && errorMessage && (
        <div className="mt-4 flex items-start gap-3 rounded-xl border border-[#f2b8a6] bg-[#ffdad6] px-4 py-3 text-[#93000a]">
          <XCircle className="mt-0.5 h-5 w-5 shrink-0" />
          <div>
            <p className="text-sm font-semibold">上传失败</p>
            <p className="mt-1 text-sm leading-6">{errorMessage}</p>
          </div>
        </div>
      )}
    </section>
  )
}
