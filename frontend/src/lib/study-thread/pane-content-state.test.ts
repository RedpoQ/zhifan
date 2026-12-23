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
import { workspaceStore } from '@/lib/workspace/workspace-store'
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
  window.localStorage.clear()
  workspaceStore.reset()
  paneContentStore.resetForTests()
})

function mixedPracticePack(packId = 'pack-mixed'): PracticePack {
  return {
    packId,
    hint: '先想清楚因果方向',
    items: [
      {
        itemId: 'item-mc',
        questionId: 'q-mc',
        kind: 'multiple_choice',
        prompt: '图 3 里哪些关系有原文依据？',
        options: [
          { key: 'A', label: '甲先于乙' },
          { key: 'B', label: '乙影响甲' },
          { key: 'C', label: '两者有因果关系' },
        ],
      },
      {
        itemId: 'item-sa',
        questionId: 'q-sa',
        kind: 'short_answer',
        prompt: '用自己的话说明因果链为什么不能颠倒。',
        options: [],
      },
    ],
  }
}

function practiceDraftStorageEntries(): Record<string, string> {
  const entries: Record<string, string> = {}
  for (let index = 0; index < window.localStorage.length; index += 1) {
    const key = window.localStorage.key(index)
    if (!key || !key.includes('practice-draft')) continue
    entries[key] = window.localStorage.getItem(key) ?? ''
  }
  return entries
}

function restoreStorageEntries(entries: Record<string, string>): void {
  for (const [key, value] of Object.entries(entries)) {
    window.localStorage.setItem(key, value)
  }
}

function simulatePracticeDraftRefresh(): void {
  const entries = practiceDraftStorageEntries()
  paneContentStore.resetForTests()
  restoreStorageEntries(entries)
}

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

describe('paneContentStore：练习未提交草稿持久化（#943）', () => {
  it('刷新后按工作区、线程、题包和题目恢复多选勾选与简答文本', () => {
    workspaceStore.reset({ workspaceId: 'ws-a' })
    const initial = mixedPracticePack()
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'C')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '切页前写了一半的简答')
    expect(Object.keys(practiceDraftStorageEntries()).length).toBeGreaterThan(0)

    simulatePracticeDraftRefresh()
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['A', 'C'])
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa']).toBe(
      '切页前写了一半的简答',
    )
  })

  it('切到其他线程再返回保留本线程草稿，其他线程与工作区不套用', () => {
    workspaceStore.reset({ workspaceId: 'ws-a' })
    const initial = mixedPracticePack('pack-shared')
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'B')

    paneContentStore.resolvePracticeRead('thread-other', initial, {})
    expect(paneContentStore.read('thread-other').practice.draftPicks).toEqual({})

    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['B'])

    simulatePracticeDraftRefresh()
    workspaceStore.reset({ workspaceId: 'ws-b' })
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks).toEqual({})
  })

  it('题目顺序变化时按选项真实 key 与题目身份恢复，不按索引恢复', () => {
    const initial = mixedPracticePack('pack-order')
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'C')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '按题目身份恢复')

    simulatePracticeDraftRefresh()
    const reordered: PracticePack = {
      ...initial,
      items: [
        { ...initial.items[1]!, prompt: '简答题干顺序变了' },
        {
          ...initial.items[0]!,
          options: [...initial.items[0]!.options].reverse(),
        },
      ],
    }
    paneContentStore.resolvePracticeRead(THREAD_ID, reordered, {})
    const practice = paneContentStore.read(THREAD_ID).practice
    expect(practice.draftPicks['item-mc']).toEqual(['A', 'C'])
    expect(practice.draftTexts['item-sa']).toBe('按题目身份恢复')
  })

  it('新题组不套用旧草稿；提交成功或服务端已有判定清除对应草稿，提交失败保留', () => {
    const initial = mixedPracticePack('pack-old')
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '会被提交失败的草稿')

    paneContentStore.failPracticeSubmission(THREAD_ID, new Error('network'))
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['A'])
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa']).toBe(
      '会被提交失败的草稿',
    )

    paneContentStore.recordPracticeSubmission(THREAD_ID, 'item-mc', verdict('item-mc'))
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toBeUndefined()
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa']).toBe(
      '会被提交失败的草稿',
    )

    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {
      'item-sa': verdict('item-sa'),
    })
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa']).toBeUndefined()

    paneContentStore.resolvePracticeGeneration(THREAD_ID, mixedPracticePack('pack-new'))
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks).toEqual({})
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts).toEqual({})

    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks).toEqual({})
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts).toEqual({})
  })

  it('身份不明的旧包不恢复也不写入本地草稿，内存草稿不带入另一个身份不明包', () => {
    const legacyUnknown: PracticePack = {
      hint: null,
      items: [
        {
          itemId: '',
          questionId: '',
          kind: 'short_answer',
          prompt: '身份不明的题',
          options: [],
        },
      ],
    }
    const anotherUnknown: PracticePack = {
      ...legacyUnknown,
      items: [{ ...legacyUnknown.items[0]!, prompt: '另一个身份不明的题' }],
    }
    paneContentStore.resolvePracticeRead(THREAD_ID, legacyUnknown, {})
    paneContentStore.setPracticeDraftText(THREAD_ID, '', '不应持久化')
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['']).toBe('不应持久化')
    expect(practiceDraftStorageEntries()).toEqual({})

    paneContentStore.resolvePracticeRead(THREAD_ID, anotherUnknown, {})
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts).toEqual({})
    expect(practiceDraftStorageEntries()).toEqual({})
  })

  it('迟到的旧读请求不覆盖新题包', () => {
    const oldPack = mixedPracticePack('pack-old')
    const newPack = mixedPracticePack('pack-new')
    paneContentStore.resolvePracticeRead(THREAD_ID, oldPack, {})
    const readToken = paneContentStore.beginPracticeRead(THREAD_ID)
    paneContentStore.beginPracticeGeneration(THREAD_ID)
    paneContentStore.resolvePracticeGeneration(THREAD_ID, newPack)

    paneContentStore.resolvePracticeRead(THREAD_ID, oldPack, {}, readToken)
    expect(paneContentStore.read(THREAD_ID).practice.pack?.packId).toBe('pack-new')
  })

  it('同题包重读恢复草稿时不重放提交，也不清除已使用提示事实', () => {
    const initial = mixedPracticePack('pack-hint')
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    paneContentStore.markPracticeHintExposed(THREAD_ID)
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'B')
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBe('id:pack-hint')

    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    const practice = paneContentStore.read(THREAD_ID).practice
    expect(practice.hintExposedPackKey).toBe('id:pack-hint')
    expect(practice.draftPicks['item-mc']).toEqual(['B'])
    expect(practice.submissions).toEqual({})
  })

  it('真实刷新后从本地恢复已使用提示事实，不串到其他线程或新题包', () => {
    workspaceStore.reset({ workspaceId: 'ws-hint-refresh' })
    const initial = mixedPracticePack('pack-hint-refresh')
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    paneContentStore.markPracticeHintExposed(THREAD_ID)
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    expect(practiceDraftStorageEntries()).not.toEqual({})

    simulatePracticeDraftRefresh()
    paneContentStore.resolvePracticeRead(THREAD_ID, initial, {})
    const restored = paneContentStore.read(THREAD_ID).practice
    expect(restored.hintExposedPackKey).toBe('id:pack-hint-refresh')
    expect(restored.draftPicks['item-mc']).toEqual(['A'])

    paneContentStore.resolvePracticeRead('thread-hint-other', initial, {})
    expect(paneContentStore.read('thread-hint-other').practice.hintExposedPackKey).toBeNull()

    paneContentStore.resolvePracticeGeneration(THREAD_ID, mixedPracticePack('pack-hint-next'))
    expect(paneContentStore.read(THREAD_ID).practice.hintExposedPackKey).toBeNull()
  })
})

describe('paneContentStore：换组生成期间冻结旧题写入（#943 P1 竞态）', () => {
  it('生成中拒绝草稿、提示与提交状态写入，不改 store 不写 localStorage', () => {
    workspaceStore.reset({ workspaceId: 'ws-race' })
    const oldPack = mixedPracticePack('pack-race')
    paneContentStore.resolvePracticeRead(THREAD_ID, oldPack, {})
    const oldKey = 'id:pack-race'
    const token = paneContentStore.beginPracticeGeneration(THREAD_ID)

    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '生成中写入的简答')
    paneContentStore.markPracticeHintExposed(THREAD_ID)
    expect(
      paneContentStore.recordPracticeSubmission(THREAD_ID, 'item-mc', verdict('item-mc'), oldKey),
    ).toBe(false)
    expect(
      paneContentStore.failPracticeSubmission(THREAD_ID, new Error('network'), oldKey),
    ).toBe(false)

    const frozen = paneContentStore.read(THREAD_ID).practice
    expect(frozen.phase).toBe('generating')
    expect(frozen.draftPicks).toEqual({})
    expect(frozen.draftTexts).toEqual({})
    expect(frozen.hintExposedPackKey).toBeNull()
    expect(frozen.submissions).toEqual({})
    expect(frozen.submitFailure).toBeNull()
    expect(practiceDraftStorageEntries()).toEqual({})

    expect(
      paneContentStore.resolvePracticeGeneration(
        THREAD_ID,
        mixedPracticePack('pack-race-next'),
        token,
      ),
    ).toBe(true)
    const switched = paneContentStore.read(THREAD_ID).practice
    expect(switched.pack?.packId).toBe('pack-race-next')
    expect(switched.draftPicks).toEqual({})
    expect(switched.draftTexts).toEqual({})
    expect(switched.hintExposedPackKey).toBeNull()
    expect(practiceDraftStorageEntries()).toEqual({})
  })

  it('已有草稿与提示在生成期间保持原样，失败后恢复可写', () => {
    workspaceStore.reset({ workspaceId: 'ws-race-keep' })
    const oldPack = mixedPracticePack('pack-race-keep')
    paneContentStore.resolvePracticeRead(THREAD_ID, oldPack, {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '确认前的简答草稿')
    paneContentStore.markPracticeHintExposed(THREAD_ID)
    const beforeStorage = practiceDraftStorageEntries()
    expect(beforeStorage).not.toEqual({})
    const token = paneContentStore.beginPracticeGeneration(THREAD_ID)

    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'B')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '生成中覆盖')
    const frozen = paneContentStore.read(THREAD_ID).practice
    expect(frozen.draftPicks['item-mc']).toEqual(['A'])
    expect(frozen.draftTexts['item-sa']).toBe('确认前的简答草稿')
    expect(frozen.hintExposedPackKey).toBe('id:pack-race-keep')
    expect(practiceDraftStorageEntries()).toEqual(beforeStorage)

    paneContentStore.failPractice(THREAD_ID, new Error('network'), 'generate', token)
    const failed = paneContentStore.read(THREAD_ID).practice
    expect(failed.phase).toBe('failed')
    expect(failed.pack?.packId).toBe('pack-race-keep')
    expect(failed.draftPicks['item-mc']).toEqual(['A'])
    expect(failed.draftTexts['item-sa']).toBe('确认前的简答草稿')
    expect(failed.hintExposedPackKey).toBe('id:pack-race-keep')
    expect(practiceDraftStorageEntries()).toEqual(beforeStorage)

    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'B')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '失败后继续写')
    const recovered = paneContentStore.read(THREAD_ID).practice
    expect(recovered.draftPicks['item-mc']).toEqual(['A', 'B'])
    expect(recovered.draftTexts['item-sa']).toBe('失败后继续写')
    expect(practiceDraftStorageEntries()).not.toEqual(beforeStorage)
  })

  it('生成期间重挂载发起的缓存读在生成成功后迟到返回，不覆盖新题包/作答/草稿/提示', () => {
    workspaceStore.reset({ workspaceId: 'ws-race-late-read-success' })
    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-old'), {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    const generationToken = paneContentStore.beginPracticeGeneration(THREAD_ID)
    const readToken = paneContentStore.beginPracticeRead(THREAD_ID)
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating')

    expect(
      paneContentStore.resolvePracticeGeneration(
        THREAD_ID,
        mixedPracticePack('pack-race-next'),
        generationToken,
      ),
    ).toBe(true)
    expect(paneContentStore.read(THREAD_ID).practice.pack?.packId).toBe('pack-race-next')
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'B')
    paneContentStore.markPracticeHintExposed(THREAD_ID)
    paneContentStore.recordPracticeSubmission(
      THREAD_ID,
      'item-sa',
      verdict('item-sa'),
      'id:pack-race-next',
    )
    const beforeLateRead = paneContentStore.read(THREAD_ID).practice
    const storageBefore = practiceDraftStorageEntries()

    expect(
      paneContentStore.resolvePracticeRead(
        THREAD_ID,
        mixedPracticePack('pack-old'),
        {},
        readToken,
      ),
    ).toBe(false)

    const afterLateRead = paneContentStore.read(THREAD_ID).practice
    expect(afterLateRead.phase).toBe('ready')
    expect(afterLateRead.pack?.packId).toBe('pack-race-next')
    expect(afterLateRead.submissions).toEqual(beforeLateRead.submissions)
    expect(afterLateRead.submissions['item-sa']).toBeDefined()
    expect(afterLateRead.draftPicks['item-mc']).toEqual(['B'])
    expect(afterLateRead.hintExposedPackKey).toBe('id:pack-race-next')
    expect(practiceDraftStorageEntries()).toEqual(storageBefore)
  })

  it('生成失败后迟到的旧读不覆盖恢复的旧题、草稿、提示与失败状态', () => {
    workspaceStore.reset({ workspaceId: 'ws-race-late-read-failure' })
    const oldPack = mixedPracticePack('pack-old')
    paneContentStore.resolvePracticeRead(THREAD_ID, oldPack, {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    paneContentStore.markPracticeHintExposed(THREAD_ID)
    const generationToken = paneContentStore.beginPracticeGeneration(THREAD_ID)
    const readToken = paneContentStore.beginPracticeRead(THREAD_ID)
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating')

    paneContentStore.failPractice(THREAD_ID, new Error('network'), 'generate', generationToken)
    const failed = paneContentStore.read(THREAD_ID).practice
    expect(failed.phase).toBe('failed')
    expect(failed.failure).not.toBeNull()
    const storageBefore = practiceDraftStorageEntries()

    expect(
      paneContentStore.resolvePracticeRead(THREAD_ID, oldPack, {}, readToken),
    ).toBe(false)

    const after = paneContentStore.read(THREAD_ID).practice
    expect(after.phase).toBe('failed')
    expect(after.failure).not.toBeNull()
    expect(after.pack?.packId).toBe('pack-old')
    expect(after.draftPicks['item-mc']).toEqual(['A'])
    expect(after.hintExposedPackKey).toBe('id:pack-old')
    expect(practiceDraftStorageEntries()).toEqual(storageBefore)
  })

  it('缓存读换到新题包时清掉旧题包遗留的提交失败提示', () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-submit-fail'), {})
    paneContentStore.failPracticeSubmission(THREAD_ID, new Error('network'))
    expect(paneContentStore.read(THREAD_ID).practice.submitFailure).not.toBeNull()

    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-next'), {})
    expect(paneContentStore.read(THREAD_ID).practice.submitFailure).toBeNull()
  })

  it('迟到旧生成与旧失败被 generation token 忽略，不覆盖新生成结果', () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-old'), {})
    const firstToken = paneContentStore.beginPracticeGeneration(THREAD_ID)
    const secondToken = paneContentStore.beginPracticeGeneration(THREAD_ID)

    expect(
      paneContentStore.resolvePracticeGeneration(
        THREAD_ID,
        mixedPracticePack('pack-stale'),
        firstToken,
      ),
    ).toBe(false)
    paneContentStore.failPractice(THREAD_ID, new Error('stale failure'), 'generate', firstToken)
    expect(paneContentStore.read(THREAD_ID).practice.phase).toBe('generating')
    expect(paneContentStore.read(THREAD_ID).practice.pack?.packId).toBe('pack-old')

    expect(
      paneContentStore.resolvePracticeGeneration(
        THREAD_ID,
        mixedPracticePack('pack-fresh'),
        secondToken,
      ),
    ).toBe(true)
    expect(paneContentStore.read(THREAD_ID).practice.pack?.packId).toBe('pack-fresh')
  })

  it('提交在飞写入 store，同题包重读保留，回执成功应用并清理', () => {
    workspaceStore.reset({ workspaceId: 'ws-pending-submit' })
    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-pending'), {})
    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-mc', 'id:pack-pending'),
    ).toBe(true)
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toEqual({
      itemId: 'item-mc',
      packKey: 'id:pack-pending',
    })

    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-sa', 'id:pack-pending'),
    ).toBe(false)

    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-pending'), {})
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toEqual({
      itemId: 'item-mc',
      packKey: 'id:pack-pending',
    })

    expect(
      paneContentStore.recordPracticeSubmission(
        THREAD_ID,
        'item-mc',
        verdict('item-mc'),
        'id:pack-other',
      ),
    ).toBe(false)
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toEqual({
      itemId: 'item-mc',
      packKey: 'id:pack-pending',
    })

    expect(
      paneContentStore.recordPracticeSubmission(
        THREAD_ID,
        'item-mc',
        verdict('item-mc'),
        'id:pack-pending',
      ),
    ).toBe(true)
    const afterSuccess = paneContentStore.read(THREAD_ID).practice
    expect(afterSuccess.pendingSubmission).toBeNull()
    expect(afterSuccess.submissions['item-mc']).toBeDefined()
  })

  it('提交失败回执应用并清理在飞事实，生成中拒绝新提交', () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-pending-fail'), {})
    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-mc', 'id:pack-pending-fail'),
    ).toBe(true)
    expect(
      paneContentStore.failPracticeSubmission(
        THREAD_ID,
        new Error('network'),
        'id:pack-pending-fail',
        'item-mc',
      ),
    ).toBe(true)
    const afterFailure = paneContentStore.read(THREAD_ID).practice
    expect(afterFailure.pendingSubmission).toBeNull()
    expect(afterFailure.submitFailure).not.toBeNull()

    const token = paneContentStore.beginPracticeGeneration(THREAD_ID)
    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-sa', 'id:pack-pending-fail'),
    ).toBe(false)
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toBeNull()
    expect(
      paneContentStore.resolvePracticeGeneration(
        THREAD_ID,
        mixedPracticePack('pack-pending-next'),
        token,
      ),
    ).toBe(true)
    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-mc', 'id:pack-pending-next'),
    ).toBe(true)
  })

  it('换到不同题包时清掉旧题包的在飞提交事实', () => {
    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-pending-old'), {})
    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-mc', 'id:pack-pending-old'),
    ).toBe(true)
    paneContentStore.resolvePracticeRead(THREAD_ID, mixedPracticePack('pack-pending-newer'), {})
    expect(paneContentStore.read(THREAD_ID).practice.pendingSubmission).toBeNull()
  })

  it('换组成功只清理本线程旧草稿，不误删其他线程的草稿', () => {
    workspaceStore.reset({ workspaceId: 'ws-race-scope' })
    const oldPack = mixedPracticePack('pack-race-old')
    paneContentStore.resolvePracticeRead(THREAD_ID, oldPack, {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    paneContentStore.resolvePracticeRead('thread-other', oldPack, {})
    paneContentStore.togglePracticeDraftPick('thread-other', 'item-mc', 'C')
    expect(Object.keys(practiceDraftStorageEntries()).length).toBe(2)

    const token = paneContentStore.beginPracticeGeneration(THREAD_ID)
    expect(
      paneContentStore.resolvePracticeGeneration(
        THREAD_ID,
        mixedPracticePack('pack-race-new'),
        token,
      ),
    ).toBe(true)
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks).toEqual({})
    expect(Object.keys(practiceDraftStorageEntries()).length).toBe(1)

    paneContentStore.resolvePracticeRead('thread-other', oldPack, {})
    expect(paneContentStore.read('thread-other').practice.draftPicks['item-mc']).toEqual(['C'])
  })
})

describe('paneContentStore：提交在飞冻结本题草稿写入（#964）', () => {
  function submitRacePack(packId = 'pack-submit-race'): PracticePack {
    return {
      packId,
      hint: '先想清楚因果方向',
      items: [
        {
          itemId: 'item-sa',
          questionId: 'q-sa',
          kind: 'short_answer',
          prompt: '先说明甲为什么先发生。',
          options: [],
        },
        {
          itemId: 'item-sa2',
          questionId: 'q-sa2',
          kind: 'short_answer',
          prompt: '再说明乙如何受影响。',
          options: [],
        },
        {
          itemId: 'item-mc',
          questionId: 'q-mc',
          kind: 'multiple_choice',
          prompt: '图 3 里哪些关系有原文依据？',
          options: [
            { key: 'A', label: '甲先于乙' },
            { key: 'B', label: '乙影响甲' },
            { key: 'C', label: '两者有因果关系' },
          ],
        },
      ],
    }
  }

  function shortAnswerVerdict(itemId: string, answerText: string): SubmitPracticePackItemResult {
    return {
      status: 'applied',
      itemId,
      questionId: 'q-sa',
      unitId: null,
      cardId: null,
      result: 'unknown',
      selectedKey: '',
      selectedLabel: '',
      correctKey: '',
      correctLabel: '参考要点。',
      correctExplanation: '参考要点。',
      answerText,
      expectedAnswer: '参考要点。',
      judged: false,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    }
  }

  function mcVerdict(itemId: string): SubmitPracticePackItemResult {
    return {
      status: 'applied',
      itemId,
      questionId: 'q-mc',
      unitId: null,
      cardId: null,
      result: 'wrong',
      selectedKey: 'A',
      selectedLabel: '甲先于乙',
      selectedKeys: ['A'],
      selectedLabels: ['甲先于乙'],
      correctKey: 'A\nC',
      correctLabel: '甲先于乙\n两者有因果关系',
      correctKeys: ['A', 'C'],
      correctLabels: ['甲先于乙', '两者有因果关系'],
      correctExplanation: '原文给了两条依据。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: true,
      review: null,
    }
  }

  function persistedDraft(packId: string) {
    const entries = practiceDraftStorageEntries()
    const raw = entries[
      Object.keys(entries).find((key) => key.includes(encodeURIComponent(`id:${packId}`))) ?? ''
    ]
    return raw ? (JSON.parse(raw) as { picks: Record<string, string[]>; texts: Record<string, string> }) : null
  }

  it('简答提交在飞时拒绝直接写本题草稿，不写 localStorage，其他题目仍可写', () => {
    workspaceStore.reset({ workspaceId: 'ws-submit-race-sa' })
    const packId = 'pack-submit-race-sa'
    paneContentStore.resolvePracticeRead(THREAD_ID, submitRacePack(packId), {})
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', 'original')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa2', '另一题原稿')
    expect(persistedDraft(packId)?.texts['item-sa']).toBe('original')

    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-sa', `id:${packId}`),
    ).toBe(true)
    const before = practiceDraftStorageEntries()

    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', 'original plus edits')
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa']).toBe('original')
    expect(practiceDraftStorageEntries()).toEqual(before)
    expect(persistedDraft(packId)?.texts['item-sa']).toBe('original')

    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa2', '另一题修改后')
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'B')
    const practice = paneContentStore.read(THREAD_ID).practice
    expect(practice.draftTexts['item-sa']).toBe('original')
    expect(practice.draftTexts['item-sa2']).toBe('另一题修改后')
    expect(practice.draftPicks['item-mc']).toEqual(['B'])
    expect(persistedDraft(packId)?.texts['item-sa']).toBe('original')
    expect(persistedDraft(packId)?.texts['item-sa2']).toBe('另一题修改后')
    expect(persistedDraft(packId)?.picks['item-mc']).toEqual(['B'])
  })

  it('多选题提交在飞时拒绝勾选写入；成功回执只清本题并保留其他题目草稿', () => {
    workspaceStore.reset({ workspaceId: 'ws-submit-race-mc' })
    const packId = 'pack-submit-race-mc'
    paneContentStore.resolvePracticeRead(THREAD_ID, submitRacePack(packId), {})
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa2', '另一题原稿')

    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-mc', `id:${packId}`),
    ).toBe(true)
    const before = practiceDraftStorageEntries()

    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'B')
    paneContentStore.togglePracticeDraftPick(THREAD_ID, 'item-mc', 'A')
    expect(paneContentStore.read(THREAD_ID).practice.draftPicks['item-mc']).toEqual(['A'])
    expect(practiceDraftStorageEntries()).toEqual(before)
    expect(persistedDraft(packId)?.picks['item-mc']).toEqual(['A'])

    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa2', '另一题修改后')
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa2']).toBe('另一题修改后')

    expect(
      paneContentStore.recordPracticeSubmission(
        THREAD_ID,
        'item-mc',
        mcVerdict('item-mc'),
        `id:${packId}`,
      ),
    ).toBe(true)
    const after = paneContentStore.read(THREAD_ID).practice
    expect(after.pendingSubmission).toBeNull()
    expect(after.submissions['item-mc']).toBeDefined()
    expect(after.draftPicks['item-mc']).toBeUndefined()
    expect(after.draftTexts['item-sa2']).toBe('另一题修改后')
    expect(persistedDraft(packId)?.picks['item-mc']).toBeUndefined()
    expect(persistedDraft(packId)?.texts['item-sa2']).toBe('另一题修改后')
  })

  it('提交失败不清原始草稿并恢复可写；成功回执只清本题草稿', () => {
    workspaceStore.reset({ workspaceId: 'ws-submit-race-fail' })
    const packId = 'pack-submit-race-fail'
    paneContentStore.resolvePracticeRead(THREAD_ID, submitRacePack(packId), {})
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', 'original')
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa2', '另一题原稿')

    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-sa', `id:${packId}`),
    ).toBe(true)
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '提交期间被拒的编辑')
    expect(
      paneContentStore.failPracticeSubmission(
        THREAD_ID,
        new Error('network'),
        `id:${packId}`,
        'item-sa',
      ),
    ).toBe(true)
    const failed = paneContentStore.read(THREAD_ID).practice
    expect(failed.pendingSubmission).toBeNull()
    expect(failed.draftTexts['item-sa']).toBe('original')
    expect(failed.draftTexts['item-sa2']).toBe('另一题原稿')
    expect(persistedDraft(packId)?.texts['item-sa']).toBe('original')

    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', '恢复后的编辑')
    expect(paneContentStore.read(THREAD_ID).practice.draftTexts['item-sa']).toBe('恢复后的编辑')

    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-sa', `id:${packId}`),
    ).toBe(true)
    expect(
      paneContentStore.recordPracticeSubmission(
        THREAD_ID,
        'item-sa',
        shortAnswerVerdict('item-sa', '恢复后的编辑'),
        `id:${packId}`,
      ),
    ).toBe(true)
    const done = paneContentStore.read(THREAD_ID).practice
    expect(done.submissions['item-sa']?.answerText).toBe('恢复后的编辑')
    expect(done.draftTexts['item-sa']).toBeUndefined()
    expect(done.draftTexts['item-sa2']).toBe('另一题原稿')
    expect(persistedDraft(packId)?.texts['item-sa']).toBeUndefined()
    expect(persistedDraft(packId)?.texts['item-sa2']).toBe('另一题原稿')
  })

  it('记入笔记在本题提交在飞时被冻结，其他题目与提示暴露不受影响', () => {
    workspaceStore.reset({ workspaceId: 'ws-submit-race-noted' })
    const packId = 'pack-submit-race-noted'
    paneContentStore.resolvePracticeRead(THREAD_ID, submitRacePack(packId), {})
    paneContentStore.setPracticeDraftText(THREAD_ID, 'item-sa', 'original')
    expect(
      paneContentStore.beginPracticeSubmission(THREAD_ID, 'item-sa', `id:${packId}`),
    ).toBe(true)

    paneContentStore.markPracticeItemNoted(THREAD_ID, 'item-sa')
    expect(paneContentStore.read(THREAD_ID).practice.notedItems['item-sa']).toBeUndefined()
    paneContentStore.markPracticeItemNoted(THREAD_ID, 'item-sa2')
    expect(paneContentStore.read(THREAD_ID).practice.notedItems['item-sa2']).toBe(true)

    paneContentStore.markPracticeHintExposed(THREAD_ID)
    const afterHint = paneContentStore.read(THREAD_ID).practice
    expect(afterHint.hintExposedPackKey).toBe(`id:${packId}`)
    expect(afterHint.draftTexts['item-sa']).toBe('original')
    expect(persistedDraft(packId)?.texts['item-sa']).toBe('original')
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

describe('生成中的首次内容预览（#1230）', () => {
  it('只认生成中的预览：收敛之后迟到的读取不再写回正文', () => {
    paneContentStore.beginExplainerGeneration(THREAD_ID)
    paneContentStore.setExplainerPreview(THREAD_ID, { title: '二分查找', text: '取中点比较。' })
    expect(paneContentStore.read(THREAD_ID).explain.preview).toEqual({
      title: '二分查找',
      text: '取中点比较。',
    })

    paneContentStore.resolveExplainerGeneration(THREAD_ID, explainer('新版本'))
    paneContentStore.setExplainerPreview(THREAD_ID, { title: '二分查找', text: '迟到的正文。' })

    expect(paneContentStore.read(THREAD_ID).explain.preview).toBeNull()
  })

  it('取消与失败都清掉预览，旧讲解仍然可读', () => {
    paneContentStore.resolveExplainerRead(THREAD_ID, explainer('旧版本'))

    paneContentStore.beginExplainerGeneration(THREAD_ID)
    paneContentStore.setExplainerPreview(THREAD_ID, { title: 'T', text: '半句正文。' })
    paneContentStore.cancelExplainerGeneration(THREAD_ID)
    expect(paneContentStore.read(THREAD_ID).explain).toMatchObject({
      phase: 'ready',
      preview: null,
    })

    paneContentStore.beginExplainerGeneration(THREAD_ID)
    paneContentStore.setExplainerPreview(THREAD_ID, { title: 'T', text: '半句正文。' })
    paneContentStore.failExplainer(THREAD_ID, new Error('boom'), 'generate')
    expect(paneContentStore.read(THREAD_ID).explain).toMatchObject({
      phase: 'failed',
      preview: null,
    })
    expect(
      paneContentStore.read(THREAD_ID).explain.explainer?.artifact.document.summaryMarkdown,
    ).toBe('旧版本')
  })

  it('新的一次生成从空预览开始，不沿用上一次的开头', () => {
    paneContentStore.beginExplainerGeneration(THREAD_ID)
    paneContentStore.setExplainerPreview(THREAD_ID, { title: '上一次', text: '上一次的开头。' })

    paneContentStore.beginExplainerGeneration(THREAD_ID)

    expect(paneContentStore.read(THREAD_ID).explain.preview).toBeNull()
  })
})
