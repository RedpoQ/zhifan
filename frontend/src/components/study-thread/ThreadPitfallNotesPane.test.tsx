import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadPitfallNotesPane } from '@/components/study-thread/ThreadPitfallNotesPane'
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
    onRecoverNote: vi.fn(),
    ...overrides.handlers,
  }
  render(
    <ThreadPitfallNotesPane
      noteState={overrides.body === undefined && overrides.handlers ? noteState('') : noteState(body)}
      draft={draftOf(body)}
      candidates={overrides.candidates ?? []}
      showEmptyHint={false}
      reviewNotice={null}
      recoveringNote={false}
      recoverNoteError={null}
      {...handlers}
    />,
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

  it('扁平笔记流按条目渲染，锚点可回跳、悬停动作可加入复查或删除', () => {
    const handlers = renderPane({
      body: ['- 相关性不等于因果性', '  出处：原文第 3 页 · 段落 chunk-7', '', '第二段理解'].join('\n'),
    })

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
    // 悬停才显隐：默认是透明，不是隐藏（键盘聚焦时也能出现）
    const actionBar = screen.getByTestId('pitfall-add-review-0').parentElement!
    expect(actionBar.className).toContain('opacity-0')
    expect(actionBar.className).toContain('group-hover:opacity-100')
    expect(actionBar.className).toContain('focus-within:opacity-100')
  })

  it('有条目时正文编辑器默认收起，自由输入可展开并静默保存', () => {
    const handlers = renderPane({ body: '- 一条坑点' })

    expect(screen.queryByLabelText('坑点笔记正文')).not.toBeInTheDocument()
    fireEvent.click(screen.getByTestId('pitfall-editor-toggle'))
    const editor = screen.getByLabelText('坑点笔记正文')
    fireEvent.change(editor, { target: { value: '- 一条坑点\n\n- 新增一条' } })
    expect(handlers.onBodyChange).toHaveBeenCalledWith('- 一条坑点\n\n- 新增一条')
  })

  it('空笔记直接给编辑区（没有条目时不需要先展开），顶部有「按我的笔记考我」', () => {
    const handlers = renderPane({ body: '' })

    expect(screen.getByLabelText('坑点笔记正文')).toBeInTheDocument()
    fireEvent.click(screen.getByTestId('pitfall-quiz-me'))
    expect(handlers.onQuizMe).toHaveBeenCalled()
  })
})
