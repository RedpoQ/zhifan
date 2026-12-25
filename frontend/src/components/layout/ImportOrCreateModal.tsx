import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router-dom'
import { FileUp, HelpCircle, StickyNote, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import {
  IMPORT_ACCEPT_ATTRIBUTE,
  importMaterialToWorkbench,
  validateImportFile,
} from '@/components/workspace/import-material'
import {
  createStudyThread,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
} from '@/lib/clients/study-threads'
import { studyThreadPath } from '@/lib/routes'
import { useSlidingIndicator } from '@/lib/use-sliding-indicator'

type ModalTab = 'upload' | 'question' | 'snippet'

interface ImportOrCreateModalProps {
  open: boolean
  onClose: () => void
  onImported?: () => void
}

export function ImportOrCreateModal({ open, onClose, onImported }: ImportOrCreateModalProps) {
  if (!open) return null
  return <ImportOrCreateDialog onClose={onClose} onImported={onImported} />
}

function ImportOrCreateDialog({
  onClose,
  onImported,
}: Omit<ImportOrCreateModalProps, 'open'>) {
  const navigate = useNavigate()
  const dialogRef = useRef<HTMLDivElement>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const restoreFocusOnUnmountRef = useRef(true)

  const [tab, setTab] = useState<ModalTab>('upload')
  const {
    containerRef: tablistRef,
    indicatorRef: tabIndicatorRef,
    ready: tabIndicatorReady,
    indicatorStyle: tabIndicatorStyle,
  } = useSlidingIndicator({ activeKey: tab })
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [questionText, setQuestionText] = useState('')
  const [questionTitle, setQuestionTitle] = useState('')
  const [snippetText, setSnippetText] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [isDragActive, setIsDragActive] = useState(false)

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const frame = window.requestAnimationFrame(() => {
      closeButtonRef.current?.focus()
    })
    return () => {
      window.cancelAnimationFrame(frame)
      if (restoreFocusOnUnmountRef.current && previousFocus?.isConnected) {
        previousFocus.focus()
      }
    }
  }, [])

  useEffect(() => {
    function onWindowKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape' || submitting) return
      event.preventDefault()
      event.stopPropagation()
      onClose()
    }
    window.addEventListener('keydown', onWindowKeyDown)
    return () => window.removeEventListener('keydown', onWindowKeyDown)
  }, [onClose, submitting])

  function containFocus(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Tab') return
    const container = dialogRef.current
    if (!container) return
    const focusables = Array.from(
      container.querySelectorAll<HTMLElement>(
        'button:not(:disabled), [href], input:not([type="file"]):not(:disabled), textarea:not(:disabled), select:not(:disabled)',
      ),
    )
    const first = focusables[0]
    const last = focusables.at(-1)
    if (!first || !last) return
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }

  function selectUploadFile(file: File | null) {
    if (!file) {
      setSelectedFile(null)
      setError(null)
      return
    }
    const check = validateImportFile(file)
    if (!check.allowed) {
      setSelectedFile(null)
      setError(check.message)
      if (fileInputRef.current) fileInputRef.current.value = ''
      return
    }
    setSelectedFile(file)
    setError(null)
  }

  async function handleUploadSubmit(event: React.FormEvent) {
    event.preventDefault()
    if (!selectedFile || submitting) return
    const check = validateImportFile(selectedFile)
    if (!check.allowed) {
      setError(check.message)
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const target = await importMaterialToWorkbench(selectedFile)
      onImported?.()
      restoreFocusOnUnmountRef.current = false
      onClose()
      navigate(target.path)
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : '导入资料失败，请检查文件格式后重试')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleTextSubmit(event: React.FormEvent, mode: 'question' | 'snippet') {
    event.preventDefault()
    const body = (mode === 'question' ? questionText : snippetText).trim()
    if (!body || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      const derivedTitle =
        mode === 'question' && questionTitle.trim()
          ? questionTitle.trim()
          : body.split('\n')[0].slice(0, 32)
      const created = await createStudyThread({
        idempotencyKey: nextIdempotencyKey(`create-${mode}`),
        title: derivedTitle,
        problemStatement: body,
      })
      notifyStudyThreadsChanged()
      onImported?.()
      restoreFocusOnUnmountRef.current = false
      onClose()
      navigate(studyThreadPath(created.bundle.thread.id))
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : '创建学习主题失败，请重试')
    } finally {
      setSubmitting(false)
    }
  }

  const modalContent = (
    <div
      className="motion-backdrop-enter fixed inset-0 z-50 flex items-center justify-center bg-[var(--ink)]/30 p-4"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget && !submitting) onClose()
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="import-create-modal-title"
        onKeyDown={containFocus}
        className="motion-dialog-enter w-full max-w-lg rounded-panel border border-[var(--border)] bg-[var(--panel-bg)] p-5 shadow-panel"
      >
        <div className="flex items-center justify-between gap-3">
          <h2 id="import-create-modal-title" className="text-base font-semibold text-[var(--ink)]">
            导入资料或新建学习
          </h2>
          <Button
            ref={closeButtonRef}
            type="button"
            variant="ghost"
            className="h-8 min-h-0 w-8 p-0"
            aria-label="关闭弹窗"
            disabled={submitting}
            onClick={onClose}
          >
            <Icon icon={X} />
          </Button>
        </div>

        <div
          ref={(node) => {
            tablistRef.current = node
          }}
          className="relative mt-4 flex flex-wrap gap-1 rounded-control bg-[var(--surface-soft)] p-1"
          role="tablist"
        >
          {tabIndicatorReady ? (
            <span
              ref={tabIndicatorRef}
              aria-hidden="true"
              data-motion-indicator="import-create-tab"
              className="pointer-events-none absolute rounded-control bg-[var(--panel-bg)] shadow-card"
              style={tabIndicatorStyle}
            />
          ) : null}
          {(
            [
              { id: 'upload', label: '导入资料', icon: FileUp },
              { id: 'question', label: '输入问题', icon: HelpCircle },
              { id: 'snippet', label: '粘贴片段', icon: StickyNote },
            ] as const
          ).map((item) => {
            const active = tab === item.id
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={active}
                data-motion-active={active ? 'true' : undefined}
                onClick={() => {
                  setTab(item.id)
                  setError(null)
                }}
                className={`relative z-10 inline-flex flex-1 shrink-0 items-center justify-center gap-1 whitespace-nowrap rounded-control px-3 py-1 text-xs font-medium transition-colors ${
                  active
                    ? `${tabIndicatorReady ? 'bg-transparent' : 'bg-[var(--panel-bg)] shadow-card'} text-[var(--ink)]`
                    : 'text-[var(--secondary)] hover:text-[var(--ink)]'
                }`}
              >
                <Icon icon={item.icon} className="h-5 w-5" />
                {item.label}
              </button>
            )
          })}
        </div>

        {error && (
          <div
            role="alert"
            className="mt-3 rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
          >
            {error}
          </div>
        )}

        {tab === 'upload' && (
          <form onSubmit={handleUploadSubmit} className="mt-4 space-y-4">
            <div
              onDragOver={(event) => {
                event.preventDefault()
                if (!submitting) setIsDragActive(true)
              }}
              onDragLeave={(event) => {
                event.preventDefault()
                setIsDragActive(false)
              }}
              onDrop={(event) => {
                event.preventDefault()
                setIsDragActive(false)
                if (submitting) return
                if (event.dataTransfer.files.length > 1) {
                  setError('每次仅支持上传一个文件，请逐份导入。')
                  return
                }
                selectUploadFile(event.dataTransfer.files?.[0] ?? null)
              }}
              className={`rounded-card border border-dashed p-5 text-center transition-colors ${
                isDragActive
                  ? 'border-[var(--primary)] bg-[var(--surface-container-low)]'
                  : 'border-[var(--field-border)] bg-[var(--surface)]'
              }`}
            >
              <input
                ref={fileInputRef}
                aria-label="选择要导入的资料文件"
                type="file"
                accept={IMPORT_ACCEPT_ATTRIBUTE}
                className="sr-only"
                onChange={(event) => {
                  selectUploadFile(event.target.files?.[0] ?? null)
                }}
              />
              <p className="text-sm font-medium text-[var(--ink)]">
                {selectedFile ? selectedFile.name : '支持 PDF、Markdown、PPTX、DOCX 资料'}
              </p>
              <p className="mt-1 text-xs text-[var(--secondary)]">
                导入后得到一份可读资料；按章节组织教学是接下来的单独一步。
              </p>
              <Button
                type="button"
                variant="secondary"
                className="mt-3 h-8 min-h-0 px-3 text-xs"
                onClick={() => fileInputRef.current?.click()}
              >
                {selectedFile ? '更换文件' : '选择文件'}
              </Button>
            </div>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" className="h-9 min-h-0 px-3 text-xs" disabled={submitting} onClick={onClose}>
                取消
              </Button>
              <Button type="submit" variant="primary" className="h-9 min-h-0 px-4 text-xs" disabled={!selectedFile || submitting}>
                {submitting ? '正在导入…' : '导入资料'}
              </Button>
            </div>
          </form>
        )}

        {tab === 'question' && (
          <form onSubmit={(event) => handleTextSubmit(event, 'question')} className="mt-4 space-y-3">
            <div>
              <label htmlFor="modal-question-title" className="mb-1 block text-xs font-medium text-[var(--ink)]">
                主题名称（可选）
              </label>
              <input
                id="modal-question-title"
                type="text"
                value={questionTitle}
                onChange={(event) => setQuestionTitle(event.target.value)}
                placeholder="例如：二分查找边界条件"
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              />
            </div>
            <div>
              <label htmlFor="modal-question-body" className="mb-1 block text-xs font-medium text-[var(--ink)]">
                你想弄懂什么问题？
              </label>
              <textarea
                id="modal-question-body"
                rows={4}
                required
                value={questionText}
                onChange={(event) => setQuestionText(event.target.value)}
                placeholder="写下你的卡点、错题现象或概念疑问…"
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" className="h-9 min-h-0 px-3 text-xs" disabled={submitting} onClick={onClose}>
                取消
              </Button>
              <Button type="submit" variant="primary" className="h-9 min-h-0 px-4 text-xs" disabled={!questionText.trim() || submitting}>
                {submitting ? '正在创建…' : '开始学习'}
              </Button>
            </div>
          </form>
        )}

        {tab === 'snippet' && (
          <form onSubmit={(event) => handleTextSubmit(event, 'snippet')} className="mt-4 space-y-3">
            <div>
              <label htmlFor="modal-snippet-body" className="mb-1 block text-xs font-medium text-[var(--ink)]">
                粘贴文本片段
              </label>
              <textarea
                id="modal-snippet-body"
                rows={5}
                required
                value={snippetText}
                onChange={(event) => setSnippetText(event.target.value)}
                placeholder="粘贴一段公式推导、代码或教材原文，以它为课题新建学习线程…"
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" className="h-9 min-h-0 px-3 text-xs" disabled={submitting} onClick={onClose}>
                取消
              </Button>
              <Button type="submit" variant="primary" className="h-9 min-h-0 px-4 text-xs" disabled={!snippetText.trim() || submitting}>
                {submitting ? '正在创建…' : '新建学习线程'}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  )

  return typeof document !== 'undefined' ? createPortal(modalContent, document.body) : modalContent
}
