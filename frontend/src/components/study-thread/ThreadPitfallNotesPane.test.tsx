import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ThreadPitfallNotesPane,
  type PitfallReviewAvailability,
} from '@/components/study-thread/ThreadPitfallNotesPane'
import type { ArtifactNoteState } from '@/lib/clients/study-threads'
import type { StudyThreadDraftSnapshot } from '@/lib/study-thread/draft-persistence'
import type { PitfallCandidate } from '@/lib/study-thread/pitfall-candidates'
import { EMPTY_DRAFT_SNAPSHOT } from '@/lib/study-thread/draft-persistence'

function noteState(bodyMarkdown: string): ArtifactNoteState {
  return {
    status: 'ready',
    note: {
      id: 'note-1',
      title: '坑点',
      bodyMarkdown,
      revision: 3,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
      deletedAt: null,
      folderId: null,
    },
  }
}

function draftOf(body: string): StudyThreadDraftSnapshot {
  return { ...EMPTY_DRAFT_SNAPSHOT, noteId: 'note-1', title: '坑点', body, revision: 3 }
}

function renderPane(overrides: {
  body?: string
  candidates?: PitfallCandidate[]
  reviewAvailability?: PitfallReviewAvailability
  handlers?: Partial<Parameters<typeof ThreadPitfallNotesPane>[0]>
} = {}) {
  const body = overrides.body ?? ''
  const handlers = {
    onBodyChange: vi.fn(),
    onTitleChange: vi.fn(),
    onFlush: vi.fn(),
    onRetrySave: vi.fn(),
    onSaveOverConflict: vi.fn(),
    onDiscardLocal: vi.fn(),
    onReloadNote: vi.fn(),
    onAcceptCandidate: vi.fn(),
    onDismissCandidate: vi.fn(),
    onRemoveEntry: vi.fn(),
    onOpenAnchor: vi.fn(),
    onAddToReview: vi.fn(),
    onQuizMe: vi.fn(),
    onOpenQuizForReview: vi.fn(),
    onRecoverNote: vi.fn(),
    ...overrides.handlers,
  }
  render(
    <MemoryRouter>
      <ThreadPitfallNotesPane
        noteState={overrides.body === undefined && overrides.handlers ? noteState('') : noteState(body)}
        draft={draftOf(body)}
        candidates={overrides.candidates ?? []}
        showEmptyHint={false}
        reviewNotice={null}
        reviewAvailability={overrides.reviewAvailability ?? { status: 'available' }}
        recoveringNote={false}
        recoverNoteError={null}
        {...handlers}
      />
    </MemoryRouter>,
  )
  return handlers
}

function candidate(overrides: Partial<PitfallCandidate> = {}): PitfallCandidate {
  return {
    id: 'pitfall-candidate-1',
    threadId: 'thread-1',
    quote: '相关性不等于因果性',
    anchor: { page: 3, chunkId: 'chunk-7' },
    sourceTitle: '相关性与因果',
    origin: 'selection',
    createdAt: '2026-11-28T00:00:00Z',
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('ThreadPitfallNotesPane（视图 3：坑点笔记）', () => {
  it('候选条标明来源与待确认，采纳把候选文字与锚点交给调用方', () => {
    const handlers = renderPane({ candidates: [candidate()] })

    const strip = screen.getByTestId('pitfall-candidate-strip')
    expect(within(strip).getByText('划词候选 · 待确认')).toBeInTheDocument()
    expect(within(strip).getByText('原文第 3 页 · 段落 chunk-7')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('pitfall-candidate-accept-pitfall-candidate-1'))
    expect(handlers.onAcceptCandidate).toHaveBeenCalledWith(
      'pitfall-candidate-1',
      '相关性不等于因果性',
    )
  })

  it('微调后采纳用编辑过的文字，忽略只移除候选', () => {
    const handlers = renderPane({ candidates: [candidate()] })

    fireEvent.click(screen.getByTestId('pitfall-candidate-edit-pitfall-candidate-1'))
    fireEvent.change(screen.getByLabelText('微调候选文字'), {
      target: { value: '相关性只说明协同变化（我改过的说法）' },
    })
    fireEvent.click(screen.getByRole('button', { name: '微调后采纳' }))
    expect(handlers.onAcceptCandidate).toHaveBeenCalledWith(
      'pitfall-candidate-1',
      '相关性只说明协同变化（我改过的说法）',
    )

    fireEvent.click(screen.getByTestId('pitfall-candidate-dismiss-pitfall-candidate-1'))
    expect(handlers.onDismissCandidate).toHaveBeenCalledWith('pitfall-candidate-1')
  })

  it('编辑器优先置顶，条目操作默认折叠且展开后动作直接可见', () => {
    const handlers = renderPane({
      body: ['- 相关性不等于因果性', '  出处：原文第 3 页 · 段落 chunk-7', '', '第二段理解'].join('\n'),
    })

    // 不在输入框上方重复展示纯文本镜像
    expect(screen.queryByText(/已识别条目/)).not.toBeInTheDocument()

    const disclosure = screen.getByTestId('pitfall-entries-disclosure')
    expect(disclosure).not.toHaveAttribute('open')
    const editor = screen.getByLabelText('坑点笔记正文')
    expect(
      Boolean(editor.compareDocumentPosition(disclosure) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true)

    const flow = screen.getByTestId('pitfall-entry-flow')
    expect(within(flow).getAllByRole('listitem')).toHaveLength(2)

    fireEvent.click(screen.getByTestId('pitfall-anchor-0'))
    expect(handlers.onOpenAnchor).toHaveBeenCalledWith({ page: 3, chunkId: 'chunk-7' })

    fireEvent.click(screen.getByTestId('pitfall-add-review-0'))
    expect(handlers.onAddToReview).toHaveBeenCalledWith('相关性不等于因果性')

    fireEvent.click(screen.getByTestId('pitfall-remove-1'))
    expect(handlers.onRemoveEntry).toHaveBeenCalledWith('1')

    // 没有锚点的条目不给一个假「回到原文」
    expect(screen.queryByTestId('pitfall-anchor-1')).not.toBeInTheDocument()
    // 展开后条目操作直接可见，不再藏在 opacity-0 里
    const actionBar = screen.getByTestId('pitfall-add-review-0').parentElement!
    expect(actionBar.className).not.toContain('opacity-0')
  })

  it('自由输入始终可见（就是这份笔记的正文），输入即静默保存', () => {
    const handlers = renderPane({ body: '- 一条坑点' })

    const editor = screen.getByLabelText('坑点笔记正文')
    expect(editor.className).toContain('resize-y')
    fireEvent.change(editor, { target: { value: '- 一条坑点\n\n- 新增一条' } })
    expect(handlers.onBodyChange).toHaveBeenCalledWith('- 一条坑点\n\n- 新增一条')
  })

  it('空笔记也有编辑区，顶部有「按我的笔记考我」', () => {
    const handlers = renderPane({ body: '' })

    expect(screen.getByLabelText('坑点笔记正文')).toBeInTheDocument()
    fireEvent.click(screen.getByTestId('pitfall-quiz-me'))
    expect(handlers.onQuizMe).toHaveBeenCalled()
  })

  it('没有可用复查会话时先说明限制并禁用按钮，保留笔记', () => {
    const handlers = renderPane({
      body: '- 相关性不等于因果性',
      reviewAvailability: {
        status: 'unavailable',
        reason: '这是自由课题，没有可加入的复习会话，笔记会保留。',
      },
    })

    const button = screen.getByTestId('pitfall-add-review-0')
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('aria-describedby', 'pitfall-review-restriction')
    const restriction = screen.getByTestId('pitfall-review-restriction')
    expect(restriction).toHaveAttribute('role', 'status')
    expect(restriction).toHaveTextContent('这是自由课题，没有可加入的复习会话，笔记会保留。')
    expect(screen.getByLabelText('坑点笔记正文')).toHaveValue('- 相关性不等于因果性')

    fireEvent.click(button)
    expect(handlers.onAddToReview).not.toHaveBeenCalled()
  })

  it('无会话时指引是切到线程内巩固测验的动作按钮，不是 /analysis 外链', () => {
    const handlers = renderPane({
      body: '- 相关性不等于因果性',
      reviewAvailability: {
        status: 'unavailable',
        reason: '这次学习还没有关联复习会话，请切到「2. 巩固测验」开始一次挑战。',
        guide: { target: 'quiz', label: '去「2. 巩固测验」开始一次挑战' },
      },
    })

    const guide = screen.getByTestId('pitfall-review-guide')
    expect(guide.tagName).toBe('BUTTON')
    expect(guide).toHaveTextContent('去「2. 巩固测验」开始一次挑战')
    expect(guide).not.toHaveAttribute('href')
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getByTestId('pitfall-add-review-0')).toBeDisabled()

    fireEvent.click(guide)
    expect(handlers.onOpenQuizForReview).toHaveBeenCalledTimes(1)
  })

  it('资料失效时只说明限制，没有任何引导入口', () => {
    renderPane({
      body: '- 相关性不等于因果性',
      reviewAvailability: {
        status: 'unavailable',
        reason: '这次学习还没有关联复习会话，而且原资料已缺失，暂时不能从这里开始复习；笔记会保留。',
      },
    })

    expect(screen.queryByTestId('pitfall-review-guide')).not.toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getByTestId('pitfall-review-restriction')).toHaveTextContent('笔记会保留')
    expect(screen.getByTestId('pitfall-add-review-0')).toBeDisabled()
  })
})
