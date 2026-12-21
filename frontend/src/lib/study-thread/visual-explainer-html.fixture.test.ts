import { readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'

import { describe, expect, it } from 'vitest'

import type {
  ChallengePracticeChoice,
  ChallengeSubmission,
  StudyThreadBundle,
} from '@/lib/clients/study-threads'
import { SUBNET_CHALLENGE_PROMPT, subnetLessonFor } from '@/lib/study-thread/subnet-explainer'
import { buildStudyThreadExplainerHtml } from '@/lib/study-thread/visual-explainer-html'

/**
 * 真实模板 fixture：Go 宿主的静态白名单（`desktop/internal/preview`）跑的是
 * **这份由真实渲染函数产出的文档**，不是手写样例。
 *
 * 两侧共用同一个文件：
 * - 这里证明「模板改了什么、磁盘上的 fixture 就会变」（不带 WRITE_EXPLAINER_FIXTURE
 *   时是等值断言，改模板却忘了刷 fixture 会直接变红）；
 * - `desktop/internal/preview/validate_test.go` 读同一份字节，证明它过得了 guard
 *   并被宿主注入预览 CSP。
 *
 * Tauri 退役后这份 fixture 从 `frontend/src-tauri/src/tests/fixtures/` 移到
 * `desktop/internal/preview/testdata/`：字节未变（同一份模板输出），只是消费者
 * 从 Rust guard 换成了 Go guard。
 *
 * 数据取验收路径（子网 /24 → /26），并故意带上需要转义的字符。
 */

// vitest 以 `frontend/` 为工作目录运行（见 package.json 脚本）。
const FIXTURE_PATH = path.resolve(
  process.cwd(),
  '../desktop/internal/preview/testdata/study-thread-explainer.html',
)

const threadId = 'thread-6f1f0d0d5b7a4f0f8d3f0a1c2b3d4e5f'
const noteId = 'note-11111111111111111111111111111111'
const conversationId = 'conversation-4444444444444444444444444444'
const sessionId = 'review-session-2222222222222222222222222222'
const promptId = 'review-prompt-3333333333333333333333333333'
const lesson = subnetLessonFor(SUBNET_CHALLENGE_PROMPT)

if (!lesson) throw new Error('subnet lesson fixture must exist')

const bundle: StudyThreadBundle = {
  thread: {
    id: threadId,
    title: '子网划分：/24 与 /22 对照，再迁移到 /26',
    problemStatement: '讲清 192.168.1.20 与 192.168.2.50 在 /24 下不同网，以及 /22 为什么会并到同一网段',
    checkpointSummary: '已能说出网络地址 = IP 与掩码按位与',
    nextAction: '用 /26 独立判断 192.168.1.62 与 192.168.1.65',
    revision: 4,
    sourceRef: null,
    noteId,
    conversationId,
    reviewSessionId: sessionId,
    objectiveVersionId: null,
    createdAt: '2026-11-18T03:37:49+00:00',
    updatedAt: '2026-11-18T03:37:49+00:00',
  },
  artifactNoteState: {
    status: 'ready',
    note: {
      id: noteId,
      title: '子网划分：/24 与 /22 对照',
      bodyMarkdown:
        '/24：192.168.1.20 的网络地址是 192.168.1.0，192.168.2.50 的是 192.168.2.0，两者不同网。\n\n' +
        '/22：掩码 255.255.252.0，两个 IP 都落在 192.168.0.0/22，于是同网。\n\n' +
        '公式对照 $x^2 + y^2 = z^2$ 与\n\n$$\n\\frac{1}{2}\n$$\n\n' +
        '注意边界：a < b & c > d，"引号" 与 \'单引号\' 都要原样显示。',
      revision: 3,
      createdAt: '2026-11-18T03:37:49+00:00',
      updatedAt: '2026-11-18T03:37:49+00:00',
      deletedAt: null,
      folderId: null,
    },
  },
  sourceState: { status: 'none', source: null, detail: null },
  checkpoints: [
    {
      id: 'thread-checkpoint-5555555555555555555555555555',
      threadId,
      sequence: 1,
      entryKind: 'correction',
      learnerQuote: '/24 下这两个 IP 在同一网段。',
      source: null,
      evidenceQuote:
        '按位与要逐字节算：192.168.1.20 与 255.255.255.0 得到 192.168.1.0；192.168.2.50 得到 192.168.2.0。',
      checkpointSummary: '网络地址 = IP 与掩码按位与',
      nextAction: '换成 /22 再算一次',
      noteId,
      noteRevision: 2,
      reviewSessionId: null,
      promptId: null,
      responseId: null,
      createdAt: '2026-11-18T03:40:00+00:00',
    },
    {
      id: 'thread-checkpoint-6666666666666666666666666666',
      threadId,
      sequence: 2,
      entryKind: 'next_action',
      learnerQuote: '那 /22 就是把前 22 位当网络位。',
      source: null,
      evidenceQuote: '192.168.0.0/22 覆盖 192.168.0.0–192.168.3.255，所以两个 IP 同网。',
      checkpointSummary: '掩码位数决定覆盖范围',
      nextAction: '用 /26 判断 192.168.1.62 与 192.168.1.65',
      noteId,
      noteRevision: 3,
      reviewSessionId: null,
      promptId: null,
      responseId: null,
      createdAt: '2026-11-18T03:45:00+00:00',
    },
  ],
  activeChallenge: {
    id: 'thread-challenge-7777777777777777777777777777',
    threadId,
    reviewSessionId: sessionId,
    promptId,
    promptBody: lesson.practice.prompt,
    interaction: 'single_choice',
    origin: 'user',
    mode: 'new_condition',
    state: 'active',
    targetSource: null,
    createdAt: '2026-11-18T03:50:00+00:00',
    updatedAt: '2026-11-18T03:50:00+00:00',
  },
  schedule: {
    scheduleId: 'review-schedule-88888888888888888888888888',
    dueAt: '2026-11-21T03:50:00+00:00',
    state: 'scheduled',
  },
  latestSubmission: null,
}

// 绑定题的标准选项集（冻结在 challenge 上，正确答案不下发）。
const practiceChoice: ChallengePracticeChoice = {
  interactionMode: 'single_choice',
  options: [
    { key: 'A', text: '62 → 192.168.1.0，65 → 192.168.1.0，同网' },
    { key: 'B', text: '62 → 192.168.1.0，65 → 192.168.1.64，不同网' },
    { key: 'C', text: '62 → 192.168.1.64，65 → 192.168.1.0，不同网' },
    { key: 'D', text: '仅凭 /26 无法判断，需要 /24 掩码' },
  ],
}

const selectedOptionKeys = ['B']

const submission: ChallengeSubmission = {
  threadId,
  reviewSessionId: sessionId,
  promptId,
  practiceChoice,
  selectedOptionKeys: [...selectedOptionKeys],
  response: {
    id: 'review-response-999999999999999999999999999',
    sessionId,
    promptId,
    body: '/26 的块大小是 64：62 落在 0–63，网络地址 192.168.1.0；65 落在 64–127，网络地址 192.168.1.64。两者不同网。',
    selfAssessment: null,
    selfAssessmentSource: null,
  } as ChallengeSubmission['response'],
  hintUsed: true,
  hints: [
    {
      id: 'hint-1',
      body: '先算块大小：256 - 192 = 64',
      level: 1,
      revealedAt: '2026-11-18T03:51:30+00:00',
    },
  ],
  formalJudgement: { result: 'unknown', source: 'not_judged' } as ChallengeSubmission['formalJudgement'],
}

const snapshot = {
  promptBody: `${lesson.practice.prompt}（题干里故意放 <script>alert(1)</script> 与 a & b）`,
  submission,
  feedback: {
    id: 'review-feedback-aaaaaaaaaaaaaaaaaaaaaaaaaaaa',
    responseId: submission.response.id,
    sourceType: 'model_inference',
    verdict: 'partial',
    body: '两个网络地址算对了；漏掉的是「块边界从哪开始」这一句前提（推测错因，待确认）。',
    modelRef: 'deepseek-chat',
    producedAt: '2026-11-18T03:52:10+00:00',
    createdAt: '2026-11-18T03:52:10+00:00',
    mastery: null,
    capabilityConclusion: null,
  } as NonNullable<Parameters<typeof buildStudyThreadExplainerHtml>[1]>['feedback'],
}

const reference = {
  label: '展开迁移题参考解（建议先自己算完再对照）',
  prompt: lesson.practice.prompt,
  body: lesson.practice.solution,
}

const html = buildStudyThreadExplainerHtml(bundle, snapshot, reference)

describe('单页图解 fixture（真实模板 → Go guard 共用）', () => {
  it('模板输出稳定，且 fixture 与模板同步', () => {
    if (process.env.WRITE_EXPLAINER_FIXTURE === '1') {
      writeFileSync(FIXTURE_PATH, html, 'utf8')
    }
    const onDisk = readFileSync(FIXTURE_PATH, 'utf8')
    expect(onDisk).toBe(html)
  })

  it('fixture 形态符合验收要求：参考解折叠、题面在场、无外部引用', () => {
    // 标准题选项 → 同一份快照 → 导出：选项集与所选 key 都在页面上。
    for (const option of practiceChoice.options) {
      expect(html).toContain(option.text)
    }
    expect(html).toContain('本题选项 · 单选题（✓ 为本次选择）')
    expect(html).toContain('<li class="picked"><span class="mark">✓</span> <span class="key">B.</span> ')
    expect(html).toContain('<details class="solution">')
    expect(html).not.toMatch(/<details[^>]*\bopen\b/)
    expect(html).toContain(lesson.practice.prompt)
    // 转义：注入的 <script> 只能以字面量出现，不能成为真实元素。
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(html).not.toMatch(/<script/i)
    expect(html).not.toMatch(/https?:\/\//i)
    // 与 `git diff --check` 同一条规则：自动生成的 fixture 不允许行尾空白。
    expect(html).not.toMatch(/[ \t]+$/m)
    expect(Buffer.byteLength(html, 'utf8')).toBeLessThan(4 * 1024 * 1024)
  })
})
