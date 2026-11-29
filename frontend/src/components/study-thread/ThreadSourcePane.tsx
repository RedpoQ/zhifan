import { useCallback, useEffect, useState } from 'react'
import { AlertCircle, BookOpen, Quote } from 'lucide-react'

import {
  ReadingBlocks,
  ReadingErrorAlert,
  ReadingSkeleton,
  ReadingUnlocatableAlert,
} from '@/components/reading'
import { ReadingMicroBlank } from '@/components/study-thread/ReadingMicroBlank'
import { SourcePicker } from '@/components/study-thread/SourcePicker'
import { StepCard } from '@/components/workspace-host/openui/local-learning'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { getLearningUnitReading } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'
import type { SourceState, StudyThreadSourceRef } from '@/lib/clients/study-threads'

export type SourceJump = { chunkId: string; request: number }

type ThreadSourcePaneProps = {
  sourceState: SourceState
  sourceJump?: SourceJump
  savingSource?: boolean
  defaultEditingSource?: boolean
  onBindSource: (sourceRef: StudyThreadSourceRef | null) => Promise<void>
  onQuoteEvidence: (payload: { evidenceQuote: string; sourceRef: StudyThreadSourceRef }) => void
  onExplainExcerpt?: (payload: { excerpt: string; sourceTitle: string }) => void
}

function sourceDetailLabel(detail: string | null): string {
  switch (detail) {
    case 'document_not_found':
      return '关联的原资料已不在资料库中，但你之前确认的学习经过与作品笔记不受影响。'
    case 'learning_unit_not_in_document':
      return '该学习单元已从资料中移除或重新划分，请重新选择原文位置。'
    case 'chunk_not_in_document':
    case 'chunk_not_in_learning_unit':
      return '原段落位置已不存在，请重新选择当前版本中的位置。'
    case 'document_revision_changed':
    case 'learning_unit_revision_changed':
      return '资料已被重新解析，历史定位不再指向最新修订。重新确认位置后即可继续对照原文。'
    default:
      return '当前原文位置暂时无法打开，可重新绑定最新资料位置。'
  }
}

export function ThreadSourcePane({
  sourceState,
  sourceJump,
  savingSource = false,
  defaultEditingSource = false,
  onBindSource,
  onQuoteEvidence,
  onExplainExcerpt,
}: ThreadSourcePaneProps) {
  const [editingSource, setEditingSource] = useState(defaultEditingSource)
  const [reading, setReading] = useState<ReadingResponse | null>(null)
  const [readingError, setReadingError] = useState<string | null>(null)
  const [loadingReading, setLoadingReading] = useState(false)

  const boundSource = sourceState.source
  const documentId = boundSource?.documentId
  const learningUnitId = boundSource?.learningUnitId
  const chunkId = sourceJump?.chunkId ?? boundSource?.chunkId ?? null
  const [reloadTick, setReloadTick] = useState(0)

  const handleRetryReading = useCallback(() => {
    setReadingError(null)
    setLoadingReading(true)
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    if (sourceState.status !== 'ready' || !documentId || !learningUnitId) {
      return
    }
    let cancelled = false
    getLearningUnitReading(documentId, learningUnitId)
      .then((data) => {
        if (cancelled) return
        setReading(data)
        setReadingError(null)
        setLoadingReading(false)
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setReading(null)
        setReadingError(reason instanceof Error ? reason.message : '读取正文失败')
        setLoadingReading(false)
      })
    return () => {
      cancelled = true
    }
  }, [sourceState.status, documentId, learningUnitId, reloadTick])

  useEffect(() => {
    if (reading && chunkId) {
      document.getElementById(`chunk-${chunkId}`)?.scrollIntoView?.({ block: 'start' })
    }
  }, [reading, chunkId, sourceJump])

  const activeReading = reading?.documentId === documentId && reading?.learningUnitId === learningUnitId
    ? reading
    : null
  const targetIndex = activeReading?.blocks.findIndex((block) => chunkId !== null && block.chunkIds.includes(chunkId)) ?? -1

  async function handleConfirmBind(nextSource: StudyThreadSourceRef | null) {
    await onBindSource(nextSource)
    setEditingSource(false)
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs text-[var(--secondary)]">
          <Icon icon={BookOpen} className="h-5 w-5 text-[var(--primary)]" />
          {sourceState.status === 'ready' && reading ? (
            <span>
              {reading.documentTitle} · {reading.unitTitle}
            </span>
          ) : sourceState.status === 'none' ? (
            <span>未绑定资料位置</span>
          ) : (
            <span className="text-[var(--warning-text)]">原文定位需要更新</span>
          )}
        </div>
        <Button
          type="button"
          variant="ghost"
          onClick={() => setEditingSource((prev) => !prev)}
        >
          {editingSource ? '收起' : boundSource ? '调整位置' : '绑定资料'}
        </Button>
      </div>

      {editingSource && (
        <SourcePicker
          initialSource={boundSource}
          saving={savingSource}
          confirmVariant={sourceState.status === 'none' ? 'primary' : 'secondary'}
          onConfirm={handleConfirmBind}
          onCancel={() => setEditingSource(false)}
        />
      )}

      {sourceState.status === 'missing' || sourceState.status === 'unlocatable' ? (
        <div
          role="alert"
          className="space-y-2 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] p-4 text-sm text-[var(--warning-text)]"
        >
          <div className="flex items-center gap-2 font-medium">
            <Icon icon={AlertCircle} />
            <span>{sourceState.status === 'missing' ? '关联资料已缺失' : '原文段落定位已失效'}</span>
          </div>
          <p className="text-xs leading-relaxed">{sourceDetailLabel(sourceState.detail)}</p>
          {!editingSource && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => setEditingSource(true)}
            >
              重新选择资料位置
            </Button>
          )}
        </div>
      ) : sourceState.status === 'none' ? (
        !editingSource && (
          <p className="py-2 text-sm text-[var(--secondary)]">
            未绑定资料位置，无资料也可继续写作与演练。
          </p>
        )
      ) : readingError ? (
        <ReadingErrorAlert error={readingError} documentId={documentId} onRetry={handleRetryReading} />
      ) : loadingReading || !activeReading ? (
        <ReadingSkeleton />
      ) : activeReading.status === 'UNLOCATABLE' ? (
        <ReadingUnlocatableAlert documentId={documentId} />
      ) : activeReading.blocks.length === 0 ? (
        <ReadingBlocks reading={activeReading} chunkId={chunkId} />
      ) : (
        <StepCard
          key={`${activeReading.documentId}:${activeReading.learningUnitId}:${activeReading.contentRevisionId}:${chunkId}:${sourceJump?.request}`}
          count={activeReading.blocks.length}
          initialIndex={Math.max(0, targetIndex)}
        >
          {(index) => {
            const block = activeReading.blocks[index]
            return (
              <>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    className="h-8 min-h-0 px-2 text-xs"
                    onClick={() => {
                      const targetChunk = block.chunkIds[0] ?? chunkId ?? undefined
                      onQuoteEvidence({
                        evidenceQuote: block.text.slice(0, 220),
                        sourceRef: {
                          documentId: activeReading.documentId,
                          learningUnitId: activeReading.learningUnitId,
                          ...(targetChunk ? { chunkId: targetChunk } : {}),
                          ...(activeReading.contentRevisionId
                            ? { contentRevisionId: activeReading.contentRevisionId }
                            : {}),
                        },
                      })
                    }}
                  >
                    <Icon icon={Quote} className="h-5 w-5" />
                    引第 {index + 1} 段
                  </Button>
                  {onExplainExcerpt && (
                    <Button
                      type="button"
                      variant="ghost"
                      className="h-8 min-h-0 px-2 text-xs"
                      onClick={() =>
                        onExplainExcerpt({
                          excerpt: block.text.slice(0, 400),
                          sourceTitle: `${activeReading.documentTitle} · ${activeReading.unitTitle}`,
                        })
                      }
                    >
                      解释第 {index + 1} 段
                    </Button>
                  )}
                </div>
                <ReadingBlocks
                  reading={{ ...activeReading, blocks: [block] }}
                  chunkId={targetIndex === -1 || targetIndex === index ? chunkId : null}
                />
                <ReadingMicroBlank key={block.id} text={block.text} />
              </>
            )
          }}
        </StepCard>
      )}
    </div>
  )
}
