import { AlertCircle, BookOpen, Layers } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card, CardHeader } from '@/components/ui/card'
import { useReadingFontSize } from '@/lib/chrome/reading-preferences'
import type { ReadingBody } from '@/lib/api-types'

type ReadingBlocksProps = {
  reading: ReadingBody
  chunkId: string | null
}

export function ReadingBlocks({ reading, chunkId }: ReadingBlocksProps) {
  const fontSize = useReadingFontSize()
  const isChunkMissing =
    Boolean(chunkId) && !reading.blocks.some((b) => b.chunkIds.includes(chunkId as string))

  return (
    <article
      className="min-w-0 space-y-5 rounded-2xl border border-[var(--border)] bg-[var(--panel-bg)] p-6 shadow-sm"
      data-reading-body-status="loaded"
      data-reading-block-count={reading.blocks.length}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-3">
        <div className="flex items-center gap-2">
          <BookOpen className="h-4 w-4 text-primary" />
          <p className="text-sm font-medium text-[var(--secondary)]">
            持久化正文（非规则摘要）
          </p>
        </div>
        <Badge variant="outline" className="text-xs text-muted-foreground">
          {reading.blocks.length} 个正文段落
        </Badge>
      </div>

      {isChunkMissing && (
        <Alert variant="destructive" role="region" aria-label="引用未匹配警告">
          <AlertCircle className="h-4 w-4" />
          <AlertTitle className="text-sm font-semibold">引用未匹配</AlertTitle>
          <AlertDescription>
            <p role="alert" className="text-sm">
              该引用不属于此单元修订，无法定位。
            </p>
          </AlertDescription>
        </Alert>
      )}

      {reading.blocks.length === 0 ? (
        <Card className="border-dashed bg-muted/20">
          <CardHeader className="text-center py-8">
            <Layers className="mx-auto h-8 w-8 text-muted-foreground/60" />
            <p className="mt-2 text-sm text-muted-foreground">该单元修订暂无正文段落</p>
          </CardHeader>
        </Card>
      ) : (
        <div className="min-w-0 space-y-6">
          {reading.blocks.map((block) => {
            const isTargeted = Boolean(chunkId && block.chunkIds.includes(chunkId))

            return (
              <section
                key={block.id}
                data-reading-block={block.id}
                className={`min-w-0 scroll-mt-6 rounded-xl border p-4 transition-colors ${
                  isTargeted
                    ? 'border-primary/50 bg-primary/[0.02] ring-1 ring-primary/20'
                    : 'border-border/60 bg-card hover:border-border'
                }`}
              >
                {/* Chunk anchor targets */}
                {block.chunkIds
                  .filter((id) => reading.blocks.find((b) => b.chunkIds.includes(id)) === block)
                  .map((id) => (
                    <span key={id} id={`chunk-${id}`} className="block scroll-mt-24" />
                  ))}

                {/* Section title */}
                {block.section && (
                  <h3 className="mb-2 text-sm font-semibold text-foreground">
                    {block.section}
                  </h3>
                )}

                {/* Scope location type: page or slide */}
                {block.locationType !== 'logical' && (
                  <h3
                    className="mb-2 text-sm font-semibold text-primary"
                    data-block-location-status={`${block.locationType}:${block.number ?? ''}`}
                  >
                    {block.locationType === 'slide' ? '幻灯片' : 'PDF 页'} {block.number}
                  </h3>
                )}

                {/* Literal untruncated content */}
                <div className="relative mt-2 min-w-0 max-w-full rounded-lg bg-[var(--surface-soft)]/50 p-4">
                  <pre
                    className="min-w-0 max-w-full whitespace-pre-wrap break-words break-all font-sans leading-[var(--leading-reading)] text-[var(--ink)]"
                    data-testid="reading-source-text"
                    style={{ tabSize: 4, fontSize }}
                  >
                    {block.text}
                  </pre>
                </div>
              </section>
            )
          })}
        </div>
      )}
    </article>
  )
}
