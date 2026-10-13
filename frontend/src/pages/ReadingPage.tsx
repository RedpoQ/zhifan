import { useEffect, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { SourceCard } from '@/components/source/SourceCard'
import { SourcePanel } from '@/components/source/SourcePanel'
import { getLearningUnitReading } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'

function sourceLabel(source: ReadingResponse['blocks'][number]['sources'][number]) {
  const locator = source.locator
  if (locator.format === 'markdown') {
    const lines = locator.lines1BasedHalfOpen
    return lines ? `Markdown 行 ${lines[0]}–${Math.max(lines[0], lines[1] - 1)}` : 'Markdown 逻辑位置'
  }
  return `DOCX 正文块 ${locator.bodyChildOrdinal}${locator.rowOrdinal ? ` · 行 ${locator.rowOrdinal} / 单元格 ${locator.cellOrdinal} / 段落 ${locator.paragraphOrdinal}` : ''}`
}

export function ReadingPage() {
  const { documentId, unitId } = useParams()
  const [params] = useSearchParams()
  const chunkId = params.get('chunkId')
  const [loaded, setReading] = useState<ReadingResponse | null>(null)
  const reading = loaded?.documentId === documentId && loaded?.learningUnitId === unitId ? loaded : null
  const [failure, setError] = useState<{ documentId: string; unitId: string; message: string } | null>(null)
  const error = failure && failure.documentId === documentId && failure.unitId === unitId ? failure.message : ''

  useEffect(() => {
    let cancelled = false
    if (documentId && unitId) {
      getLearningUnitReading(documentId, unitId).then((data) => {
        if (!cancelled) { setReading(data); setError(null) }
      }).catch((reason: unknown) => {
        if (!cancelled) { setReading(null); setError({ documentId, unitId, message: reason instanceof Error ? reason.message : '读取失败' }) }
      })
    }
    return () => { cancelled = true }
  }, [documentId, unitId])

  useEffect(() => {
    if (reading && chunkId) document.getElementById(`chunk-${chunkId}`)?.scrollIntoView?.({ block: 'start' })
  }, [reading, chunkId])

  return (
    <main className="mx-auto max-w-6xl space-y-5 p-6 text-[var(--ink)]">
      <nav className="flex flex-wrap gap-5 text-[var(--primary)]">
        <Link to={`/analysis/${documentId}`}>返回学习地图</Link>
        <Link to={`/study/${documentId}`} state={{ unitId }}>旧版训练（兼容入口）</Link>
        <Link to={`/recall/${documentId}/${unitId}`}>开始无 Key 主动回忆</Link>
        <Link to={`/recall/${documentId}/${unitId}?mode=ai`}>AI 学习任务</Link>
        <Link to={`/history/${documentId}`}>资料学习历史</Link>
      </nav>
      <h1 className="text-2xl font-bold">{reading?.documentTitle ?? '资料阅读'}</h1>
      {error ? <p role="alert">{error}</p> : !reading ? <p>正在读取正文…</p> : <>
        <h2 className="text-xl font-semibold">{reading.unitTitle}</h2>
        <p className="break-all text-xs text-[var(--secondary)]">内容修订：{reading.contentRevisionId ?? '未知'} · {reading.status}</p>
        {reading.limitations.map((text) => <p key={text} className="text-sm text-[var(--secondary)]">{text}</p>)}
        {reading.status === 'UNLOCATABLE' ? <p role="status">无法可靠定位原文；此处没有已验证引用。</p> : <div className="grid items-start gap-6 xl:grid-cols-[1fr_22rem]">
          <article className="min-w-0 space-y-5 rounded-2xl border border-[var(--border)] bg-white p-6">
            <p className="text-sm text-[var(--secondary)]">持久化正文（非规则摘要）</p>
            {chunkId && !reading.blocks.some((b) => b.chunkIds.includes(chunkId)) && <p role="alert">该引用不属于此单元修订，无法定位。</p>}
            {reading.blocks.map((block) => <section key={block.id} className="scroll-mt-6">
              {block.chunkIds.filter((id) => reading.blocks.find((b) => b.chunkIds.includes(id)) === block).map((id) => <span key={id} id={`chunk-${id}`} className="block scroll-mt-24" />)}
              {block.section && <h3 className="mb-2 text-sm font-semibold">{block.section}</h3>}
              {block.locationType !== 'logical' && <h3 className="mb-2 font-semibold">{block.locationType === 'slide' ? '幻灯片' : 'PDF 页'} {block.number}</h3>}
              <pre className="whitespace-pre-wrap break-words font-mono text-sm leading-7" style={{ tabSize: 4 }}>{block.text}</pre>
            </section>)}
          </article>
          <SourcePanel title="原文依据与逻辑位置">
            <div className="mt-5 space-y-4">
              {reading.status === 'PAGE_SCOPE' ? <p className="text-sm">页级提取文本；不是精确字符引用，未验证原始字节定位。</p> : reading.blocks.flatMap((block) => block.sources.map((source, index) =>
                <SourceCard key={`${block.id}-${index}`} index={index + 1} hideOpen locationLabel={sourceLabel(source)} source={{ id: `${block.id}-${index}`, page: 0, documentTitle: reading.documentTitle, section: block.section ?? undefined, excerpt: source.quote }} />
              ))}
            </div>
          </SourcePanel>
        </div>}
      </>}
    </main>
  )
}
