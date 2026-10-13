import { useEffect, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { LearningRecordView } from '@/components/study/LearningRecordView'
import { createAiTasks, createRecall, getRecall, getRecallReview, getLearningRecord, submitRecall } from '@/lib/api'
import type { LearningRecord, RecallQuestion } from '@/lib/api-types'

function RecallSession({ documentId, unitId, questionId, reviewTaskId, ai }: { documentId: string; unitId: string; questionId: string | null; reviewTaskId: string | null; ai: boolean }) {
  const [question, setQuestion] = useState<RecallQuestion | null>(null)
  const [tasks, setTasks] = useState<RecallQuestion[]>([])
  const [generationStatus, setGenerationStatus] = useState('')
  const [answer, setAnswer] = useState('')
  const [record, setRecord] = useState<LearningRecord | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submissionKey = useRef(crypto.randomUUID())
  const [submitted, setSubmitted] = useState<{ answer: string; action: 'answer' | 'skip' } | null>(null)

  useEffect(() => {
    let cancelled = false
    async function load() {
      if (!questionId) return
      try {
        const review = reviewTaskId ? await getRecallReview(reviewTaskId) : null
        const data = review?.question ?? await getRecall(questionId)
        if (data.documentId !== documentId || data.learningUnitId !== unitId || data.questionId !== questionId) throw new Error('任务与资料/单元不匹配。')
        const saved = review?.attemptId ? await getLearningRecord(documentId, review.attemptId) : null
        if (!cancelled) { setQuestion(data); if (saved) setRecord(saved) }
      } catch (reason) { if (!cancelled) setError(reason instanceof Error ? reason.message : '读取任务失败') }
    }
    void load()
    return () => { cancelled = true }
  }, [documentId, unitId, questionId, reviewTaskId])

  async function start() {
    setBusy(true); setError('')
    try {
      if (ai) {
        const result = await createAiTasks(documentId, unitId)
        setTasks(result.questions); setQuestion(result.questions[0])
        setGenerationStatus(result.status === 'reused' ? '复用历史 AI 任务（保留当时生成身份）' : 'AI 任务已生成并保存 · 结构与来源已校验')
      } else setQuestion(await createRecall(documentId, unitId))
    }
    catch (reason) { setError(reason instanceof Error ? reason.message : '无法建立可靠任务') }
    finally { setBusy(false) }
  }
  async function submit(action: 'answer' | 'skip') {
    if (!question || busy) return
    setBusy(true); setError('')
    const request = submitted ?? { answer: action === 'skip' ? '' : answer, action }
    setSubmitted(request)
    try { setRecord(await submitRecall(question.questionId, request.answer, request.action, submissionKey.current, reviewTaskId ?? undefined)) }
    catch (reason) { setError(reason instanceof Error ? reason.message : '提交失败；可重试同一提交') }
    finally { setBusy(false) }
  }

  const isAi = question ? question.generationPath === 'grounded_ai_learning_v1' : ai
  return <main className="mx-auto max-w-5xl space-y-5 p-6 text-[var(--ink)]">
    <nav className="flex flex-wrap gap-4 text-[var(--primary)]"><Link to={`/read/${documentId}/${unitId}`}>返回阅读</Link><Link to={`/history/${documentId}`}>资料学习历史</Link></nav>
    <h1 className="text-2xl font-bold">{isAi ? 'AI 学习任务' : '无 Key 主动回忆'}</h1>
    {isAi ? <p>使用已配置的 Provider / Model，发送当前单元资料生成任务。参考答案用于自主核对，系统不自动评价开放回答。<Link to="/settings">配置模型</Link> · <Link to={`/recall/${documentId}/${unitId}`}>基础主动回忆（无需 AI）</Link></p> : <p>无需配置 AI API Key，基础学习可用。本路径不调用远程模型，也不自动判断回答正确性。</p>}
    {generationStatus && <p role="status">{generationStatus}</p>}
    {!record && !submitted && tasks.length > 1 && <nav className="flex gap-3" aria-label="AI 任务选择">{tasks.map((task, index) => <Button key={task.questionId} variant="secondary" onClick={() => { setQuestion(task); setAnswer(''); submissionKey.current = crypto.randomUUID() }} disabled={busy || question?.questionId === task.questionId}>任务 {index + 1}</Button>)}</nav>}
    {record ? <LearningRecordView key={record.attemptId} initial={record} /> : question ? <section className="space-y-4">
      <p role="status">正在回忆{reviewTaskId ? ' · 复习再次回答' : ''}</p>
      <p>{question.stem}</p>
      {question.generationProvenance?.modelId && <p>生成模型：{question.generationProvenance.provider} · {question.generationProvenance.modelId}</p>}
      <p className="break-all text-sm">来源绑定 · Revision：{question.contentRevisionId} · 路径：{question.generationPath}</p>
      <label className="block">你的回答<textarea aria-label="你的回答" value={answer} onChange={(event) => setAnswer(event.target.value)} disabled={busy || submitted !== null} className="mt-2 block min-h-48 w-full rounded-xl border p-4" /></label>
      <p className="text-sm">保存成功后才显示冻结参考。曾阅读原文不代表已验证闭卷或独立作答。</p>
      <div className="flex gap-4"><Button onClick={() => submit('answer')} disabled={busy || (!answer.trim() && !submitted)}>提交回答</Button>
        <Button variant="secondary" onClick={() => submit('skip')} disabled={busy || submitted !== null}>明确跳过</Button></div>
      {submitted && !busy && error && <Button onClick={() => submit(submitted.action)}>重试原提交</Button>}
    </section> : <Button onClick={start} disabled={busy || !!questionId}>{busy ? (isAi ? '正在生成 AI 任务…' : '正在建立任务…') : questionId ? '读取原任务…' : isAi ? '生成 AI 学习任务' : '开始主动回忆'}</Button>}
    {record && tasks.some(t => t.questionId !== question?.questionId) && <div className="flex gap-3">{tasks.filter(t => t.questionId !== question?.questionId).map((task) => <Button key={task.questionId} onClick={() => { setQuestion(task); setRecord(null); setAnswer(''); setSubmitted(null); submissionKey.current = crypto.randomUUID() }}>继续任务 {tasks.indexOf(task) + 1}</Button>)}</div>}
    {error && <p role="alert">{error}</p>}
  </main>
}

export function RecallPage() {
  const { documentId, unitId } = useParams()
  const [params] = useSearchParams()
  if (!documentId || !unitId) return <p role="alert">请选择资料与 LearningUnit。</p>
  return <RecallSession key={`${documentId}:${unitId}:${params.toString()}`} documentId={documentId} unitId={unitId} questionId={params.get('questionId')} reviewTaskId={params.get('reviewTaskId')} ai={params.get('mode') === 'ai'} />
}
