import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ModelNotConfiguredError } from '@/lib/api-errors'
import { ArtifactApiError, type UnitExplainerResponse } from '@/lib/clients/artifacts'
import {
  StudyThreadApiError,
  type ArtifactNoteState,
  type PracticePack,
  type SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'
import { EMPTY_DRAFT_SNAPSHOT } from '@/lib/study-thread/draft-persistence'
import {
  deriveNotePanePhase,
  describePaneContentFailure,
  paneContentStore,
  panePhaseLabel,
} from '@/lib/study-thread/pane-content-state'

const THREAD_ID = 'thread-pane-state-1'

function explainer(summary = '本节精讲'): UnitExplainerResponse {
  return {
    status: 'generated',
    complexity: 'static_card',
    provenance: 'test',
    materialScope: 'none',
    artifact: {
      artifactId: 'artifact-1',
      kind: 'lesson',
      title: '本节精讲',
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'static_card',
        materialScope: 'none',
        title: '本节精讲',
        summaryMarkdown: summary,
        html: '',
        fallbackBlocks: [],
        provenance: 'test',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
    },
  } as UnitExplainerResponse
}

function pack(packId = 'pack-1'): PracticePack {
  return {
    packId,
    hint: null,
    items: [
      {
        itemId: 'item-1',
        questionId: 'q-1',
        kind: 'true_false',
        prompt: '相关性能否直接推出因果？',
        options: [
          { key: 'A', label: '能' },
          { key: 'B', label: '不能' },
        ],
      },
    ],
  }
}

function verdict(itemId = 'item-1'): SubmitPracticePackItemResult {
  return {
    status: 'applied',
    itemId,
    questionId: 'q-1',
    unitId: 'unit-1',
    cardId: 'card-1',
    result: 'correct',
    selectedKey: 'B',
    selectedLabel: '不能',
    correctKey: 'B',
    correctLabel: '不能',
    correctExplanation: '相关性不排除混杂因素。',
    hintUsed: false,
    wrongOrHint: false,
  }
}

beforeEach(() => {
  paneContentStore.resetForTests()
})

describe('paneContentStore：讲解/练习内容相位唯一事实源', () => {
  it('未知线程的初始相位是读取中（两个 pane 挂载即读缓存）', () => {
    const snapshot = paneContentStore.read('thread-never-seen')
    expect(snapshot.explain.phase).toBe('loading')
    expect(snapshot.practice.phase).toBe('loading')
  })

  it('缓存未命中回到未生成，不是失败', () => {
    paneContentStore.beginExplainerRead(THREAD_ID)
    paneContentStore.resolveExplainerRead(THREAD_ID, null)
    expect(paneContentStore.read(THREAD_ID).explain.phase).toBe('idle')
    expect(paneContentStore.read(THREAD_ID).explain.failure).toBeNull()
  })

  it('纯缓存未命中保留模型失败，已确认模型可用的未命中才能恢复未生成', () => {
    paneContentStore.resolveExplainerRead(THREAD_ID, new ModelNotConfiguredError('no_profile'))
    paneContentStore.beginExplainerRead(THREAD_ID)
    paneContentStore.resolveExplainerRead(THREAD_ID, null)
    expect(paneContentStore.read(THREAD_ID).explain).toMatchObject({
      phase: 'failed',
      failure: { kind: 'model', reason: 'no_profile', retry: null },
    })

    paneContentStore.resolveExplainerRead(THREAD_ID, 'model-available')
    expect(paneContentStore.read(THREAD_ID).explain).toMatchObject({ phase: 'idle', failure: null })
  })

  it('生成中保留旧内容，成功后才替换', () => {
    paneContentStore.resolveExplainerRead(THREAD_ID, explainer('旧版本'))
    paneContentStore.beginExplainerGeneration(THREAD_ID)

    const generating = paneContentStore.read(THREAD_ID).explain
    expect(generating.phase).toBe('generating')
    expect(generating.explainer?.artifact.document.summaryMarkdown).toBe('旧版本')

    paneContentStore.resolveExplainerGeneration(THREAD_ID, explainer('新版本'))
    const ready = paneContentStore.read(THREAD_ID).explain
    expect(ready.phase).toBe('ready')
    expect(ready.explainer?.artifact.document.summaryMarkdown).toBe('新版本')
    expect(ready.failure).toBeNull()
  })

  it('失败保留旧内容并记住重试动作', () => {
    paneContentStore.resolveExplainerRead(THREAD_ID, explainer('旧版本'))
    paneContentStore.failExplainer(
      THREAD_ID,
      new Error('请求超时 (15000ms)'),
      'force-interactive',
    )

    const failed = paneContentStore.read(THREAD_ID).explain
    expect(failed.phase).toBe('failed')
    expect(failed.explainer?.artifact.document.summaryMarkdown).toBe('旧版本')
    expect(failed.failure).toEqual({
      kind: 'message',
      message: '生成讲解失败，已有内容已保留，可重试。',
      retry: 'force-interactive',
    })
  })

  it('已有内容时，后到的空缓存结果不覆盖它', () => {
    paneContentStore.resolveExplainerRead(THREAD_ID, explainer())
    paneContentStore.beginExplainerRead(THREAD_ID)
    paneContentStore.resolveExplainerRead(THREAD_ID, null)
    expect(paneContentStore.read(THREAD_ID).explain.phase).toBe('ready')
  })

  it('生成中不被更早发起的缓存读覆盖（线程页与工作区标签同读一份）', () => {
    paneContentStore.resolveExplainerRead(THREAD_ID, explainer('旧版本'))
    paneContentStore.beginExplainerGeneration(THREAD_ID)
    paneContentStore.resolveExplainerRead(THREAD_ID, explainer('过期的缓存'))

    const generating = paneContentStore.read(THREAD_ID).explain
    expect(generating.phase).toBe('generating')
    expect(generating.explainer?.artifact.document.summaryMarkdown).toBe('旧版本')

    paneContentStore.resolvePracticeRead(THREAD_ID, pack('pack-1'), {})
    paneContentStore.beginPracticeGeneration(THREAD_ID)
    paneContentStore.resolvePracticeRead(THREAD_ID, pack('pack-old'), {})
    expect(paneContentStore.read(THREAD_ID).practice.pack?.packId).toBe('pack-1')
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating')
  })

  it('练习换一组时清掉上一组作答判定，同一组保留', () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, pack('pack-1'), {})
    paneContentStore.recordPracticeSubmission(THREAD_ID, 'item-1', verdict())
    expect(paneContentStore.read(THREAD_ID).practice.submissions['item-1']).toBeDefined()

    paneContentStore.resolvePracticeGeneration(THREAD_ID, pack('pack-1'))
    expect(paneContentStore.read(THREAD_ID).practice.submissions['item-1']).toBeDefined()

    paneContentStore.resolvePracticeGeneration(THREAD_ID, pack('pack-2'))
    expect(paneContentStore.read(THREAD_ID).practice.submissions).toEqual({})
  })

  it('提示暴露按题包身份单调保留，成功换组才清掉', () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, pack('pack-1'), {})
    paneContentStore.markPracticeHintExposed(THREAD_ID)
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBe('id:pack-1')

    paneContentStore.resolvePracticeRead(THREAD_ID, pack('pack-1'), {})
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBe('id:pack-1')

    paneContentStore.failPractice(THREAD_ID, new Error('network'), 'regenerate')
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBe('id:pack-1')

    paneContentStore.resolvePracticeGeneration(THREAD_ID, pack('pack-1'))
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBe('id:pack-1')

    paneContentStore.resolvePracticeGeneration(THREAD_ID, pack('pack-2'))
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBeNull()
  })

  it('历史题包没有 packId 时不预设提示暴露，同题身份重读仍保留', () => {
    const legacy = pack()
    delete legacy.packId
    legacy.hint = '历史提示'
    paneContentStore.resolvePracticeRead(THREAD_ID, legacy, {})
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBeNull()

    paneContentStore.markPracticeHintExposed(THREAD_ID)
    const key = paneContentStore.read(THREAD_ID).practice.hintExposedPackKey
    expect(key).toContain('items:item-1|hint:历史提示')
    paneContentStore.resolvePracticeRead(THREAD_ID, legacy, {})
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBe(key)
  })

  it('出题失败保留已有题包，作答失败不影响内容相位', () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, pack('pack-1'), {})
    paneContentStore.failPractice(THREAD_ID, new StudyThreadApiError('模型出题失败', 'MODEL_GENERATION_FAILED', 503), 'generate')

    const failed = paneContentStore.read(THREAD_ID).practice
    expect(failed.phase).toBe('failed')
    expect(failed.pack?.items).toHaveLength(1)
    expect(failed.failure).toEqual({
      kind: 'message',
      message: '模型出题失败',
      retry: 'generate',
    })

    paneContentStore.failPracticeSubmission(THREAD_ID, new Error('boom'))
    const afterSubmitFailure = paneContentStore.read(THREAD_ID).practice
    expect(afterSubmitFailure.phase).toBe('failed')
    expect(afterSubmitFailure.submitFailure?.kind).toBe('message')

    paneContentStore.recordPracticeSubmission(THREAD_ID, 'item-1', verdict())
    expect(paneContentStore.read(THREAD_ID).practice.submitFailure).toBeNull()
  })

  it('能力重读后可清掉旧的模型失败并保留内容，普通失败不受影响', () => {
    paneContentStore.resolveExplainerRead(THREAD_ID, explainer('保留讲解'))
    paneContentStore.resolvePracticeRead(THREAD_ID, pack('pack-1'), {})
    paneContentStore.failExplainer(THREAD_ID, new ModelNotConfiguredError('no_profile'), null)
    paneContentStore.failPractice(
      THREAD_ID,
      new StudyThreadApiError('还没有可用的模型。', 'MODEL_NOT_CONFIGURED', 503, {
        reason: 'no_profile',
      }),
      'generate',
    )
    paneContentStore.failPracticeSubmission(THREAD_ID, new ModelNotConfiguredError('no_profile'))

    paneContentStore.clearModelFailures(THREAD_ID)
    const cleared = paneContentStore.read(THREAD_ID)
    expect(cleared.explain).toMatchObject({ phase: 'ready', failure: null })
    expect(cleared.explain.explainer?.artifact.document.summaryMarkdown).toBe('保留讲解')
    expect(cleared.practice).toMatchObject({
      phase: 'ready',
      failure: null,
      submitFailure: null,
    })
    expect(cleared.practice.pack?.packId).toBe('pack-1')

    paneContentStore.failExplainer(
      THREAD_ID,
      new Error('请求超时 (15000ms)'),
      'force-interactive',
    )
    paneContentStore.clearModelFailures(THREAD_ID)
    expect(paneContentStore.read(THREAD_ID).explain.failure).toEqual({
      kind: 'message',
      message: '生成讲解失败，已有内容已保留，可重试。',
      retry: 'force-interactive',
    })
  })

  it('订阅只通知本线程，并在退订后停止', () => {
    const listener = vi.fn()
    const unsubscribe = paneContentStore.subscribe(THREAD_ID, listener)

    paneContentStore.beginExplainerGeneration(THREAD_ID)
    expect(listener).toHaveBeenCalledTimes(1)

    paneContentStore.beginExplainerGeneration('thread-other')
    expect(listener).toHaveBeenCalledTimes(1)

    unsubscribe()
    paneContentStore.beginExplainerGeneration(THREAD_ID)
    expect(listener).toHaveBeenCalledTimes(1)
  })
})

describe('describePaneContentFailure：失败归类', () => {
  it('模型未配置走 ModelGuidance 的分类，而不是当普通错误', () => {
    const failure = describePaneContentFailure(
      new StudyThreadApiError('还没有可用的模型。', 'MODEL_NOT_CONFIGURED', 503, {
        reason: 'no_credential',
      }),
      { fallback: '兜底', retry: 'generate' },
    )
    expect(failure).toEqual({ kind: 'model', reason: 'no_credential', retry: 'generate' })
  })

  it('后端领域错误用它自己的文案', () => {
    const failure = describePaneContentFailure(
      new ArtifactApiError('PROVIDER_REQUEST_FAILED', 'AI Provider 请求失败。', 502),
      { fallback: '兜底', retry: 'regenerate' },
    )
    expect(failure).toEqual({
      kind: 'message',
      message: 'AI Provider 请求失败。',
      retry: 'regenerate',
    })
  })

  it('传输层错误只给兜底文案，不透传原始 HTTP 文案', () => {
    for (const raw of [
      new Error('请求超时 (15000ms)'),
      new Error('Unexpected token < in JSON at position 0'),
      new Error('HTTP 502 Bad Gateway'),
      'not an error object',
    ]) {
      const failure = describePaneContentFailure(raw, {
        fallback: '生成讲解失败，已有内容已保留，可重试。',
        retry: null,
      })
      expect(failure).toEqual({
        kind: 'message',
        message: '生成讲解失败，已有内容已保留，可重试。',
        retry: null,
      })
    }
  })
})

describe('deriveNotePanePhase：笔记相位只从既有 owner 派生', () => {
  const readyNote: ArtifactNoteState = {
    status: 'ready',
    note: {
      id: 'note-1',
      title: '草稿',
      bodyMarkdown: '正文',
      revision: 1,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
      deletedAt: null,
      folderId: null,
    },
  }

  it('有正文且已保存 → 已就绪', () => {
    expect(
      deriveNotePanePhase(readyNote, {
        ...EMPTY_DRAFT_SNAPSHOT,
        body: '正文',
        revision: 1,
      }),
    ).toBe('ready')
  })

  it('正文为空 → 未开始', () => {
    expect(
      deriveNotePanePhase(readyNote, { ...EMPTY_DRAFT_SNAPSHOT, body: '   ', revision: 1 }),
    ).toBe('idle')
  })

  it('保存中 → 保存中；保存失败 → 失败', () => {
    expect(
      deriveNotePanePhase(readyNote, { ...EMPTY_DRAFT_SNAPSHOT, body: '正文', saving: true }),
    ).toBe('generating')
    expect(
      deriveNotePanePhase(readyNote, {
        ...EMPTY_DRAFT_SNAPSHOT,
        body: '正文',
        saveError: '保存失败',
      }),
    ).toBe('failed')
  })

  it('笔记缺失或已删除 → 失败（窗格内给重建主操作）', () => {
    expect(deriveNotePanePhase({ status: 'missing', note: null }, EMPTY_DRAFT_SNAPSHOT)).toBe(
      'failed',
    )
    expect(
      deriveNotePanePhase(
        { status: 'deleted', note: readyNote.note },
        { ...EMPTY_DRAFT_SNAPSHOT, body: '正文' },
      ),
    ).toBe('failed')
  })
})

describe('panePhaseLabel：标签用内容状态词，不用展开状态', () => {
  it('讲解/练习与笔记用各自的动作词', () => {
    expect(panePhaseLabel('explain', 'idle')).toBe('未生成')
    expect(panePhaseLabel('practice', 'generating')).toBe('生成中')
    expect(panePhaseLabel('note', 'idle')).toBe('未写')
    expect(panePhaseLabel('note', 'generating')).toBe('保存中')
    expect(panePhaseLabel('note', 'ready')).toBe('已保存')
    expect(panePhaseLabel('explain', 'failed')).toBe('失败')
  })
})
