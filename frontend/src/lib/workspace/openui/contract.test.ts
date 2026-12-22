import { describe, expect, it } from 'vitest'

import { decodeOpenUIArtifact, OPENUI_ARTIFACT_SCHEMA_VERSION } from './artifact'
import { OPENUI_BIND_SLIDER_PROP, OPENUI_CATALOG_VERSION } from './catalog'
import {
  applyContractParameter,
  contractTrace,
  decodeLearningUIContract,
  evaluateContractConditions,
  LEARNING_UI_CONTRACT_VERSION,
  LEARNING_UI_RUNTIME_VERSION,
  MAX_CONTRACT_BINDINGS,
  MAX_CONTRACT_CONDITIONS,
  MAX_CONTRACT_LOCAL_PARAMETERS,
  contractParameterValues,
  readContractBinding,
  readContractBindings,
  restoreContractState,
  type LearningUIContract,
} from './contract'
import { boundSliderReading, createOpenUIState } from './state'
import { plotGeometry } from './visuals'

function artifactInput(
  options: {
    revision?: number
    plotBind?: string
    sliderAMin?: number
    sliderAMax?: number
    sliderAValue?: number
  } = {},
) {
  const {
    revision = 3,
    plotBind = 'slider-a',
    sliderAMin = -2,
    sliderAMax = 2,
    sliderAValue = 1,
  } = options
  return {
    artifactId: 'art_1',
    rendererKind: 'openui',
    schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
    catalogVersion: OPENUI_CATALOG_VERSION,
    raw: '{}',
    revision,
    title: '参数探索',
    document: {
      components: [
        {
          id: 'slider-a',
          component: 'slider',
          props: { label: 'a', min: sliderAMin, max: sliderAMax, step: 0.1, value: sliderAValue },
        },
        {
          id: 'slider-h',
          component: 'slider',
          props: { label: 'h', min: -4, max: 4, step: 0.1, value: 0 },
        },
        {
          id: 'slider-k',
          component: 'slider',
          props: { label: 'k', min: -4, max: 4, step: 0.1, value: 0 },
        },
        {
          id: 'curve',
          component: 'plot',
          props: {
            title: '曲线',
            xMin: -2,
            xMax: 2,
            yMin: -2,
            yMax: 6,
            points: [
              { x: -2, y: 5 },
              { x: 0, y: 1 },
              { x: 2, y: 5 },
            ],
            bindSliderId: plotBind,
          },
        },
        {
          id: 'roots',
          component: 'plot',
          props: {
            title: '两根',
            xMin: -2,
            xMax: 2,
            yMin: -2,
            yMax: 2,
            points: [
              { x: -1, y: 0 },
              { x: 1, y: 0 },
            ],
            bindSliderId: plotBind,
          },
        },
        { id: 'answer', component: 'shortAnswer', props: { prompt: '曲线怎么变？', maxLength: 200 } },
      ],
    },
  }
}

function makeArtifact(options: Parameters<typeof artifactInput>[0] = {}) {
  const decoded = decodeOpenUIArtifact(artifactInput(options))
  if (decoded.status !== 'ok') throw new Error(`fixture invalid: ${decoded.status}`)
  return decoded.artifact
}

function contractInput(overrides: Record<string, unknown> = {}) {
  return {
    contractVersion: LEARNING_UI_CONTRACT_VERSION,
    capabilityId: 'explainer.param_quadratic',
    activity: { activityId: 'act_1', activityKind: 'practice', objectiveId: 'obj_1' },
    localState: [
      { componentId: 'slider-a', parameterId: 'a', minimum: -2, maximum: 2, value: 1, step: 0.1 },
      { componentId: 'slider-h', parameterId: 'h', minimum: -4, maximum: 4, value: 0, step: 0.1 },
      { componentId: 'slider-k', parameterId: 'k', minimum: -4, maximum: 4, value: 0, step: 0.1 },
    ],
    bindings: [
      {
        sourceComponentId: 'slider-a',
        targetComponentId: 'curve',
        targetSchemaRef: 'openui:catalog_v2:plot',
        bindProp: OPENUI_BIND_SLIDER_PROP,
      },
    ],
    derivations: [{ derivationId: 'quadratic.readings', componentId: 'curve' }],
    conditions: [],
    computation: {
      family: 'quadratic',
      computeOwner: 'app.services.explainer_param_demo',
      entryPoint: 'quadratic_readings',
    },
    learnerAction: {
      action: 'submit-answer',
      componentId: 'answer',
      componentSchemaRef: 'openui:catalog_v2:shortAnswer',
      submissionOwner: 'app.services.artifact_service',
      submissionEntry: 'submit_artifact_answer',
    },
    revision: { artifactId: 'art_1', revision: 3 },
    fallback: {
      capabilityIds: ['explainer.generic_relation', 'openui.plot'],
      textCapabilityId: 'text.markdown',
    },
    ...overrides,
  }
}

function makeContract(overrides: Record<string, unknown> = {}): LearningUIContract {
  const decoded = decodeLearningUIContract(contractInput(overrides))
  if (decoded.status !== 'ok') throw new Error(`fixture invalid: ${decoded.issue}`)
  return decoded.contract
}

describe('契约解码', () => {
  it('完整文档解码成契约，字段与后端个别名一致', () => {
    const decoded = decodeLearningUIContract(contractInput())

    expect(decoded.status).toBe('ok')
    if (decoded.status !== 'ok') return
    expect(decoded.contract.contractVersion).toBe(LEARNING_UI_CONTRACT_VERSION)
    expect(decoded.contract.capabilityId).toBe('explainer.param_quadratic')
    expect(decoded.contract.activity.objectiveId).toBe('obj_1')
    expect(decoded.contract.localState.map((entry) => entry.parameterId)).toEqual(['a', 'h', 'k'])
    expect(decoded.contract.bindings.map((entry) => entry.targetComponentId)).toEqual(['curve'])
    expect(decoded.contract.bindings[0].bindProp).toBe(OPENUI_BIND_SLIDER_PROP)
    expect(decoded.contract.bindings[0].targetSchemaRef).toBe('openui:catalog_v2:plot')
    expect(decoded.contract.derivations).toEqual([
      { derivationId: 'quadratic.readings', componentId: 'curve' },
    ])
    expect(decoded.contract.conditions).toEqual([])
    expect(decoded.contract.computation.computeOwner).toBe('app.services.explainer_param_demo')
    expect(decoded.contract.learnerAction.componentSchemaRef).toBe(
      'openui:catalog_v2:shortAnswer',
    )
    expect(decoded.contract.learnerAction.submissionEntry).toBe('submit_artifact_answer')
    expect(decoded.contract.revision).toEqual({ artifactId: 'art_1', revision: 3 })
    expect(decoded.contract.fallback.capabilityIds).toEqual([
      'explainer.generic_relation',
      'openui.plot',
    ])
    expect(decoded.contract.fallback.textCapabilityId).toBe('text.markdown')
  })

  it('坏文档只报 issue，不抛错', () => {
    const cases: [unknown, string][] = [
      [null, 'not-an-object'],
      [{ ...contractInput(), contractVersion: 'learning_ui_contract_v2' }, 'unsupported-version'],
      [{ ...contractInput(), capabilityId: '' }, 'invalid-capability'],
      [{ ...contractInput(), localState: [] }, 'invalid-local-state'],
      [
        {
          ...contractInput(),
          localState: [
            { componentId: 'slider-a', parameterId: 'a', minimum: 2, maximum: -2, value: 0, step: 0.1 },
          ],
        },
        'invalid-local-state',
      ],
      [
        {
          ...contractInput(),
          bindings: [
            { sourceComponentId: 'x', targetComponentId: 'y', targetSchemaRef: 'openui:catalog_v2:plot', bindProp: 'bindSlider' },
          ],
        },
        'invalid-bindings',
      ],
      [{ ...contractInput(), bindings: [] }, 'invalid-bindings'],
      [
        {
          ...contractInput(),
          bindings: Array.from({ length: MAX_CONTRACT_BINDINGS + 1 }, (_, index) => ({
            sourceComponentId: 'slider-a',
            targetComponentId: `display-${index}`,
            targetSchemaRef: 'openui:catalog_v2:plot',
            bindProp: OPENUI_BIND_SLIDER_PROP,
          })),
        },
        'invalid-bindings',
      ],
      [
        {
          ...contractInput(),
          derivations: [{ derivationId: 'quadratic.readings', componentId: '' }],
        },
        'invalid-derivations',
      ],
      [
        {
          ...contractInput(),
          conditions: Array.from({ length: MAX_CONTRACT_CONDITIONS + 1 }, () => ({
            componentId: 'answer',
            effect: 'disable',
            parameterId: 'a',
            comparison: 'eq',
            operand: 0,
          })),
        },
        'invalid-conditions',
      ],
      [
        {
          ...contractInput(),
          conditions: [
            { componentId: 'answer', effect: 'call', parameterId: 'a', comparison: 'eq', operand: 0 },
          ],
        },
        'invalid-conditions',
      ],
      [
        {
          ...contractInput(),
          conditions: [
            { componentId: 'answer', effect: 'disable', parameterId: 'a', comparison: 'a > 0', operand: 0 },
          ],
        },
        'invalid-conditions',
      ],
      [
        {
          ...contractInput(),
          conditions: [
            { componentId: 'curve', effect: 'disable', parameterId: 'a', comparison: 'eq', operand: 0 },
          ],
        },
        'invalid-conditions',
      ],
      [
        {
          ...contractInput(),
          conditions: [
            { componentId: 'ghost', effect: 'reveal', parameterId: 'a', comparison: 'eq', operand: 0 },
          ],
        },
        'invalid-conditions',
      ],
      [
        {
          ...contractInput(),
          localState: Array.from({ length: MAX_CONTRACT_LOCAL_PARAMETERS + 1 }, (_, index) => ({
            componentId: `slider-${index}`,
            parameterId: `p${index}`,
            minimum: -1,
            maximum: 1,
            value: 0,
            step: 0.1,
          })),
        },
        'invalid-local-state',
      ],
      [{ ...contractInput(), computation: { family: 'cubic' } }, 'invalid-computation'],
      [
        {
          ...contractInput(),
          learnerAction: {
            action: 'submit-answer',
            componentId: 'answer',
            componentSchemaRef: '',
            submissionOwner: 'app.services.artifact_service',
            submissionEntry: 'submit_artifact_answer',
          },
        },
        'invalid-learner-action',
      ],
      [{ ...contractInput(), revision: { artifactId: 'art_1', revision: 1.5 } }, 'invalid-revision'],
      [
        { ...contractInput(), fallback: { capabilityIds: [], textCapabilityId: 'text.markdown' } },
        'invalid-fallback',
      ],
    ]

    for (const [input, issue] of cases) {
      const decoded = decodeLearningUIContract(input)
      expect(decoded.status).toBe('invalid')
      if (decoded.status !== 'invalid') continue
      expect(decoded.issue).toBe(issue)
    }
  })
})

describe('单一 slider → plot 闭环', () => {
  it('拖动只改本地状态并让联动值跟着变，图形标记随之移动', () => {
    const artifact = makeArtifact()
    const contract = makeContract()
    const before = createOpenUIState(artifact)

    const initial = readContractBinding(contract, artifact, before)
    expect(initial.status).toBe('ok')
    if (initial.status !== 'ok') return
    expect(initial.parameter.parameterId).toBe('a')
    expect(initial.slider.value).toBe(1)

    const applied = applyContractParameter(contract, artifact, before, {
      parameterId: 'a',
      value: 0.5,
    })
    expect(applied.status).toBe('applied')
    if (applied.status !== 'applied') return
    expect(applied.result.ignored).toBe(false)
    expect(applied.result.submitted).toBeNull()
    expect(applied.result.state.sliderValues['slider-a']).toBe(0.5)
    expect(applied.result.state.submissions).toEqual({})

    const after = readContractBinding(contract, artifact, applied.result.state)
    expect(after.status).toBe('ok')
    if (after.status !== 'ok') return
    expect(after.slider.value).toBe(0.5)

    const geometry = (markerValue: number | null) =>
      plotGeometry({
        xMin: -2,
        xMax: 2,
        yMin: -2,
        yMax: 6,
        points: [
          { x: -2, y: 5 },
          { x: 0, y: 1 },
          { x: 2, y: 5 },
        ],
        markerValue,
      })
    expect(geometry(initial.slider.value).markerX).not.toBe(
      geometry(after.slider.value).markerX,
    )
  })

  it('契约没声明的参数被拒绝，状态不变', () => {
    const artifact = makeArtifact()
    const contract = makeContract()
    const state = createOpenUIState(artifact)

    const rejected = applyContractParameter(contract, artifact, state, {
      parameterId: 'b',
      value: 1,
    })
    expect(rejected).toEqual({ status: 'rejected', reason: 'unknown-parameter' })

    const outOfRange = applyContractParameter(contract, artifact, state, {
      parameterId: 'a',
      value: 99,
    })
    expect(outOfRange.status).toBe('applied')
    if (outOfRange.status !== 'applied') return
    expect(outOfRange.result.state.sliderValues['slider-a']).toBe(2)
  })

  it('过期契约的拖动被忽略，不会把旧值写进新内容', () => {
    const revised = makeArtifact({ revision: 4 })
    const contract = makeContract()
    const state = createOpenUIState(revised)

    const stale = applyContractParameter(contract, revised, state, {
      parameterId: 'a',
      value: 0.5,
    })
    expect(stale.status).toBe('applied')
    if (stale.status !== 'applied') return
    expect(stale.result.ignored).toBe(true)
    expect(stale.result.ignoredReason).toBe('stale-revision')
    expect(stale.result.state.sliderValues).toEqual({})
  })

  it('契约与卡片的联动目标不一致时不联动', () => {
    const artifact = makeArtifact({ plotBind: 'slider-h' })
    const contract = makeContract()
    const state = createOpenUIState(artifact)

    expect(readContractBinding(contract, artifact, state)).toEqual({
      status: 'invalid',
      reason: 'binding-mismatch',
    })
  })

  it('契约范围与卡片里的 slider 范围不一致时不联动', () => {
    const artifact = makeArtifact({ sliderAMin: -1, sliderAMax: 1 })
    const contract = makeContract()
    const state = createOpenUIState(artifact)

    expect(readContractBinding(contract, artifact, state)).toEqual({
      status: 'invalid',
      reason: 'parameter-range-mismatch',
    })
  })

  it('联动目标不存在时退化为不联动', () => {
    const artifact = makeArtifact()
    const contract = makeContract({
      bindings: [
        {
          sourceComponentId: 'slider-a',
          targetComponentId: 'curve-gone',
          targetSchemaRef: 'openui:catalog_v2:plot',
          bindProp: OPENUI_BIND_SLIDER_PROP,
        },
      ],
    })
    const state = createOpenUIState(artifact)

    expect(readContractBinding(contract, artifact, state)).toEqual({
      status: 'invalid',
      reason: 'binding-target-missing',
    })
  })
})

describe('artifact revision 失效与恢复', () => {
  it('同一 revision 恢复拖动值', () => {
    const artifact = makeArtifact()
    const contract = makeContract()
    const applied = applyContractParameter(contract, artifact, createOpenUIState(artifact), {
      parameterId: 'a',
      value: 0.5,
    })
    expect(applied.status).toBe('applied')
    if (applied.status !== 'applied') return

    const restored = restoreContractState(contract, artifact, applied.result.state)
    expect(restored.invalidation).toBeNull()
    expect(restored.contractCurrent).toBe(true)
    expect(restored.state.sliderValues['slider-a']).toBe(0.5)
  })

  it('revision 变化时旧本地状态失效，契约也不再成立', () => {
    const previous = makeArtifact()
    const contract = makeContract()
    const applied = applyContractParameter(contract, previous, createOpenUIState(previous), {
      parameterId: 'a',
      value: 0.5,
    })
    expect(applied.status).toBe('applied')
    if (applied.status !== 'applied') return

    const revised = makeArtifact({ revision: 4 })
    const restored = restoreContractState(contract, revised, applied.result.state)
    expect(restored.invalidation).toBe('revision-mismatch')
    expect(restored.contractCurrent).toBe(false)
    expect(restored.state.sliderValues).toEqual({})
    expect(restored.state.revision).toBe(4)
  })

  it('换了 artifact 时旧状态同样失效', () => {
    const artifact = makeArtifact()
    const contract = makeContract({ revision: { artifactId: 'art_2', revision: 3 } })
    const state = createOpenUIState(artifact)

    expect(readContractBinding(contract, artifact, state)).toEqual({
      status: 'invalid',
      reason: 'contract-revision-mismatch',
    })
    const restored = restoreContractState(contract, artifact, state)
    expect(restored.contractCurrent).toBe(false)
  })
})

function twoPlots() {
  return [
    {
      sourceComponentId: 'slider-a',
      targetComponentId: 'curve',
      targetSchemaRef: 'openui:catalog_v2:plot',
      bindProp: OPENUI_BIND_SLIDER_PROP,
    },
    {
      sourceComponentId: 'slider-a',
      targetComponentId: 'roots',
      targetSchemaRef: 'openui:catalog_v2:plot',
      bindProp: OPENUI_BIND_SLIDER_PROP,
    },
  ]
}

function gateAnswerWhenComparison(comparison: string, operand: number, effect = 'disable') {
  return [
    {
      componentId: 'answer',
      effect,
      parameterId: 'a',
      comparison,
      operand,
    },
  ]
}

function sliderState(parameterId: string, value: number) {
  const artifact = makeArtifact()
  const contract = makeContract()
  const applied = applyContractParameter(contract, artifact, createOpenUIState(artifact), {
    parameterId,
    value,
  })
  if (applied.status !== 'applied') throw new Error('fixture drag rejected')
  return { artifact, contract, state: applied.result.state }
}

describe('多绑定：同一活动更新多个已有组件', () => {
  it('两条联动各自读值，拖动一个参数两条都动', () => {
    const artifact = makeArtifact()
    const contract = makeContract({ bindings: twoPlots() })
    const before = createOpenUIState(artifact)

    const initial = readContractBindings(contract, artifact, before)
    expect(initial.map((entry) => entry.reading.status)).toEqual(['ok', 'ok'])
    expect(initial.map((entry) => entry.binding.targetComponentId)).toEqual(['curve', 'roots'])

    const dragged = sliderState('a', 0.25)
    const after = readContractBindings(contract, artifact, dragged.state)
    expect(after.map((entry) => entry.reading.status)).toEqual(['ok', 'ok'])
    for (const { reading } of after) {
      if (reading.status !== 'ok') throw new Error('unexpected reading')
      expect(reading.slider.value).toBe(0.25)
    }
  })

  it('一条联动目标缺失只让那一条退化，另一条照常', () => {
    const artifact = makeArtifact()
    const contract = makeContract({
      bindings: [
        twoPlots()[0],
        { ...twoPlots()[1], targetComponentId: 'roots-gone' },
      ],
    })

    const readings = readContractBindings(contract, artifact, createOpenUIState(artifact))
    expect(readings[0].reading.status).toBe('ok')
    expect(readings[1].reading).toEqual({
      status: 'invalid',
      reason: 'binding-target-missing',
    })
  })

  it('重复驱动同一展示组件、或超过上限的绑定被拒绝', () => {
    const shared = twoPlots()[0]
    const duplicate = decodeLearningUIContract(
      contractInput({ bindings: [shared, { ...shared, sourceComponentId: 'slider-h' }] }),
    )
    expect(duplicate.status).toBe('invalid')
    if (duplicate.status !== 'invalid') return
    expect(duplicate.issue).toBe('invalid-bindings')
  })
})

describe('条件显示与条件禁用', () => {
  it('禁用由 local state 纯函数决定：同一份契约，拖到 0 就禁用', () => {
    const contract = makeContract({ conditions: gateAnswerWhenComparison('eq', 0) })
    const artifact = makeArtifact()

    const initial = evaluateContractConditions(contract, artifact, createOpenUIState(artifact))
    expect(initial.disabled).toEqual([])

    const atZero = sliderState('a', 0)
    expect(evaluateContractConditions(contract, makeArtifact(), atZero.state).disabled).toEqual(['answer'])

    const away = sliderState('a', 1.5)
    expect(evaluateContractConditions(contract, makeArtifact(), away.state).disabled).toEqual([])
  })

  it('条件显示：谓词不成立时隐藏目标组件', () => {
    const contract = makeContract({
      conditions: [
        {
          componentId: 'curve',
          effect: 'reveal',
          parameterId: 'h',
          comparison: 'gte',
          operand: 0,
        },
      ],
    })
    const below = sliderState('h', -1)
    expect(evaluateContractConditions(contract, makeArtifact(), below.state).hidden).toEqual(['curve'])

    const atZero = sliderState('h', 0)
    expect(evaluateContractConditions(contract, makeArtifact(), atZero.state).hidden).toEqual([])
  })

  it('谓词读到契约没声明的参数时判为未决，不猜', () => {
    const contract = makeContract({
      conditions: gateAnswerWhenComparison('eq', 0).map((rule) => ({
        ...rule,
        parameterId: 'b',
      })),
    })
    const feedback = evaluateContractConditions(contract, makeArtifact(), createOpenUIState(makeArtifact()))
    expect(feedback.undetermined).toEqual(['answer'])
    expect(feedback.disabled).toEqual([])
  })

  it('没有条件声明时什么都不隐藏、不禁用', () => {
    const contract = makeContract()
    const feedback = evaluateContractConditions(contract, makeArtifact(), createOpenUIState(makeArtifact()))
    expect(feedback).toEqual({ hidden: [], disabled: [], undetermined: [] })
  })
})

describe('运行时 trace 与受控恢复', () => {
  it('trace 带两个 revision、当前性与登记过的失败原因', () => {
    const artifact = makeArtifact()
    const contract = makeContract()
    const state = createOpenUIState(artifact)

    expect(contractTrace(contract, artifact, state)).toEqual({
      traceVersion: LEARNING_UI_RUNTIME_VERSION,
      activityId: 'act_1',
      artifactId: 'art_1',
      contractRevision: 3,
      stateRevision: 3,
      fault: null,
    })
    expect(contractTrace(contract, artifact, state, 'binding-target-missing').fault).toBe(
      'binding-target-missing',
    )

    const revised = makeArtifact({ revision: 4 })
    const stale = contractTrace(contract, revised, state, 'contract-revision-mismatch')
    expect(stale.stateRevision).toBeNull()
    expect(stale.contractRevision).toBe(3)
  })

  it('恢复只交出契约声明过的参数，契约外的组件不会混进来', () => {
    const artifact = makeArtifact()
    const contract = makeContract()
    const applied = applyContractParameter(contract, artifact, createOpenUIState(artifact), {
      parameterId: 'a',
      value: 0.5,
    })
    if (applied.status !== 'applied') throw new Error('fixture drag rejected')

    const snapshot = {
      interactive: {
        ...applied.result.state,
        sliderValues: { ...applied.result.state.sliderValues, 'slider-extra': 9 },
      },
    }
    const restored = restoreContractState(contract, artifact, snapshot)
    expect(restored.invalidation).toBeNull()
    expect(restored.parameters).toEqual({ a: 0.5, h: 0, k: 0 })
    expect(restored.parameters['slider-extra']).toBeUndefined()
  })

  it('revision 变了时恢复回落契约初值，条件照常可判', () => {
    const contract = makeContract({ conditions: gateAnswerWhenComparison('eq', 1) })
    const revised = makeArtifact({ revision: 4 })
    const restored = restoreContractState(contract, revised, {
      interactive: { artifactId: 'art_1', revision: 3, sliderValues: { 'slider-a': 0 } },
    })

    expect(restored.invalidation).toBe('revision-mismatch')
    expect(restored.contractCurrent).toBe(false)
    expect(restored.parameters).toEqual({ a: 1, h: 0, k: 0 })
    expect(evaluateContractConditions(contract, revised, restored.state).disabled).toEqual(['answer'])
  })
})

describe('条件的作用面与值来源', () => {
  it('disable 只能落在接收作答的组件上，reveal 只能指向契约声明过的组件', () => {
    const answerGate = makeContract({
      conditions: [
        { componentId: 'answer', effect: 'disable', parameterId: 'a', comparison: 'eq', operand: 0 },
      ],
    })
    expect(answerGate.conditions).toHaveLength(1)

    // reveal 指向被绑定的展示组件是合法的（它是契约声明过的组件）。
    const revealCurve = makeContract({
      conditions: [
        { componentId: 'curve', effect: 'reveal', parameterId: 'a', comparison: 'eq', operand: 0 },
      ],
    })
    expect(revealCurve.conditions).toHaveLength(1)

    for (const conditions of [
      [{ componentId: 'curve', effect: 'disable', parameterId: 'a', comparison: 'eq', operand: 0 }],
      [{ componentId: 'ghost', effect: 'reveal', parameterId: 'a', comparison: 'eq', operand: 0 }],
      // 答案组件不能被整体隐藏：学习者会因此无法提交。
      [{ componentId: 'answer', effect: 'reveal', parameterId: 'a', comparison: 'eq', operand: 0 }],
    ]) {
      const decoded = decodeLearningUIContract(contractInput({ conditions }))
      expect(decoded.status).toBe('invalid')
      if (decoded.status !== 'invalid') continue
      expect(decoded.issue).toBe('invalid-conditions')
    }
  })

  it('卡片 value 与契约 value 不一致时，条件按卡片（渲染可见的那个值）判定', () => {
    // 卡片上是 0，契约初值写的是 1：旋钮在 0，条件就不能按 1 判定。
    const artifact = makeArtifact({ sliderAValue: 0 })
    const contract = makeContract({
      localState: [
        { componentId: 'slider-a', parameterId: 'a', minimum: -2, maximum: 2, value: 1, step: 0.1 },
        { componentId: 'slider-h', parameterId: 'h', minimum: -4, maximum: 4, value: 0, step: 0.1 },
        { componentId: 'slider-k', parameterId: 'k', minimum: -4, maximum: 4, value: 0, step: 0.1 },
      ],
      conditions: [
        { componentId: 'curve', effect: 'reveal', parameterId: 'a', comparison: 'gte', operand: 1 },
      ],
    })
    const state = createOpenUIState(artifact)

    const curve = artifact.document.nodes.find((node) => node.id === 'curve')
    if (!curve) throw new Error('fixture missing curve')
    // 渲染读到的值与条件读到的值是同一个。
    expect(boundSliderReading(curve, state, artifact.document.nodes)?.value).toBe(0)
    expect(contractParameterValues(contract, artifact, state).a).toBe(0)
    expect(evaluateContractConditions(contract, artifact, state).hidden).toEqual(['curve'])

    const dragged = sliderState('a', 1.5)
    expect(contractParameterValues(contract, artifact, dragged.state).a).toBe(1.5)
    expect(evaluateContractConditions(contract, artifact, dragged.state).hidden).toEqual([])
  })

  it('卡片里没有该滑杆时条件判为未决，不拿契约初值顶替', () => {
    const artifact = makeArtifact()
    const contract = makeContract({
      localState: [
        { componentId: 'slider-gone', parameterId: 'a', minimum: -2, maximum: 2, value: 1, step: 0.1 },
        { componentId: 'slider-h', parameterId: 'h', minimum: -4, maximum: 4, value: 0, step: 0.1 },
        { componentId: 'slider-k', parameterId: 'k', minimum: -4, maximum: 4, value: 0, step: 0.1 },
      ],
      conditions: [
        { componentId: 'answer', effect: 'disable', parameterId: 'a', comparison: 'gte', operand: 1 },
      ],
    })
    const state = createOpenUIState(artifact)

    expect(contractParameterValues(contract, artifact, state)).toEqual({ h: 0, k: 0 })
    expect(evaluateContractConditions(contract, artifact, state)).toEqual({
      hidden: [],
      disabled: [],
      undetermined: ['answer'],
    })
  })
})
