import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { getDocuments, getLearningUnits } from '@/lib/api'
import type { DocumentListItem, LearningUnitResponse } from '@/lib/api-types'
import type { StudyThreadSourceRef } from '@/lib/clients/study-threads'
import { UPLOAD_PATH } from '@/lib/routes'

type SourcePickerProps = {
  initialSource?: StudyThreadSourceRef | null
  saving?: boolean
  submitLabel?: string
  confirmVariant?: 'primary' | 'secondary'
  onConfirm: (sourceRef: StudyThreadSourceRef | null) => void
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
  const [documents, setDocuments] = useState<DocumentListItem[]>([])
  const [docsLoading, setDocsLoading] = useState(true)
  const [docsError, setDocsError] = useState<string | null>(null)

  const [documentId, setDocumentId] = useState(initialSource?.documentId ?? '')
  const [units, setUnits] = useState<LearningUnitResponse[]>([])
  const [unitsLoading, setUnitsLoading] = useState(false)
  const [unitsError, setUnitsError] = useState<string | null>(null)

  const [learningUnitId, setLearningUnitId] = useState(initialSource?.learningUnitId ?? '')
  const [chunkId, setChunkId] = useState(initialSource?.chunkId ?? '')

  useEffect(() => {
    let cancelled = false
    getDocuments()
      .then((res) => {
        if (cancelled) return
        setDocuments(res.documents)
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
  }, [])

  useEffect(() => {
    if (!documentId) {
      return
    }
    let cancelled = false
    getLearningUnits(documentId)
      .then((res) => {
        if (cancelled) return
        setUnits(res.units)
        setUnitsLoading(false)
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setUnits([])
        setUnitsError(reason instanceof Error ? reason.message : '读取学习单元失败')
        setUnitsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [documentId])

  const selectedUnit = units.find((u) => u.id === learningUnitId) ?? null
  const chunks = selectedUnit?.sourceRefs ?? []

  function handleConfirm() {
    if (!documentId || !learningUnitId) return
    onConfirm({
      documentId,
      learningUnitId,
      ...(chunkId ? { chunkId } : {}),
    })
  }

  return (
    <div className="space-y-3 rounded-card bg-[var(--surface)] p-4 text-sm text-[var(--ink)]">
      {docsLoading ? (
        <p className="text-xs text-[var(--muted)]">正在加载资料列表…</p>
      ) : docsError ? (
        <p role="alert" className="text-xs text-[var(--error-text)]">
          {docsError}
        </p>
      ) : documents.length === 0 ? (
        <div className="space-y-2">
          <p className="text-xs text-[var(--muted)]">暂无已上传资料，不绑定资料也可直接学习。</p>
          <Button asChild variant={confirmVariant} className="h-8 min-h-0 px-3 text-xs">
            <Link to={UPLOAD_PATH}>前往资料库上传资料</Link>
          </Button>
        </div>
      ) : (
        <>
          <div className="space-y-1">
            <label htmlFor="source-picker-doc" className="block text-xs font-medium text-[var(--secondary)]">
              资料文档
            </label>
            <select
              id="source-picker-doc"
              value={documentId}
              onChange={(event) => {
                const nextDocId = event.target.value
                setDocumentId(nextDocId)
                setLearningUnitId('')
                setChunkId('')
                setUnits([])
                setUnitsError(null)
                setUnitsLoading(Boolean(nextDocId))
              }}
              className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            >
              <option value="">不绑定资料</option>
              {documents.map((doc) => (
                <option key={doc.id} value={doc.id}>
                  {doc.title || doc.fileName}
                </option>
              ))}
            </select>
          </div>

          {documentId && (
            <div className="space-y-1">
              <label htmlFor="source-picker-unit" className="block text-xs font-medium text-[var(--secondary)]">
                学习单元
              </label>
              {unitsLoading ? (
                <p className="text-xs text-[var(--muted)]">正在读取学习单元…</p>
              ) : unitsError ? (
                <p role="alert" className="text-xs text-[var(--error-text)]">
                  {unitsError}
                </p>
              ) : (
                <select
                  id="source-picker-unit"
                  value={learningUnitId}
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
            </div>
          )}

          {learningUnitId && chunks.length > 0 && (
            <div className="space-y-1">
              <label htmlFor="source-picker-chunk" className="block text-xs font-medium text-[var(--secondary)]">
                定位段落（可选）
              </label>
              <select
                id="source-picker-chunk"
                value={chunkId}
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
        </>
      )}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        {documents.length > 0 && (
          <Button
            type="button"
            variant={confirmVariant}
            disabled={saving || !documentId || !learningUnitId}
            onClick={handleConfirm}
          >
            {saving ? '保存中…' : submitLabel}
          </Button>
        )}
        {initialSource && (
          <Button
            type="button"
            variant="ghost"
            disabled={saving}
            onClick={() => onConfirm(null)}
          >
            解除绑定
          </Button>
        )}
        {onCancel && (
          <Button type="button" variant="ghost" disabled={saving} onClick={onCancel}>
            取消
          </Button>
        )}
      </div>
    </div>
  )
}
