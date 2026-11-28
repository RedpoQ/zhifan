/**
 * 复习工作区：一道真实题目的作答、提示、反馈与下次复习安排。
 *
 * 数据边界（ARCHITECTURE_CONTRACT §3 / §6）：
 * - 所有读写都经 `lib/clients/review.ts`，组件不碰 `fetch` / `invoke`；
 * - 不碰旧 ReviewTask 状态机：旧队列只是 `/weakness` 的入口，本组件不写它的状态；
 * - 不展示掌握率、记忆强度或「巩固中」：会话 `mastery` 与回答 `verification`
 *   后端恒为 `null`，这里也不替它们补一个结论。
 *
 * 写入语义：
 * - **只有 `active` 会话接受作答**（后端 `record_response` 显式要求 `state == 'active'`）：
 *   `prepared` 会话在界面上先说明「先开始这回复习」，提交按钮禁用；万一仍然被拒，
 *   409 会翻成「先开始这回复习」这类可读说明，而不是把错误码丢给学习者；
 * - 三条写入（提示、作答、反馈）与排期都用**内容推导的幂等键**，重发得到
 *   `already_applied` 而不是新的一行；同时有 single-flight 守卫，提交中再点不会
 *   发第二次请求；
 * - 排期写入成功后只发布一次（`lib/review/schedule-events.ts`），本组件不自留
 *   一份 `schedule`：同屏所有展示排期的地方从同一个事实渲染。
 * - 失败一律显式呈现（`role="alert"`），不把失败的写入显示成成功；
 * - 代码实践没有「运行代码」：后端不执行代码，界面上写明这一点。
 */

import { useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import {
  recordReviewFeedback,
  recordReviewHint,
  recordReviewResponse,
  scheduleReviewNextCheck,
  type ReviewFeedbackVerdict,
  type ReviewHint,
  type ReviewNextSuggestion,
  type ReviewPrompt,
  type ReviewResponse,
  type ReviewSchedule,
  type ReviewSelfAssessment,
  type ReviewSession,
} from '@/lib/clients/review'
import { readClock } from '@/lib/local-date'
import {
  answerDraftFor,
  answeredPromptIds,
  composeAnswer,
  emptyAnswerDraft,
  firstOpenPrompt,
  nextOpenPrompt,
  promptHeadline,
  promptRest,
  questionShapeFor,
  responsesForPrompt,
  shortPromptTitle,
  REVIEW_QUESTION_KIND_LABELS,
  type QuestionShape,
  type ReviewAnswerDraft,
} from '@/lib/review/question-shape'
import {
  addDaysLocalDate,
  feedbackDedupeKey,
  hintBodyFor,
  hintDedupeKey,
  hintLevelLabel,
  latestScheduleFor,
  MAX_HINT_LEVEL,
  responseDedupeKey,
  reviewWriteFailure,
  scheduleDedupeKey,
  sourceRef,
} from '@/lib/review/review-facts'
import { publishReviewSchedule } from '@/lib/review/schedule-events'
import {
  REVIEW_FEEDBACK_SOURCE_KEYS,
  REVIEW_FEEDBACK_SOURCE_LABELS,
  REVIEW_FEEDBACK_VERDICT_LABELS,
  REVIEW_SELF_ASSESSMENT_LABELS,
  REVIEW_SESSION_STATE_LABELS,
  suggestionReasonLabel,
} from '@/lib/review/review-labels'

import { ReviewAnswerArea } from './ReviewAnswerArea'
import { ReviewEvidence } from './ReviewEvidence'
import { ReviewReference } from './ReviewReference'

type WriteState =
  | { status: 'idle' }
  | { status: 'saving' }
  | { status: 'saved'; message: string }
  | { status: 'already'; message: string }
  | { status: 'invalid'; message: string }
  | { status: 'skipped'; message: string }
  | { status: 'error'; message: string }

const IDLE: WriteState = { status: 'idle' }

const SUBMIT_LABELS: Record<QuestionShape['kind'], string> = {
  fill: '检查填空并验证',
  single: '提交单选答案',
  explain: '确认概念理解并记入系统',
  code: '检查答案并提交',
}

const SCHEDULE_CHOICES = [
  { days: 1, label: '明天' },
  { days: 3, label: '3 天后' },
  { days: 7, label: '7 天后' },
] as const

const SELF_ASSESSMENT_OPTIONS: ReviewSelfAssessment[] = ['understood', 'partial', 'unsure']

const VERDICT_OPTIONS: ReviewFeedbackVerdict[] = ['correct', 'partial', 'wrong', 'unknown']

function renderWriteNotice(state: WriteState, testId: string) {
  if (state.status === 'idle' || state.status === 'saving') return null
  const isProblem = state.status === 'error' || state.status === 'invalid'
  const isSaved = state.status === 'saved' || state.status === 'already'
  return (
    <p
      data-testid={testId}
      role={isProblem ? 'alert' : 'status'}
      className={
        isProblem
          ? 'text-sm font-medium text-[var(--error-text)]'
          : isSaved
            ? 'text-sm text-[var(--success-text)]'
            : 'text-sm text-[var(--secondary)]'
      }
    >
      {state.status === 'error'
        ? `保存失败：${state.message}`
        : state.status === 'invalid'
          ? state.message
          : state.status === 'already'
            ? `这条记录已经保存过，没有重复提交。${state.message}`
            : state.message}
    </p>
  )
}

type Props = {
  session: ReviewSession
  /** 该会话已记录的排期（可能为空：还没有安排过下次复习）。 */
  schedules: ReviewSchedule[]
}

export function ReviewWorkspace({ session, schedules }: Props) {
  const clock = useMemo(() => readClock(), [])
  const prompts = useMemo(() => session.records?.prompts ?? [], [session])
  const initialResponses = session.records?.responses ?? []

  const [hints, setHints] = useState<ReviewHint[]>(() => session.records?.hints ?? [])
  const [responses, setResponses] = useState<ReviewResponse[]>(initialResponses)
  const [skipped, setSkipped] = useState<string[]>([])
  const [activePromptId, setActivePromptId] = useState<string | null>(
    () => firstOpenPrompt(prompts, initialResponses, new Set())?.id ?? prompts[0]?.id ?? null,
  )
  const [draft, setDraft] = useState<ReviewAnswerDraft>(() => {
    const initial =
      firstOpenPrompt(prompts, initialResponses, new Set()) ?? prompts[0] ?? null
    return initial
      ? answerDraftFor(questionShapeFor(initial.interaction, initial.body))
      : emptyAnswerDraft()
  })
  const [selfAssessment, setSelfAssessment] = useState<ReviewSelfAssessment | null>(null)

  const [answerWrite, setAnswerWrite] = useState<WriteState>(IDLE)
  const [hintWrite, setHintWrite] = useState<WriteState>(IDLE)
  const [feedbackWrite, setFeedbackWrite] = useState<WriteState>(IDLE)
  const [scheduleWrite, setScheduleWrite] = useState<WriteState>(IDLE)

  const [feedbackVerdict, setFeedbackVerdict] = useState<ReviewFeedbackVerdict>('unknown')
  const [feedbackBody, setFeedbackBody] = useState('')

  const [suggestion, setSuggestion] = useState<ReviewNextSuggestion | null>(null)
  const [queueOpen, setQueueOpen] = useState(false)

  // single-flight：state 更新是异步的，连点两下时只靠 `disabled` 会漏第二下。
  const submitInFlight = useRef(false)
  const hintInFlight = useRef(false)
  const feedbackInFlight = useRef(false)
  const scheduleInFlight = useRef(false)

  const activePrompt = prompts.find((prompt) => prompt.id === activePromptId) ?? null
  const shape = activePrompt
    ? questionShapeFor(activePrompt.interaction, activePrompt.body)
    : null
  const promptResponses = activePrompt ? responsesForPrompt(responses, activePrompt.id) : []
  const latestResponse =
    promptResponses.length > 0 ? promptResponses[promptResponses.length - 1] : null
  const promptHints = activePrompt
    ? hints.filter((hint) => hint.promptId === activePrompt.id || hint.promptId === null)
    : []

  // 排期没有本地副本：写入成功后由 `publishReviewSchedule` 交给唯一真相源，
  // 展示值始终来自页面合并后的 `schedules`（见 lib/review/schedule-events.ts）。
  // 同一会话多行时选哪一条由 `latestScheduleFor` 一份规则决定。
  const schedule = useMemo(
    () => latestScheduleFor(schedules, session.id, clock.todayLocalDate),
    [schedules, session.id, clock.todayLocalDate],
  )
  const nextPrompt = activePrompt
    ? nextOpenPrompt(prompts, responses, new Set(skipped), activePrompt.id)
    : null
  const answeredIds = useMemo(() => answeredPromptIds(responses), [responses])
  const source = sourceRef(session)

  /** 只有 active 会话能作答；prepared 会话必须先 activate（后端硬前置）。 */
  const canAnswer = session.state === 'active'
  const answerNotice = renderWriteNotice(answerWrite, 'review-answer-notice')
  const hintNotice = renderWriteNotice(hintWrite, 'review-hint-notice')
  const feedbackNotice = renderWriteNotice(feedbackWrite, 'review-feedback-notice')
  const scheduleNotice = renderWriteNotice(scheduleWrite, 'review-schedule-notice')

  function selectPrompt(prompt: ReviewPrompt) {
    setActivePromptId(prompt.id)
    setDraft(answerDraftFor(questionShapeFor(prompt.interaction, prompt.body)))
    setSelfAssessment(null)
    setAnswerWrite(IDLE)
    setFeedbackWrite(IDLE)
    setFeedbackVerdict('unknown')
    setFeedbackBody('')
    setHintWrite(IDLE)
  }

  async function submitAnswer() {
    if (!activePrompt || !shape || submitInFlight.current) return
    if (session.state !== 'active') {
      // 状态归后端所有：这里不乐观改状态，只解释为什么现在不能写。
      setAnswerWrite({
        status: 'invalid',
        message: '这次复习还没有开始，或者已经结束：回到复习页点「开始这回复习」后再作答。',
      })
      return
    }
    const composed = composeAnswer(shape, draft)
    if (!composed.ok) {
      setAnswerWrite({ status: 'invalid', message: composed.reason })
      return
    }
    const prompt = activePrompt
    submitInFlight.current = true
    setAnswerWrite({ status: 'saving' })
    try {
      const result = await recordReviewResponse(session.id, {
        body: composed.body,
        promptId: prompt.id,
        ...(selfAssessment ? { selfAssessment } : {}),
        sourceType: 'user_report',
        hintUsed: promptHints.length > 0,
        dedupeKey: responseDedupeKey({
          sessionId: session.id,
          promptId: prompt.id,
          body: composed.body,
          selfAssessment,
        }),
      })
      setResponses((previous) => [
        ...previous.filter((response) => response.id !== result.response.id),
        result.response,
      ])
      setAnswerWrite({
        status: result.status === 'already_applied' ? 'already' : 'saved',
        message: '作答已记录（本人填写）。',
      })
    } catch (reason) {
      setAnswerWrite({ status: 'error', message: reviewWriteFailure(reason) })
    } finally {
      submitInFlight.current = false
    }
  }

  async function requestHint() {
    if (!activePrompt || hintInFlight.current) return
    if (promptHints.length >= MAX_HINT_LEVEL) {
      setHintWrite({
        status: 'invalid',
        message: `这一题已经用满 ${MAX_HINT_LEVEL} 层提示。`,
      })
      return
    }
    const prompt = activePrompt
    const level = promptHints.length + 1
    hintInFlight.current = true
    setHintWrite({ status: 'saving' })
    try {
      const result = await recordReviewHint(session.id, {
        body: hintBodyFor(level, session, prompt),
        promptId: prompt.id,
        level,
        dedupeKey: hintDedupeKey(session.id, prompt.id, level),
      })
      setHints((previous) =>
        previous.some((hint) => hint.id === result.hint.id)
          ? previous
          : [...previous, result.hint],
      )
      setHintWrite({
        status: result.status === 'already_applied' ? 'already' : 'saved',
        message: `第 ${level} 层提示（${hintLevelLabel(level)}）已记录。`,
      })
    } catch (reason) {
      setHintWrite({ status: 'error', message: reviewWriteFailure(reason) })
    } finally {
      hintInFlight.current = false
    }
  }

  async function submitFeedback() {
    if (!latestResponse || feedbackInFlight.current) return
    const body = feedbackBody.trim()
    if (!body) {
      setFeedbackWrite({ status: 'invalid', message: '先写下核对说明，再记录结论。' })
      return
    }
    const response = latestResponse
    feedbackInFlight.current = true
    setFeedbackWrite({ status: 'saving' })
    try {
      const result = await recordReviewFeedback(session.id, response.id, {
        body,
        sourceType: 'user_report',
        verdict: feedbackVerdict,
        dedupeKey: feedbackDedupeKey({
          responseId: response.id,
          sourceType: 'user_report',
          verdict: feedbackVerdict,
          body,
        }),
      })
      setResponses((previous) =>
        previous.map((item) =>
          item.id === response.id
            ? {
                ...item,
                feedbacks: item.feedbacks.some((feedback) => feedback.id === result.feedback.id)
                  ? item.feedbacks
                  : [...item.feedbacks, result.feedback],
              }
            : item,
        ),
      )
      setFeedbackWrite({
        status: result.status === 'already_applied' ? 'already' : 'saved',
        message: '已记录你的核对结论（本人自报，不算模型判定）。',
      })
    } catch (reason) {
      setFeedbackWrite({ status: 'error', message: reviewWriteFailure(reason) })
    } finally {
      feedbackInFlight.current = false
    }
  }

  async function scheduleNext(days: number) {
    if (scheduleInFlight.current) return
    const dueAt = addDaysLocalDate(clock.todayLocalDate, days)
    scheduleInFlight.current = true
    setScheduleWrite({ status: 'saving' })
    try {
      const result = await scheduleReviewNextCheck(session.id, {
        dueAt,
        dedupeKey: scheduleDedupeKey(session.id, dueAt),
      })
      // 只有后端确认写入后才发布：失败 / 409 的路径不会走到这里。
      publishReviewSchedule(result.schedule)
      setSuggestion(result.suggestion)
      setScheduleWrite({
        status: 'saved',
        message: `已安排下次复习日期（${dueAt}）。`,
      })
    } catch (reason) {
      setScheduleWrite({ status: 'error', message: reviewWriteFailure(reason) })
    } finally {
      scheduleInFlight.current = false
    }
  }

  function skipPrompt() {
    if (!activePrompt) return
    const prompt = activePrompt
    const nextSkipped = [...skipped, prompt.id]
    setSkipped(nextSkipped)
    const target = firstOpenPrompt(prompts, responses, new Set(nextSkipped))
    if (target) {
      selectPrompt(target)
      return
    }
    setAnswerWrite({
      status: 'skipped',
      message: '本页没有其它未作答的题目了：当前题目仍留在页面上；跳过只影响当前浏览，不会改动已保存记录。',
    })
  }

  if (!activePrompt || !shape) {
    return (
      <section
        data-testid="review-no-prompt"
        className={`${SURFACE_SECTION} space-y-2 px-5 py-5 text-sm text-[var(--secondary)]`}
      >
        <h2 className="text-base font-semibold text-[var(--ink)]">这个复习会话还没有题目</h2>
        <p>
          题目来自已保存的学习记录，本页不会凭空生成示例题干。
        </p>
        <p>会话：{session.title ?? session.scopeKind} · 状态 {REVIEW_SESSION_STATE_LABELS[session.state]}</p>
        <div className="flex flex-wrap gap-2 pt-1">
          <Button asChild variant="ghost"><Link to="/weakness">查看弱点</Link></Button>
          <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
        </div>
      </section>
    )
  }

  return (
    <div className="space-y-4" data-testid="review-workspace" data-session-id={session.id}>
      <section className={`${SURFACE_SECTION} space-y-3 px-5 py-5`}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="rounded-full bg-[var(--state-hover)] px-2 py-1 font-semibold text-[var(--ink)]">
              题型：{REVIEW_QUESTION_KIND_LABELS[shape.kind]}
            </span>
            <span className="rounded-full border border-[var(--border)] px-2 py-1 text-[var(--secondary)]">
              第 {activePrompt.sequence} 题 · {REVIEW_SESSION_STATE_LABELS[session.state]}
            </span>
            <span className="text-[var(--secondary)]" data-testid="review-source">
              来源：
              {source.href ? (
                <Link className="underline decoration-[var(--border)] hover:text-[var(--primary)]" to={source.href}>
                  {source.text}
                </Link>
              ) : (
                source.text
              )}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              onClick={() => void requestHint()}
              disabled={hintWrite.status === 'saving'}
              title={`分级引导只由会话事实生成，不改写题目（最多 ${MAX_HINT_LEVEL} 层）`}
            >
              生成提示（本机）
            </Button>
            <Button
              variant="ghost"
              disabled
              title="改写题目需要模型生成新题干，当前暂不支持该功能；本页不会伪造考法。"
            >
              换一种考法
            </Button>
            <Button variant="ghost" onClick={skipPrompt} title="只在当前页面换题，不改动已保存记录">
              跳过此题
            </Button>
          </div>
        </div>

        <p className="text-xs leading-5 text-[var(--secondary)]">
          提示是本机按会话事实生成的分级引导（概念启发 → 来源定位 → 回看原文），不含答案；
          「换一种考法」需要模型生成新题，当前暂不支持，因此保持禁用。
        </p>

        <div className="space-y-2" data-testid="review-question">
          <h2
            className="text-lg font-semibold leading-7 text-[var(--ink)]"
            data-testid="review-question-title"
          >
            {promptHeadline(activePrompt)}
          </h2>
          {promptRest(activePrompt) ? (
            <p
              className="whitespace-pre-wrap text-sm leading-7 text-[var(--ink)]"
              data-testid="review-question-body"
            >
              {promptRest(activePrompt)}
            </p>
          ) : null}
        </div>

        {promptHints.length > 0 ? (
          <div className="space-y-2 border-l-2 border-[var(--border-strong)] bg-[var(--state-hover)] px-3 py-2 text-xs text-[var(--secondary)]">
            <p className="font-semibold text-[var(--ink)]" data-testid="review-hint-count">
              已用提示 {promptHints.length} 次
            </p>
            <ul className="space-y-1">
              {promptHints.map((hint) => (
                <li key={hint.id} data-testid="review-hint-body">
                  <span className="font-medium text-[var(--ink)]">第 {hint.level ?? '?'} 层</span>：
                  {hint.body}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {hintNotice}

        {canAnswer ? null : (
          <p
            role="status"
            data-testid="review-not-active"
            className="border-l-2 border-[var(--border-strong)] bg-[var(--state-hover)] px-3 py-2 text-xs text-[var(--secondary)]"
          >
            这次复习还没开始（或已经结束），暂时不能作答。回到复习页点「开始这回复习」，
            再回到这里提交答案。
          </p>
        )}

        <ReviewAnswerArea
          shape={shape}
          draft={draft}
          disabled={answerWrite.status === 'saving' || !canAnswer}
          onChange={setDraft}
        />

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] pt-3">
          <label className="flex items-center gap-2 text-xs text-[var(--secondary)]">
            <span>自评（可选）</span>
            <select
              value={selfAssessment ?? ''}
              disabled={answerWrite.status === 'saving'}
              onChange={(event) =>
                setSelfAssessment((event.target.value || null) as ReviewSelfAssessment | null)
              }
              className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              data-testid="review-self-assessment"
            >
              <option value="">未自评</option>
              {SELF_ASSESSMENT_OPTIONS.map((option) => (
                <option key={option} value={option}>
                  {REVIEW_SELF_ASSESSMENT_LABELS[option]}
                </option>
              ))}
            </select>
            <span>自报，不会变成判定</span>
          </label>
          <Button
            variant="primary"
            onClick={() => void submitAnswer()}
            disabled={answerWrite.status === 'saving' || !canAnswer}
          >
            {answerWrite.status === 'saving' ? '提交中…' : SUBMIT_LABELS[shape.kind]}
          </Button>
        </div>
        {answerNotice}
      </section>

      {/*
       * 阶段 ②：提交后才出现参考入口，默认折叠（`ReviewReference` 自己持有展开状态）。
       * 这是前端流程约定，后端并未阻止先去看原文，所以文案里不冒充强制顺序。
       */}
      {latestResponse ? (
        <ReviewReference key={activePrompt.id} session={session} prompt={activePrompt} />
      ) : null}

      {latestResponse ? (
        <section
          className={`${SURFACE_SECTION} space-y-3 px-6 py-6`}
          data-testid="review-feedback-panel"
        >
          <h3 className="text-base font-semibold text-[var(--ink)]">这条作答的反馈</h3>
          <p className="text-xs leading-5 text-[var(--secondary)]">
            反馈按来源分开展示：模型反馈与你的自评补充各自保留，不合并成分数，也不代表已经掌握。
          </p>
          {latestResponse.feedbacks.length === 0 ? (
            <p className="text-sm text-[var(--secondary)]">还没有反馈记录。</p>
          ) : (
            <ul className="space-y-2 text-sm text-[var(--ink)]">
              {latestResponse.feedbacks.map((feedback) => (
                <li key={feedback.id} data-testid="review-feedback-item" className="rounded-control border border-[var(--border)] px-3 py-2">
                  <span
                    className="font-medium"
                    data-source-type={feedback.sourceType}
                    title={REVIEW_FEEDBACK_SOURCE_KEYS[feedback.sourceType]}
                  >
                    {REVIEW_FEEDBACK_SOURCE_LABELS[feedback.sourceType]}
                  </span>
                  <span className="text-[var(--secondary)]">
                    {' · '}
                    {feedback.verdict === null
                      ? '未给结论'
                      : REVIEW_FEEDBACK_VERDICT_LABELS[feedback.verdict]}
                  </span>
                  ：{feedback.body}
                </li>
              ))}
            </ul>
          )}
          <form
            className="space-y-2 border-t border-[var(--border)] pt-3"
            onSubmit={(event) => {
              event.preventDefault()
              void submitFeedback()
            }}
          >
            <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--secondary)]">
              <label className="flex items-center gap-2">
                <span>你的核对结论</span>
                <select
                  value={feedbackVerdict}
                  disabled={feedbackWrite.status === 'saving'}
                  onChange={(event) =>
                    setFeedbackVerdict(event.target.value as ReviewFeedbackVerdict)
                  }
                  className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  data-testid="review-feedback-verdict"
                >
                  {VERDICT_OPTIONS.map((verdict) => (
                    <option key={verdict} value={verdict}>
                      {REVIEW_FEEDBACK_VERDICT_LABELS[verdict]}
                    </option>
                  ))}
                </select>
              </label>
              <span>以「本人自报」记录，不会被当成模型判定。</span>
            </div>
            <label className="block space-y-1 text-xs text-[var(--secondary)]" htmlFor="review-feedback-body">
              <span>核对说明</span>
              <textarea
                id="review-feedback-body"
                rows={2}
                value={feedbackBody}
                disabled={feedbackWrite.status === 'saving'}
                onChange={(event) => setFeedbackBody(event.target.value)}
                placeholder="例如：第二空写成了 None 而不是 []，因为……"
                className="w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              />
            </label>
            <Button variant="primary" type="submit" disabled={feedbackWrite.status === 'saving'}>
              {feedbackWrite.status === 'saving' ? '记录中…' : '记录我的核对结论'}
            </Button>
          </form>
          {feedbackNotice}
        </section>
      ) : null}

      <ReviewEvidence
        session={session}
        shape={shape}
        hints={hints}
        responses={responses}
        schedule={schedule}
        todayLocalDate={clock.todayLocalDate}
      />

      <section className={`${SURFACE_SECTION} space-y-3 px-6 py-6`}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--secondary)]">
            <span>安排下次复习：</span>
            {SCHEDULE_CHOICES.map((choice) => (
              <Button
                key={choice.days}
                variant="secondary"
                onClick={() => void scheduleNext(choice.days)}
                disabled={scheduleWrite.status === 'saving'}
              >
                {choice.label}
              </Button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button asChild variant="ghost">
              <Link to="/notes">去笔记页沉淀核心解析</Link>
            </Button>
            {nextPrompt ? (
              <Button variant="primary" onClick={() => selectPrompt(nextPrompt)}>
                下一题：{String(nextPrompt.sequence).padStart(2, '0')} · {shortPromptTitle(nextPrompt)}
              </Button>
            ) : (
              <Button variant="primary" disabled>没有下一题了</Button>
            )}
          </div>
        </div>
        <p className="text-xs leading-5 text-[var(--secondary)]">
          「去笔记页」只会打开笔记页面，不会自动保存当前内容。
        </p>
        {scheduleNotice}
        {suggestion ? (
          <p className="text-xs leading-5 text-[var(--secondary)]" data-testid="review-schedule-basis">
            排期依据：
            {suggestion.reasons.length > 0
              ? suggestion.reasons.map(suggestionReasonLabel).join('；')
              : '未填写原因'}
          </p>
        ) : null}
      </section>

      <details
        className={`${SURFACE_BLOCK} px-5 py-4`}
        open={queueOpen}
        onToggle={(event) => setQueueOpen(event.currentTarget.open)}
      >
        <summary className="inline-flex min-h-8 cursor-pointer items-center py-1 text-sm font-semibold text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]">
          查看全部清单 ({prompts.length})
        </summary>
        <ol className="mt-2 space-y-1 text-sm text-[var(--secondary)]" data-testid="review-prompt-queue">
          {prompts.map((prompt) => {
            const answered = answeredIds.has(prompt.id)
            const isSkipped = skipped.includes(prompt.id)
            return (
              <li key={prompt.id}>
                <button
                  type="button"
                  onClick={() => selectPrompt(prompt)}
                  className={`flex w-full items-baseline justify-between gap-2 rounded-control px-2 py-1 text-left hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${
                    prompt.id === activePrompt.id ? 'font-semibold text-[var(--ink)]' : ''
                  }`}
                >
                  <span className="min-w-0 truncate">
                    {String(prompt.sequence).padStart(2, '0')} · {shortPromptTitle(prompt, 24)}
                  </span>
                  <span className="shrink-0 text-xs">
                    {answered ? '已作答' : isSkipped ? '本页已跳过' : '未作答'}
                  </span>
                </button>
              </li>
            )
          })}
        </ol>
      </details>
    </div>
  )
}

