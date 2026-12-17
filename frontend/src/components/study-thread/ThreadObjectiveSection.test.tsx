import { useState } from 'react'

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadObjectiveSection } from '@/components/study-thread/ThreadObjectiveSection'
import { submitAnswer } from '@/lib/api'
import {
  ObjectiveApiError,
  createObjectiveInstrument,
  getObjectiveClaimProfile,
  getObjectiveEvidence,
  getObjectiveVersion,
  sealThreadObjective,
  type ObjectiveClaimProfile,
  type ObjectiveEvidenceLedger,
  type ObjectiveVersion,
} from '@/lib/clients/objectives'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, submitAnswer: vi.fn() }
})

vi.mock('@/lib/clients/objectives', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/objectives')>()
  return {
    ...actual,
    sealThreadObjective: vi.fn(),
    getObjectiveVersion: vi.fn(),
    createObjectiveInstrument: vi.fn(),
    getObjectiveEvidence: vi.fn(),
    getObjectiveClaimProfile: vi.fn(),
  }
})

const sealObjectiveMock = vi.mocked(sealThreadObjective)
const getVersionMock = vi.mocked(getObjectiveVersion)
const createInstrumentMock = vi.mocked(createObjectiveInstrument)
const getEvidenceMock = vi.mocked(getObjectiveEvidence)
const getClaimProfileMock = vi.mocked(getObjectiveClaimProfile)
const submitAnswerMock = vi.mocked(submitAnswer)

const FROZEN_TEXT = '三个必要条件：定义域、对应法则、值域。'

function sealedVersion(overrides: Partial<ObjectiveVersion> = {}): ObjectiveVersion {
  return {
    id: 'ov-1',
    objectiveId: 'obj-1',
    versionNo: 1,
    actionText: '回忆并写出',
    contentText: '函数定义的三个必要条件',
    condition: { appDeliverySourceExposure: 'none_before_submission', appDeliveryAssistance: 'none' },
    criterion: {
      type: 'retrieval_text_set_v1',
      responseMode: 'text',
      completion: 'all_required',
      requiredElements: [{ id: 'r1', acceptedTexts: [FROZEN_TEXT] }],
    },
    constructFamily: 'retrieval_access',
    grounding: {
      formatVersion: 1,
      capturedAt: '2026-12-01T00:00:00Z',
      sourceMode: 'no_material',
      limitations: ['bounded_definition_grounding_only'],
      sources: [],
    },
    freshness: { overall: 'not_applicable', sources: [] },
    sealedAt: '2026-12-01T00:00:00Z',
    createdAt: '2026-12-01T00:00:00Z',
    ...overrides,
  }
}

function ledger(contributions: string[]): ObjectiveEvidenceLedger {
  return {
    objectiveVersionId: 'ov-1',
    records: contributions.map((contribution, index) => ({
      attemptId: `attempt-${index + 1}`,
      objectiveVersionId: 'ov-1',
      contribution,
      mappingStatus: 'exact_bound_v3',
      observationStatus: 'performance',
      adapterStatus: 'retrieval_text_set_v1',
      conditionStatus: 'matched',
      criterionResult: contribution === 'supporting' ? 'satisfied' : 'not_met',
      reasonCodes: ['retrieval_response_not_met'],
      limitations: ['per_attempt_only'],
    })),
  }
}

function profile(overrides: Partial<ObjectiveClaimProfile> = {}): ObjectiveClaimProfile {
  return {
    objectiveVersionId: 'ov-1',
    profileVersion: 'zhifan_warranted_claim_profile_v1',
    interpretationVersion: 'zhifan_evidence_interpretation_v1',
    supported: true,
    contested: true,
    coverageStatus: 'observed',
    coverageReasonCodes: [],
    requiredDimensions: ['criterion_text_contract'],
    unobservedDimensions: [],
    relevantUnobserved: false,
    supportingAttemptIds: ['attempt-1'],
    counterAttemptIds: ['attempt-2'],
    unjudgeableRecords: [],
    excludedRecords: [],
    limitations: [],
    ...overrides,
  }
}

/** 页面把版本 ID 写进 URL 后再传回来：prop 会从 null 变成密封出的 ID。 */
function Harness() {
  const [objectiveVersionId, setObjectiveVersionId] = useState<string | null>(null)
  return (
    <ThreadObjectiveSection
      threadId="thread-1"
      objectiveVersionId={objectiveVersionId}
      onObjectiveVersionChange={setObjectiveVersionId}
    />
  )
}

function renderSection(overrides: { objectiveVersionId?: string | null } = {}) {
  const onObjectiveVersionChange = vi.fn()
  render(
    <ThreadObjectiveSection
      threadId="thread-1"
      objectiveVersionId={overrides.objectiveVersionId ?? null}
      onObjectiveVersionChange={onObjectiveVersionChange}
    />,
  )
  return { onObjectiveVersionChange }
}

function fillSealForm() {
  fireEvent.change(screen.getByLabelText('你要做什么'), { target: { value: '回忆并写出' } })
  fireEvent.change(screen.getByLabelText('要掌握的内容'), {
    target: { value: '函数定义的三个必要条件' },
  })
  fireEvent.change(screen.getByLabelText('完整答案 1'), { target: { value: FROZEN_TEXT } })
}

beforeEach(() => {
  vi.clearAllMocks()
  getEvidenceMock.mockResolvedValue(ledger([]))
  getClaimProfileMock.mockResolvedValue(
    profile({
      supported: false,
      contested: false,
      coverageStatus: 'unobserved',
      relevantUnobserved: true,
      unobservedDimensions: ['criterion_text_contract'],
      supportingAttemptIds: [],
      counterAttemptIds: [],
    }),
  )
})

function sealed(overrides: Partial<ObjectiveVersion> = {}) {
  return { status: 'applied' as const, objectiveVersion: sealedVersion(overrides) }
}

describe('ThreadObjectiveSection', () => {
  it('returns one sealed version for two same-tick submissions', async () => {
    sealObjectiveMock.mockResolvedValue(sealed())
    const { onObjectiveVersionChange } = renderSection()
    fillSealForm()
    const form = screen.getByTestId('objective-seal').closest('form')!
    act(() => {
      fireEvent.submit(form)
      fireEvent.submit(form)
    })

    await waitFor(() => expect(onObjectiveVersionChange).toHaveBeenCalledWith('ov-1'))
    expect(onObjectiveVersionChange).toHaveBeenCalledTimes(1)
    expect(sealObjectiveMock).toHaveBeenCalledTimes(1)
    expect(sealObjectiveMock.mock.calls[0][2].idempotencyKey).toBeTruthy()
  })

  it('密封能力目标后显示目标版本，并把版本 ID 交给页面', async () => {
    sealObjectiveMock.mockResolvedValue(sealed())
    const { onObjectiveVersionChange } = renderSection()

    fillSealForm()
    fireEvent.click(screen.getByTestId('objective-seal'))

    await waitFor(() => expect(sealObjectiveMock).toHaveBeenCalledTimes(1))
    // 密封是线程作用域的命令：版本与「这条线程的目标」由后端一个事务写入。
    expect(sealObjectiveMock.mock.calls[0][0]).toBe('thread-1')
    const sent = sealObjectiveMock.mock.calls[0][1]
    expect(sent.actionText).toBe('回忆并写出')
    expect(sent.contentText).toBe('函数定义的三个必要条件')
    expect(sent.criterion.requiredElements).toEqual([{ id: 'r1', acceptedTexts: [FROZEN_TEXT] }])
    // 交付条件来自常量，不是界面可编辑字段。
    expect(sent.condition).toBeUndefined()
    expect(sealObjectiveMock.mock.calls[0][2].idempotencyKey).toBeTruthy()

    await waitFor(() => expect(onObjectiveVersionChange).toHaveBeenCalledWith('ov-1'))
    expect(await screen.findByTestId('objective-version-id')).toHaveTextContent('ov-1')
    expect(screen.getByTestId('thread-objective-section')).toHaveAttribute(
      'data-objective-version-id',
      'ov-1',
    )
  })

  it('空表单只显示普通用户能懂的文案，不暴露工程术语', () => {
    renderSection()
    const text = document.body.textContent ?? ''
    for (const term of ['动作', '目标内容', '判据文本', '密封']) {
      expect(text).not.toContain(term)
    }
    expect(text).toContain('自定义自测标准（可选）')
    expect(text).not.toContain('保存成一个不会自动改变的版本')
    expect(screen.getByTestId('objective-create-disclosure')).not.toHaveAttribute('open')
    expect(text).toContain('再按要求作答')
    expect(text).not.toContain('再按要求 作答')
    expect(screen.getByLabelText('你要做什么')).toBeInTheDocument()
    expect(screen.getByLabelText('要掌握的内容')).toBeInTheDocument()
    expect(screen.getByLabelText('完整答案 1')).toBeInTheDocument()
    // 只有 1 条答案时不显示冗余删除按钮；再加一条后才显示删除按钮。
    expect(screen.queryByRole('button', { name: '删除答案 1' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByTestId('objective-add-criterion'))
    expect(screen.getByRole('button', { name: '删除答案 1' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '删除答案 2' })).toBeInTheDocument()
  })

  it('密封失败后重试沿用同一个幂等键，换了内容才换键', async () => {
    sealObjectiveMock
      .mockRejectedValueOnce(new Error('连接中断'))
      .mockRejectedValueOnce(new Error('连接中断'))
      .mockResolvedValue(sealed())
    renderSection()

    fillSealForm()
    fireEvent.click(screen.getByTestId('objective-seal'))
    await screen.findByTestId('objective-seal-error')
    fireEvent.click(screen.getByTestId('objective-seal'))
    await waitFor(() => expect(sealObjectiveMock).toHaveBeenCalledTimes(2))
    expect(sealObjectiveMock.mock.calls[1][2].idempotencyKey).toBe(
      sealObjectiveMock.mock.calls[0][2].idempotencyKey,
    )

    // 换一段内容就是新的密封意图：不能复用旧键，否则后端会把新定义当成重放。
    fireEvent.change(screen.getByLabelText('要掌握的内容'), { target: { value: '函数定义的另外两点' } })
    fireEvent.click(screen.getByTestId('objective-seal'))
    await waitFor(() => expect(sealObjectiveMock).toHaveBeenCalledTimes(3))
    expect(sealObjectiveMock.mock.calls[2][2].idempotencyKey).not.toBe(
      sealObjectiveMock.mock.calls[0][2].idempotencyKey,
    )
    expect(sealObjectiveMock.mock.calls[2][1].contentText).toBe('函数定义的另外两点')
  })

  it('判据没填完整时不发请求，只报表单原因', async () => {
    renderSection()

    fireEvent.change(screen.getByLabelText('你要做什么'), { target: { value: '回忆并写出' } })
    fireEvent.change(screen.getByLabelText('要掌握的内容'), { target: { value: '函数定义' } })
    fireEvent.click(screen.getByTestId('objective-seal'))

    expect(await screen.findByTestId('objective-seal-error')).toHaveTextContent(
      '请填好你要做什么、要掌握的内容，以及至少一个完整答案。',
    )
    expect(sealObjectiveMock).not.toHaveBeenCalled()
  })

  it('密封被后端拒绝时显示错误码与后端原因，不留版本', async () => {
    sealObjectiveMock.mockRejectedValue(
      new ObjectiveApiError('目标定义不合法：criterion 不合法', 'INVALID_OBJECTIVE', 422),
    )
    const { onObjectiveVersionChange } = renderSection()

    fillSealForm()
    fireEvent.click(screen.getByTestId('objective-seal'))

    const error = await screen.findByTestId('objective-seal-error')
    expect(error).toHaveAttribute('data-objective-error-code', 'INVALID_OBJECTIVE')
    expect(error).toHaveTextContent('目标定义不合法：criterion 不合法')
    expect(onObjectiveVersionChange).not.toHaveBeenCalled()
  })

  it('从 URL 读回已密封版本，并呈现账本的支持与反对各一条', async () => {
    getVersionMock.mockResolvedValue(sealedVersion())
    getEvidenceMock.mockResolvedValue(ledger(['supporting', 'counter']))
    getClaimProfileMock.mockResolvedValue(profile())

    renderSection({ objectiveVersionId: 'ov-1' })

    await waitFor(() => expect(getEvidenceMock).toHaveBeenCalledWith('ov-1'))
    const records = await screen.findAllByTestId('objective-evidence-record')
    expect(records.map((record) => record.getAttribute('data-contribution'))).toEqual([
      'supporting',
      'counter',
    ])
    expect(records[0]).toHaveTextContent('支持')
    expect(records[1]).toHaveTextContent('反对')
    expect(screen.getByTestId('objective-claim-conclusion')).toHaveAttribute(
      'data-objective-claim-conclusion',
      'both',
    )
  })

  it('仪器的判据不可执行时显示 no_executable_instrument 与后端原因，并读回同一覆盖理由', async () => {
    getVersionMock.mockResolvedValue(sealedVersion())
    createInstrumentMock.mockRejectedValue(
      new ObjectiveApiError(
        '该目标版本没有可执行的仪器：unsupported retrieval task scope',
        'no_executable_instrument',
        422,
        'unsupported retrieval task scope',
      ),
    )
    getClaimProfileMock.mockResolvedValue(
      profile({
        supported: false,
        contested: false,
        coverageStatus: 'unknown',
        coverageReasonCodes: ['no_executable_instrument'],
        requiredDimensions: null,
        unobservedDimensions: null,
        relevantUnobserved: null,
        supportingAttemptIds: [],
        counterAttemptIds: [],
      }),
    )

    renderSection({ objectiveVersionId: 'ov-1' })
    await screen.findByTestId('objective-version-id')
    fireEvent.click(screen.getByTestId('objective-instrument-generate'))

    const refusal = await screen.findByTestId('objective-instrument-refusal')
    expect(refusal).toHaveAttribute('data-objective-instrument-code', 'no_executable_instrument')
    expect(refusal).toHaveTextContent('no_executable_instrument')
    expect(refusal).toHaveTextContent('unsupported retrieval task scope')

    await waitFor(() =>
      expect(screen.getByTestId('objective-claim-conclusion')).toHaveAttribute(
        'data-objective-claim-conclusion',
        'no_instrument',
      ),
    )
    expect(screen.getByTestId('objective-claim-conclusion')).toHaveTextContent(
      'no_executable_instrument',
    )
  })

  it('作答提交到既有 questions 端点，成功后重读账本', async () => {
    getVersionMock.mockResolvedValue(sealedVersion())
    createInstrumentMock.mockResolvedValue({
      objectiveVersionId: 'ov-1',
      generated: 1,
      questions: [
        {
          id: 'q-1',
          objectiveVersionId: 'ov-1',
          learningUnitId: null,
          type: 'concept_recall',
          interactionMode: 'text',
          stem: '请回忆并写出「函数定义的三个必要条件」的冻结判据文本。',
          options: [],
          difficulty: 'L1',
        },
      ],
    })
    submitAnswerMock
      .mockRejectedValueOnce(new Error('连接中断'))
      .mockRejectedValueOnce(new Error('连接中断'))
      .mockResolvedValue({
      attemptId: 'attempt-9',
      result: 'correct',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
      evaluation: {},
      explanation: '目标文本来自此 exact ObjectiveVersion 的冻结判据。',
      sourceRefs: [],
    })

    renderSection({ objectiveVersionId: 'ov-1' })
    await screen.findByTestId('objective-version-id')
    fireEvent.click(screen.getByTestId('objective-instrument-generate'))

    const input = await screen.findByTestId('objective-answer-input')
    fireEvent.change(input, { target: { value: FROZEN_TEXT } })
    fireEvent.click(screen.getByTestId('objective-answer-submit'))

    await screen.findByTestId('objective-answer-error')
    fireEvent.click(screen.getByTestId('objective-answer-submit'))
    await waitFor(() => expect(submitAnswerMock).toHaveBeenCalledTimes(2))
    await screen.findByTestId('objective-answer-error')
    const firstRequest = submitAnswerMock.mock.calls[0]
    expect(submitAnswerMock.mock.calls[1]).toEqual(firstRequest)

    const revised = `${FROZEN_TEXT}补充说明。`
    fireEvent.change(input, { target: { value: revised } })
    fireEvent.click(screen.getByTestId('objective-answer-submit'))
    await waitFor(() => expect(submitAnswerMock).toHaveBeenCalledTimes(3))
    expect(firstRequest[0]).toBe('q-1')
    expect(firstRequest[1]).toBe(FROZEN_TEXT)
    expect(submitAnswerMock.mock.calls[2][1]).toBe(revised)
    expect(submitAnswerMock.mock.calls[2][4]).not.toBe(firstRequest[4])
    expect(await screen.findByTestId('objective-answer-receipt')).toHaveAttribute(
      'data-answer-result',
      'correct',
    )
    // 首次读账本 + 作答成功后重读。
    await waitFor(() => expect(getEvidenceMock).toHaveBeenCalledTimes(2))
  })

  it('恢复读取期间不出可提交的密封表单，读回后显示这条线程的版本', async () => {
    let resolveVersion: (value: ObjectiveVersion) => void = () => {}
    getVersionMock.mockImplementation(
      () =>
        new Promise<ObjectiveVersion>((resolve) => {
          resolveVersion = resolve
        }),
    )

    renderSection({ objectiveVersionId: 'ov-saved' })

    // 读的这段时间里用户不能对着「即将被恢复的版本」再密封一份，
    // 否则两份异步响应谁后回来谁赢。
    await screen.findByTestId('objective-loading')
    expect(screen.queryByTestId('objective-seal')).not.toBeInTheDocument()

    resolveVersion(sealedVersion({ id: 'ov-saved' }))
    await screen.findByTestId('objective-version-id')
    expect(screen.getByTestId('thread-objective-section')).toHaveAttribute(
      'data-objective-version-id',
      'ov-saved',
    )
  })

  it('密封后读账本期间换目标，晚到的密封续体不再把版本写回 URL', async () => {
    sealObjectiveMock.mockResolvedValue(sealed())
    let resolveLedger: (value: ObjectiveEvidenceLedger) => void = () => {}
    getEvidenceMock.mockImplementationOnce(
      () =>
        new Promise<ObjectiveEvidenceLedger>((resolve) => {
          resolveLedger = resolve
        }),
    )
    const { onObjectiveVersionChange } = renderSection()

    fillSealForm()
    fireEvent.click(screen.getByTestId('objective-seal'))

    // 版本已显示（用户看得见刚密封的那份），但账本还在读。
    fireEvent.click(await screen.findByTestId('objective-replace'))
    expect(onObjectiveVersionChange).toHaveBeenLastCalledWith(null)

    resolveLedger(ledger([]))
    await waitFor(() => expect(getClaimProfileMock).toHaveBeenCalled())
    // 用户已经换了目标：晚到的续体不能把刚清掉的版本重新写回 URL。
    expect(onObjectiveVersionChange).toHaveBeenLastCalledWith(null)
    expect(screen.getByTestId('objective-seal')).toBeInTheDocument()
  })

  it('把同一条判据从第 2 行移到第 1 行会换幂等键，不因元素 ID 变化撞成冲突', async () => {
    sealObjectiveMock
      .mockRejectedValueOnce(new Error('连接中断'))
      .mockResolvedValue(sealed())
    renderSection()

    fireEvent.change(screen.getByLabelText('你要做什么'), { target: { value: '回忆并写出' } })
    fireEvent.change(screen.getByLabelText('要掌握的内容'), {
      target: { value: '函数定义的三个必要条件' },
    })
    // 第 1 行空、第 2 行写判据：请求里它的元素 ID 是 r2。
    fireEvent.click(screen.getByTestId('objective-add-criterion'))
    fireEvent.change(screen.getByLabelText('完整答案 2'), { target: { value: FROZEN_TEXT } })
    fireEvent.click(screen.getByTestId('objective-seal'))
    await screen.findByTestId('objective-seal-error')
    expect(sealObjectiveMock.mock.calls[0][1].criterion.requiredElements).toEqual([
      { id: 'r2', acceptedTexts: [FROZEN_TEXT] },
    ])

    // 删掉空行，同一条判据挪到第 1 行：文本没变，元素 ID 变成 r1，就是新请求。
    fireEvent.click(screen.getByLabelText('删除答案 1'))
    fireEvent.click(screen.getByTestId('objective-seal'))
    await waitFor(() => expect(sealObjectiveMock).toHaveBeenCalledTimes(2))
    expect(sealObjectiveMock.mock.calls[1][1].criterion.requiredElements).toEqual([
      { id: 'r1', acceptedTexts: [FROZEN_TEXT] },
    ])
    expect(sealObjectiveMock.mock.calls[1][2].idempotencyKey).not.toBe(
      sealObjectiveMock.mock.calls[0][2].idempotencyKey,
    )
  })

  it('页面把新版本 ID 写回 prop 时，不会重置刚生成的仪器', async () => {
    sealObjectiveMock.mockResolvedValue(sealed())
    createInstrumentMock.mockResolvedValue({
      objectiveVersionId: 'ov-1',
      generated: 1,
      questions: [
        {
          id: 'q-1',
          objectiveVersionId: 'ov-1',
          learningUnitId: null,
          type: 'concept_recall',
          interactionMode: 'text',
          stem: '请回忆并写出「函数定义的三个必要条件」的冻结判据文本。',
          options: [],
          difficulty: 'L1',
        },
      ],
    })

    render(<Harness />)
    fillSealForm()
    fireEvent.click(screen.getByTestId('objective-seal'))

    // 密封成功 → prop 变化（URL 回写）→ 生成仪器 → 输入框必须在。
    await screen.findByTestId('objective-version-id')
    fireEvent.click(screen.getByTestId('objective-instrument-generate'))
    expect(await screen.findByTestId('objective-answer-input')).toBeInTheDocument()
    // 刚密封的版本已经在本组件里读过，不该因为 URL 回写再读一次。
    expect(getVersionMock).not.toHaveBeenCalled()
  })
})
