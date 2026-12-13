import { readingStatusLabel } from '@/lib/reading-status-labels'
import { declinedActivityCopy } from '@/lib/observation-labels'
import { verdictWordingOf } from '@/lib/verdict-labels'
import { useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { SourceCard } from '@/components/source/SourceCard'
import { saveSelfCheck, startRecallReview } from '@/lib/api'
import type { LearningRecord, ReadingResponse, SelfAssessment } from '@/lib/api-types'

import { SELF_ASSESSMENT_LABELS } from '@/lib/self-assessment'

function sourceLabel(source: ReadingResponse['blocks'][number]['sources'][number]) {
  const locator = source.locator
  if (locator.format === 'markdown') {
    const lines = locator.lines1BasedHalfOpen
    return lines ? `Markdown 行 ${lines[0]}–${Math.max(lines[0], lines[1] - 1)}` : 'Markdown 逻辑位置'
  }
  return `DOCX 正文块 ${locator.bodyChildOrdinal}${locator.rowOrdinal ? ` · 行 ${locator.rowOrdinal} / 单元格 ${locator.cellOrdinal} / 段落 ${locator.paragraphOrdinal}` : ''}`
}

export function LearningRecordView({ initial }: { initial: LearningRecord }) {
  const [record, setRecord] = useState(initial)
  const [choice, setChoice] = useState<SelfAssessment | ''>(initial.selfAssessment ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const saveKey = useRef(crypto.randomUUID())
  const reviewKey = useRef(crypto.randomUUID())
  const navigate = useNavigate()
  const reference = record.referenceReading
  const declined = declinedActivityCopy(record.activity)

  async function save() {
    if (!choice || busy) return
    setBusy(true); setError('')
    try {
      setRecord(await saveSelfCheck(record.documentId, record.attemptId, choice, saveKey.current))
      saveKey.current = crypto.randomUUID()
    } catch (reason) { setError(reason instanceof Error ? reason.message : '保存失败') }
    finally { setBusy(false) }
  }
  async function review() {
    setBusy(true); setError('')
    try {
      const result = await startRecallReview(record.documentId, record.attemptId, reviewKey.current)
      navigate(`/recall/${record.documentId}/${record.learningUnitId}?questionId=${encodeURIComponent(result.question.questionId)}&reviewTaskId=${encodeURIComponent(result.reviewTaskId)}`)
    } catch (reason) { setError(reason instanceof Error ? reason.message : '开始复习失败') }
    finally { setBusy(false) }
  }

  return <section
    className="min-w-0 space-y-5 [overflow-wrap:anywhere]"
    data-record-status={record.selfAssessment ? 'self_checked' : 'awaiting_self_check'}
    data-record-activity={record.activity}
    data-record-evaluation-status={record.systemEvaluation.result}
    data-record-generation-status={record.generationPath}
  >
    <p role="status" aria-live="polite" data-record-status-announcement="present">{record.selfAssessment ? '自主核对已保存' : '已提交，等待自主核对'}{declined ? ` · ${declined.status}` : ''}</p>
    <p>{record.generationPath === 'grounded_ai_learning_v1' ? 'AI 生成 · 历史任务' : record.generationPath === 'source_bound_recall_v1' ? '基础回忆 · 历史任务' : `历史任务 · ${record.generationPath}`}</p>
    {record.generationProvenance?.modelId && <p className="break-all text-sm">当时生成：{record.generationProvenance.provider} · {record.generationProvenance.modelId} · {record.generationProvenance.baseUrl} · {record.generationProvenance.generatedAt} · {record.generationProvenance.generationTaskId}</p>}
    <h2 className="text-xl font-semibold">原任务</h2><p>{record.stem}</p>
    <p>{record.dueRecall ? '到期自查' : record.reviewTaskId ? '复习再次回答' : '初次/普通回答'} · 提交时间：{record.answerSubmittedAt}</p>
    {record.dueRecall && record.activity === 'answer' && (
      <p className="text-sm text-[var(--secondary)]">本次回答已保存，下次复查时间已更新。</p>
    )}
    <p className="break-all text-sm">Revision：{record.contentRevisionId ?? '未知'} · Snapshot：{record.instrumentSnapshotId ?? '缺失'}</p>
    {record.sourceAttemptId && <Link to={`/history/${record.documentId}/${record.sourceAttemptId}`} className="text-[var(--primary)]">查看此次复习的原记录</Link>}
    <h2 className="text-xl font-semibold">原始回答</h2>
    <pre className="whitespace-pre-wrap rounded-xl border p-4 font-mono">{record.rawAnswer || (declined ? declined.raw : '原始回答为空')}</pre>
    <p data-evaluation-status={record.systemEvaluation.result}>{verdictWordingOf(record.systemEvaluation.result).recorded}</p>
    <p className="text-sm text-[var(--secondary)]">系统评价与用户自主核对独立保存；自评不表示掌握或系统认证。</p>
    {record.systemEvaluation.scorer?.identity && <p>当时评价方法：{record.systemEvaluation.scorer.identity} {record.systemEvaluation.scorer.version}</p>}
    {record.systemEvaluation.limitations.map((text) => <p key={text} className="text-sm">评价限制：{text}</p>)}
    {record.generationPath === 'grounded_ai_learning_v1' && <section className="space-y-2"><h2 className="text-xl font-semibold">冻结参考答案</h2><pre className="whitespace-pre-wrap">{record.frozenReference}</pre>{record.explanation && <p data-record-explanation-status="present">解释：{record.explanation}</p>}<p>结构与来源定位校验不等于参考答案语义已获证明；请对照原文自主核对。</p>{record.referenceSourceRefs.map((ref, index) => <p key={index}>引用原文：{ref.excerpt} · Chunk：{ref.chunkId} · 位置号：{ref.page}</p>)}</section>}
    <h2 className="text-xl font-semibold">冻结参考内容与来源</h2>
    {reference ? <div data-reference-status="present">
      <p className="min-w-0 [overflow-wrap:anywhere]" data-reference-identity-status="present" data-reading-status={reference.status}>{reference.documentTitle} · {reference.unitTitle} · {readingStatusLabel(reference.status)}</p>
      {reference.limitations.map((text) => <p key={text} className="text-sm">{text}</p>)}
      {reference.status === 'PAGE_SCOPE' && <p data-reference-precision-status="page_scope">页/幻灯片范围，不是精确字符引用。</p>}
      {reference.blocks.map((block) => <section key={block.id} className="space-y-2 rounded-xl border p-4">
        <h3 data-block-location-status={`${block.locationType}:${block.number ?? ''}`}>{block.locationType === 'slide' ? `幻灯片 ${block.number}` : block.locationType === 'page' ? `PDF 页 ${block.number}` : '逻辑原文位置'}</h3>
        <pre className="whitespace-pre-wrap break-words font-mono text-sm" style={{ tabSize: 4 }}>{block.text}</pre>
        {block.sources.map((source, index) => <SourceCard key={index} index={index + 1} hideOpen locationLabel={sourceLabel(source)} source={{ id: `${block.id}-${index}`, page: 0, documentTitle: reference.documentTitle, excerpt: source.quote }} />)}
      </section>)}
    </div> : <>
      <p data-reference-status="missing">历史记录 / 来源信息不完整，无法定位完整原文。未使用当前资料补齐。</p>
      {record.frozenReference && <pre className="whitespace-pre-wrap">{record.frozenReference}</pre>}
      {record.referenceSourceRefs.map((ref, index) => <p key={index}>当时来源声明：{ref.chunkId} · 位置号 {ref.page} · {ref.excerpt}（精度未确认）</p>)}
    </>}
    <Link to={`/read/${record.documentId}/${record.learningUnitId}`} className="text-[var(--primary)]">定位该 Revision 原文（来源缺失时不替换版本）</Link>
    {record.limitations.map((text) => <p key={text} className="text-sm text-[var(--secondary)]">{text}</p>)}
    <fieldset disabled={busy} className="space-y-3" data-self-check-status={choice ? 'chosen' : 'unchosen'}>
      <legend className="font-semibold">自主核对（主观记录，非系统评分）</legend>
      {Object.entries(SELF_ASSESSMENT_LABELS).map(([value, label]) => <label key={value} className="mr-4 inline-flex gap-2">
        <input type="radio" name={`self-${record.attemptId}`} value={value} checked={choice === value} onChange={() => setChoice(value as SelfAssessment)} />{label}
      </label>)}
      <div><Button variant="primary" data-self-check-save-status={!choice || busy ? 'disabled' : 'idle'} onClick={save} disabled={!choice || busy}>保存自主核对</Button></div>
    </fieldset>
    {record.dueRecall && record.activity === 'answer' && record.selfAssessment === 'MATCHES_REFERENCE' && (
      <p role="status">自查通过（非变式释放）</p>
    )}
    {record.selfAssessments.length > 0 && <section><h3>自主核对修订记录（保留每次事实）</h3><ol>
      {record.selfAssessments.map((check) => <li key={check.id}>{SELF_ASSESSMENT_LABELS[check.selfAssessment]} · {check.selfCheckedAt}</li>)}
    </ol></section>}
    {error && <p role="alert">{error}</p>}
    <div className="flex flex-wrap gap-4">
      {['source_bound_recall_v1', 'grounded_ai_learning_v1'].includes(record.generationPath) && <Button variant="primary" data-record-review-again-status={busy ? 'busy' : 'idle'} onClick={review} disabled={busy}>{record.generationPath === 'grounded_ai_learning_v1' ? '再次复习 AI 任务' : '再次主动回忆'}</Button>}
      <Link to={`/history/${record.documentId}`} className="text-[var(--primary)]">查看资料学习历史</Link>
      <Link to={`/analysis/${record.documentId}`} className="text-[var(--primary)]">继续学习 · 选择当前单元</Link>
    </div>
  </section>
}
