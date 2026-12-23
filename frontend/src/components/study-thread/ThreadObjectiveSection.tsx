import { verdictWordingOf } from '@/lib/verdict-labels'
import { useCallback, useEffect, useRef, useState } from 'react'
import { CheckCircle2, ChevronDown, CircleHelp, RefreshCw, Target, XCircle } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { CARD_TITLE, SUBSECTION_TITLE } from '@/components/ui/typography'
import { submitAnswer } from '@/lib/api'
import {
  NO_EXECUTABLE_INSTRUMENT,
  ObjectiveApiError,
  createObjectiveInstrument,
  getObjectiveClaimProfile,
  getObjectiveEvidence,
  getObjectiveVersion,
  sealThreadObjective,
  type ObjectiveClaimProfile,
  type ObjectiveEvidenceRecord,
  type ObjectiveInstrumentQuestion,
  type ObjectiveVersion,
} from '@/lib/clients/objectives'
import { useOperationGate } from '@/lib/single-flight'
import { useStudyThreadEntryExtras } from '@/lib/study-thread/entry-extras-context'

/**
 * 「能力目标」区（#288 P2 自由探索旅程的前端接线）。
 *
 * 一条无来源线程（`sourceRef: null`）里的完整回合：写下能力目标 → 密封成不可变版本
 * → 用一件真实仪器作答 → 读回证据账本与 claim profile。它不新建页面、不复制线程
 * 状态，也不判断「支持 / 反对」：判据能否执行归 #286 的 `retrieval_task`，贡献与
 * 覆盖结论归 #286 的 ledger / profile，这里只呈现后端给出的结论与拒绝理由。
 *
 * 直接操作工作台以外的模型能力一律不碰：密封、出仪器、作答、读账本都不调用模型
 * （无 Provider 时这条路径照常可用）。
 */
type ThreadObjectiveSectionProps = {
  threadId: string
  /** 已密封的目标版本 ID；由页面从 URL 读，刷新后仍指向同一个版本。 */
  objectiveVersionId: string | null
  onObjectiveVersionChange: (objectiveVersionId: string | null) => void
}

type SealError = { code: string | null; message: string }

type InstrumentState =
  | { status: 'idle' }
  | { status: 'creating' }
  | { status: 'ready'; question: ObjectiveInstrumentQuestion }
  | { status: 'refused'; code: string; reason: string | null; message: string }
  | { status: 'failed'; message: string }

type EvidenceState =
  | { status: 'idle' | 'loading' }
  | { status: 'ready'; records: ObjectiveEvidenceRecord[]; profile: ObjectiveClaimProfile }
  | { status: 'failed'; message: string }

type AnswerReceipt = { attemptId: string; result: string; explanation: string }

/** 每条 ledger 记录的贡献词：后端枚举 → 界面词，不做第二次判定。 */
const CONTRIBUTION_LABELS: Record<string, string> = {
  supporting: '支持',
  counter: '反对',
  unjudgeable: '不可判',
  excluded: '已排除',
}

function contributionLabel(contribution: string): string {
  return Object.hasOwn(CONTRIBUTION_LABELS, contribution) ? CONTRIBUTION_LABELS[contribution] : '贡献未识别'
}

function describeError(reason: unknown, fallback: string): string {
  if (reason instanceof ObjectiveApiError) return reason.message
  if (reason instanceof Error && reason.message) return reason.message
  return fallback
}

/**
 * 覆盖结论的一行摘要。`no_executable_instrument` 来自后端 `coverageReasonCodes`，
 * 不是「界面认为没有仪器」；同一份 profile 里的字段决定结论，界面不重算。
 */
function claimConclusion(profile: ObjectiveClaimProfile): {
  key: 'no_instrument' | 'both' | 'supported' | 'contested' | 'unjudgeable'
  label: string
  detail: string
} {
  if (profile.coverageReasonCodes.includes(NO_EXECUTABLE_INSTRUMENT)) {
    return {
      key: 'no_instrument',
      label: '无仪器',
      detail: '这个目标版本没有可用的检查方式，所以还没有可判定的结果。',
    }
  }
  if (profile.supported && profile.contested) {
    return {
      key: 'both',
      label: '支持与反对并存',
      detail: '至少一次作答满足要求，另一次没有满足；两次作答都各自保留，互不覆盖。',
    }
  }
  if (profile.supported) {
    return { key: 'supported', label: '支持', detail: '至少一次作答满足已经写下的要求。' }
  }
  if (profile.contested) {
    return { key: 'contested', label: '反对', detail: '至少一次作答没有满足已经写下的要求。' }
  }
  return {
    key: 'unjudgeable',
    label: '不可判',
    detail:
      profile.coverageStatus === 'unobserved'
        ? '还没有可判断的作答。'
        : '这个目标版本还没有可判断的作答结果。',
  }
}

export function ThreadObjectiveSection({
  threadId,
  objectiveVersionId,
  onObjectiveVersionChange,
}: ThreadObjectiveSectionProps) {
  const operations = useOperationGate()
  const { extras, pending: extrasPending } = useStudyThreadEntryExtras()
  const seededObjective =
    extras?.objective && extras.objective.versionId === objectiveVersionId
      ? extras.objective
      : null
  const [actionText, setActionText] = useState('')
  const [contentText, setContentText] = useState('')
  const [criterionTexts, setCriterionTexts] = useState<string[]>([''])
  const [sealing, setSealing] = useState(false)
  const [sealError, setSealError] = useState<SealError | null>(null)

  const [version, setVersion] = useState<ObjectiveVersion | null>(null)
  const [versionError, setVersionError] = useState<string | null>(null)
  const [instrument, setInstrument] = useState<InstrumentState>({ status: 'idle' })
  const [evidence, setEvidence] = useState<EvidenceState>({ status: 'idle' })

  const [answerText, setAnswerText] = useState('')
  const [answering, setAnswering] = useState(false)
  const [answerError, setAnswerError] = useState<string | null>(null)
  const [answerReceipt, setAnswerReceipt] = useState<AnswerReceipt | null>(null)
  const readSeqRef = useRef(0)
  /**
   * 已经读过的版本 ID。仅靠 `version.id` 判断会有一个竞态：用户点「换一个能力目标」
   * 时本地先清空 version，而 URL 参数还在下一轮渲染才消失，effect 会以为「新版本」
   * 又把刚关掉的版本读回来。记下已请求过的 ID 就与 URL 更新时序无关。
   */
  const requestedVersionRef = useRef<string | null>(null)
  /**
   * 版本代次。读取与密封都是异步的，回来时用户可能已经换了目标或又密封了一份：
   * 只有发起时的那一代才能改画面。没有这个判定时，慢回来的旧读取会把刚密封的
   * 版本覆盖回去（URL 与服务端指针已经是新的，画面还是旧的），晚到的密封续体也会把用户
   * 刚清掉的版本重新写回 URL。
   */
  const versionSeqRef = useRef(0)

  const readEvidence = useCallback(
    async (objectiveVersionIdToRead: string) => {
      const seq = ++readSeqRef.current
      setEvidence({ status: 'loading' })
      try {
        const [ledger, profile] = await Promise.all([
          getObjectiveEvidence(objectiveVersionIdToRead),
          getObjectiveClaimProfile(objectiveVersionIdToRead),
        ])
        if (seq !== readSeqRef.current) return
        setEvidence({ status: 'ready', records: ledger.records ?? [], profile })
      } catch (reason: unknown) {
        if (seq !== readSeqRef.current) return
        setEvidence({ status: 'failed', message: describeError(reason, '读取证据账本失败') })
      }
    },
    [],
  )

  const readVersion = useCallback(
    async (objectiveVersionIdToRead: string) => {
      const seq = ++versionSeqRef.current
      try {
        // 先等读回来再改状态：effect 里同步 setState 会多渲染一轮。
        const loaded = await getObjectiveVersion(objectiveVersionIdToRead)
        if (seq !== versionSeqRef.current) return
        setVersion(loaded)
        setVersionError(null)
        setInstrument({ status: 'idle' })
        setAnswerReceipt(null)
        setAnswerText('')
        setAnswerError(null)
        await readEvidence(loaded.id)
      } catch (reason: unknown) {
        if (seq !== versionSeqRef.current) return
        setVersion(null)
        setEvidence({ status: 'idle' })
        setVersionError(describeError(reason, '读取自测标准失败'))
      }
    },
    [readEvidence],
  )

  useEffect(() => {
    // 没有版本 ID 时不做任何事：清空由「换一个能力目标」与线程重挂载各自负责。
    // 已经读到的同一个版本也不重读。读取放在下一个宏任务里，理由与
    // `ThreadPracticePackPane` 读已存题包相同：effect 里同步 setState 会级联渲染。
    if (!objectiveVersionId || requestedVersionRef.current === objectiveVersionId) return
    // The entry read already answers this version: wait for it rather than
    // reading the same definition and ledger again.
    if (extrasPending) return
    const timer = window.setTimeout(() => {
      // 真正发起读取时才记下这个 ID：effect 被反复触发（含开发期双调用）时，
      // 提前记下会让第二次调用直接跳过，永远读不到。
      requestedVersionRef.current = objectiveVersionId
      if (seededObjective) {
        versionSeqRef.current += 1
        readSeqRef.current += 1
        setVersion(seededObjective.version)
        setVersionError(null)
        setInstrument({ status: 'idle' })
        setAnswerReceipt(null)
        setAnswerText('')
        setAnswerError(null)
        setEvidence({
          status: 'ready',
          records: seededObjective.evidence.records ?? [],
          profile: seededObjective.claimProfile,
        })
        return
      }
      void readVersion(objectiveVersionId)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [objectiveVersionId, readVersion, seededObjective, extrasPending])

  function updateCriterionText(index: number, value: string) {
    setCriterionTexts((current) => current.map((text, at) => (at === index ? value : text)))
  }

  function addCriterionText() {
    setCriterionTexts((current) => [...current, ''])
  }

  function removeCriterionText(index: number) {
    setCriterionTexts((current) => {
      const next = current.filter((_, at) => at !== index)
      return next.length > 0 ? next : ['']
    })
  }

  async function handleSeal(event: React.FormEvent) {
    event.preventDefault()
    if (sealing) return
    const trimmedAction = actionText.trim()
    const trimmedContent = contentText.trim()
    const elements = criterionTexts
      .map((text, index) => ({ id: `r${index + 1}`, acceptedTexts: [text.trim()] }))
      .filter((element) => element.acceptedTexts[0])
    if (!trimmedAction || !trimmedContent || elements.length === 0) {
      setSealError({ code: null, message: '请填好你要做什么、要掌握的内容，以及至少一个完整答案。' })
      return
    }
    const signature = JSON.stringify({
      threadId,
      action: trimmedAction,
      content: trimmedContent,
      // 元素 ID 来自输入行号，必须一起进签名：把同一个判据从第 2 行挪到第 1 行，
      // 请求的元素 ID 就从 r2 变成 r1。只按文本签名会复用旧幂等键，后端按「同键不同请求」
      // 返回 IDEMPOTENCY_CONFLICT，用户的重试永远失败。
      criterion: elements,
    })
    return operations.run('objective-seal', signature, async (key) => {
      setSealing(true)
      setSealError(null)
      const seq = ++versionSeqRef.current
      try {
        // 判据形状、可执行性与条件都由后端判定；界面只把用户写的原样送上去。
        // 密封与「这条线程的目标是哪个版本」由后端一个事务写入（#153）。
        const sealed = await sealThreadObjective(
          threadId,
          {
            actionText: trimmedAction,
            contentText: trimmedContent,
            criterion: {
              type: 'retrieval_text_set_v1',
              responseMode: 'text',
              completion: 'all_required',
              requiredElements: elements,
            },
          },
          { idempotencyKey: key },
        )
        operations.retire('objective-seal', signature)
        // 请求已经提交（服务端指针已写入）。用户若在这期间点了「换一个能力目标」，
        // 画面与 URL 保持用户的选择，不把刚清掉的版本写回去；下次进入仍会读到它。
        if (seq !== versionSeqRef.current) return
        setVersion(sealed.objectiveVersion)
        setInstrument({ status: 'idle' })
        setAnswerReceipt(null)
        setAnswerText('')
        setAnswerError(null)
        await readEvidence(sealed.objectiveVersion.id)
        // 读账本也要时间：这期间用户可能已经点了「换一个能力目标」，那就不再把版本写回 URL。
        if (seq !== versionSeqRef.current) return
        // 这个版本已经在本组件里读过（就是刚密封的那份）：记下它，页面把 ID 写进
        // URL 后的重渲染不会再发一次读取，把刚生成的仪器状态清掉。
        requestedVersionRef.current = sealed.objectiveVersion.id
        onObjectiveVersionChange(sealed.objectiveVersion.id)
      } catch (reason: unknown) {
        setSealError({
          code: reason instanceof ObjectiveApiError ? reason.code : null,
          message: describeError(reason, '保存自测标准失败'),
        })
      } finally {
        setSealing(false)
      }
    })
  }

  async function handleGenerateInstrument() {
    if (!version || instrument.status === 'creating') return
    return operations.run('objective-instrument', version.id, async () => {
      setInstrument({ status: 'creating' })
      const seq = versionSeqRef.current
      try {
        const created = await createObjectiveInstrument(version.id, { maxQuestions: 1 })
        if (seq !== versionSeqRef.current) return
        const question = created.questions[0]
        setInstrument(
          question ? { status: 'ready', question } : { status: 'failed', message: '后端没有返回可作答的仪器。' },
        )
      } catch (reason: unknown) {
        if (seq !== versionSeqRef.current) return
        if (reason instanceof ObjectiveApiError && reason.code === NO_EXECUTABLE_INSTRUMENT) {
          // #286 owns the reason; show it verbatim instead of a generic failure.
          setInstrument({
            status: 'refused',
            code: NO_EXECUTABLE_INSTRUMENT,
            reason: reason.reason,
            message: reason.message,
          })
          // 同一个版本在没有仪器时读取账本，覆盖理由也应来自后端。
          await readEvidence(version.id)
          return
        }
        setInstrument({
          status: 'failed',
          message: describeError(reason, '生成仪器失败'),
        })
      }
    })
  }

  async function handleSubmitAnswer(event: React.FormEvent) {
    event.preventDefault()
    if (instrument.status !== 'ready' || answering) return
    const questionId = instrument.question.id
    const text = answerText.trim()
    if (!text) {
      setAnswerError('请先写下你的回答。')
      return
    }
    const intent = JSON.stringify([questionId, text])
    return operations.run('objective-answer', intent, async (key) => {
      setAnswering(true)
      setAnswerError(null)
      const seq = versionSeqRef.current
      try {
        const result = await submitAnswer(questionId, text, undefined, undefined, key)
        operations.retire('objective-answer', intent)
        if (seq !== versionSeqRef.current) return
        setAnswerReceipt({
          attemptId: result.attemptId,
          result: result.result,
          explanation: result.explanation,
        })
        setAnswerText('')
        if (version) await readEvidence(version.id)
      } catch (reason: unknown) {
        if (seq === versionSeqRef.current) setAnswerError(describeError(reason, '提交作答失败'))
      } finally {
        if (seq === versionSeqRef.current) setAnswering(false)
      }
    })
  }

  function handleReplaceObjective() {
    // 作废在途的读取与密封续体，它们回来时不能再把画面改回旧版本。
    versionSeqRef.current += 1
    readSeqRef.current += 1
    setAnswering(false)
    // 仍然记下当前版本 ID：URL 参数晚一步才消失，不这样记的话 effect 会把它读回来。
    requestedVersionRef.current = version?.id ?? null
    onObjectiveVersionChange(null)
    setVersion(null)
    setInstrument({ status: 'idle' })
    setAnswerReceipt(null)
    setSealError(null)
    setAnswerError(null)
  }

  const criterionCount = version?.criterion?.requiredElements.length ?? criterionTexts.length
  const conclusion = evidence.status === 'ready' ? claimConclusion(evidence.profile) : null
  /**
   * 有版本 ID 但画面还没有版本 = 正在读。这一段不能出可提交的密封表单：否则用户可以对着
   * 即将被恢复的旧版本再密封一份，两份异步响应谁后回来谁赢。
   */
  const resolvingVersion = Boolean(objectiveVersionId) && !version && !versionError

  const hasActiveContent = Boolean(version || versionError || resolvingVersion)

  return (
    <section
      aria-label="自定义自测标准"
      data-testid="thread-objective-section"
      data-thread-id={threadId}
      data-objective-version-id={version?.id ?? ''}
      className={
        hasActiveContent
          ? 'mx-auto w-full max-w-[68ch] space-y-4 rounded-card border border-[var(--border-soft)] bg-[var(--paper)] p-4'
          : 'mx-auto w-full max-w-[68ch]'
      }
    >
      {hasActiveContent && (
        <header className="space-y-1">
          <h2 className={`flex items-center gap-2 ${CARD_TITLE}`}>
            <Icon icon={Target} className="h-5 w-5 text-[var(--secondary)]" />
            自定义自测标准
          </h2>
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            按你设定的知识点和标准答案出题自测，判分只依据你的真实作答。
          </p>
        </header>
      )}

      {versionError && (
        <p role="alert" data-testid="objective-load-error" className="text-xs text-[var(--error-text)]">
          {versionError}
        </p>
      )}

      {!version && !versionError && resolvingVersion && (
        <p data-testid="objective-loading" className="text-xs text-[var(--secondary)]">
          正在读取这条线程上次的自测标准…
        </p>
      )}

      {!version && !versionError && !resolvingVersion && (
        <details
          open={Boolean(sealError)}
          data-testid="objective-create-disclosure"
          className="group rounded-control border border-[var(--border-soft)] bg-[var(--surface)]"
        >
          <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-[var(--secondary)] select-none hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden">
            <span className="flex items-center gap-2">
              <Icon icon={Target} className="size-4 shrink-0 text-[var(--secondary)]" iconClassName="size-4" />
              <span>自定义自测标准（可选）</span>
            </span>
            <Icon
              icon={ChevronDown}
              className="size-4 shrink-0 text-[var(--secondary)] transition-transform duration-[var(--duration-micro)] group-open:rotate-180"
              iconClassName="size-4"
            />
          </summary>
          <form onSubmit={handleSeal} className="space-y-3 border-t border-[var(--border-soft)] p-4">
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            无需资料也能自测：写下要掌握的内容和完整答案，保存后即可出题，再按要求作答。
          </p>
          <div className="space-y-1">
            <label htmlFor="objective-action" className="block text-xs font-medium text-[var(--secondary)]">
              你要做什么
            </label>
            <input
              id="objective-action"
              type="text"
              value={actionText}
              maxLength={200}
              onChange={(event) => setActionText(event.target.value)}
              placeholder="例如：回忆并写出"
              className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            />
            <p className="text-xs text-[var(--muted)]">
              如果写法暂时无法检查，系统会说明具体原因，不会保存不合要求的目标。
            </p>
          </div>

          <div className="space-y-1">
            <label htmlFor="objective-content" className="block text-xs font-medium text-[var(--secondary)]">
              要掌握的内容
            </label>
            <input
              id="objective-content"
              type="text"
              value={contentText}
              maxLength={4000}
              onChange={(event) => setContentText(event.target.value)}
              placeholder="例如：函数定义的三个必要条件"
              className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            />
          </div>

          <fieldset className="space-y-2">
            <legend className={`${SUBSECTION_TITLE} pb-1`}>完整答案（每条写一个完整答案）</legend>
            {criterionTexts.map((text, index) => (
              <div key={index} className="flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <label
                    htmlFor={`objective-criterion-${index + 1}`}
                    className="block text-xs font-medium text-[var(--secondary)]"
                  >
                    完整答案 {index + 1}
                  </label>
                  <input
                    id={`objective-criterion-${index + 1}`}
                    type="text"
                    value={text}
                    onChange={(event) => updateCriterionText(index, event.target.value)}
                    placeholder="例如：三个必要条件：定义域、对应法则、值域。"
                    className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  />
                </div>
                {criterionTexts.length > 1 && (
                  <Button
                    type="button"
                    variant="ghost"
                    className="mt-5 h-9 min-h-0 shrink-0 px-2 text-xs"
                    aria-label={`删除答案 ${index + 1}`}
                    onClick={() => removeCriterionText(index)}
                  >
                    删除
                  </Button>
                )}
              </div>
            ))}
            <Button
              type="button"
              variant="secondary"
              data-testid="objective-add-criterion"
              className="h-8 min-h-0 shrink-0 px-3 text-xs"
              onClick={addCriterionText}
            >
              再加一个答案
            </Button>
          </fieldset>

          <p className="rounded-control bg-[var(--surface-soft)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]">
            作答时：提交前看不到来源，也没有辅助。
          </p>

          {sealError && (
            <p
              role="alert"
              data-testid="objective-seal-error"
              data-objective-error-code={sealError.code ?? ''}
              className="text-xs text-[var(--error-text)]"
            >
              没能保存这次自测标准{sealError.code ? `（${sealError.code}）` : ''}：{sealError.message}
            </p>
          )}

          <div className="flex justify-end">
            <Button
              type="submit"
              variant="primary"
              data-testid="objective-seal"
              className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
              disabled={sealing}
            >
              {sealing ? '保存中…' : '保存自测标准'}
            </Button>
          </div>
          </form>
        </details>
      )}

      {version && (
        <div className="space-y-4">
          <div className="space-y-2 rounded-control bg-[var(--surface-soft)] p-3 text-xs leading-relaxed text-[var(--secondary)]">
            <p className="font-mono text-xs break-all text-[var(--ink)]" data-testid="objective-version-id">
              目标版本 {version.id}
            </p>
            <p>
              练习「{version.actionText}」· 内容「{version.contentText}」· 完整答案 {criterionCount} 条
            </p>
            <p>
              来源：{version.grounding?.sourceMode === 'no_material' ? '无资料（no_material）' : version.grounding?.sourceMode ?? '未知'}
              {' · '}新鲜度：{version.freshness?.overall ?? '未知'}
            </p>
            <Button
              type="button"
              variant="ghost"
              data-testid="objective-replace"
              className="h-7 min-h-0 px-2 text-xs"
              onClick={handleReplaceObjective}
            >
              换一个标准
            </Button>
          </div>

          <div className="space-y-2" data-objective-instrument-status={instrument.status}>
            <div className="flex items-center justify-between gap-2">
              <h3 className={SUBSECTION_TITLE}>仪器</h3>
              <Button
                type="button"
                variant="secondary"
                data-testid="objective-instrument-generate"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                disabled={instrument.status === 'creating'}
                onClick={() => void handleGenerateInstrument()}
              >
                {instrument.status === 'creating' ? '正在生成…' : '生成仪器'}
              </Button>
            </div>

            {instrument.status === 'refused' && (
              <div
                role="alert"
                data-testid="objective-instrument-refusal"
                data-objective-instrument-code={instrument.code}
                className="space-y-1 border-l-2 border-[var(--error-text)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed"
              >
                <p className="font-mono text-xs text-[var(--error-text)]">{instrument.code}</p>
                <p className="text-[var(--ink)]">原因：{instrument.reason ?? '后端未给出原因'}</p>
                <p className="text-[var(--secondary)]">
                  这个目标版本没有生成任何题目，也没有写入任何记录：无法检查时会直接说明原因，而不是降低要求。
                </p>
              </div>
            )}

            {instrument.status === 'failed' && (
              <p role="alert" className="text-xs text-[var(--error-text)]">
                生成仪器失败：{instrument.message}
              </p>
            )}

            {instrument.status === 'ready' && (
              <form onSubmit={handleSubmitAnswer} className="space-y-2">
                <p
                  data-testid="objective-instrument-stem"
                  className="rounded-control bg-[var(--surface)] px-3 py-2 text-sm leading-relaxed text-[var(--ink)]"
                >
                  {instrument.question.stem}
                </p>
                <label
                  htmlFor="objective-answer"
                  className="block text-xs font-medium text-[var(--secondary)]"
                >
                  你的回答（每提交一次记一次作答）
                </label>
                <textarea
                  id="objective-answer"
                  data-testid="objective-answer-input"
                  rows={2}
                  value={answerText}
                  onChange={(event) => setAnswerText(event.target.value)}
                  placeholder="按上面的完整答案作答，不要只写关键词。"
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                />
                {answerError && (
                  <p role="alert" data-testid="objective-answer-error" className="text-xs text-[var(--error-text)]">
                    {answerError}
                  </p>
                )}
                <div className="flex justify-end">
                  <Button
                    type="submit"
                    variant="primary"
                    data-testid="objective-answer-submit"
                    className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                    disabled={answering}
                  >
                    {answering ? '提交中…' : '提交作答'}
                  </Button>
                </div>
              </form>
            )}

            {answerReceipt && (
              <p
                role="status"
                data-testid="objective-answer-receipt"
                data-answer-result={answerReceipt.result}
                className="text-xs leading-relaxed text-[var(--secondary)]"
              >
                本次作答已记入 Attempt {answerReceipt.attemptId}：
                {verdictWordingOf(answerReceipt.result).answer}
                {answerReceipt.explanation ? `（${answerReceipt.explanation}）` : ''}
              </p>
            )}
          </div>

          <div className="space-y-2 border-t border-[var(--border-soft)] pt-3" data-testid="objective-evidence">
            <div className="flex items-center justify-between gap-2">
              <h3 className={SUBSECTION_TITLE}>证据账本</h3>
              <Button
                type="button"
                variant="ghost"
                className="h-7 min-h-0 shrink-0 px-2 text-xs"
                onClick={() => {
                  if (version) void readEvidence(version.id)
                }}
              >
                <Icon icon={RefreshCw} className="h-5 w-5" />
                重新读取
              </Button>
            </div>

            {evidence.status === 'loading' && (
              <p role="status" className="text-xs text-[var(--secondary)]">
                正在读取证据…
              </p>
            )}

            {evidence.status === 'failed' && (
              <p role="alert" className="text-xs text-[var(--error-text)]">
                读取证据失败：{evidence.message}
              </p>
            )}

            {evidence.status === 'ready' && (
              <>
                {conclusion && (
                  <p
                    data-testid="objective-claim-conclusion"
                    data-objective-claim-conclusion={conclusion.key}
                    className="flex items-start gap-2 rounded-control bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--ink)]"
                  >
                    <Icon
                      icon={
                        conclusion.key === 'supported'
                          ? CheckCircle2
                          : conclusion.key === 'contested' || conclusion.key === 'no_instrument'
                            ? XCircle
                            : CircleHelp
                      }
                      className="mt-1 h-4 w-4 shrink-0 text-[var(--secondary)]"
                    />
                    <span>
                      <strong className="font-semibold">{conclusion.label}</strong>：{conclusion.detail}
                      {evidence.profile.coverageReasonCodes.length > 0 && (
                        <span className="block font-mono text-xs text-[var(--secondary)]">
                          coverageReasonCodes: {evidence.profile.coverageReasonCodes.join(', ')}
                        </span>
                      )}
                    </span>
                  </p>
                )}

                {evidence.records.length === 0 ? (
                  <p className="text-xs text-[var(--secondary)]">
                    这个版本还没有任何作答记录：还没有提交过答案。
                  </p>
                ) : (
                  <ul className="space-y-1">
                    {evidence.records.map((record) => (
                      <li
                        key={record.attemptId}
                        data-testid="objective-evidence-record"
                        data-contribution={record.contribution}
                        data-attempt-id={record.attemptId}
                        className="rounded-control border border-[var(--border-soft)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
                      >
                        <span className="font-medium text-[var(--ink)]">
                          {contributionLabel(record.contribution)}
                        </span>
                        <span className="ml-2 font-mono text-xs">{record.attemptId}</span>
                        <span className="block">
                          结果：{record.criterionResult} · 条件：{record.conditionStatus} · 对应：
                          {record.mappingStatus}
                        </span>
                        {record.reasonCodes.length > 0 && (
                          <span className="block font-mono text-xs">
                            reasonCodes: {record.reasonCodes.join(', ')}
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
