import { describe, expect, it } from 'vitest'

import type { ReviewFeedback, ReviewResponse } from '@/lib/clients/review'
import type {
  ChallengeSubmission,
  StudyThreadChallenge,
  StudyThreadSavedSubmission,
} from '@/lib/clients/study-threads'

import {
  captureChallengeSnapshot,
  challengeFacts,
  isModelFeedback,
  matchesChallenge,
  snapshotFromSaved,
  visibleChallengeSnapshot,
} from './challenge-snapshot'

const CHALLENGE: StudyThreadChallenge = {
  id: 'challenge-1',
  threadId: 'thread-1',
  reviewSessionId: 'session-1',
  promptId: 'prompt-26',
  promptBody: '换成 /26，192.168.1.62 和 192.168.1.65 的网络地址各是什么？',
  interaction: 'text',
  origin: 'user',
  mode: 'manual',
  state: 'submitted',
  targetSource: null,
  createdAt: '2026-11-18T05:00:00Z',
  updatedAt: '2026-11-18T05:00:00Z',
}

function feedback(overrides: Partial<ReviewFeedback> = {}): ReviewFeedback {
  return {
    id: 'feedback-1',
    responseId: 'response-1',
    sourceType: 'model_inference',
    verdict: null,
    body: '点评：网络地址算对了，可以补一句掩码长度的影响。',
    modelRef: 'fixture',
    producedAt: '2026-11-18T05:01:00Z',
    createdAt: '2026-11-18T05:01:00Z',
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function response(overrides: Partial<ReviewResponse> = {}): ReviewResponse {
  return {
    id: 'response-1',
    sessionId: 'session-1',
    promptId: 'prompt-26',
    body: '62 在 0–63 → 192.168.1.0；65 在 64–127 → 192.168.1.64。',
    selfAssessment: null,
    selfAssessmentSource: null,
    sourceType: 'user_report',
    hintUsed: true,
    occurredAt: '2026-11-18T05:00:30Z',
    observationId: null,
    createdAt: '2026-11-18T05:00:30Z',
    feedbacks: [],
    verification: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function saved(overrides: Partial<StudyThreadSavedSubmission> = {}): StudyThreadSavedSubmission {
  const submitted = response()
  return {
    threadId: 'thread-1',
    challengeId: 'challenge-1',
    reviewSessionId: 'session-1',
    promptId: 'prompt-26',
    promptBody: CHALLENGE.promptBody,
    interaction: 'text',
    challengeState: 'submitted',
    submittedAt: submitted.occurredAt,
    response: submitted,
    answerText: submitted.body,
    responseId: submitted.id,
    hintUsed: true,
    hints: [{ id: 'hint-1', body: '先算块大小', level: 1, revealedAt: '2026-11-18T05:00:10Z' }],
    formalJudgement: {
      result: 'unknown',
      source: 'not_judged',
      reason: 'no_frozen_rubric',
      capabilityStatus: 'unverified',
    },
    feedbacks: [],
    ...overrides,
  }
}

describe('snapshotFromSaved', () => {
  it('turns the persisted answer into the same snapshot the submit receipt gives', () => {
    const snapshot = snapshotFromSaved(saved())
    expect(snapshot).not.toBeNull()
    expect(snapshot!.promptBody).toBe(CHALLENGE.promptBody)
    expect(snapshot!.submission.response.id).toBe('response-1')
    expect(snapshot!.submission.response.body).toContain('192.168.1.64')
    expect(snapshot!.submission.hintUsed).toBe(true)
    expect(snapshot!.feedback).toBeNull()

    const facts = challengeFacts(snapshot!)
    expect(facts.prompt).toBe(CHALLENGE.promptBody)
    expect(facts.answer).toContain('192.168.1.64')
    expect(facts.hintStatus).toBe('作答前查看了提示')
    expect(facts.judgement).toBe('未自动判定')
    expect(facts.judgementReason).toBe('本题没有冻结的判定标准。')
    expect(facts.feedback).toBeNull()
  })

  it('keeps only commentary belonging to this saved answer', () => {
    const snapshot = snapshotFromSaved(
      saved({
        feedbacks: [
          feedback({ id: 'feedback-older', responseId: 'response-1', body: '旧点评' }),
          feedback({ id: 'feedback-other', responseId: 'response-9', body: '别的作答的点评' }),
          feedback({ id: 'feedback-newer', responseId: 'response-1', body: '最新点评' }),
        ],
      }),
    )
    expect(snapshot?.feedback?.id).toBe('feedback-newer')
    expect(challengeFacts(snapshot!).feedback).toBe('最新点评')
  })

  it('derives the persisted correction and transfer question after a reload', () => {
    const body = [
      '错因：漏了主机位边界。',
      '纠正：先算块大小再分段。',
      '迁移题（同知识点、新情境，作答后自动判定）：换成 /26 判断同网。',
      '迁移题题目标识：question-transfer-abc',
    ].join('\n')
    const snapshot = snapshotFromSaved(
      saved({
        feedbacks: [feedback({ id: 'feedback-correction', responseId: 'response-1', body })],
      }),
    )
    expect(snapshot).not.toBeNull()
    expect(challengeFacts(snapshot!).correction).toEqual({
      cause: '漏了主机位边界。',
      correction: '先算块大小再分段。',
      approach: null,
      transfer: { prompt: '换成 /26 判断同网。', questionId: 'question-transfer-abc' },
    })
  })

  it('refuses a snapshot whose answer does not match its own identity', () => {
    expect(snapshotFromSaved(saved({ response: response({ id: 'response-9' }) }))).toBeNull()
    expect(snapshotFromSaved(saved({ response: response({ promptId: 'prompt-other' }) }))).toBeNull()
    expect(snapshotFromSaved(saved({ response: response({ sessionId: 'session-9' }) }))).toBeNull()
  })

  it('keeps the owner reason when a bound answer could not be judged', () => {
    const snapshot = snapshotFromSaved(
      saved({
        formalJudgement: {
          result: 'unknown',
          source: 'not_judged',
          reason: 'practice_binding_does_not_match_question',
          capabilityStatus: 'unverified',
        },
      }),
    )!
    const facts = challengeFacts(snapshot)
    expect(facts.judgement).toBe('未自动判定')
    expect(facts.judgementReason).toContain('题目标准已变更')
  })
})

describe('captureChallengeSnapshot (submit receipt)', () => {
  it('matches the challenge and keeps the newest model commentary only', () => {
    const submission: ChallengeSubmission = {
      threadId: 'thread-1',
      reviewSessionId: 'session-1',
      promptId: 'prompt-26',
      response: response({
        feedbacks: [
          feedback({ id: 'older', responseId: 'response-1', body: '旧点评' }),
          feedback({ id: 'newer', responseId: 'response-1', body: '新点评' }),
          feedback({ id: 'foreign', responseId: 'response-2', body: '别的作答' }),
        ],
      }),
      hintUsed: true,
      hints: [],
      formalJudgement: {
        result: 'unknown',
        source: 'not_judged',
        reason: 'no_frozen_rubric',
        capabilityStatus: 'unverified',
      },
    }
    const snapshot = captureChallengeSnapshot(CHALLENGE, submission)
    expect(snapshot?.feedback?.id).toBe('newer')
    expect(matchesChallenge(submission, CHALLENGE)).toBe(true)
    expect(
      matchesChallenge(
        { ...submission, promptId: 'prompt-24' },
        CHALLENGE,
      ),
    ).toBe(false)
  })

  it('shows an app-judged pass as independent only when no hint was recorded', () => {
    const judged: ChallengeSubmission = {
      threadId: 'thread-1',
      reviewSessionId: 'session-1',
      promptId: 'prompt-26',
      response: response(),
      hintUsed: false,
      hints: [],
      formalJudgement: {
        result: 'correct',
        source: 'app_judged',
        reason: null,
        capabilityStatus: 'verified',
      },
    }
    const independent = captureChallengeSnapshot(CHALLENGE, judged)!
    expect(challengeFacts(independent).judgement).toBe('这道题独立通过')
    const helped = captureChallengeSnapshot(CHALLENGE, { ...judged, hintUsed: true })!
    expect(challengeFacts(helped).judgement).toBe('借助提示答对')
  })
})

describe('challengeFacts 提示三态', () => {
  it('明确未记录与未知都不声称完全独立通过', () => {
    const judged = {
      result: 'correct',
      source: 'app_judged',
      reason: null,
      capabilityStatus: 'verified',
    }
    const notRecorded = snapshotFromSaved(
      saved({
        hintUsed: false,
        hintState: {
          state: 'not_recorded',
          source: 'challenge',
          scope: { kind: 'challenge_submission' },
        },
        formalJudgement: judged,
      }),
    )!
    const recordedFacts = challengeFacts(notRecorded)
    expect(recordedFacts.hintStatus).toBe('本次未记录使用提示')
    expect(recordedFacts.judgement).toBe('本次通过（应用内未记录提示）')

    const unknown = snapshotFromSaved(
      saved({
        hintUsed: null,
        hintState: {
          state: 'unknown',
          source: 'challenge',
          scope: { kind: 'challenge_submission' },
        },
        formalJudgement: judged,
      }),
    )!
    const unknownFacts = challengeFacts(unknown)
    expect(unknownFacts.hintStatus).toBe('提示状态未知（旧记录未保存提示字段）')
    expect(unknownFacts.judgement).toBe('本次通过（提示状态未知）')
  })
})

describe('visibleChallengeSnapshot', () => {
  const snapshot = snapshotFromSaved(saved())!
  const transferChallenge: StudyThreadChallenge = {
    ...CHALLENGE,
    id: 'challenge-transfer',
    promptId: 'prompt-transfer',
    promptBody: '迁移题：换成 /26 判断同网。',
    state: 'active',
  }

  it('hides the previous question snapshot while another challenge is active', () => {
    expect(visibleChallengeSnapshot(snapshot, transferChallenge)).toBeNull()
  })

  it('keeps the snapshot viewable when it belongs to the active challenge', () => {
    const activeSame: StudyThreadChallenge = { ...CHALLENGE, state: 'active' }
    expect(visibleChallengeSnapshot(snapshot, activeSame)).toBe(snapshot)
  })

  it('keeps historical snapshots viewable when no challenge is active', () => {
    expect(visibleChallengeSnapshot(snapshot, null)).toBe(snapshot)
    expect(visibleChallengeSnapshot(snapshot, { ...CHALLENGE, state: 'submitted' })).toBe(snapshot)
  })
})

describe('isModelFeedback', () => {
  it('rejects user-reported commentary and commentary on another answer', () => {
    const submission: ChallengeSubmission = {
      threadId: 'thread-1',
      reviewSessionId: 'session-1',
      promptId: 'prompt-26',
      response: response(),
      hintUsed: false,
      hints: [],
      formalJudgement: {
        result: 'unknown',
        source: 'not_judged',
        reason: 'no_frozen_rubric',
        capabilityStatus: 'unverified',
      },
    }
    expect(isModelFeedback(submission, feedback())).toBe(true)
    expect(isModelFeedback(submission, feedback({ sourceType: 'user_report' }))).toBe(false)
    expect(isModelFeedback(submission, feedback({ responseId: 'response-2' }))).toBe(false)
  })
})
