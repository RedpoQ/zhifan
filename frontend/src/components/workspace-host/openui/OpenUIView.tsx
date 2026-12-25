/**
 * 交互内容视图（注册为 `openui` 内容类型）。
 *
 * 渲染零请求：组件只调用 `runtime.dispatch`（本地状态或提交回调），不 import
 * 任何客户端；artifact 与提交都由宿主注入。
 * 不兼容/非法内容只降级为只读说明，不整页崩溃。
 */

import { verdictLabel } from '@/lib/verdict-labels'
import { useSyncExternalStore, type ReactNode } from 'react'

import { OpenUIBlock } from './renderers'
import { isOpenUIAdapter, type OpenUIAdapter, type OpenUISnapshot } from './openui-adapter'
import { MissingResourceView } from '../MissingResourceView'
import type { TabRendererProps } from '../registry'
import { Button } from '@/components/ui/button'
import { contentKindLabel, type ContentRef } from '@/lib/workspace/content-ref'
import { defaultResourceName } from '@/lib/workspace/context-envelope'
import { openContent } from '@/lib/workspace/open-content'
import type { OpenUIAnswer } from '@/lib/workspace/openui/actions'
import {
  evaluateContractConditions,
  type LearningUIContractFault,
} from '@/lib/workspace/openui/contract'
import { practiceChoiceForNode } from '@/lib/workspace/openui/practice'
import type {
  OpenUIPracticeFeedback,
  OpenUIReviewFollowup,
} from '@/lib/workspace/openui/feedback'

export type OpenUIPracticeFeedbackActionContext = {
  artifactId: string
  componentId: string
  feedback: OpenUIPracticeFeedback
  hintUsed: boolean
}

export type OpenUIViewProps = TabRendererProps & {
  renderPracticeFeedbackAction?: (context: OpenUIPracticeFeedbackActionContext) => ReactNode
}

export function OpenUIView(props: OpenUIViewProps) {
  if (!isOpenUIAdapter(props.adapter)) {
    return <MissingResourceView reason="load-failed" detail="交互视图缺少适配器" />
  }
  return (
    <OpenUIContent
      adapter={props.adapter}
      renderPracticeFeedbackAction={props.renderPracticeFeedbackAction}
    />
  )
}

function OpenUIContent({
  adapter,
  renderPracticeFeedbackAction,
}: {
  adapter: OpenUIAdapter
  renderPracticeFeedbackAction?: (context: OpenUIPracticeFeedbackActionContext) => ReactNode
}) {
  const runtime = adapter.openui
  const snapshot = useSyncExternalStore(runtime.subscribe, runtime.getSnapshot, runtime.getSnapshot)

  if (snapshot.status === 'idle' || snapshot.status === 'loading') {
    return (
      <p role="status" className="p-4 text-sm text-[var(--secondary)]" data-testid="openui-loading">
        正在准备交互内容…
      </p>
    )
  }

  if (snapshot.status === 'incompatible') {
    return <IncompatibleContent snapshot={snapshot} />
  }

  if (snapshot.status === 'error') {
    return (
      <div role="alert" className="space-y-2 p-4 text-sm text-[var(--secondary)]" data-testid="openui-error">
        <p className="font-semibold text-[var(--ink)]">交互内容无法显示</p>
        <p>{snapshot.message}</p>
      </div>
    )
  }

  const { artifact, interactive, readOnly, contract } = snapshot
  // 降级（未知组件/忽略属性）与丢弃（属性非法）都要说明，否则用户只会看到“少了一块”。
  const notable = snapshot.diagnostics
  const submitFeedback = snapshot.submitFeedback
  // 条件显示/禁用由契约声明的谓词 + local state 决定；不执行任何模型给的表达式。
  const feedback = contract
    ? evaluateContractConditions(contract, artifact, interactive)
    : null
  const nodes = feedback
    ? artifact.document.nodes.filter((node) => !feedback.hidden.includes(node.id))
    : artifact.document.nodes

  function submit(componentId: string, answer: OpenUIAnswer) {
    runtime.dispatch({
      type: 'submit-answer',
      componentId,
      answer,
      artifactId: artifact.artifactId,
      revision: artifact.revision,
    })
  }

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="openui-view">
      <header className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--border)] px-3 py-2">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-[var(--ink)]">
            {artifact.title ?? '交互内容'}
          </p>
          <p
            className="text-xs text-[var(--secondary)]"
            data-testid="openui-meta"
            data-artifact-revision={artifact.revision}
            data-catalog-version={artifact.catalogVersion}
            title={`修订 ${artifact.revision} · catalog v${artifact.catalogVersion}`}
          >
            互动教学内容{artifact.ephemeral ? ' · 临时预览' : ''}
          </p>
        </div>
        <SourceSummary sources={artifact.sources} />
      </header>

      <div className="min-h-0 flex-1 space-y-3 overflow-auto p-3">
        {readOnly ? (
          <p
            role="status"
            data-testid="openui-readonly-banner"
            className="rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-sm text-[var(--secondary)]"
          >
            正在只读回看修订 {artifact.revision}；不会生成新修订或记录正式作答。
          </p>
        ) : null}
        {readOnly ? <RevisionHistoryPanel snapshot={snapshot} /> : null}
        {snapshot.ignoredInteractions > 0 ? (
          <p
            role="status"
            data-testid="openui-ignored-events"
            className="rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-xs text-[var(--secondary)]"
          >
            已忽略 {snapshot.ignoredInteractions} 次过期或无效交互
            {snapshot.lastIgnoredReason ? `（${ignoredReasonLabel(snapshot.lastIgnoredReason)}）` : ''}。
          </p>
        ) : null}
        {snapshot.contractFault ? <ContractFaultNote fault={snapshot.contractFault} /> : null}
        {snapshot.submitError ? (
          <p role="alert" className="rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-sm text-[var(--secondary)]">
            {snapshot.submitError}
          </p>
        ) : null}

        {nodes.map((node) => (
          <div key={node.id} className="space-y-2">
            <OpenUIBlock
              node={node}
              state={interactive}
              documentNodes={artifact.document.nodes}
              practice={practiceChoiceForNode(artifact.document.nodes, artifact.practiceChoice, node)}
              readOnly={readOnly}
              disabled={feedback?.disabled.includes(node.id) ?? false}
              handlers={{
                local: (action) =>
                  runtime.dispatch({
                    ...action,
                    artifactId: artifact.artifactId,
                    revision: artifact.revision,
                  }),
                submit,
              }}
            />
            {submitFeedback?.componentId === node.id ? (
              <PracticeFeedbackPanel
                feedback={submitFeedback.feedback}
                action={renderPracticeFeedbackAction?.({
                  artifactId: artifact.artifactId,
                  componentId: node.id,
                  feedback: submitFeedback.feedback,
                  hintUsed: Object.keys(interactive.hintsOpen).length > 0,
                })}
              />
            ) : null}
          </div>
        ))}

        {notable.length > 0 ? (
          <details className="rounded-xl border border-dashed border-[var(--border)] p-2 text-xs text-[var(--secondary)]">
            <summary className="-my-1.5 inline-flex min-h-6 cursor-pointer items-center py-1.5">{notable.length} 处内容已降级或忽略</summary>
            <ul className="mt-1 list-disc space-y-1 pl-4">
              {notable.map((diagnostic, index) => (
                <li key={index}>{diagnostic.message}</li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>
    </div>
  )
}

/**
 * 契约运行不起来时的文字说明。
 *
 * 这是「runtime 失败时退回静态内容或文字解释」的落点：组件照常按卡片内容渲染，
 * 只是不再按契约联动/禁用；不猜原因、不假装成功。
 */
function ContractFaultNote({ fault }: { fault: LearningUIContractFault }) {
  return (
    <p
      role="status"
      data-testid="openui-contract-degraded"
      data-contract-fault={fault}
      className="rounded-xl border border-dashed border-[var(--border)] p-2 text-xs text-[var(--secondary)]"
    >
      联动规则暂时不可用（{contractFaultLabel(fault)}）；已退回静态内容与文字说明，交互仍可用。
    </p>
  )
}

function contractFaultLabel(fault: LearningUIContractFault): string {
  switch (fault) {
    case 'contract-revision-mismatch':
      return '规则与当前修订不一致'
    case 'unsupported-version':
      return '规则版本不受支持'
    case 'invalid-document':
      return '规则内容不合法'
    default:
      return '规则无法解析'
  }
}

function ignoredReasonLabel(reason: string): string {
  switch (reason) {
    case 'read-only':
      return '旧修订只读'
    case 'stale-artifact':
      return '来自其它工件'
    case 'stale-revision':
      return '来自旧修订'
    case 'state-stale':
      return '状态属于旧修订'
    case 'duplicate-submission':
      return '重复提交'
    case 'invalid-answer':
    case 'invalid-local-action':
      return '结构或取值不合法'
    case 'unknown-component':
      return '组件不在当前修订'
    case 'contract-hidden':
      return '当前参数下该组件不显示'
    case 'contract-disabled':
      return '当前参数下该组件被禁用'
    default:
      return '已拒绝'
  }
}

function RevisionHistoryPanel({
  snapshot,
}: {
  snapshot: Extract<OpenUISnapshot, { status: 'ready' }>
}) {
  return (
    <section
      data-testid="openui-history"
      aria-label={`修订 ${snapshot.artifact.revision} 的已记录作答`}
      className="rounded-xl border border-[var(--border)] bg-[var(--panel-bg)] p-3 text-sm"
    >
      <h3 className="font-semibold text-[var(--ink)]">
        修订 {snapshot.artifact.revision} 的已记录作答（只读）
      </h3>
      {snapshot.historyStatus === 'loading' ? (
        <p role="status" data-testid="openui-history-loading" className="mt-1 text-xs text-[var(--secondary)]">
          正在读取历史作答…
        </p>
      ) : null}
      {snapshot.historyStatus === 'idle' ? (
        <p data-testid="openui-history-unavailable" className="mt-1 text-xs text-[var(--secondary)]">
          此视图未接入历史作答读取。
        </p>
      ) : null}
      {snapshot.historyStatus === 'failed' ? (
        <p role="alert" data-testid="openui-history-error" className="mt-1 text-xs text-[var(--error-text)]">
          {snapshot.historyError ?? '读取历史作答失败。'}
        </p>
      ) : null}
      {snapshot.historyStatus === 'ready' && snapshot.historySubmissions.length === 0 ? (
        <p data-testid="openui-history-empty" className="mt-1 text-xs text-[var(--secondary)]">
          这个修订没有已记录的正式作答。
        </p>
      ) : null}
      {snapshot.historyStatus === 'ready' && snapshot.historySubmissions.length > 0 ? (
        <ul className="mt-2 space-y-1">
          {snapshot.historySubmissions.map((submission) => (
            <li
              key={submission.observationId}
              data-testid="openui-history-submission"
              data-component-id={submission.componentId}
              data-observed-revision={submission.observedRevision}
              className="rounded-lg bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]"
            >
              <span className="font-medium text-[var(--ink)]">{submission.componentId}</span>
              <span> · {submission.body || '（空作答）'}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}

function feedbackTone(feedback: OpenUIPracticeFeedback): { panel: string; headline: string } {
  const { judgement, blindSpot } = feedback
  if (blindSpot?.kind === 'wrong_answer') {
    return {
      panel: 'border-[var(--error-border)] bg-[var(--error-bg)]',
      headline: 'text-[var(--error-text)]',
    }
  }
  if (blindSpot?.kind === 'hint_dependency') {
    return {
      panel: 'border-[var(--warning-border)] bg-[var(--warning-bg)]',
      headline: 'text-[var(--warning-text)]',
    }
  }
  if (judgement.source === 'app_judged' && judgement.result === 'correct') {
    return {
      panel: 'border-[var(--success-border)] bg-[var(--success-bg)]',
      headline: 'text-[var(--success-text)]',
    }
  }
  return {
    panel: 'border-[var(--border)] bg-[var(--surface-soft)]',
    headline: 'text-[var(--ink)]',
  }
}

function PracticeFeedbackPanel({
  feedback,
  action,
}: {
  feedback: OpenUIPracticeFeedback
  action?: ReactNode
}) {
  const { judgement, blindSpot, review, notes } = feedback
  const headline = feedbackHeadline(feedback)
  const tone = feedbackTone(feedback)
  const pendingJudgement = judgement.source !== 'app_judged'
  const detail =
    blindSpot?.missingPoint ||
    judgement.errorReason ||
    (judgement.missingPoints.length > 0 ? judgement.missingPoints[0] : '')

  return (
    <section
      data-testid="openui-practice-feedback"
      aria-live="polite"
      className={`space-y-1.5 rounded-card border p-3 text-sm transition-colors ${tone.panel}`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <p className={`font-semibold ${tone.headline}`} data-testid="openui-feedback-headline">
          {headline}
        </p>
        {feedback.reviewPolicy === 'not_counted' ? (
          <span
            data-testid="openui-feedback-not-counted"
            className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-0.5 text-xs font-medium text-[var(--secondary)]"
          >
            开放讨论 · 不计入复习
          </span>
        ) : pendingJudgement ? (
          <span
            data-testid="openui-feedback-pending-judgement"
            className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-0.5 text-xs font-medium text-[var(--ink)]"
          >
            待判断
          </span>
        ) : null}
      </div>
      <p className="text-xs text-[var(--secondary)]" data-testid="openui-feedback-verdict">
        {practiceVerdictLabel(judgement)}
      </p>
      {detail ? (
        <p className="text-[var(--secondary)]" data-testid="openui-feedback-detail">
          {detail}
        </p>
      ) : null}
      {notes.length > 0 ? (
        <ul className="space-y-1 text-xs text-[var(--secondary)]" data-testid="openui-feedback-notes">
          {notes.map((note, index) => (
            <li key={index}>{noteLabel(note)}</li>
          ))}
        </ul>
      ) : null}
      {review ? <ReviewEntryButton review={review} /> : null}
      {action}
    </section>
  )
}

/**
 * 复习入口：打开已存在的复习会话（`review` 内容类型），不在本视图里新建标签状态。
 * 没有 `sessionId` 时后端反馈为空，这里也就不会出现一个死链接。
 */
function ReviewEntryButton({ review }: { review: OpenUIReviewFollowup }) {
  const dueText = review.dueAt ? `（下次 ${review.dueAt}）` : '（未指定日期）'
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        type="button"
        variant="secondary"
        className="h-7 min-h-0 px-2 text-xs"
        data-testid="openui-open-review"
        onClick={() => {
          openContent({ kind: 'review', id: review.sessionId })
        }}
      >
        去复习这条盲区{dueText}
      </Button>
      {review.reasons.length > 0 ? (
        <span className="text-xs text-[var(--secondary)]" data-testid="openui-review-reasons">
          {review.reasons.map((reason) => reasonLabel(reason)).join(' · ')}
        </span>
      ) : null}
    </div>
  )
}

function feedbackHeadline(feedback: OpenUIPracticeFeedback): string {
  const { judgement, blindSpot } = feedback
  if (blindSpot?.kind === 'wrong_answer') {
    return blindSpot.recorded ? '答错了，已记入盲区' : '答错了，暂未记入盲区'
  }
  if (blindSpot?.kind === 'hint_dependency') {
    return blindSpot.recorded
      ? '作答前用了提示，已记为待复习要点'
      : '作答前用了提示，暂无可记录的盲区'
  }
  if (blindSpot?.kind === 'diagnosis_pending') {
    return '已记录本次作答，尚未自动判定'
  }
  if (judgement.source === 'app_judged' && judgement.result === 'correct') {
    return '答对了'
  }
  if (feedback.reviewPolicy === 'not_counted') {
    return '已记录你的想法，这道题不计入复习'
  }
  return '已记录本次作答'
}

function practiceVerdictLabel(judgement: OpenUIPracticeFeedback['judgement']): string {
  if (judgement.source !== 'app_judged') return '判定依据：无（未自动判定对错）'
  return `判定结果：自动核对 · ${verdictLabel(judgement.result)}`
}

/** 后端说的是「没发生什么」，这里只照实转述，不扩写成产品承诺。 */
function noteLabel(note: string): string {
  if (note === 'artifact_not_bound_to_question') {
    return '这张卡没有绑定练习题，本次只记录作答，未判定对错。'
  }
  if (note === 'open_discussion_not_counted') {
    return '这是一道开放讨论题：没有判定标准，只记录作答，不计入复习。'
  }
  if (note === 'choice_answer_not_judged') {
    return '选择题只按卡片绑定的选项核对；没有可验证的选项时未自动判定。'
  }
  if (note === 'choice_selection_not_verified') {
    return '这次提交没有带可验证的选项标识（只提交了序号或文字），因此未自动判定。'
  }
  if (note === 'judgement_unavailable:practice_binding_does_not_match_question') {
    return '这道题的选项和卡片绑定时不一致，因此未自动判定；请重新生成练习卡。'
  }
  if (note === 'judgement_unavailable:question_has_no_closed_option_set') {
    return '这道题没有闭合选项集合，不能按选项判定对错。'
  }
  if (note === 'answer_has_no_judgeable_text') {
    return '这次提交没有可比较的文字（只有选项序号），因此未自动判定。'
  }
  if (note === 'criterion_could_not_evaluate_submission') {
    return '这道题的核对规则无法评价这次作答（既不是对，也不是错）。'
  }
  if (note === 'hint_evidence_recorded_without_judgement') {
    return '这次只提交了选项序号，没有可比较的文字，所以未判定对错；提示使用已作为独立证据记录。'
  }
  if (note === 'hint_preserved_existing_failure_evidence') {
    return '这道题已有更早的错因记录，本次只补充“用过提示”并重新排入复习，原记录保持不变。'
  }
  if (note.startsWith('judgement_unavailable:')) {
    return '题目当前不可判定（例如已过期或缺少文字核对规则）。'
  }
  if (note.startsWith('review_followup_unavailable:')) {
    return '复习排期未建立。'
  }
  return '本次反馈包含未识别的说明。'
}

function reasonLabel(reason: string): string {
  switch (reason) {
    case 'no_explicit_due_date':
      return '未指定复习日期'
    case 'explicit_due_at':
      return '已指定复习日期'
    case 'hint_was_used':
      return '作答前用过提示'
    case 'unanswered_prompt':
      return '有未作答的提示'
    case 'teaching_segment_closed':
      return '讲解环节已结束'
    default:
      return reason.startsWith('session_state_') ? `复习会话状态：${reason.slice(14)}` : reason
  }
}

function IncompatibleContent({
  snapshot,
}: {
  snapshot: Extract<OpenUISnapshot, { status: 'incompatible' }>
}) {
  return (
    <div className="space-y-2 p-4" data-testid="openui-incompatible">
      <p role="status" className="text-sm font-semibold text-[var(--ink)]">
        {snapshot.title ?? '这份交互内容无法渲染'}
      </p>
      <p className="text-sm text-[var(--secondary)]">{snapshot.message}</p>
      <p className="text-xs text-[var(--secondary)]">下面是原始内容，仅供阅读；交互已关闭。</p>
      <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-[var(--surface-soft)] p-2 font-mono text-xs text-[var(--secondary)]">
        {snapshot.raw}
      </pre>
    </div>
  )
}

function SourceSummary({ sources }: { sources: ContentRef[] }) {
  if (sources.length === 0) {
    return (
      <span className="shrink-0 rounded-lg bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]">
        无可核实来源
      </span>
    )
  }

  return (
    <ul aria-label="内容来源" className="flex min-w-0 flex-wrap gap-1">
      {sources.map((source) => (
        <li
          key={`${source.kind}-${defaultResourceName(source)}`}
          className="max-w-full truncate rounded-lg bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]"
        >
          {contentKindLabel(source.kind)} · {defaultResourceName(source)}
        </li>
      ))}
    </ul>
  )
}
