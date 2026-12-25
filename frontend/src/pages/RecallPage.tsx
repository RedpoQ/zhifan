import { useEffect, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader } from '@/components/ui/card'
import { Separator } from '@/components/ui/separator'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { ModelGuidance } from '@/components/model/ModelGuidance'
import { LearningRecordView } from '@/components/study/LearningRecordView'
import { createAiTasks, createRecall, getRecall, getRecallReview, getLearningRecord, submitRecall } from '@/lib/api'
import { isModelNotConfiguredError } from '@/lib/api-errors'
import type { DueRecallSnapshot, LearningRecord, RecallQuestion } from '@/lib/api-types'

/** 一次回忆提交的内容意图：回答正文 + 动作。重试原样重发同一份。 */
type RecallRequest = { answer: string; action: 'answer' | 'skip' }

/**
 * 本页「原始回答」的提交状态。四个相位互斥，所以「已提交」不可能还在存，
 * 「保存失败」也不可能同时带着成功记录（#578 R-11）。
 */
type RecallSubmission =
  | { phase: 'idle' }
  | { phase: 'saving'; request: RecallRequest }
  | { phase: 'failed'; request: RecallRequest; error: string }
  | { phase: 'saved'; request: RecallRequest }

const IDLE_SUBMISSION: RecallSubmission = { phase: 'idle' }

function RecallSession({ documentId, unitId, questionId, reviewTaskId, ai, dueReview }: {
  documentId: string
  unitId: string
  questionId: string | null
  reviewTaskId: string | null
  ai: boolean
  dueReview: DueRecallSnapshot | null
}) {
  const [question, setQuestion] = useState<RecallQuestion | null>(null)
  const [tasks, setTasks] = useState<RecallQuestion[]>([])
  const [completedQuestions, setCompletedQuestions] = useState<string[]>([])
  const [generationStatus, setGenerationStatus] = useState('')
  const [answer, setAnswer] = useState('')
  const [record, setRecord] = useState<LearningRecord | null>(null)
  const [error, setError] = useState('')
  // 「没有可用模型」的 reason：与学习工作台、Agent 面板共用同一份引导。
  const [modelReason, setModelReason] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [loading, setLoading] = useState(!!questionId)
  const [loadRetry, setLoadRetry] = useState(0)
  const submissionKey = useRef(crypto.randomUUID())
  const [submission, setSubmission] = useState<RecallSubmission>(IDLE_SUBMISSION)
  // 单飞锁用 ref：同 tick 的第二次点击在 state 上还看到相位未变。键是本次意图的
  // 幂等键（`submissionKey`），所以“重试原提交”Join 同一请求而不是再发一份。
  const submitInFlight = useRef<{ key: string; promise: Promise<void> } | null>(null)
  const startInFlight = useRef(false)
  const submitted = submission.phase === 'idle' ? null : submission.request
  const saving = submission.phase === 'saving'
  const submitError = submission.phase === 'failed' ? submission.error : null
  const displayError = error || submitError

  useEffect(() => {
    let cancelled = false
    async function load() {
      if (!questionId) return
      setLoading(true); setError('')
      try {
        const review = reviewTaskId ? await getRecallReview(reviewTaskId) : null
        const data = review?.question ?? await getRecall(questionId)
        if (data.documentId !== documentId || data.learningUnitId !== unitId || data.questionId !== questionId) throw new Error('任务与资料/单元不匹配。')
        const saved = review?.attemptId ? await getLearningRecord(documentId, review.attemptId) : null
        if (saved && (saved.documentId !== documentId || saved.learningUnitId !== unitId || saved.questionId !== questionId)) throw new Error('已保存记录与任务不匹配。')
        if (!cancelled) { setQuestion(data); if (saved) setRecord(saved) }
      } catch (reason) { if (!cancelled) setError(reason instanceof Error ? reason.message : '读取任务失败') }
      finally { if (!cancelled) setLoading(false) }
    }
    void load()
    return () => { cancelled = true }
  }, [documentId, unitId, questionId, reviewTaskId, loadRetry])

  async function start() {
    if (startInFlight.current) return
    startInFlight.current = true
    setStarting(true); setError(''); setModelReason(null)
    try {
      if (ai) {
        const result = await createAiTasks(documentId, unitId)
        if (!result.questions.length) throw new Error('没有可用的 AI 任务；可直接从资料开始回忆。')
        setTasks(result.questions); setQuestion(result.questions[0])
        setGenerationStatus(result.status === 'reused' ? '复用历史 AI 任务（保留当时生成身份）' : 'AI 任务已生成并保存 · 结构与来源已校验')
      } else setQuestion(await createRecall(documentId, unitId))
    }
    catch (reason) {
      if (isModelNotConfiguredError(reason)) setModelReason(reason.reason)
      else setError(reason instanceof Error ? reason.message : '无法建立可靠任务')
    }
    finally { startInFlight.current = false; setStarting(false) }
  }

  /**
   * 提交（或重试）本次原始回答。
   *
   * 同一次意图只有一个幂等键、一个在飞请求：双击 / 重试按钮连点都 Join 同一个
   * promise，不会在后端记出第二条 Attempt（D-31）。
   */
  function submit(action: 'answer' | 'skip'): Promise<void> {
    const running = submitInFlight.current
    if (running && running.key === submissionKey.current) return running.promise
    if (!question || record || submission.phase === 'saving') return Promise.resolve()
    const request: RecallRequest =
      submission.phase === 'idle'
        ? { answer: action === 'skip' ? '' : answer, action }
        : submission.request
    if (submission.phase === 'idle' && request.answer.trim() === '' && request.action === 'answer') {
      return Promise.resolve()
    }

    const key = submissionKey.current
    setSubmission({ phase: 'saving', request })
    const promise = runSubmit(key, request).finally(() => {
      if (submitInFlight.current?.key === key) submitInFlight.current = null
    })
    submitInFlight.current = { key, promise }
    return promise
  }

  async function runSubmit(key: string, request: RecallRequest): Promise<void> {
    if (!question) return
    try {
      const saved = dueReview
        ? await submitRecall(question.questionId, request.answer, request.action, key, undefined, dueReview)
        : await submitRecall(question.questionId, request.answer, request.action, key, reviewTaskId ?? undefined)
      setRecord(saved)
      setCompletedQuestions(previous => [...previous, question.questionId])
      setSubmission({ phase: 'saved', request })
    }
    catch (reason) {
      setSubmission({
        phase: 'failed',
        request,
        error: reason instanceof Error ? reason.message : '提交失败；可重试同一提交',
      })
    }
  }

  function selectTask(task: RecallQuestion) {
    setQuestion(task); setRecord(null); setAnswer(''); setSubmission(IDLE_SUBMISSION); setError('')
    submissionKey.current = crypto.randomUUID()
  }

  const isAi = question ? question.generationPath === 'grounded_ai_learning_v1' : ai
  const remainingTasks = tasks.filter(task => !completedQuestions.includes(task.questionId))
  const recallStatus = displayError
    ? 'error'
    : loading
      ? 'loading'
      : record
        ? 'record'
        : question
          ? saving
            ? 'saving'
            : submission.phase === 'idle'
              ? 'answering'
              : 'submitted'
          : 'start'
  return <section
    className="mx-auto max-w-5xl space-y-6 p-4 text-[var(--ink)] sm:p-6"
    data-recall-status={recallStatus}
    data-recall-task-status={reviewTaskId ? 'review_round' : 'initial'}
    data-recall-generation-status={question ? (isAi ? 'ai' : 'source_bound') : 'unknown'}
  >
    <nav className="flex flex-wrap gap-2" aria-label="任务导航">
      {dueReview ? (
        <Button asChild variant="ghost"><Link to="/">返回今日学习台</Link></Button>
      ) : (
        <Button asChild variant="ghost"><Link to={`/read/${documentId}/${unitId}`}>返回阅读</Link></Button>
      )}
      <Button asChild variant="ghost"><Link to={`/history/${documentId}`}>资料学习历史</Link></Button>
    </nav>
    <header className="space-y-3">
      {/* 一条主线：这一页就是主动回忆与自主核对。任务来自 AI 还是来自资料本身，
          只影响它怎么被生成，不构成第二种学习模式。 */}
      <Badge variant="secondary">{dueReview ? '到期复查' : '主动回忆 · 自主核对'}</Badge>
      <h1 className="text-3xl font-semibold tracking-tight text-[var(--ink)]">{dueReview ? '到期复查 · 自主核对' : '主动回忆 · 自主核对'}</h1>
      <p className="max-w-3xl text-sm leading-7 text-[var(--secondary)]">优先复用该单元已保存的任务；没有历史任务时，再通过已配置的模型根据资料生成。参考答案仅供自主核对，系统不会自动评判开放回答。</p>
      {/* 两个方向都是动作，不是两种模式：模型不可用时仍能直接从资料开始。 */}
      <div className="flex flex-wrap gap-2">
        <Button asChild variant="secondary"><Link to={`/recall/${documentId}/${unitId}${isAi ? '' : '?mode=ai'}`}>{isAi ? '直接从资料开始回忆' : '让 AI 出这道题'}</Link></Button>
        <Button asChild variant="ghost"><Link to="/settings">配置模型</Link></Button>
      </div>
    </header>
    {generationStatus && <Alert role="status"><AlertDescription>{generationStatus}</AlertDescription></Alert>}
    {modelReason && !displayError && <Card><CardContent className="pt-6"><ModelGuidance reason={modelReason} /><p className="mt-3 text-sm leading-6 text-[var(--secondary)]">模型生成的任务需要模型。直接从资料开始的回忆不依赖模型，仍可使用。</p></CardContent></Card>}
    {displayError && <Alert variant="destructive"><h2 className="mb-2 font-semibold">{submitted ? '提交未确认' : questionId ? '读取任务失败' : '任务请求失败'}</h2>
      <AlertDescription><p>{displayError}</p>{submitted && <p className="mt-2">回答与提交标识已保留，请重试原提交；确认保存前不会展示参考。</p>}</AlertDescription>
      {questionId && !question && <Button className="mt-3" variant="secondary" disabled={loading} onClick={() => setLoadRetry(value => value + 1)}>重试读取原任务</Button>}
    </Alert>}
    {loading ? <Card aria-busy="true"><CardHeader><p role="status" aria-live="polite" data-recall-phase="loading">读取原任务…</p></CardHeader><CardContent className="space-y-3" aria-hidden="true"><Skeleton className="h-6 w-3/4" /><Skeleton className="h-48 w-full" /></CardContent></Card>
      : record ? <Card><CardHeader><h2 className="text-lg font-semibold">已保存记录与自主核对</h2><CardDescription>原始回答、冻结参考与主观核对分别记录，不代表系统认证。</CardDescription></CardHeader><CardContent><LearningRecordView key={record.attemptId} initial={record} /></CardContent></Card>
        : question ? <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_16rem]">
          <Card className="min-w-0">
            <CardHeader className="space-y-4">
              <p role="status" aria-live="polite" data-recall-phase="recalling" className="text-sm text-[var(--secondary)]">正在回忆{reviewTaskId ? ' · 复习再次回答' : ''}</p>
              {!submitted && tasks.length > 1 && <nav className="flex flex-wrap gap-2" aria-label="AI 任务选择">{remainingTasks.map(task => <Button key={task.questionId} type="button" variant="secondary" data-recall-task-switch={tasks.indexOf(task) + 1} onClick={() => selectTask(task)} disabled={saving || question.questionId === task.questionId} aria-current={question.questionId === task.questionId ? 'step' : undefined}>任务 {tasks.indexOf(task) + 1}</Button>)}</nav>}
              <h2 className="whitespace-pre-wrap break-words text-xl font-semibold leading-8">{question.stem}</h2>
            </CardHeader>
            <CardContent>
              <form className="space-y-4" aria-busy={saving} onSubmit={event => { event.preventDefault(); void submit(submitted?.action ?? 'answer') }}>
                <label htmlFor="recall-answer" className="block text-sm font-semibold">你的回答</label>
                <Textarea id="recall-answer" value={answer} onChange={event => setAnswer(event.target.value)} disabled={saving || submitted !== null} aria-describedby="recall-answer-help" className="min-h-56 resize-y leading-7" placeholder="用自己的话写下回忆，不确定的部分也可以如实记录。" />
                <p id="recall-answer-help" className="text-sm leading-6 text-[var(--secondary)]">保存成功后才显示冻结参考。曾阅读原文不代表已验证闭卷或独立作答。草稿仅保留在本页，切换任务或刷新不会恢复。</p>
                <Separator />
                <div className="flex flex-wrap gap-3">
                  {submitted ? <Button variant="primary" type="submit" data-recall-submit-status={saving ? 'saving' : 'retry'} disabled={saving}>{saving ? '正在确认保存…' : '重试原提交'}</Button>
                    : <><Button variant="primary" type="submit" data-recall-submit-status={saving ? 'saving' : 'idle'} disabled={saving || !answer.trim()}>提交回答</Button><Button type="button" variant="secondary" data-recall-skip-status={saving ? 'busy' : 'idle'} onClick={() => void submit('skip')} disabled={saving}>明确跳过</Button></>}
                </div>
                {saving && <p role="status" aria-live="polite" data-recall-phase="saving" className="text-sm text-[var(--secondary)]">正在保存{submitted?.action === 'skip' ? '跳过记录' : '原始回答'}，参考尚未显示…</p>}
              </form>
            </CardContent>
          </Card>
          <aside className="space-y-4" aria-label="任务来源与边界">
            <Card><CardHeader><h2 className="font-semibold">任务来源</h2></CardHeader><CardContent className="space-y-3 text-sm leading-6">
              {question.generationProvenance?.modelId && <p className="break-all">生成模型：{question.generationProvenance.provider} · {question.generationProvenance.modelId}</p>}
              <dl className="space-y-3 break-all"><div><dt className="text-[var(--muted)]">资料版本</dt><dd title={question.contentRevisionId}>{question.contentRevisionId}</dd></div><div><dt className="text-[var(--muted)]">任务版本</dt><dd title={question.instrumentSnapshotId}>{question.instrumentSnapshotId}</dd></div><div><dt className="text-[var(--muted)]">生成方式</dt><dd title={question.generationPath}>{question.generationPath === 'grounded_ai_learning_v1' ? '基于资料的 AI 生成' : question.generationPath === 'source_bound_recall_v1' ? '基于资料的本地回忆' : question.generationPath}</dd></div></dl>
            </CardContent></Card>
            <Card><CardHeader><h2 className="font-semibold">核对方式</h2></CardHeader><CardContent className="space-y-3 text-sm leading-6 text-[var(--secondary)]"><p>先保存原始回答，再对照冻结参考自主核对。</p><p>系统不自动评价回答；自主核对是主观记录，不表示掌握。</p><p>明确跳过仅记录未作答，不表示错误。</p></CardContent></Card>
          </aside>
        </div>
          : !questionId && <Card><CardHeader><h2 className="text-lg font-semibold">{isAi ? '获取来源绑定任务' : '从刚读过的内容开始'}</h2><CardDescription className="leading-6">{isAi ? '点击后优先复用该单元已保存的任务；没有历史任务时才请求模型。请求失败时，仍可直接从资料开始回忆。' : '先尝试复述，再查看保留的原文。不进行关键词评分，也不把复述结果当作掌握。'}</CardDescription></CardHeader><CardContent className="space-y-4"><Button variant="primary" data-recall-start-status={starting ? 'busy' : 'idle'} onClick={() => void start()} disabled={starting}>{starting ? (isAi ? '正在获取 AI 任务…' : '正在建立任务…') : isAi ? '获取 AI 学习任务' : '开始回忆'}</Button>{starting && <p role="status" className="text-sm text-[var(--secondary)]">{isAi ? '正在获取任务：检查历史任务，必要时请求模型并校验来源。' : '正在建立来源绑定任务…'}</p>}</CardContent></Card>}
    {record && remainingTasks.length > 0 && <Card><CardHeader><h2 className="font-semibold">其他已保存任务</h2><CardDescription>每个任务独立提交，切换后不会预先显示参考。</CardDescription></CardHeader><CardContent className="flex flex-wrap gap-3">{remainingTasks.map(task => <Button key={task.questionId} variant="secondary" data-recall-continue-task={tasks.indexOf(task) + 1} onClick={() => selectTask(task)}>继续任务 {tasks.indexOf(task) + 1}</Button>)}</CardContent></Card>}
  </section>
}

export function RecallPage() {
  const { documentId, unitId } = useParams()
  const [params] = useSearchParams()
  const questionId = params.get('questionId')
  const reviewTaskId = params.get('reviewTaskId')
  const cardId = params.get('cardId')
  const expectedReviewDueAt = params.get('dueAt')
  const ai = params.get('mode') === 'ai'
  const dueReview = cardId && expectedReviewDueAt ? { cardId, expectedReviewDueAt } : null
  if (
    !documentId || !unitId || (reviewTaskId && !questionId) ||
    ((cardId || expectedReviewDueAt) && (!dueReview || !questionId || reviewTaskId || ai))
  ) {
    return <Alert variant="destructive"><AlertDescription>请选择资料、学习单元与匹配的原任务。</AlertDescription></Alert>
  }
  return <RecallSession key={`${documentId}:${unitId}:${params.toString()}`} documentId={documentId} unitId={unitId} questionId={questionId} reviewTaskId={reviewTaskId} ai={ai} dueReview={dueReview} />
}
