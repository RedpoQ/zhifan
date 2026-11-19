import { useEffect, useId, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK } from '@/components/ui/surface'
import { SUBSECTION_TITLE } from '@/components/ui/typography'
import { AgentProviderRequestError, createAgentProvider } from '@/lib/api'
import type { AgentProvider } from '@/lib/api-types'
import {
  parseModelsJson,
  type ImportedProviderEntry,
} from './models-json-import'

/**
 * 从 pi 的 `models.json` 导入 Provider。
 *
 * 每个 Provider 独立结果：一个同名冲突或配置非法不阻断其他条目，也不会留下
 * 半成品（写库只发生在后端 `POST`，它自己是原子的）。密钥只用于这一次提交：
 * 预览里最多出现「已提供密钥」，任何位置都不渲染它的值。
 */

const CONTROL =
  'min-h-10 w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

type RowStatus = 'pending' | 'created' | 'exists' | 'invalid' | 'failed'

interface ImportRow {
  name: string
  entry?: ImportedProviderEntry
  status: RowStatus
  message?: string
}

const STATUS_TEXT: Record<RowStatus, string> = {
  pending: '待导入',
  created: '已导入',
  exists: '已存在，未改动',
  invalid: '配置不合法',
  failed: '导入失败',
}

interface ProviderImportDialogProps {
  onCancel: () => void
  onImported: (providers: AgentProvider[]) => void
}

function toRows(entries: ImportedProviderEntry[]): ImportRow[] {
  return entries.map((entry) => ({
    name: entry.name,
    entry,
    status: 'pending' as RowStatus,
    ...(entry.problem ? { status: 'invalid' as RowStatus, message: entry.problem } : {}),
  }))
}

function classifyFailure(reason: unknown): { status: RowStatus; message: string } {
  const message = reason instanceof Error ? reason.message : '导入失败，请稍后重试'
  if (reason instanceof AgentProviderRequestError) {
    if (reason.code === 'REVISION_CONFLICT') return { status: 'exists', message }
    if (reason.code === 'MODEL_CAPABILITY_UNSUPPORTED' || reason.code === 'VALIDATION_FAILED') {
      return { status: 'invalid', message }
    }
  }
  return { status: 'failed', message }
}

export function ProviderImportDialog({ onCancel, onImported }: ProviderImportDialogProps) {
  const titleId = useId()
  const fieldId = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const [text, setText] = useState('')
  const [parseError, setParseError] = useState<string | null>(null)
  const [rows, setRows] = useState<ImportRow[] | null>(null)
  const [importing, setImporting] = useState(false)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog || dialog.open) return
    dialog.showModal()
  }, [])

  function close() {
    dialogRef.current?.close()
    onCancel()
  }

  function parse() {
    const result = parseModelsJson(text)
    if (!result.ok) {
      setParseError(result.error)
      setRows(null)
      return
    }
    setParseError(null)
    setRows(toRows(result.entries))
  }

  async function readFile(file: File) {
    // 用户自己选的文件；这里不读任何默认路径（默认路径里可能有真实凭据）。
    const content = await file.text()
    setText(content)
    setRows(null)
    setParseError(null)
  }

  async function importAll() {
    if (!rows || importing) return
    setImporting(true)
    const created: AgentProvider[] = []
    const next = rows.map((row) => ({ ...row }))
    for (const row of next) {
      const draft = row.entry?.draft
      if (!draft) continue
      try {
        const provider = await createAgentProvider({
          name: draft.name,
          kind: 'api_key',
          protocol: draft.protocol,
          baseUrl: draft.baseUrl,
          models: draft.models,
          ...(draft.apiKey ? { apiKey: draft.apiKey } : {}),
        })
        row.status = 'created'
        created.push(provider)
      } catch (reason) {
        const failure = classifyFailure(reason)
        row.status = failure.status
        row.message = failure.message
      }
      setRows([...next])
    }
    setImporting(false)
    if (created.length > 0) onImported(created)
  }

  const importable = rows?.filter((row) => row.entry?.draft).length ?? 0

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault()
        close()
      }}
      className="m-auto w-[min(44rem,94vw)] max-w-full rounded-panel border border-[var(--border)] bg-card p-0 text-[var(--ink)] shadow-panel"
    >
      <div className="space-y-5 p-6">
        <div>
          <h2 id={titleId} className={SUBSECTION_TITLE}>
            从 models.json 导入
          </h2>
          <p className="mt-2 text-sm leading-6 text-[var(--secondary)]">
            粘贴 pi 的 models.json 内容，或选择该文件。按 providers 下的每个条目逐个创建；
            同名的已存在 Provider 不会被覆盖。
          </p>
        </div>

        <div>
          <label htmlFor={`${fieldId}-file`} className="mb-2 block text-sm font-medium">
            选择文件（可选）
          </label>
          <input
            id={`${fieldId}-file`}
            type="file"
            accept="application/json,.json"
            onChange={(event) => {
              const file = event.target.files?.[0]
              if (file) void readFile(file)
            }}
            className="block w-full text-sm text-[var(--secondary)] file:mr-3 file:rounded-control file:border file:border-[var(--border)] file:bg-[var(--panel-bg)] file:px-3 file:py-2 file:text-sm file:text-[var(--ink)]"
          />
        </div>

        <div>
          <label htmlFor={`${fieldId}-text`} className="mb-2 block text-sm font-medium">
            JSON 内容
          </label>
          <textarea
            id={`${fieldId}-text`}
            rows={7}
            value={text}
            onChange={(event) => {
              setText(event.target.value)
              setRows(null)
              setParseError(null)
            }}
            placeholder={'{\n  "providers": {\n    "example": { "baseUrl": "https://example.com/v1", "api": "openai-completions", "models": ["model-a"] }\n  }\n}'}
            className={`${CONTROL} font-mono`}
          />
        </div>

        <div className="flex items-center gap-2">
          <Button type="button" variant="secondary" onClick={parse} disabled={!text.trim() || importing}>
            解析内容
          </Button>
          {rows ? <span className="text-sm text-[var(--secondary)]">解析到 {rows.length} 个 Provider</span> : null}
        </div>

        {parseError ? (
          <p role="alert" className="rounded-card bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]">
            {parseError}
          </p>
        ) : null}

        {rows ? (
          <div className={`${SURFACE_BLOCK} divide-y divide-[var(--border)]`}>
            {rows.map((row) => (
              <div key={row.name} className="space-y-1 px-4 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-sm font-medium text-[var(--ink)]">{row.name}</span>
                  <span
                    data-testid={`import-status-${row.name}`}
                    data-status={row.status}
                    className={`text-sm ${
                      row.status === 'created'
                        ? 'text-[var(--success-text)]'
                        : row.status === 'pending'
                          ? 'text-[var(--secondary)]'
                          : 'text-[var(--error-text)]'
                    }`}
                  >
                    {STATUS_TEXT[row.status]}
                  </span>
                </div>
                {row.entry?.draft ? (
                  <p className="text-sm leading-6 text-[var(--secondary)]">
                    {row.entry.draft.baseUrl} · {row.entry.draft.models.length} 个模型 ·{' '}
                    {row.entry.draft.hasApiKey ? '已提供密钥' : '未提供密钥'}
                  </p>
                ) : null}
                {row.message ? (
                  <p className="text-sm leading-6 text-[var(--error-text)]">{row.message}</p>
                ) : null}
              </div>
            ))}
          </div>
        ) : null}

        <div className="flex items-center justify-end gap-2">
          <Button type="button" variant="secondary" onClick={close} disabled={importing}>
            取消
          </Button>
          <Button
            type="button"
            variant="secondary"
            onClick={() => void importAll()}
            disabled={!rows || importable === 0 || importing}
          >
            {importing ? '导入中...' : `导入 ${importable} 个 Provider`}
          </Button>
        </div>
      </div>
    </dialog>
  )
}
