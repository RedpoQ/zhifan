import { describe, expect, it } from 'vitest'

import type { StudyThreadBundle } from '@/lib/clients/study-threads'
import type { ChallengeSnapshot } from './challenge-snapshot'
import { buildStudyThreadExplainerHtml } from './visual-explainer-html'

function sampleBundle(): StudyThreadBundle {
  return {
    thread: {
      id: 'thread-1',
      title: '相关性不等于因果',
      problemStatement: '说明图 2 的 <script>alert(1)</script> 证据边界',
      checkpointSummary: '区分观察相关与因果推断',
      nextAction: '换图 3 独立试讲',
      revision: 3,
      sourceRef: null,
      noteId: 'note-1',
      conversationId: 'conv-1',
      reviewSessionId: 'rev-1',
      objectiveVersionId: null,
      createdAt: '2026-11-18T00:00:00Z',
      updatedAt: '2026-11-18T00:00:00Z',
    },
    artifactNoteState: {
      status: 'ready',
      note: {
        id: 'note-1',
        title: '汇报稿',
        bodyMarkdown: '两变量同向变化仅代表观察相关性。',
        revision: 2,
        createdAt: '2026-11-18T00:00:00Z',
        updatedAt: '2026-11-18T00:00:00Z',
        deletedAt: null,
        folderId: null,
      },
    },
    sourceState: { status: 'none', source: null, detail: null },
    checkpoints: [
      {
        id: 'cp-1',
        threadId: 'thread-1',
        sequence: 1,
        entryKind: 'correction',
        learnerQuote: 'A 导致 B',
        source: null,
        evidenceQuote: '仅观察数据，缺少干预或混杂控制',
        checkpointSummary: '区分相关与因果',
        nextAction: null,
        noteId: 'note-1',
        noteRevision: 2,
        reviewSessionId: null,
        promptId: null,
        responseId: null,
        createdAt: '2026-11-18T00:00:00Z',
      },
    ],
    activeChallenge: null,
    latestSubmission: null,
    schedule: { scheduleId: 'sched-1', dueAt: '2026-11-19T00:00:00Z', state: 'scheduled' },
  }
}

describe('buildStudyThreadExplainerHtml', () => {
  it('produces a self-contained HTML explainer with escaped content and no external origins', () => {
    const html = buildStudyThreadExplainerHtml(sampleBundle())
    expect(html).toContain('<!doctype html>')
    expect(html).toContain('相关性不等于因果')
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(html).not.toContain('<script>alert(1)</script>')
    expect(html).not.toMatch(/https?:\/\//i)
    expect(html).toContain('A 导致 B')
    expect(html).toContain('仅观察数据，缺少干预或混杂控制')
  })
})

function subnetSnapshot(): ChallengeSnapshot {
  return {
    promptBody:
      '两台主机 192.168.1.20 和 192.168.2.50 都使用 /24 掩码。它们在同一子网吗？请写出各自的网络地址。',
    submission: {
      threadId: 'thread-1',
      reviewSessionId: 'session-1',
      promptId: 'prompt-24',
      response: {
        id: 'response-24',
        sessionId: 'session-1',
        promptId: 'prompt-24',
        body: '不在同一子网：分别是 192.168.1.0 和 192.168.2.0。',
        selfAssessment: null,
        selfAssessmentSource: null,
        sourceType: 'user_report',
        hintUsed: true,
        occurredAt: '2026-11-18T05:00:00Z',
        observationId: null,
        createdAt: '2026-11-18T05:00:00Z',
        feedbacks: [],
        verification: null,
        capabilityConclusion: null,
      },
      hintUsed: true,
      hints: [{ id: 'hint-1', body: '先算块大小再判断', level: 1, revealedAt: '2026-11-18T04:59:00Z' }],
      formalJudgement: {
        result: 'unknown',
        source: 'not_judged',
        reason: 'no_frozen_rubric',
        capabilityStatus: 'unverified',
      },
    },
    feedback: {
      id: 'feedback-1',
      responseId: 'response-24',
      sourceType: 'model_inference',
      verdict: null,
      body: '点评：结论对了，可以补一句掩码长度的影响。',
      modelRef: 'fixture',
      producedAt: '2026-11-18T05:01:00Z',
      createdAt: '2026-11-18T05:01:00Z',
      mastery: null,
      capabilityConclusion: null,
    },
  }
}

describe('buildStudyThreadExplainerHtml with a saved answer snapshot', () => {
  it('renders the same题面/原答/hintUsed/判定/点评 the workspace shows', () => {
    const html = buildStudyThreadExplainerHtml(sampleBundle(), subnetSnapshot())
    expect(html).toContain('192.168.1.0 和 192.168.2.0')
    expect(html).toContain('作答前查看过提示')
    expect(html).toContain('未判定（无冻结评分标准 · unverified）')
    expect(html).toContain('点评：结论对了，可以补一句掩码长度的影响。')
    expect(html).toContain('192.168.1.20 和 192.168.2.50')
    // The exported page must not hand out the /26 migration answer.
    expect(html).not.toContain('192.168.1.64')
  })

  it('keeps the saved answer when model commentary failed', () => {
    const snapshot = { ...subnetSnapshot(), feedback: null }
    const html = buildStudyThreadExplainerHtml(sampleBundle(), snapshot)
    expect(html).toContain('192.168.1.0 和 192.168.2.0')
    expect(html).toContain('暂无模型点评。')
    expect(html).toContain('未判定（无冻结评分标准 · unverified）')
  })

  it('renders cause, correction and transfer prompt for a wrong-answer correction', () => {
    const snapshot = subnetSnapshot()
    const html = buildStudyThreadExplainerHtml(sampleBundle(), {
      ...snapshot,
      feedback: {
        ...snapshot.feedback!,
        body: [
          '错因：漏了主机位边界。',
          '纠正：先算块大小再分段。',
          '迁移题（同知识点、新情境，作答后自动判定）：换成 /26 判断同网。',
          '迁移题题目标识：question-transfer-abc',
        ].join('\n'),
      },
    })
    expect(html).toContain('<strong>错因：</strong>漏了主机位边界。')
    expect(html).toContain('<strong>纠正：</strong>先算块大小再分段。')
    expect(html).toContain('<strong>迁移题：</strong>换成 /26 判断同网。')
    expect(html).not.toContain('question-transfer-abc')
  })

  it('never exports commentary that belongs to another saved answer', () => {
    const snapshot = subnetSnapshot()
    const html = buildStudyThreadExplainerHtml(sampleBundle(), {
      ...snapshot,
      feedback: { ...snapshot.feedback!, responseId: 'response-other' },
    })
    expect(html).toContain('暂无模型点评。')
    expect(html).not.toContain('点评：结论对了')
  })

  it('escapes the learner answer like any other untrusted text', () => {
    const snapshot = subnetSnapshot()
    const html = buildStudyThreadExplainerHtml(sampleBundle(), {
      ...snapshot,
      submission: {
        ...snapshot.submission,
        response: {
          ...snapshot.submission.response,
          body: '<img src=x onerror=alert(1)> 192.168.1.0',
        },
      },
    })
    expect(html).not.toContain('<img src=x onerror=alert(1)>')
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;')
  })
})

describe('buildStudyThreadExplainerHtml reference solution', () => {
  const reference = {
    label: '展开迁移题参考解（建议先自己算完再对照）',
    prompt: '换成 /26，192.168.1.62 和 192.168.1.65 的网络地址各是什么？',
    body: '/26 的块大小是 64：62 → 192.168.1.0，65 → 192.168.1.64，因此不在同一子网。',
  }

  it('exports a collapsed reference solution for a submitted migration question', () => {
    const html = buildStudyThreadExplainerHtml(sampleBundle(), subnetSnapshot(), reference)
    expect(html).toContain('<details class="solution">')
    expect(html).toContain('展开迁移题参考解（建议先自己算完再对照）')
    expect(html).toContain('迁移题面：')
    expect(html).toContain('192.168.1.64')
    // Collapsed by default: the answer needs a deliberate click.
    expect(html).toContain('<details class="solution">\n          <summary>')
  })

  it('never writes the solution when the migration question is not submitted', () => {
    const html = buildStudyThreadExplainerHtml(sampleBundle(), subnetSnapshot())
    expect(html).not.toContain('<details class="solution">')
    expect(html).not.toContain('192.168.1.64')
  })

  it('escapes the reference text like any other trusted-template input', () => {
    const html = buildStudyThreadExplainerHtml(sampleBundle(), subnetSnapshot(), {
      ...reference,
      body: '<script>alert(1)</script> 192.168.1.64',
    })
    expect(html).not.toContain('<script>alert(1)</script>')
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
  })
})
describe('buildStudyThreadExplainerHtml formulas', () => {
  function formulaBundle(bodyMarkdown: string): StudyThreadBundle {
    const bundle = sampleBundle()
    return {
      ...bundle,
      artifactNoteState: {
        status: 'ready',
        note: {
          ...bundle.artifactNoteState.note,
          bodyMarkdown,
        },
      } as StudyThreadBundle['artifactNoteState'],
    }
  }

  it('renders inline and block formulas as offline semantic HTML without external resources', () => {
    const html = buildStudyThreadExplainerHtml(
      formulaBundle('行内 $x^2 + y^2 = z^2$ 与\n\n$$\n\\frac{1}{2}\n$$'),
    )
    expect(html).toContain('<span class="math-inline" role="math">')
    expect(html).toContain('<div class="math-block" role="math">')
    expect(html).toContain('<span class="math-frac"><span class="math-num">1</span>')
    expect(html).toContain('<sup>2</sup>')
    expect(html).not.toContain('$x^2 + y^2 = z^2$')
    expect(html).not.toMatch(/https?:\/\//i)
    expect(html).not.toMatch(/<script|<link|<img|<iframe|<math/i)
    expect(html).not.toMatch(/\burl\(/i)
  })

  it('keeps malformed formulas as escaped readable text', () => {
    const html = buildStudyThreadExplainerHtml(
      formulaBundle('价格 $12.50 与坏公式 $\\frac{1}$ 以及 a < b'),
    )
    expect(html).toContain('价格 $12.50 与坏公式 $\\frac{1}$')
    expect(html).toContain('&lt;')
    expect(html).not.toContain('class="math-inline"')
    expect(html).not.toContain('class="math-block"')
  })
})
