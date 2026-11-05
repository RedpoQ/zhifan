import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createNote, listNotes } from '@/lib/clients/notes'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { NotesPage } from './NotesPage'

vi.mock('@/lib/clients/notes', () => ({ listNotes: vi.fn(), createNote: vi.fn() }))

const listNotesMock = vi.mocked(listNotes)
const createNoteMock = vi.mocked(createNote)

function LocationProbe() {
  return <output data-testid="path">{useLocation().pathname}</output>
}

function renderNotes() {
  return render(<MemoryRouter><NotesPage /><LocationProbe /></MemoryRouter>)
}

const NOTE = {
  id: 'note_1',
  title: '二分查找要点',
  bodyMarkdown: '# 要点',
  revision: 4,
  createdAt: '2026-11-01T00:00:00Z',
  updatedAt: '2026-11-02T00:00:00Z',
  deletedAt: null,
  folderId: null,
}

beforeEach(() => {
  vi.clearAllMocks()
  workspaceStore.reset()
  listNotesMock.mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 })
})

describe('NotesPage', () => {
  it('lists notes and opens them in the shared workspace instead of a page-local editor', async () => {
    listNotesMock.mockResolvedValue({ items: [NOTE], total: 1, limit: 50, offset: 0 })
    renderNotes()

    const open = await screen.findByRole('button', { name: '打开' })
    fireEvent.click(open)

    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('/learning'))
    const pane = workspaceStore.getSnapshot().layout.panes.pane_1!
    expect(pane.tabs).toHaveLength(1)
    expect(pane.tabs[0]!.content).toEqual({ kind: 'note', id: 'note_1', revision: 4 })
  })

  it('offers a real "new note" entry and keeps it out of the empty-state-only path', async () => {
    createNoteMock.mockResolvedValue({
      status: 'applied',
      resourceIds: ['note_new'],
      revisions: { note_new: 1 },
      note: { ...NOTE, id: 'note_new', title: '未命名笔记', revision: 1 },
    })
    renderNotes()

    expect(await screen.findByTestId('notes-empty')).toBeInTheDocument()
    const buttons = screen.getAllByRole('button', { name: '新建笔记' })
    expect(buttons).toHaveLength(2)
    fireEvent.click(buttons[1]!)

    await waitFor(() => expect(createNoteMock).toHaveBeenCalledWith({ title: '未命名笔记' }))
    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('/learning'))
    expect(workspaceStore.getSnapshot().layout.panes.pane_1!.tabs[0]!.content).toEqual({
      kind: 'note',
      id: 'note_new',
      revision: 1,
    })
  })

  it('reports a read failure instead of an empty list', async () => {
    listNotesMock.mockRejectedValue(new Error('笔记接口不可用'))
    renderNotes()

    expect(await screen.findByText('读取笔记失败：笔记接口不可用')).toBeInTheDocument()
    expect(screen.queryByTestId('notes-empty')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument()
  })
})
