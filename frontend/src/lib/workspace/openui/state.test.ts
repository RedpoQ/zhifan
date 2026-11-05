import { describe, expect, it } from 'vitest'

import { decodeOpenUIArtifact, OPENUI_ARTIFACT_SCHEMA_VERSION } from './artifact'
import { OPENUI_CATALOG_VERSION } from './catalog'
import {
  applyOpenUIInteraction,
  createOpenUIState,
  isStateCurrent,
  restoreOpenUIState,
  type OpenUIInteractiveState,
} from './state'

const NOW = () => '2026-11-05T12:00:00.000Z'

function artifactInput(revision = 3) {
  return {
    artifactId: 'art_1',
    rendererKind: 'openui',
    schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
    catalogVersion: OPENUI_CATALOG_VERSION,
    raw: '{}',
    revision,
    document: {
      components: [
        { id: 'intro', component: 'markdown', props: { text: '正文' } },
        { id: 'hint', component: 'hint', props: { summary: '提示', body: '再看一眼' } },
        {
          id: 'slider',
          component: 'slider',
          props: { label: '参数', min: 0, max: 10, step: 0.5, examples: [{ label: '中点', value: 5 }] },
        },
        { id: 'short', component: 'shortAnswer', props: { prompt: '解释', maxLength: 20 } },
        { id: 'choice', component: 'choice', props: { prompt: '选', options: ['A', 'B'] } },
      ],
    },
  }
}

function makeArtifact(revision = 3) {
  const decoded = decodeOpenUIArtifact(artifactInput(revision))
  if (decoded.status !== 'ok') throw new Error(`fixture invalid: ${decoded.status}`)
  return decoded.artifact
}

function toggleHint(state: OpenUIInteractiveState, artifact = makeArtifact()) {
  return applyOpenUIInteraction(
    state,
    { type: 'toggle-hint', componentId: 'hint' },
    artifact,
    NOW,
  )
}

describe('初始状态', () => {
  it('绑定 artifactId 与 revision，所有交互为空', () => {
    const artifact = makeArtifact()
    const state = createOpenUIState(artifact)

    expect(state.artifactId).toBe('art_1')
    expect(state.revision).toBe(3)
    expect(state.hintsOpen).toEqual({})
    expect(state.submissions).toEqual({})
    expect(isStateCurrent(state, artifact)).toBe(true)
  })
})

describe('本地交互', () => {
  it('展开/收起提示', () => {
    const artifact = makeArtifact()
    const opened = toggleHint(createOpenUIState(artifact), artifact)
    expect(opened.submitted).toBeNull()
    expect(opened.state.hintsOpen.hint).toBe(true)

    const closed = toggleHint(opened.state, artifact)
    expect(closed.state.hintsOpen.hint).toBe(false)
  })

  it('拖动参数会 clamp 到范围内', () => {
    const artifact = makeArtifact()
    const result = applyOpenUIInteraction(
      createOpenUIState(artifact),
      { type: 'set-slider', componentId: 'slider', value: 99 },
      artifact,
      NOW,
    )

    expect(result.state.sliderValues.slider).toBe(10)
    expect(result.submitted).toBeNull()
  })

  it('切换示例同时更新值与选中示例', () => {
    const artifact = makeArtifact()
    const result = applyOpenUIInteraction(
      createOpenUIState(artifact),
      { type: 'select-example', componentId: 'slider', index: 0 },
      artifact,
      NOW,
    )

    expect(result.state.sliderValues.slider).toBe(5)
    expect(result.state.selectedExamples.slider).toBe(0)
  })

  it('动作与组件类型不匹配、或目标不存在时被忽略', () => {
    const artifact = makeArtifact()
    const base = createOpenUIState(artifact)

    const wrongKind = applyOpenUIInteraction(
      base,
      { type: 'toggle-hint', componentId: 'slider' },
      artifact,
      NOW,
    )
    expect(wrongKind.ignored).toBe(true)
    expect(wrongKind.state).toBe(base)

    const unknown = applyOpenUIInteraction(
      base,
      { type: 'set-draft', componentId: 'missing', text: 'x' },
      artifact,
      NOW,
    )
    expect(unknown.ignored).toBe(true)
    expect(unknown.state).toBe(base)
  })

  it('草稿超过 maxLength 或选项越界时被忽略', () => {
    const artifact = makeArtifact()
    const base = createOpenUIState(artifact)

    expect(
      applyOpenUIInteraction(base, { type: 'set-draft', componentId: 'short', text: 'x'.repeat(21) }, artifact, NOW)
        .ignored,
    ).toBe(true)
    expect(
      applyOpenUIInteraction(base, { type: 'select-option', componentId: 'choice', optionIndex: 5 }, artifact, NOW)
        .ignored,
    ).toBe(true)

    const typed = applyOpenUIInteraction(
      base,
      { type: 'set-draft', componentId: 'short', text: '草稿' },
      artifact,
      NOW,
    )
    expect(typed.state.drafts.short).toBe('草稿')
  })
})

describe('提交', () => {
  it('短答提交只产生一次 submission', () => {
    const artifact = makeArtifact()
    const first = applyOpenUIInteraction(
      createOpenUIState(artifact),
      { type: 'submit-answer', componentId: 'short', answer: { kind: 'short-answer', text: '我的解释' } },
      artifact,
      NOW,
    )

    expect(first.submitted).toEqual({
      artifactId: 'art_1',
      revision: 3,
      componentId: 'short',
      answer: { kind: 'short-answer', text: '我的解释' },
      submittedAt: '2026-11-05T12:00:00.000Z',
    })
    expect(first.state.submissions.short).toEqual({ kind: 'short-answer', text: '我的解释' })

    const second = applyOpenUIInteraction(
      first.state,
      { type: 'submit-answer', componentId: 'short', answer: { kind: 'short-answer', text: '再来一次' } },
      artifact,
      NOW,
    )
    expect(second.submitted).toBeNull()
    expect(second.ignored).toBe(true)
    expect(second.state).toBe(first.state)
  })

  it('空短答、错配答案类型、越界选项都不产生 submission', () => {
    const artifact = makeArtifact()
    const base = createOpenUIState(artifact)

    const empty = applyOpenUIInteraction(
      base,
      { type: 'submit-answer', componentId: 'short', answer: { kind: 'short-answer', text: '   ' } },
      artifact,
      NOW,
    )
    expect(empty.submitted).toBeNull()

    const mismatched = applyOpenUIInteraction(
      base,
      { type: 'submit-answer', componentId: 'short', answer: { kind: 'choice', optionIndex: 0 } },
      artifact,
      NOW,
    )
    expect(mismatched.submitted).toBeNull()

    const outOfRange = applyOpenUIInteraction(
      base,
      { type: 'submit-answer', componentId: 'choice', answer: { kind: 'choice', optionIndex: 2 } },
      artifact,
      NOW,
    )
    expect(outOfRange.submitted).toBeNull()
  })

  it('选择提交记录选项下标', () => {
    const artifact = makeArtifact()
    const result = applyOpenUIInteraction(
      createOpenUIState(artifact),
      { type: 'submit-answer', componentId: 'choice', answer: { kind: 'choice', optionIndex: 1 } },
      artifact,
      NOW,
    )

    expect(result.submitted?.answer).toEqual({ kind: 'choice', optionIndex: 1 })
  })

  it('revision 变化后旧状态完全失效，交互被忽略', () => {
    const oldArtifact = makeArtifact(3)
    const newArtifact = makeArtifact(4)
    const oldState = toggleHint(createOpenUIState(oldArtifact), oldArtifact).state

    const result = applyOpenUIInteraction(
      oldState,
      { type: 'toggle-hint', componentId: 'hint' },
      newArtifact,
      NOW,
    )

    expect(result.ignored).toBe(true)
    expect(result.state.revision).toBe(4)
    expect(result.state.hintsOpen).toEqual({})
  })
})

describe('状态恢复', () => {
  it('同一 revision 往返恢复交互与提交', () => {
    const artifact = makeArtifact()
    const afterHint = toggleHint(createOpenUIState(artifact), artifact).state
    const afterSubmit = applyOpenUIInteraction(
      afterHint,
      { type: 'submit-answer', componentId: 'choice', answer: { kind: 'choice', optionIndex: 0 } },
      artifact,
      NOW,
    ).state

    const serialized = { artifactRevision: artifact.revision, interactive: afterSubmit }
    const restored = restoreOpenUIState(serialized, artifact)

    expect(restored.invalidated).toBe(false)
    expect(restored.reason).toBeNull()
    expect(restored.state.hintsOpen.hint).toBe(true)
    expect(restored.state.submissions.choice).toEqual({ kind: 'choice', optionIndex: 0 })
  })

  it('revision 不同时整体失效', () => {
    const artifact = makeArtifact(3)
    const saved = toggleHint(createOpenUIState(artifact), artifact).state
    const restored = restoreOpenUIState({ artifactRevision: 3, interactive: saved }, makeArtifact(4))

    expect(restored.invalidated).toBe(true)
    expect(restored.reason).toBe('revision-mismatch')
    expect(restored.state.revision).toBe(4)
    expect(restored.state.hintsOpen).toEqual({})
  })

  it('artifactId 不同时整体失效', () => {
    const artifact = makeArtifact()
    const decoded = decodeOpenUIArtifact({ ...artifactInput(), artifactId: 'art_other' })
    if (decoded.status !== 'ok') throw new Error('fixture')
    const saved = toggleHint(createOpenUIState(artifact), artifact).state

    const restored = restoreOpenUIState({ artifactRevision: 3, interactive: saved }, decoded.artifact)
    expect(restored.reason).toBe('artifact-mismatch')
    expect(restored.state.artifactId).toBe('art_other')
  })

  it('坏数据只丢字段，不抛错', () => {
    const artifact = makeArtifact()
    const restored = restoreOpenUIState(
      {
        artifactRevision: 3,
        interactive: {
          artifactId: 'art_1',
          revision: 3,
          hintsOpen: { hint: 'yes', missing: true },
          sliderValues: { slider: 999, missing: 1 },
          selectedExamples: { slider: 9 },
          drafts: { short: 'x'.repeat(50), missing: 'y' },
          selections: { choice: 7 },
          submissions: { choice: { kind: 'choice', optionIndex: 9 }, short: { kind: 'short-answer', text: '' } },
        },
      },
      artifact,
    )

    expect(restored.invalidated).toBe(false)
    expect(restored.state.hintsOpen).toEqual({})
    expect(restored.state.sliderValues).toEqual({ slider: 10 })
    expect(restored.state.selectedExamples).toEqual({})
    expect(restored.state.drafts).toEqual({})
    expect(restored.state.selections).toEqual({})
    expect(restored.state.submissions).toEqual({})
  })

  it('非对象/缺字段视为坏数据', () => {
    const artifact = makeArtifact()
    for (const raw of [null, 'state', 42, {}, { interactive: { artifactId: 'art_1' } }]) {
      const restored = restoreOpenUIState(raw, artifact)
      expect(restored.invalidated).toBe(true)
      expect(restored.reason).toBe('invalid')
      expect(restored.state).toEqual(createOpenUIState(artifact))
    }
  })
})
