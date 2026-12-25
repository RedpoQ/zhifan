import { useOperationGate } from '@/lib/single-flight'
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type RefObject,
} from 'react'
import { createPortal } from 'react-dom'
import {
  AlertTriangle,
  BookOpenText,
  ChevronDown,
  FileText,
  Layers,
  ListChecks,
  Loader2,
} from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader } from '@/components/ui/card'
import { Separator } from '@/components/ui/separator'
import { Skeleton } from '@/components/ui/skeleton'
import {
  generateLearningUnits,
  getLearningUnits,
  getTeachingOutline,
  getWeaknessItems,
  reprocessDocument,
} from '@/lib/api'
import { clearCurrentLearningUnit } from '@/lib/document-session'
import { createReviewSession, recordReviewPrompt, type ReviewSession } from '@/lib/clients/review'
import { readClock } from '@/lib/local-date'
import {
  promptDedupeKey,
  reviewWriteFailure,
  sessionCreateIdempotencyKey,
  unitReviewPromptBody,
} from '@/lib/review/review-facts'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { useDocument } from '@/lib/use-document'
import { readUnitsPolicy } from '@/lib/units-policy'
import {
  formatSourceRefs,
  isTextCorrupted,
} from '@/lib/utils'
import { WORKSPACE_PATH, documentSectionReadingPath, studyThreadPath } from '@/lib/routes'
import { openContent } from '@/lib/workspace/open-content'
import type {
  LearningUnitResponse,
  TeachingCoverageSection,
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

/**
 * 「为这个单元开始复习」最多跟着已结束会话的链走几步。
 *
 * 正常情况只用一步（今天的会话不存在或还开着）；只有同一天连续结束多轮复习才会用更多步。
 * 上限只是防御：它不允许无限循环，也不会静默创建一个绕开幂等键的会话。
 */
const MAX_REVIEW_ROUNDS_PER_CLICK = 20

const CHAPTER_MENU_GAP = 6
const CHAPTER_MENU_MARGIN = 8
const CHAPTER_MENU_FALLBACK_WIDTH = 208
const CHAPTER_MENU_FALLBACK_HEIGHT = 168

type ChapterMenuPosition = {
  top: number
  left: number
  placement: 'top' | 'bottom'
  maxHeight: number
}

function computeChapterMenuPosition(
  triggerRect: Pick<DOMRect, 'top' | 'bottom' | 'left'>,
  menuRect: Pick<DOMRect, 'width' | 'height'>,
  viewport: { width: number; height: number },
): ChapterMenuPosition {
  const width = menuRect.width || CHAPTER_MENU_FALLBACK_WIDTH
  const measuredHeight = menuRect.height || CHAPTER_MENU_FALLBACK_HEIGHT
  const maxHeight = Math.max(0, viewport.height - CHAPTER_MENU_MARGIN * 2)
  const height = Math.min(measuredHeight, maxHeight)
  const belowTop = triggerRect.bottom + CHAPTER_MENU_GAP
  const aboveTop = triggerRect.top - CHAPTER_MENU_GAP - height
  const spaceBelow = viewport.height - CHAPTER_MENU_MARGIN - belowTop
  const spaceAbove = triggerRect.top - CHAPTER_MENU_GAP - CHAPTER_MENU_MARGIN
  const placement: 'top' | 'bottom' =
    spaceBelow >= height
      ? 'bottom'
      : spaceAbove >= height
        ? 'top'
        : spaceAbove >= spaceBelow
          ? 'top'
          : 'bottom'
  const preferredTop = placement === 'bottom' ? belowTop : aboveTop
  const top = Math.min(
    Math.max(CHAPTER_MENU_MARGIN, preferredTop),
    Math.max(CHAPTER_MENU_MARGIN, viewport.height - height - CHAPTER_MENU_MARGIN),
  )
  const maxLeft = Math.max(
    CHAPTER_MENU_MARGIN,
    viewport.width - width - CHAPTER_MENU_MARGIN,
  )
  const left = Math.min(Math.max(CHAPTER_MENU_MARGIN, triggerRect.left), maxLeft)
  return {
    top: Math.round(top),
    left: Math.round(left),
    placement,
    maxHeight: Math.round(maxHeight),
  }
}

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
  return '暂无摘要，可先阅读正文，也可直接主动回忆。'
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
  if (!excerpt) return '暂无可展示的可靠原文片段，请在阅读页确认来源。'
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
      <span className="text-xs text-[var(--muted)]" data-keypoint-status="empty">暂无核心要点</span>
    )
  }

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
      {visibleKeyPoints.map((keyPoint, keyPointIndex) => (
        <Badge
          key={`${keyPoint}-${keyPointIndex}`}
          variant="outline"
          className={compact ? 'max-w-[10rem] truncate text-xs font-normal' : 'max-w-full whitespace-normal break-words font-normal'}
          title={normalizeKeyPointText(keyPoints?.[keyPointIndex] ?? keyPoint)}
        >
          {compact ? keyPoint : normalizeKeyPointText(keyPoints?.[keyPointIndex] ?? keyPoint)}
        </Badge>
      ))}
      {hiddenCount > 0 && (
        <span className="text-xs text-[var(--muted)]">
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
    <Card className="mx-auto my-8 max-w-xl text-center">
      <CardContent className="p-8">
        <h1 className="text-3xl font-semibold tracking-tight text-[var(--ink)]">{title}</h1>
        <p className="mt-2 text-sm text-[var(--secondary)]">{description}</p>
        <div className="mt-5">{action}</div>
      </CardContent>
    </Card>
  )
}

export function AnalysisPage() {
  const params = useParams()
  const fallbackDocumentId = useCurrentDocumentId()
  const documentId = params.documentId ?? fallbackDocumentId ?? ''

  const [units, setUnits] = useState<LearningUnitResponse[]>([])
  const [weaknessItems, setWeaknessItems] = useState<WeaknessItemResponse[]>([])
  const [weaknessReadState, setWeaknessReadState] = useState<WeaknessReadState>('loading')
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  // 教学组织是否为按需的显式动作。默认按「关闭」渲染，读不到开关时保持旧行为。
  const [onDemand, setOnDemand] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [organizeError, setOrganizeError] = useState<string | null>(null)
  const [unitsConfirmed, setUnitsConfirmed] = useState(false)
  const [outlineSections, setOutlineSections] = useState<TeachingCoverageSection[]>([])
  const [outlineReadState, setOutlineReadState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [outlineRetryCount, setOutlineRetryCount] = useState(0)
  const [retryCount, setRetryCount] = useState(0)
  const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null)
  const [openMenuKey, setOpenMenuKey] = useState<string | null>(null)
  const [isReprocessing, setIsReprocessing] = useState(false)
  const operations = useOperationGate()
  const currentDocument = useRef(documentId)
  useEffect(() => {
    currentDocument.current = documentId
    return () => { currentDocument.current = '' }
  }, [documentId])
  const [reprocessDialogOpen, setReprocessDialogOpen] = useState(false)
  const [reprocessMessage, setReprocessMessage] = useState<string | null>(null)
  const [reprocessError, setReprocessError] = useState<string | null>(null)
  const reprocessTriggerRef = useRef<HTMLButtonElement>(null)

  const documentRead = useDocument(documentId || null, { refreshToken: retryCount })
  const document = documentRead.document
  const docLoading = documentRead.loading
  const docError = documentRead.error

  // Everything below (units, selected unit, weakness projection, loading) is
  // derived from ONE document. Switching identity must drop it, otherwise the
  // new document renders with the previous document's unit list and the
  // selected unit keeps pointing at an id the new list does not contain.
  // The read itself belongs to useDocument; this only resets page-derived
  // state, during render, so the new identity never paints the old units.
  const [unitsDocumentId, setUnitsDocumentId] = useState(documentId)
  if (unitsDocumentId !== documentId) {
    setUnitsDocumentId(documentId)
    setUnits([])
    setSelectedUnitId(null)
    setOpenMenuKey(null)
    setWeaknessItems([])
    setWeaknessReadState('loading')
    setLoading(true)
    setOrganizeError(null)
    setUnitsConfirmed(false)
    setOutlineSections([])
    setOutlineReadState('loading')
    setOutlineRetryCount(0)
  }

  useEffect(() => {
    if (!document || document.id !== documentId || document.status !== 'ready') return
    let cancelled = false

    async function loadUnits() {
      setLoading(true)
      setGenerating(false)
      setError(null)
      setOrganizeError(null)
      setUnitsConfirmed(false)
      try {
        // 开关先读：打开时「打开学习地图」不是教学组织动作，绝不隐式写库。
        const policy = await readUnitsPolicy()
        if (cancelled) return
        setOnDemand(policy.onDemand)

        const data = await getLearningUnits(documentId)
        if (cancelled) return
        if (data.units.length > 0) {
          setUnits(data.units)
          setUnitsConfirmed(true)
          setSelectedUnitId((prev) => prev ?? data.units[0].id)
        } else if (!policy.onDemand) {
          setGenerating(true)
          const generated = await generateLearningUnits(documentId)
          if (cancelled) return
          setUnits(generated.units)
          setUnitsConfirmed(true)
          if (generated.units.length > 0) {
            setSelectedUnitId((prev) => prev ?? generated.units[0].id)
          }
        } else {
          setUnits([])
          setUnitsConfirmed(false)
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : '加载学习单元失败')
      } finally {
        if (!cancelled) { setLoading(false); setGenerating(false) }
      }
    }

    void loadUnits()
    return () => {
      cancelled = true
    }
  }, [document, documentId])

  useEffect(() => {
    if (!document || document.id !== documentId || document.status !== 'ready') return
    let cancelled = false
    getTeachingOutline(documentId)
      .then((outline) => {
        if (cancelled) return
        setOutlineSections(outline.sections ?? [])
        setOutlineReadState('ready')
      })
      .catch(() => {
        if (cancelled) return
        setOutlineSections([])
        setOutlineReadState('error')
      })
    return () => {
      cancelled = true
    }
  }, [document, documentId, retryCount, outlineRetryCount])

  /**
   * 显式组织教学（P2 的入口）。用户点按钮才写库；完成后按返回的覆盖报告刷新列表。
   */
  async function handleOrganizeTeaching() {
    if (generating) return
    return operations.run('organize-teaching', documentId, async () => {
      setGenerating(true)
      setError(null)
      setOrganizeError(null)
      try {
        const organized = await generateLearningUnits(documentId)
        if (currentDocument.current !== documentId) return
        setUnits(organized.units)
        setUnitsConfirmed(true)
        if (organized.units.length > 0) {
          setSelectedUnitId((prev) => prev ?? organized.units[0].id)
        }
      } catch (err) {
        if (currentDocument.current !== documentId) return
        setOrganizeError(err instanceof Error ? err.message : '组织教学失败')
      } finally {
        operations.retire('organize-teaching', documentId)
        if (currentDocument.current === documentId) setGenerating(false)
      }
    })
  }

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
  const unitsCountStatus: 'pending' | 'ready' | 'not-generated' =
    loading || isReprocessing || error || generating
      ? 'pending'
      : unitsConfirmed
        ? 'ready'
        : 'not-generated'
  const outlineHasNoText = outlineReadState === 'ready'
    && outlineSections.length > 0
    && outlineSections.every((section) => section.charCount === 0)
  const hasReadableBody = (document?.chunkCount ?? 0) > 0 && !outlineHasNoText
  const primaryReadingSection = outlineSections[0] ?? null
  const hasChapterDirectory = outlineSections.length > 1
    || (outlineSections.length === 1 && outlineSections[0].section.trim() !== '')

  async function executeReprocess() {
    if (isReprocessing) return
    return operations.run('reprocess-document', documentId, async () => {
      setIsReprocessing(true)
      setReprocessMessage(null)
      setReprocessError(null)

      try {
        const result = await reprocessDocument(documentId)
        if (currentDocument.current !== documentId) return
        setSelectedUnitId(null)
        setUnits([])
        setOutlineSections([])
        setOutlineReadState('loading')
        setLoading(true)
        clearCurrentLearningUnit(documentId)
        setRetryCount((count) => count + 1)
        const titlePreview = result.learningUnitTitles.slice(0, 3).join(' / ')
        setReprocessMessage(
          titlePreview
            ? `当前内容已重新解析并重建：${result.learningUnitsCount} 个学习单元，${result.chunksCount} 个正文片段。历史作答和复习记录已保留，来源绑定的历史任务可从学习历史再次查看。学习单元：${titlePreview}`
            : `当前内容已重新解析并重建：${result.learningUnitsCount} 个学习单元，${result.chunksCount} 个正文片段。历史作答和复习记录已保留，来源绑定的历史任务可从学习历史再次查看。`,
        )
      } catch (err) {
        if (currentDocument.current !== documentId) return
        setReprocessError(err instanceof Error ? err.message : '重新解析资料失败')
      } finally {
        operations.retire('reprocess-document', documentId)
        if (currentDocument.current === documentId) setIsReprocessing(false)
        if (currentDocument.current === documentId) setReprocessDialogOpen(false)
      }
    })
  }

  if (docLoading) {
    return (
      <div role="status" className="mx-auto w-full max-w-6xl space-y-4 p-5">
        <p className="text-sm text-[var(--secondary)]">正在加载文档信息...</p>
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    )
  }

  if (!documentId) {
    return (
      <EmptyState
        title="尚未选择学习资料"
        description="目前未指定要分析的资料；请先前往资料库上传或选择一份资料，再进入学习地图。"
        data-page-status="missing_context"
        action={<Button variant="primary" asChild><Link to="/upload">返回资料库</Link></Button>}
      />
    )
  }

  if (docError || !document) {
    return (
      <EmptyState
        title="资料信息不可用"
        description={docError ?? '资料不存在'}
        data-page-status={docError ? 'document_error' : 'document_missing'}
        action={
          <div className="flex flex-wrap justify-center gap-2">
            <Button variant="secondary" onClick={() => setRetryCount((count) => count + 1)}>重试资料加载</Button>
            <Button asChild variant="ghost"><Link to="/upload">返回资料库</Link></Button>
          </div>
        }
      />
    )
  }

  return (
    <div className="mx-auto w-full max-w-7xl space-y-6 p-4 text-[var(--ink)] sm:p-6">
      <header>
        <Card>
        <CardHeader>
        <div className="flex min-w-0 flex-col gap-4">
          <div className="flex min-w-0 flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
            <div className="min-w-0">
              <Button asChild variant="ghost" className="mb-2 -ml-3"><Link to="/upload">返回资料库</Link></Button>
              <p className="text-xs font-medium text-[var(--muted)]">资料 / 学习单元</p>
              <h1 className="mt-2 break-words text-3xl font-semibold tracking-tight text-[var(--ink)]">{document.title}</h1>
              <p className="mt-2 break-all text-xs text-[var(--muted)]">{document.fileName}</p>
            </div>
            <div className="flex min-w-0 flex-wrap items-center gap-3">
              <Button
                ref={reprocessTriggerRef}
                type="button"
                variant="secondary"
                onClick={() => setReprocessDialogOpen(true)}
                disabled={isReprocessing || (loading && document.status === 'ready') || document.status === 'processing'}
              >
                {isReprocessing ? '重新解析中…' : '重新解析资料'}
              </Button>
              <Badge
                variant={document.status === 'failed' ? 'destructive' : 'outline'}
                data-document-status={document.status || 'unknown'}
              >
                {document.status === 'ready' ? '已解析' : document.status === 'processing' ? '解析中' : document.status === 'failed' ? '解析失败' : `状态未知（${document.status || '未返回'}）`}
              </Badge>
            </div>
          </div>

          {reprocessMessage && <Alert role="status"><AlertDescription>{reprocessMessage}</AlertDescription></Alert>}
          {reprocessError && <Alert variant="destructive"><AlertDescription>{reprocessError}</AlertDescription></Alert>}

          <nav aria-label="资料记录" className="flex flex-wrap gap-2">
            <Button asChild variant="secondary"><Link to={`/history/${documentId}`}>资料学习历史</Link></Button>
            <Button asChild variant="ghost"><Link to={`/weakness/document/${documentId}`}>查看已有弱点</Link></Button>
          </nav>
          <Separator />
          <div
            className="flex flex-wrap gap-3"
            data-weakness-status={weaknessReadState}
            data-weakness-pending-count={
              !isReprocessing && document.status === 'ready' && weaknessReadState === 'ready'
                ? String(activeWeaknessCount)
                : 'unknown'
            }
          >
            <Metric value={unitsCountStatus === 'ready' ? units.length : '—'} label="学习单元" />
            <Metric value={unitsCountStatus === 'ready' ? totalKeyPoints : '—'} label="核心要点" />
            <Metric
              value={!isReprocessing && document.status === 'ready' && weaknessReadState === 'ready' ? activeWeaknessCount : '—'}
              label="待复习点"
            />
            {weaknessReadState === 'error' && (
              <span className="self-center text-xs text-[var(--error-text)]">
                待复习数据暂不可用
              </span>
            )}
          </div>
        </div>
        </CardHeader>
        </Card>
      </header>

      {document.status !== 'ready' && (
        <Alert
          role="status"
          variant={document.status === 'failed' ? 'destructive' : 'default'}
          data-document-feedback={document.status === 'failed' ? 'parse-failed' : 'parsing'}
        >
          <h2 className="mb-1 font-medium">
            {document.status === 'failed'
              ? '资料解析失败，暂时无法阅读或学习'
              : '资料仍在解析中'}
          </h2>
          <AlertDescription>
            {document.status === 'failed'
              ? '解析失败时没有可读正文，也不会加载或创建学习单元。可重新解析资料或返回资料库；已有历史记录仍可访问。'
              : '确认解析完成后才会显示可阅读原文与按章节学习入口；已有历史记录仍可访问。'}
          </AlertDescription>
          <Button variant="secondary" className="mt-3" onClick={() => setRetryCount((count) => count + 1)}>刷新解析状态</Button>
        </Alert>
      )}
      {document.status === 'ready' && <div className={`grid items-start gap-6 ${selectedDisplayUnit && !loading && !error && !isReprocessing ? 'xl:grid-cols-[minmax(0,1fr)_340px]' : ''}`}>
        {/* 壳只留一个 `main` landmark（UX 审计 F6）：这里只是页面内的一块内容。 */}
        <section aria-labelledby="units-heading" className="min-w-0">
          <div className="w-full min-w-0">
            <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
              <div>
                <p
                  className="text-xs text-[var(--muted)]"
                  data-unit-counts-status={unitsCountStatus}
                  data-unit-count={unitsCountStatus === 'ready' ? units.length : undefined}
                  data-keypoint-count={unitsCountStatus === 'ready' ? totalKeyPoints : undefined}
                >
                  {unitsCountStatus === 'pending'
                    ? '单元与要点数量尚未确认'
                    : unitsCountStatus === 'not-generated'
                      ? '尚未生成单元统计'
                      : `${units.length} 个学习单元 · ${totalKeyPoints} 个核心要点`}
                </p>
                <h2 id="units-heading" className="mt-1 text-xl font-semibold text-[var(--ink)]">学习单元</h2>
              </div>
              <p className="max-w-md text-sm text-[var(--secondary)]">
                摘要与要点仅供预览，不是完整正文；你可以直接开始学习或先阅读原文。
              </p>
            </div>

            {(loading || isReprocessing) && (
              <div role="status" className="space-y-3">
                <p className="flex items-center gap-2 text-sm text-[var(--secondary)]"><Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />{isReprocessing ? '正在重新解析当前资料…' : generating ? '正在创建并保存规则学习单元…' : '正在加载学习单元...'}</p>
                <Skeleton className="h-40 w-full" /><Skeleton className="h-40 w-full" />
              </div>
            )}

            {error && !isReprocessing && (
              <Alert variant="destructive">
                <p className="mb-2 font-medium">学习单元暂不可用</p>
                <AlertDescription>{error}</AlertDescription>
                <Button variant="secondary" className="mt-4" onClick={() => setRetryCount((count) => count + 1)}>重试</Button>
              </Alert>
            )}

            {!loading && !error && !isReprocessing && displayUnits.length === 0 && (
              !hasReadableBody ? (
                <Card><CardContent className="p-8 text-center" data-unit-list-status="empty-body">
                  <h3 className="font-semibold">这份资料没有可读正文</h3>
                  <p className="mt-2 text-sm text-[var(--secondary)]">
                    这次导入没有产生可阅读的正文，所以暂时不能直接阅读原文，也不能按章节学习。
                  </p>
                  <p className="mt-1 text-xs text-[var(--muted)]">
                    可以重新解析资料，或返回资料库检查原文件；已有历史记录仍可访问。
                  </p>
                </CardContent></Card>
              ) : onDemand && !unitsConfirmed ? (
                <Card><CardContent className="p-4 text-center sm:p-6" data-unit-list-status="unorganized" data-import-reading-status="ready">
                  <h3 className="font-semibold">资料已可阅读，尚未组织教学</h3>
                  <p className="mt-2 text-sm font-medium text-[var(--ink)]">已导入，可以阅读</p>
                  <p className="mt-2 text-sm text-[var(--secondary)]">
                    导入只产生可读资料。直接阅读原文不会创建学习单元；按章节学习只在你点「组织教学」时发生。
                  </p>

                  <div className="mt-4 flex flex-wrap items-center justify-center gap-3">
                    {outlineReadState === 'ready' && primaryReadingSection && (
                      <Button variant="primary" asChild>
                        <Link to={documentSectionReadingPath(documentId, primaryReadingSection.key)}>直接阅读原文</Link>
                      </Button>
                    )}
                    <Button variant="secondary" disabled={generating} onClick={() => void handleOrganizeTeaching()}>
                      {generating ? '正在组织教学…' : '组织教学'}
                    </Button>
                  </div>

                  {/* 这句话必须可执行：大纲节点就是正文入口，组织教学不是阅读的前提（#387）。 */}
                  <p className="mt-2 text-xs text-[var(--muted)]">
                    现在就能从资料大纲点开任意一段正文；阅读不创建章节、不建线程，也不调用模型。
                  </p>

                  <section aria-labelledby="direct-reading-heading" className="mt-3 rounded-lg bg-[var(--surface-soft)] p-4 text-left">
                    <h4 id="direct-reading-heading" className="text-sm font-semibold text-[var(--ink)]">直接阅读原文</h4>
                    {outlineReadState === 'ready' && primaryReadingSection && (
                      <p className="mt-1 text-xs text-[var(--secondary)]">
                        {hasChapterDirectory
                          ? '从第一段开始读，也可以在下面的目录里选一章。'
                          : '这份资料没有章节目录，可以直接阅读全文。'}
                      </p>
                    )}
                    {outlineReadState === 'loading' && (
                      <p role="status" className="mt-2 flex items-center gap-2 text-sm text-[var(--secondary)]">
                        <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />正在读取资料目录…
                      </p>
                    )}
                    {outlineReadState === 'error' && (
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <p className="text-sm text-[var(--secondary)]">资料目录暂不可用，暂时无法直接打开原文。</p>
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => {
                            setOutlineReadState('loading')
                            setOutlineRetryCount((count) => count + 1)
                          }}
                        >
                          重新读取目录
                        </Button>
                      </div>
                    )}
                    {outlineReadState === 'ready' && primaryReadingSection && hasChapterDirectory && (
                      <nav aria-label="资料目录" className="mt-3 min-w-0 space-y-2">
                        <p className="text-xs font-medium text-[var(--muted)]">目录选章</p>
                        <ul className="flex min-w-0 flex-wrap gap-2">
                          {outlineSections.map((section) => (
                            <li key={section.key} className="min-w-0 max-w-full">
                              <Button variant="secondary" asChild className="max-w-full min-w-0 justify-between">
                                <Link
                                  aria-label={section.title}
                                  title={section.title}
                                  to={documentSectionReadingPath(documentId, section.key)}
                                >
                                  <span className="min-w-0 truncate text-left">{section.title}</span>
                                  <span className="shrink-0 text-xs text-[var(--muted)]">{section.charCount} 字</span>
                                </Link>
                              </Button>
                            </li>
                          ))}
                        </ul>
                      </nav>
                    )}
                    {outlineReadState === 'ready' && !primaryReadingSection && (
                      <p className="mt-2 text-sm text-[var(--secondary)]">资料结构里还没有可读章节，暂时无法直接打开原文。</p>
                    )}
                  </section>

                  <section aria-labelledby="chapter-study-heading" className="mt-3 rounded-lg bg-[var(--surface-soft)] p-4 text-left">
                    <h4 id="chapter-study-heading" className="text-sm font-semibold text-[var(--ink)]">按章节学习</h4>
                    <p className="mt-1 text-xs text-[var(--secondary)]">
                      按章节学习会把资料整理成学习单元，之后可以逐章开始学习。只有你点上面的「组织教学」才会创建，阅读不需要它。
                    </p>
                    {organizeError && (
                      <Alert variant="destructive" className="mt-3">
                        <p className="mb-1 font-medium">组织教学失败</p>
                        <AlertDescription>
                          {organizeError}。你仍然可以直接阅读原文，也可以再试一次。
                        </AlertDescription>
                        <Button type="button" variant="secondary" className="mt-3" disabled={generating} onClick={() => void handleOrganizeTeaching()}>
                          重试
                        </Button>
                      </Alert>
                    )}
                  </section>
                </CardContent></Card>
              ) : (
                <Card><CardContent className="p-8 text-center" data-unit-list-status="empty">
                  <h3 className="font-semibold">暂无学习单元</h3>
                  <p className="mt-2 text-sm text-[var(--secondary)]">本次创建未返回学习单元，不表示资料已经学完。可检查原文件或重新解析。</p>
                  <Button variant="secondary" className="mt-4" onClick={() => setRetryCount((count) => count + 1)}>重试</Button>
                </CardContent></Card>
              )
            )}

            {!loading && !error && !isReprocessing && displayUnits.length > 0 && (
              <div className="space-y-2" data-unit-list-status="ready">
                {displayUnits.map((item, index) => {
                  const menuKey = `row:${item.unit.id}`
                  return (
                    <PathUnitRow
                      key={item.unit.id}
                      item={item}
                      index={index}
                      selected={item.unit.id === selectedDisplayUnit?.unit.id}
                      menuOpen={openMenuKey === menuKey}
                      onSelect={() => setSelectedUnitId(item.unit.id)}
                      onMenuOpenChange={(open) => {
                        if (open) setSelectedUnitId(item.unit.id)
                        setOpenMenuKey(open ? menuKey : null)
                      }}
                    />
                  )
                })}
              </div>
            )}
          </div>
        </section>

        {!loading && !error && !isReprocessing && selectedDisplayUnit && (
          <DetailPanel
            item={selectedDisplayUnit}
            index={selectedUnitIndex >= 0 ? selectedUnitIndex : 0}
            weaknessState={weaknessReadState}
            weaknessItems={weaknessReadState === 'ready'
              ? weaknessItems.filter(
                  (weakness) => weakness.learningUnitId === selectedDisplayUnit.unit.id,
                )
              : []}
            menuOpen={openMenuKey === `panel:${selectedDisplayUnit.unit.id}`}
            onMenuOpenChange={(open) =>
              setOpenMenuKey(open ? `panel:${selectedDisplayUnit.unit.id}` : null)
            }
          />
        )}
      </div>}

      {reprocessDialogOpen ? (
        <ReprocessConfirmDialog
          pending={isReprocessing}
          triggerRef={reprocessTriggerRef}
          onCancel={() => setReprocessDialogOpen(false)}
          onConfirm={() => void executeReprocess()}
        />
      ) : null}
    </div>
  )
}

function ReprocessConfirmDialog({
  pending,
  triggerRef,
  onCancel,
  onConfirm,
}: {
  pending: boolean
  triggerRef: RefObject<HTMLButtonElement | null>
  onCancel: () => void
  onConfirm: () => void
}) {
  const dialogRef = useRef<HTMLDivElement>(null)
  const cancelButtonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const triggerElement = triggerRef.current
    cancelButtonRef.current?.focus()
    return () => {
      const returnTarget =
        previousFocus && previousFocus.isConnected ? previousFocus : triggerElement
      if (returnTarget && returnTarget.isConnected && !returnTarget.hasAttribute('disabled')) {
        returnTarget.focus()
      }
    }
  }, [triggerRef])

  const onCancelRef = useRef(onCancel)
  useEffect(() => {
    onCancelRef.current = onCancel
  }, [onCancel])

  useEffect(() => {
    function onWindowKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape' || pending) return
      event.preventDefault()
      event.stopPropagation()
      onCancelRef.current()
    }
    window.addEventListener('keydown', onWindowKeyDown, true)
    return () => window.removeEventListener('keydown', onWindowKeyDown, true)
  }, [pending])

  function containFocus(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Tab') return
    const container = dialogRef.current
    if (!container) return
    const focusables = Array.from(
      container.querySelectorAll<HTMLElement>(
        'button:not(:disabled), [href], input:not(:disabled), textarea:not(:disabled), select:not(:disabled)',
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

  return createPortal(
    <div
      className="motion-backdrop-enter fixed inset-0 z-50 flex items-center justify-center bg-[var(--ink)]/30 p-4"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget && !pending) onCancel()
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="reprocess-confirm-title"
        aria-describedby="reprocess-confirm-desc"
        onKeyDown={containFocus}
        className="motion-dialog-enter w-full max-w-md rounded-panel border border-[var(--border)] bg-[var(--panel-bg)] p-5 shadow-panel"
      >
        <h2 id="reprocess-confirm-title" className="text-base font-semibold text-[var(--ink)]">
          确认重新解析资料
        </h2>
        <p id="reprocess-confirm-desc" className="mt-2 text-sm leading-6 text-[var(--secondary)]">
          重新解析会按当前规则重建正文并刷新章节定位，已有的学习记录与笔记会保留。
        </p>
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <Button
            ref={cancelButtonRef}
            type="button"
            variant="secondary"
            disabled={pending}
            onClick={onCancel}
          >
            取消
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={pending}
            onClick={onConfirm}
          >
            {pending ? '正在重新解析…' : '继续重新解析'}
          </Button>
        </div>
      </div>
    </div>,
    document.body,
  )
}

function Metric({ value, label }: { value: number | string; label: string }) {
  return (
    <div className="min-w-[92px] rounded-lg bg-[var(--surface-soft)] px-3 py-2">
      <div className="text-lg font-semibold leading-none text-[var(--ink)]">{value}</div>
      <div className="mt-1 text-xs text-[var(--muted)]">{label}</div>
    </div>
  )
}

function PathUnitRow({
  item,
  index,
  selected,
  menuOpen,
  onSelect,
  onMenuOpenChange,
}: {
  item: DisplayUnit
  index: number
  selected: boolean
  menuOpen: boolean
  onSelect: () => void
  onMenuOpenChange: (open: boolean) => void
}) {
  return (
    <article
      data-unit-id={item.unit.id}
      data-weakness-status={item.activeWeaknessCount > 0 ? 'pending' : 'none'}
      data-weakness-pending-count={item.activeWeaknessCount}
      data-keypoint-count={effectiveKeyPoints(item.unit).length}
      data-keypoint-status={effectiveKeyPoints(item.unit).length > 0 ? 'present' : 'empty'}
    >
      <Card
        surface="block"
        className={[
          'grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-3 p-4 transition-colors sm:p-5',
          selected ? 'border-primary' : 'hover:border-primary/40',
        ].join(' ')}
      >
      <button
        type="button"
        aria-label={`选择学习单元 ${index + 1}`}
        data-unit-select-status={selected ? 'selected' : 'unselected'}
        aria-pressed={selected}
        className="mt-0.5 flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--surface-soft)] text-sm font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
        onClick={(event) => {
          event.stopPropagation()
          onSelect()
        }}
      >
        {String(index + 1).padStart(2, '0')}
      </button>

      <button
        type="button"
        aria-pressed={selected}
        data-unit-title-status={selected ? 'selected' : 'unselected'}
        className="min-w-0 rounded-md text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
        onClick={(event) => {
          event.stopPropagation()
          onSelect()
        }}
      >
        <div className="flex min-w-0 items-start gap-2">
          <h3 title={item.unit.title} className="min-w-0 flex-1 break-words text-base font-semibold leading-snug text-[var(--ink)]">
            {item.displayTitle}
          </h3>
          {item.activeWeaknessCount > 0 && (
            <Badge variant="outline" className="shrink-0">有待复习点</Badge>
          )}
        </div>
        <p className="mt-2 line-clamp-2 break-words text-sm leading-6 text-[var(--secondary)]">
          {item.displaySummary}
        </p>
        <div className="mt-3 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 text-xs text-[var(--muted)]">
          <span className="inline-flex min-w-0 max-w-full items-center gap-1">
            <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--outline-variant)]" />
            <span className="truncate">{item.sourceText}</span>
          </span>
          <span className="inline-flex shrink-0 items-center gap-1">
            <Layers className="h-3.5 w-3.5 text-[var(--outline-variant)]" />
            {effectiveKeyPoints(item.unit).length} 个要点
          </span>
          <KeyPointChips
            keyPoints={effectiveKeyPoints(item.unit)}
            totalCount={effectiveKeyPoints(item.unit).length}
            compact
          />
          {item.activeWeaknessCount > 0 && (
            <span className="inline-flex shrink-0 items-center gap-1 text-[var(--warning-text)]">
              <AlertTriangle className="h-3.5 w-3.5" />
              {item.activeWeaknessCount} 个待复习点
            </span>
          )}
        </div>
      </button>

      <div className="col-span-2 border-t border-[var(--border-soft)] pt-3">
        <UnitActions
          unit={item.unit}
          place="row"
          includeWorkspaceOpen
          menuOpen={menuOpen}
          onMenuOpenChange={onMenuOpenChange}
        />
      </div>
      </Card>
    </article>
  )
}

function UnitActions({
  unit,
  place,
  includeWorkspaceOpen = false,
  menuOpen,
  onMenuOpenChange,
}: {
  unit: LearningUnitResponse
  place: UnitActionsPlace
  includeWorkspaceOpen?: boolean
  menuOpen: boolean
  onMenuOpenChange: (open: boolean) => void
}) {
  const detailsRef = useRef<HTMLDetailsElement>(null)
  const triggerRef = useRef<HTMLElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const menuId = `unit-more-menu-${place}-${unit.id}`

  useLayoutEffect(() => {
    const menu = menuRef.current
    if (!menu) return
    if (!menuOpen) {
      menu.style.position = ''
      menu.style.top = ''
      menu.style.left = ''
      menu.style.maxHeight = ''
      menu.dataset.placement = 'bottom'
      return
    }
    function updatePosition() {
      const trigger = triggerRef.current
      if (!trigger || !menu) return
      const next = computeChapterMenuPosition(
        trigger.getBoundingClientRect(),
        menu.getBoundingClientRect(),
        { width: window.innerWidth, height: window.innerHeight },
      )
      menu.style.position = 'fixed'
      menu.style.top = `${next.top}px`
      menu.style.left = `${next.left}px`
      menu.style.maxHeight = `${next.maxHeight}px`
      menu.dataset.placement = next.placement
    }
    updatePosition()
    window.addEventListener('resize', updatePosition)
    window.addEventListener('scroll', updatePosition, true)
    return () => {
      window.removeEventListener('resize', updatePosition)
      window.removeEventListener('scroll', updatePosition, true)
    }
  }, [menuOpen])

  useEffect(() => {
    if (!menuOpen) return
    function closeOnOutsidePointer(event: MouseEvent) {
      const root = detailsRef.current
      if (!root) return
      if (event.target instanceof Node && root.contains(event.target)) return
      onMenuOpenChange(false)
    }
    document.addEventListener('mousedown', closeOnOutsidePointer, true)
    return () => document.removeEventListener('mousedown', closeOnOutsidePointer, true)
  }, [menuOpen, onMenuOpenChange])

  useEffect(() => {
    if (!menuOpen) return
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      onMenuOpenChange(false)
      triggerRef.current?.focus()
    }
    window.addEventListener('keydown', closeOnEscape, true)
    return () => window.removeEventListener('keydown', closeOnEscape, true)
  }, [menuOpen, onMenuOpenChange])

  return (
    <nav
      aria-label="单元学习方式"
      data-unit-actions-status="present"
      data-unit-id={unit.id}
      data-unit-actions-place={place}
      className="flex flex-wrap items-center gap-2 text-sm"
      onClick={(event) => event.stopPropagation()}
    >
      <StartUnitStudy unit={unit} place={place} />
      <Button variant="secondary" asChild>
        <Link to={`/read/${unit.documentId}/${unit.id}`}>阅读完整正文</Link>
      </Button>
      <details
        ref={detailsRef}
        open={menuOpen}
        data-testid={`unit-more-actions-${place}`}
        className="group relative"
      >
        <summary
          ref={triggerRef}
          role="button"
          aria-haspopup="true"
          aria-expanded={menuOpen}
          aria-controls={menuId}
          className="inline-flex h-9 min-h-9 cursor-pointer list-none items-center gap-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--secondary)] select-none hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden"
          onClick={(event) => {
            event.preventDefault()
            event.stopPropagation()
            onMenuOpenChange(!menuOpen)
          }}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' && event.key !== ' ') return
            event.preventDefault()
            event.stopPropagation()
            onMenuOpenChange(!menuOpen)
          }}
        >
          更多方式
          <ChevronDown className="h-3.5 w-3.5 transition-transform duration-[var(--duration-micro)] group-open:rotate-180" />
        </summary>
        <div
          ref={menuRef}
          id={menuId}
          data-unit-more-menu=""
          data-placement="bottom"
          className="motion-popover-enter z-[var(--z-popover)] flex max-w-[calc(100vw-1rem)] flex-col items-start gap-1.5 overflow-y-auto rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-2.5 shadow-panel sm:min-w-52"
        >
          {includeWorkspaceOpen ? <OpenUnitInWorkspace unit={unit} /> : null}
          <StartUnitReview unit={unit} />
          <Button asChild variant="ghost" className="h-8 min-h-8 w-full justify-start px-2.5 text-xs">
            <Link to={`/recall/${unit.documentId}/${unit.id}`}>直接主动回忆</Link>
          </Button>
          <Link
            className="inline-flex h-8 min-h-8 w-full items-center px-2.5 text-xs font-medium text-[var(--primary)] hover:underline focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            to={`/recall/${unit.documentId}/${unit.id}?mode=ai`}
          >
            AI 学习任务（可选）
          </Link>
        </div>
      </details>
    </nav>
  )
}

/**
 * 单元动作出现在两个地方（列表行和详情面板），同一个单元因此有两组同名按钮。
 * 驱动脚本按 `data-unit-id` + `data-unit-actions-place` 定位，不靠按钮顺序。
 */
type UnitActionsPlace = 'row' | 'panel'

/**
 * 「开始学习」：一个单元进入学习线程的唯一显式动作（Issue #288 P3）。
 *
 * 资料陪学与自由探索共用同一个线程工作台，所以这里只负责把单元变成线程并跳转
 * `/threads/:id`，不新开页面、也不复制线程状态。同单元已有线程时重开那一个
 * （`findOrCreateUnitThread` 是唯一实现：它只发一次请求，复用裁决在服务端；
 * 知识导图也走它，见 Issue #389）。
 *
 * 阅读、切章节、打开学习地图都不经过这里，所以它们都不会创建线程。
 */
function StartUnitStudy({
  unit,
  place,
}: {
  unit: LearningUnitResponse
  place: UnitActionsPlace
}) {
  const navigate = useNavigate()
  const [state, setState] = useState<
    | { status: 'idle' }
    | { status: 'opening' }
    | { status: 'error'; message: string }
  >({ status: 'idle' })
  const inFlight = useRef(false)
  const opening = useRef<AbortController | null>(null)

  useEffect(() => () => opening.current?.abort(), [])

  async function startStudy() {
    if (inFlight.current) return
    inFlight.current = true
    const controller = new AbortController()
    opening.current = controller
    setState({ status: 'opening' })
    try {
      const threadId = await findOrCreateUnitThread(unit, controller.signal)
      if (controller.signal.aborted) return
      navigate(studyThreadPath(threadId))
    } catch (reason) {
      if (controller.signal.aborted) return
      setState({
        status: 'error',
        message: reason instanceof Error ? reason.message : '打开学习线程失败',
      })
    } finally {
      if (!controller.signal.aborted) {
        inFlight.current = false
        opening.current = null
      }
    }
  }

  return (
    <span className="inline-flex flex-col items-start gap-1">
      <Button
        type="button"
        variant="primary"
        data-testid={`start-unit-study-${place}`}
        onClick={() => void startStudy()}
        disabled={state.status === 'opening'}
        title="为这个单元创建或重开学习线程，进入学习工作台"
      >
        {state.status === 'opening' ? '正在打开学习线程…' : '开始学习'}
      </Button>
      {state.status === 'error' ? (
        <span role="alert" className="max-w-xs text-xs text-[var(--error-text)]">
          {state.message}
        </span>
      ) : null}
    </span>
  )
}

/**
 * 把单元作为 `reading` 内容引用打开到中央工作区，然后离开列表页。
 *
 * 这是学习地图唯一新增的接线：渲染器（`registry.ts:121`）与读取接口
 * `getLearningUnitReading` 都已存在，这里只提供生产入口。单元行已经带着
 * `documentId` 与单元 `id`，所以 `ReadingContentRef` 的两个必填字段都真实可得，
 * 不需要新后端。
 */
function OpenUnitInWorkspace({ unit }: { unit: LearningUnitResponse }) {
  const navigate = useNavigate()
  return (
    <Button
      type="button"
      variant="secondary"
      title="在中央工作区以标签打开这个单元，不需要回列表"
      onClick={() => {
        openContent({ kind: 'reading', documentId: unit.documentId, unitId: unit.id })
        navigate(WORKSPACE_PATH)
      }}
    >
      在工作区阅读
    </Button>
  )
}

/**
 * 「为这个单元开始一次复习」：创建 `review_session` 并写入第一道回忆题。
 *
 * 只补调用点：scope 用 `resource_section` 指向真实行（documentId + unitId），
 * 状态仍由 review_session_service 拥有；这里不猜状态、不碰旧 ReviewTask。
 * 幂等键由「资料 + 单元 + 本地日历日」派生，重复点击拿到同一个会话。
 *
 * 打开方式：把**这个会话**作为 `review` 内容引用开进中央工作区，然后离开列表页。
 * 旧 `/review` 只剩路由重定向，导向它的链接会把人送回首页（#120）。
 */
function StartUnitReview({ unit }: { unit: LearningUnitResponse }) {
  const navigate = useNavigate()
  const clock = useMemo(() => readClock(), [])
  const [state, setState] = useState<
    | { status: 'idle' }
    | { status: 'saving' }
    | { status: 'error'; message: string; sessionId: string | null }
  >({ status: 'idle' })
  const inFlight = useRef(false)

  // 会话已经在服务端：入口只负责把同一个会话放进工作区，不复制它的状态。
  function openSessionInWorkspace(sessionId: string) {
    openContent({ kind: 'review', id: sessionId })
    navigate(WORKSPACE_PATH)
  }

  async function startReview() {
    if (inFlight.current) return
    inFlight.current = true
    setState({ status: 'saving' })
    const body = unitReviewPromptBody(unit.title)
    const baseKey = sessionCreateIdempotencyKey({
      documentId: unit.documentId,
      unitId: unit.id,
      localDate: clock.todayLocalDate,
    })
    let createdSessionId: string | null = null
    try {
      // 幂等键指向「这个单元今天这一轮」。重复点击拿到同一个会话；
      // 若今天上一轮已经结束，就顺着已结束会话的链开下一轮，不覆盖旧记录。
      let key = baseKey
      let openSession: ReviewSession | null = null
      for (let attempt = 0; attempt < MAX_REVIEW_ROUNDS_PER_CLICK; attempt += 1) {
        const result = await createReviewSession({
          scopeKind: 'resource_section',
          scope: { documentId: unit.documentId, unitId: unit.id, title: unit.title },
          idempotencyKey: key,
        })
        if (result.session.state === 'prepared' || result.session.state === 'active') {
          openSession = result.session
          break
        }
        key = `${baseKey}:after-${result.session.id}`
      }
      if (!openSession) {
        throw new Error('这个单元今天的复习轮次太多，暂时无法再开一轮新的复习。')
      }
      createdSessionId = openSession.id
      // 同一次交互里记录题目，否则工作区永远显示「这个复习会话还没有题目」。
      await recordReviewPrompt(openSession.id, {
        interaction: 'recall',
        body,
        origin: 'user',
        dedupeKey: promptDedupeKey(openSession.id, body),
      })
      setState({ status: 'idle' })
      openSessionInWorkspace(openSession.id)
    } catch (reason) {
      setState({
        status: 'error',
        message: createdSessionId
          ? `复习会话已创建，但题目没有写入：${reviewWriteFailure(reason)}`
          : reviewWriteFailure(reason),
        sessionId: createdSessionId,
      })
    } finally {
      inFlight.current = false
    }
  }

  return (
    <span className="inline-flex flex-col items-start gap-1">
      <Button
        type="button"
        variant="secondary"
        onClick={() => void startReview()}
        disabled={state.status === 'saving'}
        title="创建一次新的复习会话，并写入一道回忆题"
      >
        {state.status === 'saving' ? '正在创建复习…' : '为这个单元开始复习'}
      </Button>
      {state.status === 'error' ? (
        <span role="alert" className="max-w-xs text-xs text-[var(--error-text)]">
          {state.message}
          {state.sessionId ? (
            <>
              {' '}
              <button
                type="button"
                className="underline"
                onClick={() => openSessionInWorkspace(state.sessionId as string)}
              >
                在工作区打开这次复习
              </button>
            </>
          ) : null}
        </span>
      ) : null}
    </span>
  )
}

function DetailPanel({
  item,
  index,
  weaknessState,
  weaknessItems,
  menuOpen,
  onMenuOpenChange,
}: {
  item: DisplayUnit
  index: number
  weaknessState: WeaknessReadState
  weaknessItems: WeaknessItemResponse[]
  menuOpen: boolean
  onMenuOpenChange: (open: boolean) => void
}) {
  return (
    <aside
      aria-label="所选学习单元详情"
      className="min-w-0 xl:sticky xl:top-6"
      data-unit-id={item.unit.id}
      data-unit-detail-status="ready"
    >
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2 text-xs font-semibold text-[var(--secondary)]">
            <BookOpenText className="h-4 w-4" />
            当前选中单元
          </div>
          <div className="mt-3 flex items-start gap-3">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[var(--primary)] text-sm font-semibold text-[var(--on-primary)]">
              {String(index + 1).padStart(2, '0')}
            </span>
            <div className="min-w-0 flex-1">
              <h3 className="text-base font-semibold leading-snug text-[var(--ink)]">
                {item.displayTitle}
              </h3>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {item.activeWeaknessCount > 0 && (
                  <span className="rounded-md border border-[var(--warning-border)] bg-[var(--warning-bg)] px-2 py-0.5 text-xs font-semibold text-[var(--warning-text)]">
                    有待复习点
                  </span>
                )}
                <span className="text-xs text-[var(--secondary)]">{item.sourceText}</span>
              </div>
            </div>
          </div>
        </CardHeader>

        <CardContent className="space-y-5">
          <p className="text-xs leading-6 text-[var(--muted)]">以下摘要与要点仅供预览，不是完整正文或你的能力状态。</p>
          <section
            data-keypoint-status={effectiveKeyPoints(item.unit).length > 0 ? 'present' : 'empty'}
            data-keypoint-count={effectiveKeyPoints(item.unit).length}
          >
            <h4 className="mb-2 flex items-center gap-2 text-sm font-semibold text-[var(--ink)]">
              <ListChecks className="h-4 w-4 text-[var(--primary)]" />
              核心要点
            </h4>
            <KeyPointChips
              keyPoints={effectiveKeyPoints(item.unit)}
              totalCount={effectiveKeyPoints(item.unit).length}
              limit={8}
            />
          </section>

          <section className="rounded-lg bg-[var(--surface-soft)] p-3" data-detail-section="supplement">
            <details
              data-supplement-status={item.unit.difficulties?.length > 0 ? 'present' : 'empty'}
              data-supplement-count={item.unit.difficulties?.length ?? 0}
            >
              <summary className="-my-1.5 inline-flex min-h-6 cursor-pointer items-center py-1.5 text-sm font-semibold text-[var(--ink)]">
                补充提示
              </summary>
              <div className="mt-3 space-y-2 text-sm text-[var(--secondary)]">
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

          <section className="rounded-lg bg-[var(--surface-soft)] p-3" data-detail-section="mistakes">
            <details
              data-mistakes-status={
                weaknessState === 'loading'
                  ? 'loading'
                  : weaknessState === 'error'
                    ? 'error'
                    : weaknessItems.length > 0
                      ? 'present'
                      : 'empty'
              }
            >
              <summary className="-my-1.5 inline-flex min-h-6 cursor-pointer items-center py-1.5 text-sm font-semibold text-[var(--ink)]">
                易错点与原文片段
              </summary>
              <div className="mt-3 space-y-3 text-sm text-[var(--secondary)]">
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
                <p
                  className="border-t border-[var(--border-soft)] pt-3 text-xs leading-relaxed text-[var(--secondary)]"
                  data-source-status={sourceExcerpt(item.unit) ? 'present' : 'empty'}
                >
                  {sourceExcerpt(item.unit)}
                </p>
              </div>
            </details>
          </section>
          <details
            className="text-sm"
            data-summary-status={item.unit.summary?.trim() ? 'present' : 'empty'}
          >
            <summary className="-my-1.5 inline-flex min-h-6 cursor-pointer items-center py-1.5 font-medium">完整摘要与单元标题</summary>
            <p className="mt-3 break-words font-medium">{item.unit.title}</p>
            <p className="mt-2 whitespace-pre-wrap break-words leading-6 text-[var(--secondary)]">{item.unit.summary || '暂无摘要'}</p>
          </details>
          <Separator />
          <UnitActions
            unit={item.unit}
            place="panel"
            menuOpen={menuOpen}
            onMenuOpenChange={onMenuOpenChange}
          />
        </CardContent>
      </Card>
    </aside>
  )
}
