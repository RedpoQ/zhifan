import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  BookOpenText,
  FileText,
  Layers,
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
  reprocessDocument,
} from '@/lib/api'
import {
  clearCurrentLearningUnit,
  saveCurrentDocument,
  saveCurrentLearningUnit,
} from '@/lib/document-session'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import {
  formatSourceRefs,
  getCorruptedTextMessage,
  isTextCorrupted,
} from '@/lib/utils'
import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  WeaknessItemResponse,
} from '@/lib/api-types'

type DisplayUnit = {
  unit: LearningUnitResponse
  displayTitle: string
  displaySummary: string
  sourceText: string
  activeWeaknessCount: number
}

type WeaknessReadState = 'loading' | 'ready' | 'error'

const GENERIC_TITLE_PATTERNS = [
  /^学习单元\s*\d+/i,
  /^unit\s*\d+/i,
  /^第\s*\d+\s*(个)?\s*学习单元/i,
]

const FILLER_PATTERNS = [
  /^本单元(主要|重点|围绕|介绍|讲解|说明|讨论)?/,
  /^这一(部分|章节|小节)(主要|重点|围绕|介绍|讲解|说明)?/,
  /^该(部分|章节|小节|单元)(主要|重点|围绕|介绍|讲解|说明)?/,
  /^通过本单元(可以|能够)?/,
  /^学习者(需要|可以|能够)?/,
]

const TEMPLATE_NOISE_PATTERNS = [
  /学习地图/,
  /清晰可扫读/,
  /单元标题/,
  /一行摘要/,
  /来源位置/,
  /概念数量/,
  /训练入口/,
  /五秒内/,
  /其他单元/,
  /展开长文本/,
]

function isActiveWeaknessItem(weakness: WeaknessItemResponse): boolean {
  return weakness.reviewStatus !== 'validated'
}

function looksGenericTitle(title: string): boolean {
  const clean = title.trim()
  if (!clean) return true
  return GENERIC_TITLE_PATTERNS.some((pattern) => pattern.test(clean))
}

function cleanDisplayText(text: string): string {
  let clean = text
    .replace(/\s+/g, ' ')
    .replace(/[，。；：、,.!?！？;:]+$/g, '')
    .trim()

  for (const pattern of FILLER_PATTERNS) {
    clean = clean.replace(pattern, '').trim()
  }

  clean = clean
    .replace(/^[，。；：、,.!?！？;:\s]+/g, '')
    .replace(/^(关于|围绕|理解|掌握|认识|说明|介绍)\s*/g, '')
    .trim()

  return clean
}

function isUsefulTitleCandidate(text: string): boolean {
  const clean = cleanDisplayText(text)
  if (clean.length < 4) return false
  if (/^[的和与并，。；：、,.!?！？;:\s]/.test(clean)) return false
  if (/^(元与|补充段落只用于)/.test(clean)) return false
  return !TEMPLATE_NOISE_PATTERNS.some((pattern) => pattern.test(clean))
}

function splitSentences(text: string): string[] {
  return text
    .split(/[。！？!?；;\n]+/)
    .map((part) => cleanDisplayText(part))
    .filter(Boolean)
}

function extractTitleSuffix(title: string): string {
  const suffix = title.replace(/^学习单元\s*\d+\s*[·:：-]\s*/, '').trim()
  return isUsefulTitleCandidate(suffix) ? suffix : ''
}

function compactText(text: string, min = 18, max = 24): string {
  const clean = cleanDisplayText(text)
  if (!clean) return ''
  if (clean.length <= max) return clean
  const punctuationIndex = clean
    .slice(min, max + 6)
    .search(/[，。；：、,.!?！？;:]/)
  if (punctuationIndex >= 0) {
    return clean.slice(0, min + punctuationIndex)
  }
  return clean.slice(0, max)
}

function getDisplayTitle(unit: LearningUnitResponse, index: number): string {
  const rawTitle = cleanDisplayText(unit.title)
  const candidates = [
    extractTitleSuffix(unit.title),
    !looksGenericTitle(rawTitle) && isUsefulTitleCandidate(rawTitle) ? rawTitle : '',
    ...effectiveKeyPoints(unit).filter(isUsefulTitleCandidate),
    ...splitSentences(unit.summary).filter(isUsefulTitleCandidate),
    ...splitSentences(unit.sourceRefs?.[0]?.excerpt ?? '').filter(isUsefulTitleCandidate),
  ]

  const candidate = candidates.find(Boolean)
  if (candidate) return compactText(candidate, 18, 24)

  return `学习单元 ${String(index + 1).padStart(2, '0')}`
}

function getDisplaySummary(unit: LearningUnitResponse): string {
  const candidates = [
    ...splitSentences(unit.summary).filter(isUsefulTitleCandidate),
    ...effectiveKeyPoints(unit).filter(isUsefulTitleCandidate),
    ...splitSentences(unit.sourceRefs?.[0]?.excerpt ?? '').filter(isUsefulTitleCandidate),
  ]

  const summary = candidates.find(Boolean)
  if (summary) return summary
  return '暂无摘要，建议进入工作台后围绕本单元检查题进行主动回忆。'
}

function buildDisplayUnits(
  units: LearningUnitResponse[],
  weaknessItems: WeaknessItemResponse[],
  fileName?: string,
): DisplayUnit[] {
  return units.map((unit, index) => {
    const activeWeaknessCount = weaknessItems.filter(
      (weakness) => weakness.learningUnitId === unit.id && isActiveWeaknessItem(weakness),
    ).length
    return {
      unit,
      displayTitle: getDisplayTitle(unit, index),
      displaySummary: getDisplaySummary(unit),
      sourceText: formatSourceRefs(unit.sourceRefs, fileName),
      activeWeaknessCount,
    }
  })
}

function sourceExcerpt(unit: LearningUnitResponse): string {
  const excerpt = unit.sourceRefs?.find((ref) => !isTextCorrupted(ref.excerpt))?.excerpt
  if (!excerpt) return getCorruptedTextMessage()
  return excerpt.length > 120 ? `${excerpt.slice(0, 120)}...` : excerpt
}

const EMPTY_KEY_POINT_TEXT = '暂无核心要点'

function normalizeKeyPointText(keyPoint: string): string {
  return keyPoint.replace(/\s+/g, ' ').trim()
}

function effectiveKeyPoints(unit: LearningUnitResponse): string[] {
  return (unit.keyPoints ?? [])
    .map(normalizeKeyPointText)
    .filter((keyPoint) => keyPoint && keyPoint !== EMPTY_KEY_POINT_TEXT)
}

function keyPointChipText(keyPoint: string): string {
  const clean = normalizeKeyPointText(keyPoint)
  if (clean.length <= 14) return clean
  return `${clean.slice(0, 14)}...`
}

function KeyPointChips({
  keyPoints,
  totalCount,
  limit = 2,
  compact = false,
}: {
  keyPoints?: string[]
  totalCount?: number
  limit?: number
  compact?: boolean
}) {
  const usefulKeyPoints = (keyPoints ?? [])
    .map(keyPointChipText)
    .filter(Boolean)
  const visibleKeyPoints = usefulKeyPoints.slice(0, limit)
  const hiddenCount = Math.max((totalCount ?? usefulKeyPoints.length) - visibleKeyPoints.length, 0)

  if (visibleKeyPoints.length === 0) {
    return compact ? null : (
      <span className="text-xs text-[var(--secondary)]">暂无核心要点</span>
    )
  }

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
      {visibleKeyPoints.map((keyPoint, keyPointIndex) => (
        <span
          key={`${keyPoint}-${keyPointIndex}`}
          className={[
            'max-w-[10rem] truncate rounded-md border border-slate-200 bg-slate-50 text-slate-600',
            compact ? 'px-1.5 py-0.5 text-[11px]' : 'px-2 py-1 text-xs',
          ].join(' ')}
          title={keyPoint}
        >
          {keyPoint}
        </span>
      ))}
      {hiddenCount > 0 && (
        <span className={compact ? 'text-[11px] text-slate-400' : 'text-xs text-slate-400'}>
          +{hiddenCount}
        </span>
      )}
    </div>
  )
}

function EmptyState({
  title,
  description,
  action,
}: {
  title: string
  description: string
  action: React.ReactNode
}) {
  return (
    <div className="w-full px-4 py-12 text-center sm:px-8">
      <div className="rounded-xl border border-[var(--border-default)] bg-white p-8">
        <p className="text-base font-semibold text-[var(--on-surface)]">{title}</p>
        <p className="mt-2 text-sm text-[var(--secondary)]">{description}</p>
        <div className="mt-5">{action}</div>
      </div>
    </div>
  )
}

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
  const [weaknessReadState, setWeaknessReadState] = useState<WeaknessReadState>('loading')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [retryCount, setRetryCount] = useState(0)
  const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null)
  const [isReprocessing, setIsReprocessing] = useState(false)
  const [reprocessMessage, setReprocessMessage] = useState<string | null>(null)
  const [reprocessError, setReprocessError] = useState<string | null>(null)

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
          if (doc.status === 'ready' || doc.status === 'processing') saveCurrentDocument({
            id: doc.id,
            title: doc.title,
            fileName: doc.fileName,
            totalPages: doc.pageCount,
            parsedPages: doc.status === 'ready' ? doc.pageCount : 0,
            chunkCount: doc.chunkCount,
            status: doc.status,
          })
        }
      } catch (err) {
        if (!cancelled) setDocError(err instanceof Error ? err.message : '加载文档信息失败')
      } finally {
        if (!cancelled) setDocLoading(false)
      }
    }

    void loadDocument()
    return () => {
      cancelled = true
    }
  }, [documentId, retryCount])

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
    return () => {
      cancelled = true
    }
  }, [documentId, retryCount])

  useEffect(() => {
    if (!documentId) return
    let cancelled = false

    async function loadWeakness() {
      setWeaknessItems([])
      setWeaknessReadState('loading')

      try {
        const data = await getWeaknessItems(documentId)
        if (!cancelled) {
          setWeaknessItems(data.items)
          setWeaknessReadState('ready')
        }
      } catch {
        if (!cancelled) {
          setWeaknessItems([])
          setWeaknessReadState('error')
        }
      }
    }

    void loadWeakness()
    return () => {
      cancelled = true
    }
  }, [documentId, retryCount])

  const displayUnits = useMemo(
    () => buildDisplayUnits(units, weaknessReadState === 'ready' ? weaknessItems : [], document?.fileName),
    [units, weaknessItems, weaknessReadState, document?.fileName],
  )
  const selectedDisplayUnit = useMemo(
    () => displayUnits.find((item) => item.unit.id === selectedUnitId) ?? displayUnits[0] ?? null,
    [displayUnits, selectedUnitId],
  )
  const selectedUnitIndex = selectedDisplayUnit
    ? displayUnits.findIndex((item) => item.unit.id === selectedDisplayUnit.unit.id)
    : -1
  const totalKeyPoints = useMemo(
    () => units.reduce((sum, unit) => sum + effectiveKeyPoints(unit).length, 0),
    [units],
  )
  const activeWeaknessCount = useMemo(
    () => weaknessReadState === 'ready'
      ? weaknessItems.filter(isActiveWeaknessItem).length
      : 0,
    [weaknessItems, weaknessReadState],
  )

  function openStudyForUnit(unit: LearningUnitResponse) {
    saveCurrentLearningUnit(documentId, unit.id)
    navigate(`/study/${documentId}`, { state: { unitId: unit.id } })
  }

  async function handleReprocess() {
    const confirmed = window.confirm(
      '这会按当前解析规则重建资料的当前内容。已有作答和复习记录会保留为历史记录；旧版训练入口不能继续执行；来源绑定的历史任务可从历史入口再次回答。是否继续？',
    )
    if (!confirmed) return

    setIsReprocessing(true)
    setReprocessMessage(null)
    setReprocessError(null)

    try {
      const result = await reprocessDocument(documentId)
      setSelectedUnitId(null)
      clearCurrentLearningUnit(documentId)
      setRetryCount((count) => count + 1)
      const titlePreview = result.learningUnitTitles.slice(0, 3).join(' / ')
      setReprocessMessage(
        titlePreview
          ? `当前内容已重新解析并重建：${result.learningUnitsCount} 个学习单元，${result.chunksCount} 个 chunks。历史作答和复习记录已保留，旧版训练入口不能继续执行；来源绑定的历史任务可从历史入口再次回答。学习单元：${titlePreview}`
          : `当前内容已重新解析并重建：${result.learningUnitsCount} 个学习单元，${result.chunksCount} 个 chunks。历史作答和复习记录已保留，旧版训练入口不能继续执行；来源绑定的历史任务可从历史入口再次回答。`,
      )
    } catch (err) {
      setReprocessError(err instanceof Error ? err.message : '重新解析资料失败')
    } finally {
      setIsReprocessing(false)
    }
  }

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
      <EmptyState
        title="缺少资料上下文"
        description="请先从资料中心上传资料，或从最近资料进入学习地图。"
        action={
          <Link
            to="/"
            className="inline-block rounded-lg bg-[var(--primary)] px-4 py-2 text-sm font-semibold text-white"
          >
            返回资料中心
          </Link>
        }
      />
    )
  }

  if (docError || !document) {
    return (
      <EmptyState
        title="文档信息不可用"
        description={docError ?? '文档不存在'}
        action={
          <Link
            to="/"
            className="inline-block rounded-lg border border-[var(--border-default)] bg-white px-4 py-2 text-sm font-semibold text-[var(--on-surface)]"
          >
            返回资料中心
          </Link>
        }
      />
    )
  }

  return (
    <div className="flex h-[calc(100vh-64px)] min-w-0 flex-col overflow-hidden">
      <header className="border-b border-[var(--border-default)] bg-white px-5 py-4 lg:px-6">
        <div className="flex min-w-0 flex-col gap-4">
          <div className="flex min-w-0 flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
            <div className="min-w-0">
              <div className="flex items-center gap-2 text-xs font-semibold text-[var(--secondary)]">
                <Map className="h-4 w-4" />
                学习地图
              </div>
              <h2 className="mt-1 truncate text-xl font-semibold text-[var(--on-surface)]">
                {document.title}
              </h2>
            </div>
            <div className="flex min-w-0 flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() => void handleReprocess()}
                disabled={isReprocessing}
                className="shrink-0 rounded-md border border-[var(--border-default)] bg-white px-3 py-2 text-xs font-semibold text-[var(--on-surface)] hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isReprocessing ? '重新解析中…' : '重新解析资料'}
              </button>
              <span className="shrink-0 rounded-md border border-[var(--border-default)] bg-[var(--surface-container-low)] px-2 py-1 text-xs font-semibold text-[var(--on-surface)]">
                {document.status === 'ready' ? '已解析' : document.status === 'processing' ? '解析中' : document.status === 'failed' ? '解析失败' : `状态未知（${document.status || '未返回'}）`}
              </span>
            </div>
          </div>

          {reprocessMessage ? (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700">
              {reprocessMessage}
            </div>
          ) : null}

          {reprocessError ? (
            <div className="rounded-lg border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-sm text-[var(--error-text)]">
              {reprocessError}
            </div>
          ) : null}

          <nav className="flex flex-wrap gap-4 text-sm text-[var(--primary)]">
            <Link to={`/history/${documentId}`}>资料学习历史</Link>
            <Link to={`/weakness/document/${documentId}`}>查看已有复习队列</Link>
          </nav>
          <div className="flex flex-wrap gap-2">
            <Metric value={units.length} label="学习单元" />
            <Metric value={totalKeyPoints} label="核心要点" />
            <Metric
              value={weaknessReadState === 'ready' ? activeWeaknessCount : '—'}
              label="待复习点"
            />
            {weaknessReadState === 'error' && (
              <span className="self-center text-xs text-[var(--error-text)]">
                待复习数据暂不可用
              </span>
            )}
          </div>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <main className="min-w-0 flex-1 overflow-y-auto px-4 py-4 lg:px-5">
          <div className="w-full min-w-0">
            <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
              <div>
                <p className="text-sm font-semibold text-[var(--secondary)]">
                  {units.length} 个学习单元 · {totalKeyPoints} 个核心要点
                </p>
                <h3 className="mt-1 text-2xl font-semibold text-[var(--on-surface)]">
                  学习单元路径
                </h3>
              </div>
              <p className="max-w-md text-sm text-[var(--secondary)]">
                规则摘要与要点仅供预览，不是完整正文。可直接回忆，也可先阅读；AI 为可选能力。
              </p>
            </div>

            {loading && (
              <div className="flex items-center justify-center rounded-xl border border-[var(--border-default)] bg-white py-12">
                <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
                <span className="ml-3 text-sm text-[var(--secondary)]">正在加载学习单元...</span>
              </div>
            )}

            {error && (
              <div className="rounded-xl border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
                <p className="text-sm text-[var(--error-text)]">{error}</p>
                <button
                  type="button"
                  className="mt-4 rounded-lg border border-[var(--border-default)] bg-white px-4 py-2 text-sm font-semibold text-[var(--on-surface)]"
                  onClick={() => setRetryCount((count) => count + 1)}
                >
                  重试
                </button>
              </div>
            )}

            {!loading && !error && displayUnits.length === 0 && (
              <div className="rounded-xl border border-[var(--border-default)] bg-white p-8 text-center">
                <p className="text-base font-semibold text-[var(--on-surface)]">暂无学习单元</p>
                <p className="mt-2 text-sm text-[var(--secondary)]">
                  当前资料还没有可展示的学习路径，请稍后重试。
                </p>
              </div>
            )}

            {!loading && !error && displayUnits.length > 0 && (
              <div className="space-y-2">
                {displayUnits.map((item, index) => (
                  <PathUnitRow
                    key={item.unit.id}
                    item={item}
                    index={index}
                    selected={item.unit.id === selectedDisplayUnit?.unit.id}
                    onSelect={() => setSelectedUnitId(item.unit.id)}
                    onOpen={() => openStudyForUnit(item.unit)}
                  />
                ))}
              </div>
            )}
          </div>
        </main>

        {selectedDisplayUnit && (
          <DetailPanel
            item={selectedDisplayUnit}
            index={selectedUnitIndex >= 0 ? selectedUnitIndex : 0}
            weaknessState={weaknessReadState}
            weaknessItems={weaknessReadState === 'ready'
              ? weaknessItems.filter(
                  (weakness) => weakness.learningUnitId === selectedDisplayUnit.unit.id,
                )
              : []}
            onOpen={() => openStudyForUnit(selectedDisplayUnit.unit)}
          />
        )}
      </div>
    </div>
  )
}

function Metric({ value, label }: { value: number | string; label: string }) {
  return (
    <div className="min-w-[92px] rounded-lg border border-[var(--border-soft)] bg-[var(--surface-container-low)] px-3 py-2">
      <div className="text-lg font-semibold leading-none text-[var(--on-surface)]">{value}</div>
      <div className="mt-1 text-[11px] text-[var(--secondary)]">{label}</div>
    </div>
  )
}

function PathUnitRow({
  item,
  index,
  selected,
  onSelect,
  onOpen,
}: {
  item: DisplayUnit
  index: number
  selected: boolean
  onSelect: () => void
  onOpen: () => void
}) {
  return (
    <article
      className={[
        'relative grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-3 overflow-hidden rounded-lg border bg-white p-3 shadow-[0_4px_14px_rgba(15,23,42,0.025)] transition-colors',
        selected
          ? 'border-blue-300 bg-blue-50/40 shadow-[0_8px_22px_rgba(37,99,235,0.08)]'
          : 'border-[var(--border-default)] hover:border-slate-300 hover:bg-slate-50/40',
      ].join(' ')}
      onClick={onSelect}
    >
      {selected && <div className="absolute inset-y-0 left-0 w-1 bg-blue-600" />}
      <button
        type="button"
        className={[
          'mt-0.5 flex h-9 w-9 items-center justify-center rounded-lg text-sm font-semibold transition-colors',
          selected
            ? 'bg-blue-700 text-white shadow-sm'
            : 'bg-slate-100 text-slate-700',
        ].join(' ')}
        onClick={(event) => {
          event.stopPropagation()
          onSelect()
        }}
      >
        {String(index + 1).padStart(2, '0')}
      </button>

      <button
        type="button"
        className="min-w-0 text-left"
        onClick={(event) => {
          event.stopPropagation()
          onSelect()
        }}
      >
        <div className="flex min-w-0 items-start gap-2">
          <h4 className="min-w-0 flex-1 truncate text-[17px] font-semibold leading-snug text-slate-950">
            {item.displayTitle}
          </h4>
          {item.activeWeaknessCount > 0 && (
            <span className="shrink-0 rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-700">
              有待复习点
            </span>
          )}
        </div>
        <p className="mt-1 truncate text-[13px] leading-5 text-slate-500">
          {item.displaySummary}
        </p>
        <div className="mt-2 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5 text-[11px] text-slate-400">
          <span className="inline-flex min-w-0 max-w-full items-center gap-1">
            <FileText className="h-3.5 w-3.5 shrink-0 text-slate-300" />
            <span className="truncate">{item.sourceText}</span>
          </span>
          <span className="inline-flex shrink-0 items-center gap-1">
            <Layers className="h-3.5 w-3.5 text-slate-300" />
            {effectiveKeyPoints(item.unit).length} 个要点
          </span>
          <KeyPointChips
            keyPoints={effectiveKeyPoints(item.unit)}
            totalCount={effectiveKeyPoints(item.unit).length}
            compact
          />
          {item.activeWeaknessCount > 0 && (
            <span className="inline-flex shrink-0 items-center gap-1 text-amber-700">
              <AlertTriangle className="h-3.5 w-3.5" />
              {item.activeWeaknessCount} 个待复习点
            </span>
          )}
        </div>
      </button>

      <div className="col-span-2 flex flex-wrap items-center justify-end gap-3">
        <UnitActions unit={item.unit} />
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation()
            onOpen()
          }}
          className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-[var(--primary)] px-3 py-2 text-sm font-semibold text-white hover:bg-[var(--on-primary-fixed-variant)]"
        >
          旧版训练
          <ArrowRight className="h-4 w-4" />
        </button>
      </div>
    </article>
  )
}

function UnitActions({ unit }: { unit: LearningUnitResponse }) {
  return <nav aria-label="单元学习方式" className="flex flex-wrap gap-3 text-sm font-semibold text-[var(--primary)]">
    <Link to={`/read/${unit.documentId}/${unit.id}`}>阅读完整正文</Link>
    <Link to={`/recall/${unit.documentId}/${unit.id}`}>直接主动回忆</Link>
    <Link to={`/recall/${unit.documentId}/${unit.id}?mode=ai`}>AI 学习任务（可选）</Link>
  </nav>
}

function DetailPanel({
  item,
  index,
  weaknessState,
  weaknessItems,
  onOpen,
}: {
  item: DisplayUnit
  index: number
  weaknessState: WeaknessReadState
  weaknessItems: WeaknessItemResponse[]
  onOpen: () => void
}) {
  return (
    <aside className="hidden w-[320px] shrink-0 border-l border-[var(--border-default)] bg-white min-[1440px]:flex min-[1600px]:w-[360px]">
      <div className="flex min-h-0 w-full flex-col">
        <div className="border-b border-[var(--border-default)] p-5">
          <div className="flex items-center gap-2 text-xs font-semibold text-[var(--secondary)]">
            <BookOpenText className="h-4 w-4" />
            当前选中单元
          </div>
          <div className="mt-3 flex items-start gap-3">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[var(--primary)] text-sm font-semibold text-white">
              {String(index + 1).padStart(2, '0')}
            </span>
            <div className="min-w-0 flex-1">
              <h3 className="text-base font-semibold leading-snug text-[var(--on-surface)]">
                {item.displayTitle}
              </h3>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {item.activeWeaknessCount > 0 && (
                  <span className="rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-700">
                    有待复习点
                  </span>
                )}
                <span className="text-xs text-[var(--secondary)]">{item.sourceText}</span>
              </div>
            </div>
          </div>
        </div>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5">
          <section>
            <h4 className="mb-2 flex items-center gap-2 text-sm font-semibold text-[var(--on-surface)]">
              <ListChecks className="h-4 w-4 text-[var(--primary)]" />
              核心要点
            </h4>
            <KeyPointChips
              keyPoints={effectiveKeyPoints(item.unit)}
              totalCount={effectiveKeyPoints(item.unit).length}
              limit={8}
            />
          </section>

          <section className="rounded-lg border border-[var(--border-soft)] bg-[var(--surface-container-low)] p-3">
            <details>
              <summary className="cursor-pointer text-sm font-semibold text-[var(--on-surface)]">
                补充提示
              </summary>
              <div className="mt-3 space-y-2 text-sm text-[var(--on-surface-variant)]">
                {item.unit.difficulties?.length > 0 ? (
                  item.unit.difficulties.slice(0, 3).map((difficulty, difficultyIndex) => (
                    <p key={`${difficulty}-${difficultyIndex}`}>· {difficulty}</p>
                  ))
                ) : (
                  <p>暂无补充提示</p>
                )}
              </div>
            </details>
          </section>

          <section className="rounded-lg border border-[var(--border-soft)] bg-white p-3">
            <details>
              <summary className="cursor-pointer text-sm font-semibold text-[var(--on-surface)]">
                易错点与原文片段
              </summary>
              <div className="mt-3 space-y-3 text-sm text-[var(--on-surface-variant)]">
                {weaknessState === 'loading' ? (
                  <p>正在加载待复习数据…</p>
                ) : weaknessState === 'error' ? (
                  <p>待复习数据暂不可用</p>
                ) : weaknessItems.length > 0 ? (
                  <div className="space-y-2">
                    {weaknessItems.slice(0, 3).map((weakness) => (
                      <p key={weakness.id}>· {weakness.missingPoint || weakness.errorReason || weakness.concept}</p>
                    ))}
                  </div>
                ) : (
                  <p>暂无易错点记录</p>
                )}
                <p className="border-t border-[var(--border-soft)] pt-3 text-xs leading-relaxed text-[var(--secondary)]">
                  {sourceExcerpt(item.unit)}
                </p>
              </div>
            </details>
          </section>
        </div>

        <div className="border-t border-[var(--border-default)] p-5">
          <UnitActions unit={item.unit} />
          <button
            type="button"
            onClick={onOpen}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-[var(--primary)] px-4 py-3 text-sm font-semibold text-white hover:bg-[var(--on-primary-fixed-variant)]"
          >
            旧版训练
            <ArrowRight className="h-4 w-4" />
          </button>
        </div>
      </div>
    </aside>
  )
}
