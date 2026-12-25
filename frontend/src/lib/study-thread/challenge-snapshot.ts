import { judgedVerdictAnswer } from '@/lib/verdict-labels'
import type { ReviewFeedback } from '@/lib/clients/review'
import { parseChallengeCorrection } from './challenge-correction'
import type {
  ChallengeSubmission,
  StudyThreadChallenge,
  StudyThreadSavedSubmission,
} from '@/lib/clients/study-threads'

export type ChallengeSnapshot = {
  promptBody: string | null
  submission: ChallengeSubmission
  feedback: ReviewFeedback | null
}

export function matchesChallenge(submission: ChallengeSubmission, challenge: StudyThreadChallenge): boolean {
  return submission.threadId === challenge.threadId &&
    submission.reviewSessionId === challenge.reviewSessionId &&
    submission.promptId === challenge.promptId
}

/**
 * A snapshot is only shown for the question it belongs to. While a different
 * challenge is active (e.g. the transfer question started from a correction),
 * the previous question's snapshot stays history and is not rendered above the
 * new answer area. With no active challenge the saved snapshot stays viewable.
 */
export function visibleChallengeSnapshot(
  snapshot: ChallengeSnapshot | null,
  activeChallenge: StudyThreadChallenge | null,
): ChallengeSnapshot | null {
  if (!snapshot) return null
  if (activeChallenge?.state !== 'active') return snapshot
  return matchesChallenge(snapshot.submission, activeChallenge) ? snapshot : null
}

export function isModelFeedback(submission: ChallengeSubmission, feedback: ReviewFeedback): boolean {
  return feedback.responseId === submission.response.id && feedback.sourceType === 'model_inference'
}

export function captureChallengeSnapshot(
  challenge: StudyThreadChallenge,
  submission: ChallengeSubmission,
): ChallengeSnapshot | null {
  if (!matchesChallenge(submission, challenge) || !submission.response.id ||
      submission.response.sessionId !== challenge.reviewSessionId ||
      submission.response.promptId !== challenge.promptId) return null

  return {
    promptBody: challenge.promptBody,
    submission,
    feedback: [...submission.response.feedbacks].reverse().find((entry) => isModelFeedback(submission, entry)) ?? null,
  }
}

/**
 * The persisted snapshot (`bundle.latestSubmission` / GET
 * `.../challenges/{promptId}`) as the same `ChallengeSnapshot` the submit receipt
 * produces, so a reload, the OpenUI card and the HTML export cannot disagree.
 *
 * A snapshot is bound to one saved answer: if the stored answer id does not match
 * the response, or the commentary belongs to a different answer, it is dropped
 * rather than shown next to the wrong text.
 */
export function snapshotFromSaved(
  saved: StudyThreadSavedSubmission,
): ChallengeSnapshot | null {
  if (!saved.responseId || saved.response?.id !== saved.responseId) return null
  if (saved.response.sessionId !== saved.reviewSessionId) return null
  if (saved.response.promptId !== saved.promptId) return null
  const submission: ChallengeSubmission = {
    threadId: saved.threadId,
    reviewSessionId: saved.reviewSessionId,
    promptId: saved.promptId,
    response: saved.response,
    hintUsed: saved.hintUsed,
    hintState: saved.hintState,
    hints: saved.hints,
    formalJudgement: saved.formalJudgement,
    // 冻结选项集与所选 key 随快照一起走，导出/卡片不需要再看 challenge 行。
    practiceChoice: saved.practiceChoice ?? null,
    selectedOptionKeys: saved.selectedOptionKeys ?? null,
  }
  const feedback =
    [...(saved.feedbacks ?? [])]
      .reverse()
      .find((entry) => isModelFeedback(submission, entry)) ?? null
  return { promptBody: saved.promptBody, submission, feedback }
}

export function challengeFacts({ promptBody, submission, feedback }: ChallengeSnapshot) {
  const judgement = submission.formalJudgement
  const resultLabel = judgement?.source === 'app_judged' && judgement.reason !== 'no_frozen_rubric'
    ? judgedVerdictAnswer(judgement.result)
    : null
  const hintState = submission.hintState?.state
  const passLabel =
    hintState === 'shown' || (!hintState && submission.hintUsed)
      ? '借助提示答对'
      : hintState === 'unknown'
        ? '本次通过（提示状态未知）'
        : hintState === 'not_recorded'
          ? '本次通过（应用内未记录提示）'
          : '这道题独立通过'
  const judgementLabel = resultLabel && judgement?.result === 'correct'
    ? passLabel
    : resultLabel
  const reasonLabels: Record<string, string> = {
    no_frozen_rubric: '本题没有冻结的判定标准。',
    practice_binding_does_not_match_question: '题目标准已变更，本次未按新选项集判定。',
    question_has_no_closed_option_set: '这道题没有可用的选项判定标准。',
    question_has_no_text_contract: '这道题缺少可比较的文本标准。',
    question_not_answerable: '题目或资料已更新，本次未自动判定。',
    question_not_found: '题目已不存在，本次未自动判定。',
    criterion_could_not_evaluate_submission: '判定标准未能评估本次作答。',
    invalid_submission: '本次提交无法按标准判定。',
    idempotency_conflict: '本次提交与已有记录冲突，未重复判定。',
  }
  const reason = judgement?.reason ?? null
  const feedbackBody = feedback && isModelFeedback(submission, feedback) ? feedback.body : null
  return {
    prompt: promptBody || '题面未随作答提供。',
    answer: submission.response.body,
    hintStatus:
      hintState === 'shown'
        ? '作答前查看了提示'
        : hintState === 'not_recorded'
          ? '本次未记录使用提示'
          : hintState === 'unknown'
            ? '提示状态未知（旧记录未保存提示字段）'
            : submission.hintUsed
              ? '作答前查看了提示'
              : '本次未记录使用提示',
    hints: submission.hints,
    judgement: judgementLabel ?? '未自动判定',
    judgementReason:
      judgement?.source === 'app_judged' && judgementLabel
        ? null
        : reason
          ? reasonLabels[reason] ?? `未自动判定（${reason}）。`
          : null,
    missingPoints: judgement?.missingPoints ?? [],
    feedback: feedbackBody,
    correction: feedbackBody ? parseChallengeCorrection(feedbackBody) : null,
  }
}
