import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  ChevronRight,
  CircleAlert,
  CircleHelp,
  Expand,
  FileText,
  Folder,
  HelpCircle,
  Key,
  Lightbulb,
  ListChecks,
  Loader2,
  Map,
} from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import {
  generateLearningUnits,
  getDocumentById,
  getLearningUnits,
  getWeaknessItems,
} from '@/lib/api'
import { saveCurrentDocument, saveCurrentLearningUnit } from '@/lib/document-session'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { formatSourceRefs, formatLearningUnitTitle, formatLearningUnitSubtitle, isTextCorrupted, getCorruptedTextMessage } from '@/lib/utils'
import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  WeaknessItemResponse,
} from '@/lib/api-types'

/* ---------- helpers ---------- */

type UnitStatus = '待学习' | '已练习' | '有未掌握点'

function inferUnitStatus(
  _unit: LearningUnitResponse,
  _weaknessItems: WeaknessItemResponse[],
): UnitStatus {
  // P1: backend status field is a simple string; map to display labels.
  // When real training data is available, this should read from actual progress.
  const raw = _unit.status?.toLowerCase() ?? ''
  if (raw.includes('review') || raw.includes('weak') || raw.includes('需要复习')) return '有未掌握点'
  const hasWeakness = _weaknessItems.some((w) => w.learningUnitId === _unit.id)
  if (hasWeakness) return '有未掌握点'
  if (
    raw.includes('complete') ||
    raw.includes('done') ||
    raw.includes('已完成') ||
    raw.includes('progress') ||
    raw.includes('learning') ||
    raw.includes('学习中')
  ) {
    return '已练习'
  }
  return '待学习'
}

function statusStyles(status: UnitStatus) {
  switch (status) {
    case '已练习':
      return {
        bg: 'bg-[var(--success-bg)]',
        text: 'text-[var(--success-text)]',
        border: 'border-[var(--success-text)]/20',
        dot: 'bg-[var(--success-text)]',
        cardBorder: 'hover:border-[var(--success-text)]/30',
        buttonStyle: 'border border-[var(--outline-variant)] text-[var(--on-surface)] hover:bg-[var(--surface-container)]',
        buttonLabel: '继续本单元练习',
        idBg: 'bg-[var(--success-bg)] text-[var(--success-text)] border border-[var(--success-text)]/20',
      }
    case '有未掌握点':
      return {
        bg: 'bg-[var(--review-bg)]',
        text: 'text-[var(--review-text)]',
        border: 'border-[var(--review-text)]/20',
        dot: 'bg-[var(--review-text)]',
        cardBorder: 'hover:border-[var(--review-text)]/30',
        buttonStyle: 'border border-[var(--review-text)]/30 text-[var(--review-text)] hover:bg-[var(--review-bg)]',
        buttonLabel: '查看未掌握点',
        idBg: 'bg-[var(--review-bg)] text-[var(--review-text)] border border-[var(--review-text)]/20',
      }
    default:
      return {
        bg: 'bg-[var(--surface-container-high)]',
        text: 'text-[var(--secondary)]',
        border: 'border-[var(--border-default)]',
        dot: 'bg-[var(--path-line)]',
        cardBorder: 'hover:border-[var(--primary-fixed-dim)]',
        buttonStyle: 'border border-[var(--outline-variant)] text-[var(--on-surface)] hover:bg-[var(--surface-container)]',
        buttonLabel: '进入学习工作台',
        idBg: 'bg-[var(--surface-container)] text-[var(--on-surface)]',
      }
  }
}

function sourceRangeText(refs: LearningUnitResponse['sourceRefs']): string {
  return formatSourceRefs(refs)
}

/* ---------- sub-components ---------- */

function UnitCard({
  unit,
  index,
  status,
  isSelected,
  onClick,
  onPrimaryAction,
  documentTitle,
}: {
  unit: LearningUnitResponse
  index: number
  status: UnitStatus
  isSelected: boolean
  onClick: () => void
  onPrimaryAction: () => void
  documentTitle?: string
}) {
  const styles = statusStyles(status)
  const unitNumber = String(index + 1).padStart(2, '0')

  return (
    <div className="relative pl-10">
      {/* Connective path line */}
      <div
        className={`absolute -left-[30px] top-6 z-0 h-[2px] w-8 ${isSelected ? 'bg-[var(--primary)]' : status === '已练习' ? 'bg-[var(--success-text)]' : 'bg-[var(--path-line)]'}`}
      />
      {/* Path dot */}
      <div
        className={`absolute -left-[36px] top-4 z-10 flex h-4 w-4 items-center justify-center rounded-full border-4 border-white shadow-sm ${status === '已练习' ? 'bg-[var(--success-text)]' : isSelected ? 'bg-[var(--primary)] ring-2 ring-[var(--primary)]/20' : status === '有未掌握点' ? 'bg-[var(--review-text)] ring-4 ring-[var(--review-bg)]' : 'bg-[var(--path-line)]'}`}
      >
        {status === '已练习' && <Check className="h-2.5 w-2.5 text-white" />}
      </div>

      {/* Active glow */}
      {isSelected && (
        <div className="pointer-events-none absolute -z-10 scale-105 transform rounded-xl bg-[var(--primary)]/5 blur-lg inset-0" />
      )}

      {/* Card */}
      <div
        onClick={onClick}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') onClick() }}
        className={[
          'flex cursor-pointer flex-col gap-6 rounded-xl border bg-white p-5 transition-all lg:flex-row',
          'shadow-[0_8px_20px_rgba(15,23,42,0.03)]',
          isSelected
            ? 'relative overflow-hidden border-2 border-[var(--primary)] shadow-[0_12px_30px_rgba(0,40,153,0.08)]'
            : `border-[var(--border-default)] ${styles.cardBorder}`,
        ].join(' ')}
      >
        {/* Blue accent for selected */}
        {isSelected && (
          <div className="absolute bottom-0 left-0 top-0 w-1 bg-[var(--primary)]" />
        )}

        {/* ID & Title */}
        <div className="w-48 shrink-0">
          <div className="mb-2 flex items-center gap-3">
            <div
              className={`flex h-8 w-8 items-center justify-center rounded-lg text-sm font-bold ${styles.idBg}`}
            >
              {unitNumber}
            </div>
            <h5 className="text-[17px] font-semibold leading-snug text-[var(--on-surface)]">
              {formatLearningUnitTitle(unit.title, index)}
            </h5>
          </div>
          {formatLearningUnitSubtitle(unit.title, documentTitle) && (
            <p className="mb-1 text-xs text-[var(--secondary)]">
              {formatLearningUnitSubtitle(unit.title, documentTitle)}
            </p>
          )}
          <div className="mt-3 space-y-1 text-xs text-[var(--secondary)]">
            <p>来源：{sourceRangeText(unit.sourceRefs)}</p>
            <p>核心概念：{unit.keyPoints?.length ?? 0} 条</p>
          </div>
        </div>

        {/* Concepts */}
        <div className="grid flex-1 grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <p className="mb-1 text-[12px] font-semibold uppercase tracking-wide text-[var(--secondary)]">
              核心概念
            </p>
            <p className="text-sm leading-relaxed text-[var(--on-surface)]">
              {unit.keyPoints?.slice(0, 2).join('、') || '暂无核心概念'}
            </p>
          </div>
          <div>
            <p className="mb-1 text-[12px] font-semibold uppercase tracking-wide text-[var(--secondary)]">
              重难点
            </p>
            <p className="text-sm leading-relaxed text-[var(--on-surface)]">
              {unit.difficulties?.slice(0, 2).join('；') || '暂无重难点'}
            </p>
          </div>
        </div>

        {/* Status & Action */}
        <div className="flex w-32 shrink-0 flex-col items-end justify-between border-l border-[var(--border-default)] pl-6">
          <div className="mb-4 w-full text-right lg:mb-0">
            <p className="mb-1 text-[12px] font-semibold uppercase tracking-wide text-[var(--secondary)]">
              状态
            </p>
            <span
              className={`inline-block rounded-md border px-2 py-0.5 text-xs font-medium ${styles.bg} ${styles.text} ${styles.border}`}
            >
              {status}
            </span>
          </div>
          <button
            type="button"
            className={`w-full rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${styles.buttonStyle}`}
            onClick={(e) => {
              e.stopPropagation()
              onPrimaryAction()
            }}
          >
            {styles.buttonLabel}
          </button>
        </div>
      </div>
    </div>
  )
}

function DetailPanel({
  unit,
  unitIndex,
  status,
  weaknessItems,
  onPrimaryAction,
  documentTitle,
}: {
  unit: LearningUnitResponse
  unitIndex: number
  status: UnitStatus
  weaknessItems: WeaknessItemResponse[]
  onPrimaryAction: () => void
  documentTitle?: string
}) {
  const styles = statusStyles(status)
  const unitWeakness = weaknessItems.filter((w) => w.learningUnitId === unit.id)
  const unitNumber = String(unitIndex + 1).padStart(2, '0')
  const primaryButtonText = status === '有未掌握点' ? '查看未掌握点' : '进入学习工作台'

  return (
    <aside className="hidden w-full flex-col rounded-xl border border-[var(--border-default)] bg-white shadow-sm xl:flex">
      {/* Header */}
      <div className="shrink-0 border-b border-[var(--border-default)] p-6">
        <h3 className="mb-6 text-xl font-semibold text-[var(--on-surface)]">当前选中单元</h3>
        <div className="mb-6 flex items-center gap-3 rounded-xl border border-[var(--border-soft)] bg-[var(--surface-container)] p-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--primary-fixed)] text-lg font-bold text-[var(--primary)]">
            {unitNumber}
          </div>
          <div className="flex-1">
            <h4 className="text-[17px] font-semibold text-[var(--on-surface)]">{formatLearningUnitTitle(unit.title, unitIndex)}</h4>
            {formatLearningUnitSubtitle(unit.title, documentTitle) && (
              <p className="mt-0.5 text-xs text-[var(--secondary)]">{formatLearningUnitSubtitle(unit.title, documentTitle)}</p>
            )}
          </div>
          <span className={`rounded-md border px-2.5 py-1 text-xs font-medium ${styles.bg} ${styles.text} ${styles.border}`}>
            {status}
          </span>
        </div>

        <div className="space-y-4">
          <InfoRow icon={<ListChecks className="h-4 w-4" />} label="核心概念" value={`${unit.keyPoints?.length ?? 0} 条`} />
          <InfoRow icon={<Map className="h-4 w-4" />} label="学习状态" value="临时辅助标记" />
          <InfoRow icon={<CircleAlert className="h-4 w-4" />} label="未掌握点" value={unitWeakness.length > 0 ? `${unitWeakness.length} 个` : '暂无未掌握点'} />
          <InfoRow icon={<FileText className="h-4 w-4" />} label="来源位置" value={sourceRangeText(unit.sourceRefs)} />
        </div>
      </div>

      {/* Scrollable content */}
      <div className="flex-1 overflow-y-auto p-6 scroll-smooth">
        {/* Core Concepts */}
        {unit.keyPoints && unit.keyPoints.length > 0 && (
          <div className="mb-8">
            <h5 className="mb-3 flex items-center gap-2 text-sm font-semibold text-[var(--on-surface)]">
              <Key className="h-4 w-4 text-[var(--primary)]" />
              核心概念
            </h5>
            <div className="flex flex-wrap gap-2">
              {unit.keyPoints.map((point) => (
                <span
                  key={point}
                  className="rounded-lg border border-[var(--border-soft)] bg-[var(--surface-container)] px-3 py-1.5 text-xs font-medium text-[var(--on-surface-variant)]"
                >
                  {point}
                </span>
              ))}
            </div>
          </div>
        )}

        {/* Focus Points */}
        {unit.difficulties && unit.difficulties.length > 0 && (
          <div className="mb-8">
            <h5 className="mb-3 flex items-center gap-2 text-sm font-semibold text-[var(--on-surface)]">
              <AlertTriangle className="h-4 w-4 text-[var(--review-text)]" />
              重难点
            </h5>
            <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-[var(--on-surface-variant)] marker:text-[var(--secondary)]">
              {unit.difficulties.map((d) => (
                <li key={d}>{d}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Common Mistakes */}
        <div className="mb-8">
          <h5 className="mb-3 flex items-center gap-2 text-sm font-semibold text-[var(--on-surface)]">
            <CircleHelp className="h-4 w-4 text-[var(--warning-text)]" />
            易错点
          </h5>
          {unitWeakness.length > 0 ? (
            <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-[var(--on-surface-variant)] marker:text-[var(--warning-text)]">
              {unitWeakness.map((w) => (
                <li key={w.id}>{w.missingPoint || w.errorReason || w.concept}</li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-[var(--secondary)]">暂无易错点记录</p>
          )}
        </div>

        {/* Source Quote */}
        {unit.sourceRefs && unit.sourceRefs.length > 0 && (
          <div className="mb-6">
            <h5 className="mb-3 flex items-center gap-2 text-sm font-semibold text-[var(--on-surface)]">
              <FileText className="h-4 w-4 text-[var(--secondary)]" />
              原文片段
            </h5>
            <div className="rounded-xl border-l-4 border-[var(--primary)] bg-[var(--surface-container-low)] p-4 text-sm italic leading-relaxed text-[var(--on-surface)]">
              {isTextCorrupted(unit.sourceRefs[0].excerpt)
                ? getCorruptedTextMessage()
                : `"${unit.sourceRefs[0].excerpt}"`}
            </div>
            <span className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-[var(--primary)]">
              查看原文 (第 {unit.sourceRefs[0].page} 页)
            </span>
          </div>
        )}
      </div>

      {/* Footer Action */}
      <div className="shrink-0 border-t border-[var(--border-default)] bg-white p-6">
        <button
          type="button"
          onClick={onPrimaryAction}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--primary)] py-3.5 text-sm font-semibold text-white shadow-md transition-all hover:scale-[0.98] hover:bg-[var(--on-primary-fixed-variant)]"
        >
          {primaryButtonText}
          <ArrowRight className="h-4 w-4" />
        </button>
      </div>
    </aside>
  )
}

function InfoRow({ icon, label, value }: { icon: React.ReactNode; label: string; value: string }) {
  return (
    <div className="flex items-center justify-between text-sm">
      <div className="flex w-28 items-center gap-2 text-[var(--secondary)]">
        {icon}
        {label}
      </div>
      <span className="font-medium text-[var(--on-surface)]">{value}</span>
    </div>
  )
}

/* ---------- main page ---------- */

export function AnalysisPage() {
  const navigate = useNavigate()
  const params = useParams()
  const fallbackDocumentId = useCurrentDocumentId()
  const documentId = params.documentId ?? fallbackDocumentId ?? ''

  const [document, setDocument] = useState<DocumentDetailResponse | null>(null)
  const [docLoading, setDocLoading] = useState(!!documentId)
  const [docError, setDocError] = useState<string | null>(null)

  const [units, setUnits] = useState<LearningUnitResponse[]>([])
  const [weaknessItems, setWeaknessItems] = useState<WeaknessItemResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [retryCount, setRetryCount] = useState(0)
  const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null)
  const [viewMode, setViewMode] = useState<'structure' | 'reviewHint'>('structure')
  const [expandedChapters, setExpandedChapters] = useState(true)

  // Load document metadata
  useEffect(() => {
    if (!documentId) return
    let cancelled = false

    async function loadDocument() {
      setDocLoading(true)
      setDocError(null)
      try {
        const doc = await getDocumentById(documentId)
        if (!cancelled) {
          setDocument(doc)
          saveCurrentDocument({
            id: doc.id,
            title: doc.title,
            fileName: doc.fileName,
            totalPages: doc.pageCount,
            parsedPages: doc.pageCount,
            chunkCount: doc.chunkCount,
            status: doc.status === 'ready' ? 'ready' : 'processing',
          })
        }
      } catch (err) {
        if (!cancelled) setDocError(err instanceof Error ? err.message : '加载文档信息失败')
      } finally {
        if (!cancelled) setDocLoading(false)
      }
    }

    void loadDocument()
    return () => { cancelled = true }
  }, [documentId])

  // Load learning units
  useEffect(() => {
    if (!documentId) return
    let cancelled = false

    async function loadUnits() {
      setLoading(true)
      setError(null)
      try {
        const data = await getLearningUnits(documentId)
        if (cancelled) return
        if (data.units.length > 0) {
          setUnits(data.units)
          setSelectedUnitId((prev) => prev ?? data.units[0].id)
        } else {
          const generated = await generateLearningUnits(documentId)
          if (cancelled) return
          setUnits(generated.units)
          if (generated.units.length > 0) {
            setSelectedUnitId((prev) => prev ?? generated.units[0].id)
          }
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : '加载学习单元失败')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    void loadUnits()
    return () => { cancelled = true }
  }, [documentId, retryCount])

  // Load weakness items
  useEffect(() => {
    if (!documentId) return
    let cancelled = false

    async function loadWeakness() {
      try {
        const data = await getWeaknessItems(documentId)
        if (!cancelled) setWeaknessItems(data.items)
      } catch {
        // Weakness items are optional — don't block the page
      }
    }

    void loadWeakness()
    return () => { cancelled = true }
  }, [documentId])

  const selectedUnit = useMemo(
    () => units.find((u) => u.id === selectedUnitId) ?? null,
    [units, selectedUnitId],
  )
  const selectedUnitIndex = useMemo(
    () => units.findIndex((u) => u.id === selectedUnitId),
    [units, selectedUnitId],
  )

  function openStudyForUnit(unit: LearningUnitResponse) {
    saveCurrentLearningUnit(documentId, unit.id)
    navigate(`/study/${documentId}`, { state: { unitId: unit.id } })
  }

  function openPrimaryAction(unit: LearningUnitResponse) {
    if (inferUnitStatus(unit, weaknessItems) === '有未掌握点') {
      navigate(`/weakness/document/${documentId}`)
      return
    }
    openStudyForUnit(unit)
  }

  // Stats
  const totalConcepts = useMemo(
    () => units.reduce((sum, u) => sum + (u.keyPoints?.length ?? 0), 0),
    [units],
  )
  const weaknessCount = weaknessItems.length
  const flaggedCount = useMemo(
    () => units.filter((u) => inferUnitStatus(u, weaknessItems) !== '待学习').length,
    [units, weaknessItems],
  )

  // Loading state
  if (docLoading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在加载文档信息...</span>
      </div>
    )
  }

  if (!documentId) {
    return (
      <div className="mx-auto max-w-2xl px-8 py-12 text-center">
        <div className="rounded-xl border border-[var(--border-default)] bg-white p-8">
          <p className="text-base font-semibold text-[var(--on-surface)]">缺少资料上下文</p>
          <p className="mt-2 text-sm text-[var(--secondary)]">
            请先从资料中心上传资料，或从最近资料进入学习地图。
          </p>
          <Link
            to="/"
            className="mt-5 inline-block rounded-lg bg-[var(--primary)] px-4 py-2 text-sm font-semibold text-white"
          >
            返回资料中心
          </Link>
        </div>
      </div>
    )
  }

  if (docError || !document) {
    return (
      <div className="mx-auto max-w-2xl px-8 py-12 text-center">
        <div className="rounded-xl border border-[var(--error-bg)] bg-[var(--error-bg)] p-6">
          <p className="text-sm text-[var(--error-text)]">{docError ?? '文档不存在'}</p>
          <Link
            to="/"
            className="mt-4 inline-block rounded-lg border border-[var(--border-default)] bg-white px-4 py-2 text-sm font-semibold text-[var(--on-surface)] transition-colors hover:bg-[var(--surface-container)]"
          >
            返回资料中心
          </Link>
        </div>
      </div>
    )
  }

  return (
    <div className="mx-auto grid h-[calc(100vh-64px)] w-full max-w-[2048px] grid-cols-1 xl:grid-cols-[minmax(0,1fr)_380px] 2xl:grid-cols-[minmax(0,1fr)_400px]">
      {/* Center Content */}
      <section className="flex min-w-0 flex-col overflow-y-auto px-8 py-6 pb-4 scroll-smooth">
        {/* Header Section */}
        <div className="mb-8 flex flex-col gap-6 xl:flex-row xl:items-end xl:justify-between">
          <div>
            <div className="mb-2 flex items-center gap-2">
              <h2 className="text-[32px] font-bold leading-tight tracking-tight text-[var(--on-surface)]">
                学习地图
              </h2>
              <HelpCircle className="h-5 w-5 cursor-pointer text-[var(--secondary)] transition-colors hover:text-[var(--primary)]" />
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <h3 className="text-xl font-semibold text-[var(--on-surface)]">{document.title}</h3>
              <span className="rounded-md border border-[var(--success-text)]/20 bg-[var(--success-bg)] px-2 py-1 text-[12px] font-semibold uppercase tracking-wide text-[var(--success-text)]">
                已解析
              </span>
            </div>
            <p className="mt-2 text-sm text-[var(--secondary)]">
              系统已将资料拆分为 {units.length} 个学习单元，建议根据自身掌握情况选择学习顺序。
            </p>
          </div>

          {/* Stats & Toggles */}
          <div className="flex flex-col items-end gap-4">
            <div className="flex items-center gap-8">
              <StatItem value={String(units.length)} label="学习单元" />
              <StatItem value={String(totalConcepts)} label="核心概念" />
              <StatItem value={String(weaknessCount)} label="未掌握点" />
              <StatItem value={String(flaggedCount)} label="辅助标记" />
            </div>
            <div className="flex rounded-lg border border-[var(--border-default)] bg-[var(--surface-container)] p-1">
              <button
                type="button"
                onClick={() => setViewMode('structure')}
                className={`flex items-center gap-2 rounded-md px-4 py-2 text-sm font-semibold transition-colors ${
                  viewMode === 'structure'
                    ? 'bg-[var(--primary)] text-white shadow-sm'
                    : 'text-[var(--secondary)] hover:text-[var(--on-surface)]'
                }`}
              >
                <Map className="h-4 w-4" />
                结构视图
              </button>
              <button
                type="button"
                onClick={() => navigate(`/weakness/document/${documentId}`)}
                className="flex items-center gap-2 rounded-md px-4 py-2 text-sm font-semibold text-[var(--secondary)] transition-colors hover:text-[var(--on-surface)]"
              >
                <Expand className="h-4 w-4 text-[var(--review-text)]" />
                待复习提示
              </button>
            </div>
            <p className="text-xs text-[var(--secondary)]">
              当前状态为临时辅助标记，后续将接入真实学习记录。
            </p>
          </div>
        </div>

        {/* Loading */}
        {loading && (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
            <span className="ml-3 text-sm text-[var(--secondary)]">正在加载学习单元...</span>
          </div>
        )}

        {/* Error */}
        {error && (
          <div className="rounded-xl border border-[var(--error-bg)] bg-[var(--error-bg)] p-6 text-center">
            <p className="text-sm text-[var(--error-text)]">{error}</p>
            <button
              type="button"
              className="mt-4 rounded-lg border border-[var(--border-default)] bg-white px-4 py-2 text-sm font-semibold text-[var(--on-surface)] transition-colors hover:bg-[var(--surface-container)]"
              onClick={() => setRetryCount((c) => c + 1)}
            >
              重试
            </button>
          </div>
        )}

        {/* Map Container */}
        {!loading && !error && units.length > 0 && (
          <div className="relative w-full pl-8">
            {/* Vertical Path Line */}
            <div className="absolute bottom-0 left-0 top-6 z-0 w-[2px] bg-[var(--path-line)]" />

            {/* Chapter (single group for P1) */}
            <div className="relative z-10 mb-8">
              {/* Chapter Header */}
              <div
                role="button"
                tabIndex={0}
                onClick={() => setExpandedChapters(!expandedChapters)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') setExpandedChapters(!expandedChapters) }}
                className="group mb-6 flex cursor-pointer items-center rounded-xl border border-[var(--border-default)] bg-white p-4 shadow-[0_4px_12px_rgba(15,23,42,0.02)] transition-colors hover:border-[var(--primary-fixed-dim)]"
              >
                <div className="mr-4 flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--surface-container)] text-[var(--primary)] transition-colors group-hover:bg-[var(--primary-fixed)]">
                  <Folder className="h-4 w-4" />
                </div>
                <h4 className="flex-1 text-[17px] font-semibold text-[var(--on-surface)]">
                  {document.title}
                </h4>
                <span className="mr-6 text-sm text-[var(--secondary)]">{units.length} 个学习单元</span>
                <div className="flex items-center gap-3">
                  <span className="text-[12px] font-semibold uppercase tracking-wide text-[var(--secondary)]">
                    结构顺序
                  </span>
                  <span className="rounded-full bg-[var(--surface-container-high)] px-3 py-1 text-[11px] text-[var(--secondary)]">
                    待复习提示为前端弱提示
                  </span>
                </div>
                {expandedChapters ? (
                  <Expand className="ml-4 h-4 w-4 text-[var(--secondary)]" />
                ) : (
                  <ChevronRight className="ml-4 h-4 w-4 text-[var(--secondary)]" />
                )}
              </div>

              {/* Unit Cards */}
              {expandedChapters && (
                <div className="space-y-6">
                  {units.map((unit, index) => {
                    const status = inferUnitStatus(unit, weaknessItems)
                    return (
                      <UnitCard
                        key={unit.id}
                        unit={unit}
                        index={index}
                        status={status}
                        isSelected={unit.id === selectedUnitId}
                        onClick={() => setSelectedUnitId(unit.id)}
                        onPrimaryAction={() => openPrimaryAction(unit)}
                        documentTitle={document.title}
                      />
                    )
                  })}
                </div>
              )}
            </div>
          </div>
        )}

        {/* Bottom Suggestion Banner */}
        {!loading && units.length > 0 && (
          <div className="sticky bottom-0 z-20 mt-6 border-t border-[var(--border-default)] bg-white p-4 shadow-[0_-4px_20px_rgba(15,23,42,0.05)]">
            <div className="flex items-start gap-3">
              <Lightbulb className="mt-0.5 h-5 w-5 text-[var(--primary)]" />
              <div>
                <h6 className="mb-1 text-sm font-semibold text-[var(--primary)]">学习建议</h6>
                <p className="text-sm text-[var(--on-surface-variant)]">
                  {weaknessCount > 0
                    ? `当前有 ${weaknessCount} 个未掌握点。页面只做待复习提示，真实学习进度与调度规则后续再接入。`
                    : '当前未发现未掌握点。页面中的状态与顺序仍属于前端辅助标记。'}
                </p>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* Right Panel */}
      {selectedUnit && (
        <DetailPanel
          unit={selectedUnit}
          unitIndex={selectedUnitIndex >= 0 ? selectedUnitIndex : 0}
          status={inferUnitStatus(selectedUnit, weaknessItems)}
          weaknessItems={weaknessItems}
          onPrimaryAction={() => openPrimaryAction(selectedUnit)}
          documentTitle={document.title}
        />
      )}
    </div>
  )
}

function StatItem({ value, label }: { value: string; label: string }) {
  return (
    <div className="text-center">
      <div className="text-xl font-semibold text-[var(--on-surface)]">{value}</div>
      <div className="mt-1 text-[12px] font-semibold uppercase tracking-wide text-[var(--secondary)]">
        {label}
      </div>
    </div>
  )
}
