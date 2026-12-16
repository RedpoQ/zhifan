import { describe, expect, it } from 'vitest'

import {
  contentRefIdentity,
  contentRefVersion,
  decodeContentRef,
} from '@/lib/workspace/content-ref'
import { decodeOpenUIArtifact, OPENUI_ARTIFACT_SCHEMA_VERSION } from '@/lib/workspace/openui/artifact'
import { OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'
import { decodeArtifactSubmissionHistory } from '@/lib/workspace/openui/history'
import {
  applyOpenUIInteraction,
  createOpenUIState,
  openUIHistoryStateKey,
} from '@/lib/workspace/openui/state'
import type { OpenUIArtifact } from '@/lib/workspace/openui/artifact'

const NOW = () => '2026-11-06T01:00:00.000Z'

function makeArtifact(revision = 2): OpenUIArtifact {
  const decoded = decodeOpenUIArtifact({
    artifactId: 'art_1',
    rendererKind: 'openui',
    schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
    catalogVersion: OPENUI_CATALOG_VERSION,
    title: '同图修改卡',
    raw: '{"components":[]}',
    sources: [],
    ephemeral: false,
    revision,
    document: {
      components: [
        { id: 'slider', component: 'slider', props: { label: '参数', min: 0, max: 10, step: 1, value: 2 } },
        { id: 'short', component: 'shortAnswer', props: { prompt: '解释', maxLength: 100 } },
      ],
    },
  })
  if (decoded.status !== 'ok') throw new Error(`fixture invalid: ${decoded.status}`)
  return decoded.artifact
}

describe('A11 修订身份与旧事件隔离', () => {
  it('openui 内容引用可携带修订，旧修订与当前修订身份不同', () => {
    const current = decodeContentRef({ kind: 'openui', id: 'art_1' })
    const first = decodeContentRef({ kind: 'openui', id: 'art_1', revision: 1 })
    const second = decodeContentRef({ kind: 'openui', id: 'art_1', revision: 2 })
    expect(current.kind).toBe('openui')
    expect(first.kind).toBe('openui')
    expect(contentRefIdentity(current)).not.toBe(contentRefIdentity(first))
    expect(contentRefIdentity(first)).not.toBe(contentRefIdentity(second))
    expect(contentRefVersion(first)).toBe('1')
    expect(contentRefVersion(current)).toBe('')
    expect(decodeContentRef({ kind: 'openui', id: 'art_1', revision: -1 }).kind).toBe('unresolved')
  })

  it('历史交互状态按 pane + artifact + revision 分离', () => {
    const key = openUIHistoryStateKey('thread:t1', 'art_1', 2)
    expect(key).toBe('openui-history:thread:t1:art_1:r2')
    expect(key).not.toBe(openUIHistoryStateKey('thread:t2', 'art_1', 2))
    expect(key).not.toBe(openUIHistoryStateKey('thread:t1', 'art_1', 3))
  })

  it('拖动滑杆只改本地状态，不产生正式作答', () => {
    const artifact = makeArtifact(2)
    const state = createOpenUIState(artifact)
    const dragged = applyOpenUIInteraction(
      state,
      { type: 'set-slider', componentId: 'slider', value: 7 },
      artifact,
      NOW,
    )
    expect(dragged.ignored).toBe(false)
    expect(dragged.submitted).toBeNull()
    expect(dragged.state.sliderValues.slider).toBe(7)
    expect(dragged.state.submissions).toEqual({})

    const sliderAsAnswer = applyOpenUIInteraction(
      dragged.state,
      {
        type: 'submit-answer',
        componentId: 'slider',
        answer: { kind: 'short-answer', text: '拖动值' },
      },
      artifact,
      NOW,
    )
    expect(sliderAsAnswer.ignored).toBe(true)
    expect(sliderAsAnswer.ignoredReason).toBe('invalid-answer')
    expect(sliderAsAnswer.submitted).toBeNull()
    expect(sliderAsAnswer.state.submissions).toEqual({})
  })

  it('标明旧 revision 的事件被拒绝且不污染新修订状态', () => {
    const artifact = makeArtifact(2)
    const current = createOpenUIState(artifact)
    const stale = applyOpenUIInteraction(
      current,
      {
        type: 'set-slider',
        componentId: 'slider',
        value: 9,
        artifactId: 'art_1',
        revision: 1,
      },
      artifact,
      NOW,
    )
    expect(stale.ignored).toBe(true)
    expect(stale.ignoredReason).toBe('stale-revision')
    expect(stale.state).toBe(current)
    expect(stale.state.sliderValues).toEqual({})

    const otherArtifact = applyOpenUIInteraction(
      current,
      { type: 'set-slider', componentId: 'slider', value: 9, artifactId: 'art_2', revision: 2 },
      artifact,
      NOW,
    )
    expect(otherArtifact.ignoredReason).toBe('stale-artifact')
    expect(otherArtifact.state).toBe(current)

    const oldState = createOpenUIState(makeArtifact(1))
    const staleState = applyOpenUIInteraction(
      oldState,
      { type: 'set-slider', componentId: 'slider', value: 4 },
      artifact,
      NOW,
    )
    expect(staleState.ignoredReason).toBe('state-stale')
    expect(staleState.state.revision).toBe(2)
    expect(staleState.state.sliderValues).toEqual({})
  })
})

describe('历史作答解码', () => {
  it('接受线上字符串修订并兼容旧数字，丢掉畸形条目', () => {
    expect(
      decodeArtifactSubmissionHistory({
        artifactId: 'art_1',
        revision: 1,
        submissions: [
          {
            observationId: 'obs-string',
            componentId: 'short',
            body: '旧版正式作答',
            occurredAt: '2026-11-06T01:00:00+00:00',
            observedRevision: '1',
          },
          {
            observationId: 'obs-number',
            componentId: 'short',
            body: '旧客户端数字修订',
            occurredAt: null,
            observedRevision: 1,
          },
          { observationId: 'missing-body', componentId: 'short', observedRevision: '1' },
          { observationId: 'bad-rev', componentId: 'short', body: 'x', observedRevision: 'abc' },
          { observationId: 'zero-rev', componentId: 'short', body: 'x', observedRevision: '0' },
          { observationId: 'float-rev', componentId: 'short', body: 'x', observedRevision: '1.5' },
        ],
      }),
    ).toEqual([
      {
        observationId: 'obs-string',
        componentId: 'short',
        body: '旧版正式作答',
        occurredAt: '2026-11-06T01:00:00+00:00',
        observedRevision: 1,
      },
      {
        observationId: 'obs-number',
        componentId: 'short',
        body: '旧客户端数字修订',
        occurredAt: null,
        observedRevision: 1,
      },
    ])
    expect(decodeArtifactSubmissionHistory({ submissions: 'nope' })).toBeNull()
    expect(decodeArtifactSubmissionHistory(null)).toBeNull()
  })
})
