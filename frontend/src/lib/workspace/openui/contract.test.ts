import { describe, expect, it } from 'vitest'

import { decodeOpenUIArtifact, OPENUI_ARTIFACT_SCHEMA_VERSION } from './artifact'
import { OPENUI_BIND_SLIDER_PROP, OPENUI_CATALOG_VERSION } from './catalog'
import {
  applyContractParameter,
  decodeLearningUIContract,
  LEARNING_UI_CONTRACT_VERSION,
  readContractBinding,
  restoreContractState,
  type LearningUIContract,
} from './contract'
import { createOpenUIState } from './state'
import { plotGeometry } from './visuals'

function artifactInput(
  options: {
    revision?: number
    plotBind?: string
    sliderAMin?: number
    sliderAMax?: number
  } = {},
) {
  const { revision = 3, plotBind = 'slider-a', sliderAMin = -2, sliderAMax = 2 } = options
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
          props: { label: 'a', min: sliderAMin, max: sliderAMax, step: 0.1, value: 1 },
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
    binding: {
      sourceComponentId: 'slider-a',
      targetComponentId: 'curve',
      bindProp: OPENUI_BIND_SLIDER_PROP,
    },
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
    expect(decoded.contract.binding.bindProp).toBe(OPENUI_BIND_SLIDER_PROP)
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
        { ...contractInput(), binding: { sourceComponentId: 'x', targetComponentId: 'y', bindProp: 'bindSlider' } },
        'invalid-binding',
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
      binding: {
        sourceComponentId: 'slider-a',
        targetComponentId: 'curve-gone',
        bindProp: OPENUI_BIND_SLIDER_PROP,
      },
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
