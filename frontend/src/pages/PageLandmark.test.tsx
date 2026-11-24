import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import * as api from '@/lib/api'
import { saveCurrentLearningUnit } from '@/lib/document-session'
import { AnalysisPage } from './AnalysisPage'
import { LearningHistoryPage } from './LearningHistoryPage'
import { GoalsPage } from './GoalsPage'
import { ReadingPage } from './ReadingPage'
import { RecallPage } from './RecallPage'
import { StudyWorkbenchPage } from './StudyWorkbenchPage'
import { UploadPage } from './UploadPage'
import { WeaknessPage } from './WeaknessPage'

/**
 * 一个页面只能有一个 `main` landmark（`.logs/AUDIT_UX_20261112.md` F6）。
 *
 * 应用壳在 `#main-content` 上提供唯一的 `main`（skip-link 的落点）。之前目标、
 * 学习历史、阅读、回忆四个页面在壳里又开了一个 `main`，屏幕阅读器的 landmark
 * 导航会出现两个「主内容」，内层那个还抢走了语义。页面自己只能给 `section`。
 *
 * 断言放在**真实外壳**里做：页面单独渲染时本来就没有 `main`，
 * `querySelectorAll('main').length === 1` 才说明「壳那一个、页面零个」。
 */

const FIXTURES = vi.hoisted(() => ({
  reading: {
    documentId: 'doc',
    learningUnitId: 'unit',
    contentRevisionId: 'revision',
    documentTitle: '资料',
    unitTitle: '主题',
    status: 'PAGE_SCOPE',
    limitations: ['页级来源'],
    blocks: [
      { id: 'b', text: '字典查找失败时会抛出 KeyError。', section: null, chunkIds: ['c'], locationType: 'slide', number: 2, sources: [] },
    ],
  },
  record: {
    attemptId: 'a',
    documentId: 'doc',
    learningUnitId: 'unit',
    contentRevisionId: 'revision',
    instrumentSnapshotId: 'snapshot',
    questionId: 'q',
    generationPath: 'source_bound_recall_v1',
    interactionMode: 'text',
    stem: '用自己的话复述刚阅读的内容',
    rawAnswer: '不会抛出 KeyError。',
    answerPayload: {},
    answerSubmittedAt: '2026-01-02T10:00:00Z',
    activity: 'unknown',
    systemEvaluation: { result: 'unknown', scorer: { identity: null, version: null }, scorerRan: false, limitations: [] },
    referenceReading: null,
    frozenReference: '字典查找失败时会抛出 KeyError。',
    referenceSourceRefs: [],
    selfAssessments: [],
    selfAssessment: null,
    selfCheckedAt: null,
    reviewTaskId: null,
    sourceAttemptId: null,
    limitations: [],
  },
}))

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))
vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getDocuments: vi.fn().mockResolvedValue({ documents: [], total: 0 }),
    getDocumentById: vi.fn(),
    getLearningUnits: vi.fn(),
    getQuestions: vi.fn(),
    getWeaknessItems: vi.fn(),
    getReviewTasks: vi.fn(),
    getLearningUnitReading: vi.fn().mockResolvedValue(FIXTURES.reading),
    getLearningHistory: vi.fn().mockResolvedValue({ documentId: 'doc', attempts: [FIXTURES.record] }),
    getLearningRecord: vi.fn().mockResolvedValue(FIXTURES.record),
    getRecall: vi.fn().mockResolvedValue(null),
    getRecallReview: vi.fn().mockResolvedValue(null),
    createRecall: vi.fn().mockResolvedValue(null),
    createAiTasks: vi.fn().mockResolvedValue([]),
    submitRecall: vi.fn().mockResolvedValue(FIXTURES.record),
    saveSelfCheck: vi.fn().mockResolvedValue(FIXTURES.record),
    startRecallReview: vi.fn().mockResolvedValue(null),
  }
})
vi.mock('@/lib/clients/goals', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/goals')>()
  return {
    ...actual,
    listGoals: vi.fn().mockResolvedValue({ goals: [], total: 0 }),
    getGoalsProgress: vi.fn().mockResolvedValue({ goals: [], total: 0 }),
    getBudgetConflicts: vi.fn().mockResolvedValue({ conflicts: [], total: 0 }),
  }
})
vi.mock('@/lib/clients/review', () => ({ listReviewSessions: vi.fn().mockResolvedValue([]) }))

function renderInShell(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="/goals" element={<GoalsPage />} />
          <Route path="/read/:documentId/:unitId" element={<ReadingPage />} />
          <Route path="/recall/:documentId/:unitId" element={<RecallPage />} />
          <Route path="/history/:documentId" element={<LearningHistoryPage />} />
          <Route path="/history/:documentId/:attemptId" element={<LearningHistoryPage />} />
          <Route path="/upload" element={<UploadPage />} />
          <Route path="/analysis/:documentId" element={<AnalysisPage />} />
          <Route path="/study/:documentId" element={<StudyWorkbenchPage />} />
          <Route path="/weakness" element={<WeaknessPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

/** 批次 2 残留的四个旧页面也要用同一份数据形状：它们各自只开一个 landmark。 */
const DOCUMENT = {
  id: 'doc',
  title: '资料',
  fileName: 'doc.pdf',
  pageCount: 2,
  chunkCount: 2,
  status: 'ready' as const,
  createdAt: '2026-01-02T10:00:00Z',
}

const UNIT = {
  id: 'unit',
  documentId: 'doc',
  title: '学习单元',
  summary: '单元摘要',
  keyPoints: ['要点'],
  difficulties: [],
  sourceRefs: [{ page: 1, excerpt: '原文依据', chunkId: 'c' }],
  status: 'active' as const,
}

const QUESTION = {
  id: 'q',
  learningUnitId: 'unit',
  type: 'single_choice' as const,
  interactionMode: 'text' as const,
  stem: '用自己的话复述这一段。',
  options: [],
  difficulty: 'L1' as const,
}

beforeEach(() => {
  localStorage.clear()
})

describe.each([
  ['/goals', '目标'],
  ['/read/doc/unit', '阅读'],
  ['/recall/doc/unit', '回忆'],
  ['/history/doc', '学习历史'],
])('%s keeps a single main landmark', (path, label) => {
  it(`renders exactly one main inside the shell (${label})`, async () => {
    const { container } = renderInShell(path)
    // 页面外壳一挂载就成立；不等数据回来再断言，避免测试依赖 mock 的解析时机。
    expect(container.querySelectorAll('main')).toHaveLength(1)
    expect(container.querySelector('main')?.id).toBe('main-content')
    // 等一次数据渲染，确认异步内容落地后也没有第二个 main。
    await screen.findByRole('main')
    expect(container.querySelectorAll('main')).toHaveLength(1)
  })
})

/**
 * 批次 2 的已知残留（`.logs/worker-b-report.md` §4）：`/study`、`/analysis`、
 * `/upload`、`/weakness` 仍沿用旧版自带 `<main>` 的写法。这里把它们也放进真实外壳，
 * 用同一份数据夹具等页面进入“有内容”的分支，再断言 `main` 只有一个。
 */
describe.each([
  ['/study/doc', '学习工作台', () => screen.findByText('当前阶段：')],
  ['/analysis/doc', '学习地图', () => screen.findByRole('heading', { name: '学习单元' })],
  ['/upload', '资料中心', () => screen.findByRole('heading', { name: '已保存的资料' })],
  ['/weakness', '复习队列', () => screen.findByText('尚未选择学习资料')],
])('%s keeps a single main landmark (批次 2 残留页面)', (path, label, waitForContent) => {
  beforeEach(() => {
    // `/study` 的活跃单元只来自「URL state 或上次选中」：不写指针页面会停在
    // “尚未选择学习单元”分支，那个分支本来就没有 `main`，断言会变成空转。
    saveCurrentLearningUnit(DOCUMENT.id, UNIT.id)
    vi.mocked(api.getDocumentById).mockResolvedValue(DOCUMENT)
    vi.mocked(api.getLearningUnits).mockResolvedValue({
      documentId: DOCUMENT.id,
      units: [UNIT],
      total: 1,
    })
    vi.mocked(api.getQuestions).mockResolvedValue({
      learningUnitId: UNIT.id,
      questions: [QUESTION],
      total: 1,
    })
    vi.mocked(api.getWeaknessItems).mockResolvedValue({
      documentId: DOCUMENT.id,
      items: [],
      total: 0,
    })
    vi.mocked(api.getReviewTasks).mockResolvedValue({
      documentId: DOCUMENT.id,
      tasks: [],
      total: 0,
    })
  })

  it(`renders exactly one main inside the shell (${label})`, async () => {
    const { container } = renderInShell(path)
    expect(container.querySelectorAll('main')).toHaveLength(1)

    // 等页面进入“有内容”的分支：残留的第二个 main 只在这些分支里渲染。
    await waitForContent()
    await waitFor(() => expect(container.querySelectorAll('main')).toHaveLength(1))
    expect(container.querySelector('main')?.id).toBe('main-content')
  })
})
