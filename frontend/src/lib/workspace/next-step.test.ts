/**
 * 下一步派生规则：纯函数，只消费已加载事实；未知/失败返回空。
 */

import { describe, expect, it } from 'vitest'

import type { LearningUnitResponse } from '@/lib/api-types'
import type { ReviewSession, ReviewSessionState } from '@/lib/clients/review'

import {
  noteReviewSteps,
  readingSiblingSteps,
  teachingArtifactSteps,
  teachingArtifactTarget,
} from './next-step'

function unit(id: string, title = id): LearningUnitResponse {
  return {
    id,
    documentId: 'doc_1',
    title,
    summary: '',
    keyPoints: [],
    difficulties: [],
    sourceRefs: [],
    status: 'active',
  }
}

const UNITS = [unit('unit_1'), unit('unit_2'), unit('unit_3')]

describe('readingSiblingSteps', () => {
  it('中间单元给出上一个与下一个，引用带真实 documentId + unitId', () => {
    const steps = readingSiblingSteps({ learningUnitId: 'unit_2', units: UNITS })

    expect(steps.map((step) => step.label)).toEqual(['上一个单元', '下一个单元'])
    expect(steps[0]?.content).toEqual({ kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' })
    expect(steps[1]?.content).toEqual({ kind: 'reading', documentId: 'doc_1', unitId: 'unit_3' })
    // 顺序沿用接口返回顺序，不做额外排序。
    expect(steps[1]?.id).toBe('next:unit_3')
  })

  it('首尾单元只给真实存在的那一侧', () => {
    expect(readingSiblingSteps({ learningUnitId: 'unit_1', units: UNITS }).map((s) => s.label)).toEqual([
      '下一个单元',
    ])
    expect(readingSiblingSteps({ learningUnitId: 'unit_3', units: UNITS }).map((s) => s.label)).toEqual([
      '上一个单元',
    ])
  })

  it('单元表没加载到、加载失败或当前单元不在表里时返回空（不猜）', () => {
    expect(readingSiblingSteps({ learningUnitId: 'unit_2', units: null })).toEqual([])
    expect(readingSiblingSteps({ learningUnitId: 'unit_2', units: [] })).toEqual([])
    expect(readingSiblingSteps({ learningUnitId: 'unit_9', units: UNITS })).toEqual([])
    expect(readingSiblingSteps({ learningUnitId: null, units: UNITS })).toEqual([])
    // 只有一个单元时不渲染「无更多单元」占位。
    expect(
      readingSiblingSteps({ learningUnitId: 'unit_1', units: [unit('unit_1')] }),
    ).toEqual([])
  })
})

describe('teachingArtifactTarget', () => {
  it('openui / note 有渲染器，可以打开', () => {
    expect(teachingArtifactTarget({ artifactKind: 'openui', artifactId: 'art_1' })).toEqual({
      status: 'openable',
      step: {
        id: 'teaching:openui:art_1',
        label: '打开教学交互视图',
        content: { kind: 'openui', id: 'art_1' },
      },
    })
    expect(teachingArtifactTarget({ artifactKind: 'note', artifactId: 'note_1' })).toMatchObject({
      status: 'openable',
      step: { content: { kind: 'note', id: 'note_1' } },
    })
  })

  it('document / lesson 是占位视图：明确不支持，不造假按钮', () => {
    for (const artifactKind of ['document', 'lesson']) {
      const target = teachingArtifactTarget({ artifactKind, artifactId: 'a_1' })
      expect(target).toMatchObject({ status: 'unsupported' })
      if (!target || target.status !== 'unsupported') throw new Error('expected unsupported')
      expect(target.reason).toContain('占位')
    }
  })

  it('字段缺失或类型未知时返回 null', () => {
    expect(teachingArtifactTarget({ artifactKind: null, artifactId: 'art_1' })).toBeNull()
    expect(teachingArtifactTarget({ artifactKind: 'openui', artifactId: null })).toBeNull()
    expect(teachingArtifactTarget({ artifactKind: 'something-new', artifactId: 'x' })).toBeNull()
  })
})

describe('noteReviewSteps', () => {
  function session(
    id: string,
    noteId: string,
    state: ReviewSessionState,
    scopeKind: ReviewSession['scopeKind'] = 'note',
  ): ReviewSession {
    return {
      id,
      scopeKind,
      scope: scopeKind === 'note' ? { noteId } : { conceptId: noteId },
      state,
      revision: 1,
      activityId: null,
      title: null,
      createdAt: '2026-11-13T00:00:00+00:00',
      updatedAt: '2026-11-13T00:00:00+00:00',
      startedAt: null,
      endedAt: null,
      mastery: null,
      capabilityConclusion: null,
    }
  }

  it('本笔记没有任何会话时，给一条去复习页的链接（不是内容按钮）', () => {
    const steps = noteReviewSteps({
      noteId: 'note_1',
      // 其它笔记、其它 scope 的会话都不算本笔记的。
      sessions: [session('s1', 'note_2', 'active'), session('s2', 'note_1', 'active', 'concept')],
      truncated: false,
    })

    expect(steps).toHaveLength(1)
    expect(steps[0]).toMatchObject({ label: '这条笔记还没有复习任务', to: '/review' })
    expect(steps[0]?.content).toBeUndefined()
  })

  it('有 prepared/active 会话时给一条可打开的会话步骤，数量是真实条数', () => {
    const one = noteReviewSteps({
      noteId: 'note_1',
      sessions: [session('s1', 'note_1', 'prepared')],
      truncated: false,
    })
    expect(one).toHaveLength(1)
    expect(one[0]?.label).toBe('有 1 个进行中的复习')
    expect(one[0]?.content).toEqual({ kind: 'review', id: 's1' })

    // 多条进行中：数量照实说，打开接口顺序里的第一条（不排序、不猜）。
    const two = noteReviewSteps({
      noteId: 'note_1',
      sessions: [
        session('s9', 'note_1', 'completed'),
        session('s2', 'note_1', 'active'),
        session('s3', 'note_1', 'prepared'),
      ],
      truncated: false,
    })
    expect(two).toHaveLength(1)
    expect(two[0]?.label).toBe('有 2 个进行中的复习')
    expect(two[0]?.content).toEqual({ kind: 'review', id: 's2' })
  })

  it('只有已结束的会话时整条不渲染（没有可执行动作）', () => {
    expect(
      noteReviewSteps({
        noteId: 'note_1',
        sessions: [session('s1', 'note_1', 'completed'), session('s2', 'note_1', 'abandoned')],
        truncated: false,
      }),
    ).toEqual([])
  })

  it('窗口满员且窗口内只有本笔记已结束的会话时，也不让整条消失', () => {
    // 自述尝试也是 note 级会话且能占满 200 条窗口：真正进行中的复习可能在窗口外。
    const steps = noteReviewSteps({
      noteId: 'note_1',
      sessions: [
        session('s_attempt', 'note_1', 'completed'),
        session('s_other', 'note_2', 'active'),
      ],
      truncated: true,
    })

    expect(steps).toHaveLength(1)
    expect(steps[0]).toMatchObject({
      label: '复习记录较多，无法确认这条笔记是否已有任务',
      to: '/review',
    })
  })

  it('窗口满员时不断言「没有任务」，只说不知道并链到复习页', () => {
    const steps = noteReviewSteps({
      noteId: 'note_1',
      // 窗口里只有别条笔记的会话，但条数已等于 limit：本笔记的会话可能被截掉了。
      sessions: [session('s_slash', 'note_2', 'active')],
      truncated: true,
    })

    expect(steps.map((step) => step.label)).not.toContain('这条笔记还没有复习任务')
    expect(steps).toHaveLength(1)
    expect(steps[0]).toMatchObject({
      label: '复习记录较多，无法确认这条笔记是否已有任务',
      to: '/review',
    })

    // 窗口内的真实会话不因截断被藏：它能被打开这件事仍然是真的。
    expect(
      noteReviewSteps({
        noteId: 'note_1',
        sessions: [session('s_live', 'note_1', 'active')],
        truncated: true,
      })[0]?.content,
    ).toEqual({ kind: 'review', id: 's_live' })
  })

  it('会话列表没加载到或加载失败（null）时不派生，也不显示 0', () => {
    expect(noteReviewSteps({ noteId: 'note_1', sessions: null, truncated: false })).toEqual([])
  })
})

describe('teachingArtifactSteps', () => {
  it('只把能打开成视图的片段变成步骤，并按内容去重', () => {
    const steps = teachingArtifactSteps([
      { artifactKind: 'openui', artifactId: 'art_1' },
      { artifactKind: 'openui', artifactId: 'art_1' },
      { artifactKind: 'lesson', artifactId: 'lesson_1' },
      { artifactKind: 'note', artifactId: 'note_1' },
      { artifactKind: null, artifactId: null },
    ])

    expect(steps.map((step) => step.id)).toEqual(['teaching:openui:art_1', 'teaching:note:note_1'])
  })

  it('没有片段或全都不支持时返回空', () => {
    expect(teachingArtifactSteps([])).toEqual([])
    expect(teachingArtifactSteps([{ artifactKind: 'document', artifactId: 'doc_1' }])).toEqual([])
  })
})
