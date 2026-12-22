import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ExternalLearningForm } from '@/components/goals/ExternalLearningForm'
import { NoteView } from '@/components/notes/NoteView'
import { ExternalSourceTabContent } from '@/components/workspace-host/ExternalSourceTabContent'
import { GoalApiError } from '@/lib/clients/goals'
import { NotesApiError, type NoteRecord } from '@/lib/clients/notes'
import { noteDraftStore } from '@/lib/notes/editor-adapter'
import { createWorkspaceStore } from '@/lib/workspace/workspace-store'
import { openContent } from '@/lib/workspace/open-content'
import { workspaceStore } from '@/lib/workspace/workspace-store'

const mockRecordExternalReport = vi.fn()
const mockCreateExternalLearningRecord = vi.fn()
const mockGetExternalLearningRecord = vi.fn()
const mockGetNote = vi.fn()
const mockCreateNote = vi.fn()
const mockSaveNoteWithExternalRecord = vi.fn()
const mockUpdateNote = vi.fn()
const mockAttachExternalSource = vi.fn()
const mockDetachExternalSource = vi.fn()
const mockListReviewSessions = vi.fn()

vi.mock('@/lib/clients/goals', async () => {
  const actual = await vi.importActual<typeof import('@/lib/clients/goals')>('@/lib/clients/goals')
  return {
    ...actual,
    recordExternalReport: (...args: unknown[]) => mockRecordExternalReport(...args),
    createExternalLearningRecord: (...args: unknown[]) => mockCreateExternalLearningRecord(...args),
    getExternalLearningRecord: (...args: unknown[]) => mockGetExternalLearningRecord(...args),
  }
})

vi.mock('@/lib/clients/notes', async () => {
  const actual = await vi.importActual<typeof import('@/lib/clients/notes')>('@/lib/clients/notes')
  return {
    ...actual,
    getNote: (...args: unknown[]) => mockGetNote(...args),
    createNote: (...args: unknown[]) => mockCreateNote(...args),
    saveNoteWithExternalRecord: (...args: unknown[]) => mockSaveNoteWithExternalRecord(...args),
    updateNote: (...args: unknown[]) => mockUpdateNote(...args),
    attachNoteExternalSource: (...args: unknown[]) => mockAttachExternalSource(...args),
    detachNoteExternalSource: (...args: unknown[]) => mockDetachExternalSource(...args),
  }
})

vi.mock('@/lib/clients/review', () => ({
  listReviewSessions: (...args: unknown[]) => mockListReviewSessions(...args),
}))

vi.mock('@/components/notes/NoteOrganizer', () => ({
  NoteOrganizer: () => <div data-testid="note-organizer-stub" />,
}))

const BASE_NOTE: NoteRecord = {
  id: 'note_ext_1',
  title: '外部来源测试笔记',
  bodyMarkdown: '原有笔记内容',
  revision: 3,
  createdAt: '2026-11-23T00:00:00Z',
  updatedAt: '2026-11-23T00:00:00Z',
  deletedAt: null,
  folderId: null,
  externalSources: [
    { recordId: 'rec_avail_1', status: 'available' },
    { recordId: 'rec_miss_1', status: 'missing' },
  ],
}

describe('FE-EXT-UI-01 external learning sources flow', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    workspaceStore.reset()
    noteDraftStore.clear({ kind: 'note', id: 'note_ext_1' })
    mockListReviewSessions.mockResolvedValue({ items: [], total: 0 })
  })

  it('preserves leading/trailing whitespace, newlines, and Unicode and reuses dedupeKey on retry', async () => {
    const rawText = '  第一行\n\t第二行 😊  \n'
    mockRecordExternalReport
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce({
        status: 'applied',
        parse: {
          rawText,
          occurredOn: null,
          occurredOnSource: null,
          durationMinutes: null,
          durationParts: [],
          topics: [],
          quantities: [],
          accuracyPercent: null,
          reportedPercentages: [],
          reportedScores: [],
          unparsedText: null,
          assumptions: [],
          ambiguities: [],
          sourceType: 'user_report',
          verification: 'not_verified',
          capabilityClaim: null,
        },
        activity: { id: 'act_1', activityKind: 'external', goalIds: [], status: 'completed', resources: [] },
        record: {
          id: 'rec_saved_1',
          activityId: 'act_1',
          rawText,
          parsed: {},
          occurredOn: null,
          timezone: null,
          reportedAt: '2026-11-23T00:00:00Z',
          sourceType: 'user_report',
          dedupeKey: 'k1',
          createdAt: '2026-11-23T00:00:00Z',
          verification: 'not_verified',
        },
        verification: 'not_verified',
        capabilityClaim: null,
      })

    render(<ExternalLearningForm />)

    const textarea = screen.getByLabelText('外部学习原话')
    fireEvent.change(textarea, { target: { value: rawText } })
    fireEvent.click(screen.getByRole('button', { name: '保存记录' }))

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('network down'))
    const firstCall = mockRecordExternalReport.mock.calls[0]?.[0] as { rawText: string; dedupeKey: string }
    expect(firstCall.rawText).toBe(rawText)

    // Retry without editing: must send exact same rawText and dedupeKey
    fireEvent.click(screen.getByRole('button', { name: '保存记录' }))
    await waitFor(() => expect(screen.getByTestId('external-learning-saved')).toBeInTheDocument())
    const secondCall = mockRecordExternalReport.mock.calls[1]?.[0] as { rawText: string; dedupeKey: string }
    expect(secondCall.rawText).toBe(rawText)
    expect(secondCall.dedupeKey).toBe(firstCall.dedupeKey)
    expect(screen.getByTestId('external-learning-saved')).toHaveAttribute('data-record-id', 'rec_saved_1')
    expect(screen.getByTestId('external-learning-saved')).not.toHaveTextContent('Record ID:')
    expect(document.body.textContent ?? '').not.toContain('Unicode')
    expect(document.body.textContent ?? '').not.toContain('确定性规则')
  })

  it('shows available/missing sources, detaches missing source, and preserves draft on 409 conflict', async () => {
    mockGetNote.mockResolvedValue(BASE_NOTE)
    mockDetachExternalSource.mockResolvedValueOnce({ recordId: 'rec_miss_1', status: 'applied' })
    mockAttachExternalSource.mockRejectedValueOnce(
      new NotesApiError('REVISION_CONFLICT', '版本冲突', 409, { currentRevision: 5 }),
    )

    render(
      <MemoryRouter>
        <NoteView
          content={{ kind: 'note', id: 'note_ext_1', revision: 3 }}
          paneId="pane_1"
          tabId="tab_1"
          active
          adapter={null}
        />
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByTestId('note-external-sources')).toBeInTheDocument())
    expect(screen.getByTestId('note-external-source-rec_avail_1')).toHaveAttribute('data-source-status', 'available')
    expect(screen.getByTestId('note-external-source-rec_miss_1')).toHaveAttribute('data-source-status', 'missing')

    // Detach missing source
    fireEvent.click(screen.getByTestId('detach-external-source-rec_miss_1'))
    await waitFor(() => expect(mockDetachExternalSource).toHaveBeenCalledWith('note_ext_1', 'rec_miss_1', 3))
    // 草稿监听在 `useEffect` 里挂上，`findByTestId` 只证明 DOM 已提交。若在
    // `data-editor-ready` 之前就 `fireEvent.input`，事件打进还没有监听的 textarea，
    // 共享草稿里什么都没有——CI 负载高时就是这样失败的（本地能过）。这里等到组件
    // 为这个时序暴露的就绪标记，与本文件另外两处保持一致。
    const editor = await waitFor(() => {
      const el = screen.getByTestId('note-editor') as HTMLTextAreaElement
      expect(el).toHaveAttribute('data-editor-ready', 'true')
      return el
    })

    // Edit note draft, then hit 409 on attach: unsaved draft must remain intact
    fireEvent.input(editor, { target: { value: '未保存的新草稿' } })
    expect(noteDraftStore.get({ kind: 'note', id: 'note_ext_1' })?.text).toBe('未保存的新草稿')

    fireEvent.change(screen.getByTestId('attach-external-source-input'), { target: { value: 'rec_new_2' } })
    fireEvent.click(screen.getByTestId('attach-external-source-submit'))

    await waitFor(() => expect(screen.getByTestId('note-conflict')).toBeInTheDocument())
    expect(editor.value).toBe('未保存的新草稿')
    expect(noteDraftStore.get({ kind: 'note', id: 'note_ext_1' })?.text).toBe('未保存的新草稿')
  })

  it('opens multiple distinct external records independently in workspace without overwriting tabs', () => {
    const store = createWorkspaceStore()
    const noteTab = openContent({ kind: 'note', id: 'note_ext_1' }, store)
    const extTab1 = openContent({ kind: 'external', id: 'rec_1' }, store)
    const extTab2 = openContent({ kind: 'external', id: 'rec_2' }, store)

    expect(extTab1.tabId).not.toBe(noteTab.tabId)
    expect(extTab2.tabId).not.toBe(extTab1.tabId)
    const pane = store.getSnapshot().layout.panes[noteTab.paneId]
    expect(pane.tabs.map((t) => t.content)).toEqual([
      { kind: 'note', id: 'note_ext_1' },
      { kind: 'external', id: 'rec_1' },
      { kind: 'external', id: 'rec_2' },
    ])
  })

  it('distinguishes 404 missing from network failure and preserves verbatim rawText in ExternalSourceTabContent', async () => {
    const verbatim = '  前导空格\n正文 🔥  '
    mockGetExternalLearningRecord
      .mockResolvedValueOnce({
        id: 'rec_1',
        activityId: 'act_1',
        rawText: verbatim,
        parsed: { durationMinutes: 25 },
        occurredOn: '2026-11-23',
        timezone: null,
        reportedAt: '2026-11-23T08:00:00Z',
        sourceType: 'user_report',
        dedupeKey: 'k1',
        createdAt: '2026-11-23T08:00:00Z',
        verification: 'not_verified',
      })
      .mockRejectedValueOnce(new GoalApiError('记录不存在', 'RESOURCE_NOT_FOUND', 404))
      .mockRejectedValueOnce(new Error('timeout'))

    const { rerender } = render(
      <ExternalSourceTabContent
        content={{ kind: 'external', id: 'rec_1' }}
        paneId="p1"
        tabId="t1"
        active
        adapter={null}
      />,
    )

    await waitFor(() => expect(screen.getByTestId('external-source-raw-text')).toBeInTheDocument())
    expect(screen.getByTestId('external-source-raw-text').textContent).toBe(verbatim)

    rerender(
      <ExternalSourceTabContent
        content={{ kind: 'external', id: 'rec_missing' }}
        paneId="p1"
        tabId="t2"
        active
        adapter={null}
      />,
    )
    await waitFor(() => expect(screen.getByTestId('external-source-missing')).toBeInTheDocument())

    rerender(
      <ExternalSourceTabContent
        content={{ kind: 'external', id: 'rec_err' }}
        paneId="p1"
        tabId="t3"
        active
        adapter={null}
      />,
    )
    await waitFor(() => expect(screen.getByTestId('external-source-error')).toBeInTheDocument())
  })

  it('captures CRLF from clipboardData in record mode and calls createExternalLearningRecord', async () => {
    const crlfRaw = '  第一行\r\n第二行 😊  '
    mockCreateExternalLearningRecord.mockResolvedValueOnce({
      status: 'applied',
      activity: { id: 'act_2', activityKind: 'external', goalIds: [], status: 'completed', resources: [] },
      record: {
        id: 'rec_crlf_1',
        activityId: 'act_2',
        rawText: crlfRaw,
        parsed: {},
        occurredOn: null,
        timezone: null,
        reportedAt: '2026-11-23T08:00:00Z',
        sourceType: 'user_report',
        dedupeKey: 'k_crlf',
        createdAt: '2026-11-23T08:00:00Z',
        verification: 'not_verified',
      },
    })

    render(<ExternalLearningForm mode="record" />)
    const textarea = screen.getByTestId('external-learning-raw-input')
    fireEvent.paste(textarea, {
      clipboardData: {
        getData: (type: string) => (type === 'text/plain' ? crlfRaw : ''),
      },
    })

    expect(screen.getByTestId('external-learning-crlf-preserved')).toBeInTheDocument()
    fireEvent.click(screen.getByTestId('external-learning-save'))

    await waitFor(() => expect(mockCreateExternalLearningRecord).toHaveBeenCalledTimes(1))
    const payload = mockCreateExternalLearningRecord.mock.calls[0]?.[0] as { rawText: string }
    expect(payload.rawText).toBe(crlfRaw)
  })

  it('keeps externalSources visible after NoteView saveDraft', async () => {
    mockGetNote
      .mockResolvedValueOnce(BASE_NOTE)
      .mockResolvedValueOnce({ ...BASE_NOTE, revision: 4, bodyMarkdown: '已保存正文' })
    mockUpdateNote.mockResolvedValueOnce({
      status: 'applied',
      resourceIds: [BASE_NOTE.id],
      revisions: { [BASE_NOTE.id]: 4 },
      note: {
        id: BASE_NOTE.id,
        title: BASE_NOTE.title,
        bodyMarkdown: '已保存正文',
        revision: 4,
        createdAt: BASE_NOTE.createdAt,
        updatedAt: '2026-11-23T09:00:00Z',
        deletedAt: null,
        folderId: null,
      },
    })

    render(
      <MemoryRouter>
        <NoteView
          content={{ kind: 'note', id: 'note_ext_1', revision: 3 }}
          paneId="pane_1"
          tabId="tab_1"
          active
          adapter={null}
        />
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByTestId('note-external-source-rec_avail_1')).toBeInTheDocument())
    const editor = await waitFor(() => {
      const el = screen.getByTestId('note-editor') as HTMLTextAreaElement
      expect(el).toHaveAttribute('data-editor-ready', 'true')
      return el
    })
    fireEvent.input(editor, { target: { value: '已保存正文' } })
    await waitFor(() => expect(screen.getByTestId('note-save')).not.toBeDisabled())
    fireEvent.click(screen.getByTestId('note-save'))

    await waitFor(() => expect(mockUpdateNote).toHaveBeenCalled())
    expect(screen.getByTestId('note-external-source-rec_avail_1')).toBeInTheDocument()
    expect(screen.getByTestId('note-external-source-rec_miss_1')).toBeInTheDocument()
  })

  it('preserves B typed in ExternalLearningForm while A save is in-flight', async () => {
    let resolveSave!: (value: unknown) => void
    mockCreateExternalLearningRecord.mockImplementationOnce(
      () => new Promise((resolve) => { resolveSave = resolve }),
    )

    render(<ExternalLearningForm mode="record" />)
    const textarea = screen.getByTestId('external-learning-raw-input') as HTMLTextAreaElement
    fireEvent.change(textarea, { target: { value: 'Text A' } })
    fireEvent.click(screen.getByTestId('external-learning-save'))

    // While POST for A is in-flight, user types B
    fireEvent.change(textarea, { target: { value: 'Text B' } })
    expect(textarea.value).toBe('Text B')

    resolveSave({
      status: 'applied',
      activity: { id: 'act_a', activityKind: 'external', goalIds: [], status: 'completed', resources: [] },
      record: {
        id: 'rec_a',
        activityId: 'act_a',
        rawText: 'Text A',
        parsed: {},
        occurredOn: null,
        timezone: null,
        reportedAt: '2026-11-23T08:00:00Z',
        sourceType: 'user_report',
        dedupeKey: 'k_a',
        createdAt: '2026-11-23T08:00:00Z',
        verification: 'not_verified',
      },
    })

    await waitFor(() => expect(screen.getByTestId('external-learning-saved')).toBeInTheDocument())
    expect(textarea.value).toBe('Text B')
  })

  it('keeps NoteView dirty and save enabled if B is typed while A is saving in-flight', async () => {
    let resolvePut!: (value: unknown) => void
    mockGetNote
      .mockResolvedValueOnce(BASE_NOTE)
      .mockResolvedValueOnce({ ...BASE_NOTE, revision: 4, bodyMarkdown: 'Body A' })
    mockUpdateNote.mockImplementationOnce(
      () => new Promise((resolve) => { resolvePut = resolve }),
    )

    render(
      <MemoryRouter>
        <NoteView
          content={{ kind: 'note', id: 'note_ext_1', revision: 3 }}
          paneId="pane_1"
          tabId="tab_1"
          active
          adapter={null}
        />
      </MemoryRouter>,
    )

    const editor = await waitFor(() => {
      const el = screen.getByTestId('note-editor') as HTMLTextAreaElement
      expect(el).toHaveAttribute('data-editor-ready', 'true')
      return el
    })
    fireEvent.input(editor, { target: { value: 'Body A' } })
    await waitFor(() => expect(screen.getByTestId('note-save')).not.toBeDisabled())
    fireEvent.click(screen.getByTestId('note-save'))

    // While PUT for A is in-flight, user edits B
    fireEvent.input(editor, { target: { value: 'Body B' } })
    expect(noteDraftStore.get({ kind: 'note', id: 'note_ext_1' })?.text).toBe('Body B')

    resolvePut({
      status: 'applied',
      resourceIds: [BASE_NOTE.id],
      revisions: { [BASE_NOTE.id]: 4 },
      note: {
        id: BASE_NOTE.id,
        title: BASE_NOTE.title,
        bodyMarkdown: 'Body A',
        revision: 4,
        createdAt: BASE_NOTE.createdAt,
        updatedAt: '2026-11-23T09:00:00Z',
        deletedAt: null,
        folderId: null,
      },
    })

    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveAttribute('data-state', 'dirty'))
    expect(editor.value).toBe('Body B')
    expect(screen.getByTestId('note-save')).not.toBeDisabled()
    expect(noteDraftStore.isDirty({ kind: 'note', id: 'note_ext_1' })).toBe(true)
  })

  it('preserves unedited CRLF line endings when editing after paste via keyboard', async () => {
    const crlfRaw = '\r\n  pasted line A\r\nline B  \r\n'
    const expectedAfterInsert = '\r\n  pasted! line A\r\nline B  \r\n'
    mockCreateExternalLearningRecord.mockResolvedValueOnce({
      status: 'applied',
      activity: { id: 'act_3', activityKind: 'external', goalIds: [], status: 'completed', resources: [] },
      record: {
        id: 'rec_crlf_edit',
        activityId: 'act_3',
        rawText: expectedAfterInsert,
        parsed: {},
        occurredOn: null,
        timezone: null,
        reportedAt: '2026-11-23T08:00:00Z',
        sourceType: 'user_report',
        dedupeKey: 'k_crlf_edit',
        createdAt: '2026-11-23T08:00:00Z',
        verification: 'not_verified',
      },
    })

    render(<ExternalLearningForm mode="record" />)
    const textarea = screen.getByTestId('external-learning-raw-input') as HTMLTextAreaElement
    fireEvent.paste(textarea, {
      clipboardData: {
        getData: (type: string) => (type === 'text/plain' ? crlfRaw : ''),
      },
    })

    // Browser normalizes textarea.value to LF; simulate keyboard insert of '!' on line 1
    fireEvent.change(textarea, { target: { value: '\n  pasted! line A\nline B  \n' } })
    expect(screen.getByTestId('external-learning-crlf-preserved')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('external-learning-save'))
    await waitFor(() => expect(mockCreateExternalLearningRecord).toHaveBeenCalledTimes(1))
    const payload = mockCreateExternalLearningRecord.mock.calls[0]?.[0] as { rawText: string }
    expect(payload.rawText).toBe(expectedAfterInsert)
  })
})

describe('FE-EXT-PROVENANCE-01 external record provenance (#118)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  const savedWrite = (rawText: string) => ({
    status: 'applied' as const,
    activity: { id: 'act_p', activityKind: 'external', goalIds: [], status: 'completed', resources: [] },
    record: {
      id: 'rec_p',
      activityId: 'act_p',
      rawText,
      parsed: {},
      occurredOn: null,
      timezone: null,
      reportedAt: '2026-12-01T00:00:00Z',
      platform: 'B站',
      sourceUrl: 'https://example.com/a',
      sourceType: 'user_report' as const,
      dedupeKey: 'k_p',
      createdAt: '2026-12-01T00:00:00Z',
      verification: 'not_verified' as const,
    },
  })

  it('submits the stated platform and link in record mode', async () => {
    mockCreateExternalLearningRecord.mockResolvedValueOnce(savedWrite('原文'))

    render(<ExternalLearningForm mode="record" />)
    fireEvent.change(screen.getByTestId('external-learning-raw-input'), { target: { value: '原文' } })
    fireEvent.change(screen.getByLabelText('平台'), { target: { value: '  B站  ' } })
    fireEvent.change(screen.getByLabelText('原始链接'), { target: { value: ' https://example.com/a ' } })
    fireEvent.click(screen.getByTestId('external-learning-save'))

    await waitFor(() => expect(mockCreateExternalLearningRecord).toHaveBeenCalledTimes(1))
    const payload = mockCreateExternalLearningRecord.mock.calls[0]?.[0] as {
      platform: string | null
      sourceUrl: string | null
    }
    expect(payload.platform).toBe('B站')
    expect(payload.sourceUrl).toBe('https://example.com/a')
  })

  it('leaves both fields empty when the inputs are blank', async () => {
    mockCreateExternalLearningRecord.mockResolvedValueOnce(savedWrite('原文'))

    render(<ExternalLearningForm mode="record" />)
    fireEvent.change(screen.getByTestId('external-learning-raw-input'), { target: { value: '原文' } })
    fireEvent.change(screen.getByLabelText('平台'), { target: { value: '   ' } })
    fireEvent.click(screen.getByTestId('external-learning-save'))

    await waitFor(() => expect(mockCreateExternalLearningRecord).toHaveBeenCalledTimes(1))
    const payload = mockCreateExternalLearningRecord.mock.calls[0]?.[0] as {
      platform: string | null
      sourceUrl: string | null
    }
    expect(payload.platform).toBeNull()
    expect(payload.sourceUrl).toBeNull()
    expect(screen.getByLabelText('原始链接')).toHaveValue('')
  })

  it('keeps the pasted CRLF text exact while the provenance fields are filled', async () => {
    const crlfRaw = '\r\n\r\n第一段\r\n第二段  \r\n'
    mockCreateExternalLearningRecord.mockResolvedValueOnce(savedWrite(crlfRaw))

    render(<ExternalLearningForm mode="record" />)
    const textarea = screen.getByTestId('external-learning-raw-input')
    fireEvent.paste(textarea, {
      clipboardData: {
        getData: (type: string) => (type === 'text/plain' ? crlfRaw : ''),
      },
    })
    fireEvent.change(screen.getByLabelText('平台'), { target: { value: 'Coursera' } })
    fireEvent.change(screen.getByLabelText('原始链接'), { target: { value: 'https://example.com/c' } })

    expect(screen.getByTestId('external-learning-crlf-preserved')).toBeInTheDocument()
    fireEvent.click(screen.getByTestId('external-learning-save'))

    await waitFor(() => expect(mockCreateExternalLearningRecord).toHaveBeenCalledTimes(1))
    const payload = mockCreateExternalLearningRecord.mock.calls[0]?.[0] as {
      rawText: string
      platform: string | null
      sourceUrl: string | null
    }
    expect(payload.rawText).toBe(crlfRaw)
    expect(payload.platform).toBe('Coursera')
    expect(payload.sourceUrl).toBe('https://example.com/c')
  })

  it('clears the fields after a save and keeps values typed while it was in flight', async () => {
    let resolveSave!: (value: unknown) => void
    mockCreateExternalLearningRecord.mockImplementationOnce(
      () => new Promise((resolve) => { resolveSave = resolve }),
    )

    render(<ExternalLearningForm mode="record" />)
    fireEvent.change(screen.getByTestId('external-learning-raw-input'), { target: { value: '原文' } })
    fireEvent.change(screen.getByLabelText('平台'), { target: { value: 'B站' } })
    fireEvent.click(screen.getByTestId('external-learning-save'))

    // An edit while the request is in flight is not overwritten by the response.
    fireEvent.change(screen.getByLabelText('平台'), { target: { value: 'Coursera' } })
    resolveSave(savedWrite('原文'))

    await waitFor(() => expect(screen.getByTestId('external-learning-saved')).toBeInTheDocument())
    expect(screen.getByLabelText('平台')).toHaveValue('Coursera')
  })

  it('carries both fields on the report route too', async () => {
    mockRecordExternalReport.mockResolvedValueOnce({ ...savedWrite('练了两套听力'), parse: {} })

    render(<ExternalLearningForm />)
    fireEvent.change(screen.getByTestId('external-learning-raw-input'), { target: { value: '练了两套听力' } })
    fireEvent.change(screen.getByLabelText('平台'), { target: { value: 'Cambridge 19' } })
    fireEvent.change(screen.getByLabelText('原始链接'), { target: { value: 'http://example.com/t2' } })
    fireEvent.click(screen.getByTestId('external-learning-save'))

    await waitFor(() => expect(mockRecordExternalReport).toHaveBeenCalledTimes(1))
    const payload = mockRecordExternalReport.mock.calls[0]?.[0] as {
      platform: string | null
      sourceUrl: string | null
    }
    expect(payload.platform).toBe('Cambridge 19')
    expect(payload.sourceUrl).toBe('http://example.com/t2')
  })
})

// ---------------------------------------------------------------------------
// #1184：「保存原文」与「保存为笔记」是两个动作；后者是一条幂等命令。
// ---------------------------------------------------------------------------
describe('FE-EXT-CAPTURE-01 save excerpt with a linked note in one command', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  const captureWrite = (rawText: string, overrides: Record<string, unknown> = {}) => ({
    status: 'applied' as const,
    record: {
      id: 'rec_capture_1',
      activityId: 'act_capture_1',
      rawText,
      parsed: {},
      occurredOn: null,
      timezone: null,
      reportedAt: '2026-12-02T00:00:00Z',
      platform: null,
      sourceUrl: null,
      sourceType: 'user_report' as const,
      dedupeKey: 'k_capture',
      createdAt: '2026-12-02T00:00:00Z',
      verification: 'not_verified' as const,
      ...overrides,
    },
    note: {
      id: 'note_capture_1',
      title: '外部学习笔记',
      bodyMarkdown: rawText,
      revision: 1,
      createdAt: '2026-12-02T00:00:00Z',
      updatedAt: '2026-12-02T00:00:00Z',
      deletedAt: null,
      folderId: null,
      externalSources: [{ recordId: 'rec_capture_1', status: 'available' as const }],
    },
  })

  it('offers two actions and sends the exact excerpt through the single command', async () => {
    const crlfRaw = '  第一行\r\n第二行 😊  '
    mockSaveNoteWithExternalRecord.mockResolvedValueOnce(captureWrite(crlfRaw))

    render(<ExternalLearningForm mode="record" />)
    fireEvent.paste(screen.getByTestId('external-learning-raw-input'), {
      clipboardData: {
        getData: (type: string) => (type === 'text/plain' ? crlfRaw : ''),
      },
    })
    expect(screen.getByRole('button', { name: '保存原文' })).toBeInTheDocument()
    fireEvent.click(screen.getByTestId('external-learning-save-note'))

    const saved = await screen.findByTestId('external-capture-saved')
    expect(saved).toHaveAttribute('data-record-id', 'rec_capture_1')
    expect(saved).toHaveAttribute('data-note-id', 'note_capture_1')
    expect(saved).toHaveTextContent('初始正文就是这段原文')
    expect(screen.getByTestId('external-capture-open-note')).toBeInTheDocument()
    expect(mockCreateExternalLearningRecord).not.toHaveBeenCalled()
    const payload = mockSaveNoteWithExternalRecord.mock.calls[0]?.[0] as {
      rawText: string
      idempotencyKey: string
      title: string
      platform: string | null
      sourceUrl: string | null
    } & Record<string, unknown>
    expect(payload.rawText).toBe(crlfRaw)
    // 不传正文：后端用原文作为笔记初始正文，前端不自造空正文。
    expect(payload).not.toHaveProperty('bodyMarkdown')
    expect(payload.title).toBe('外部学习笔记')
    expect(payload.platform).toBeNull()
    expect(payload.sourceUrl).toBeNull()
    expect(payload.idempotencyKey).toEqual(expect.any(String))
    expect(saved).toHaveTextContent('来源：未知')
  })

  it('keeps the excerpt and the key on retry and shows the readable failure', async () => {
    const rawText = '粘贴的原文'
    mockSaveNoteWithExternalRecord
      .mockRejectedValueOnce(new Error('同一幂等键已被用于不同内容'))
      .mockResolvedValueOnce(captureWrite(rawText))

    render(<ExternalLearningForm mode="record" />)
    fireEvent.change(screen.getByTestId('external-learning-raw-input'), { target: { value: rawText } })
    fireEvent.click(screen.getByTestId('external-learning-save-note'))

    await waitFor(() =>
      expect(screen.getByTestId('external-capture-error')).toHaveTextContent('同一幂等键已被用于不同内容'),
    )
    expect(screen.queryByTestId('external-capture-saved')).not.toBeInTheDocument()
    expect(screen.getByTestId('external-learning-raw-input')).toHaveValue(rawText)

    fireEvent.click(screen.getByTestId('external-learning-save-note'))
    await waitFor(() => expect(screen.getByTestId('external-capture-saved')).toBeInTheDocument())
    expect(screen.queryByTestId('external-capture-error')).not.toBeInTheDocument()
    const first = mockSaveNoteWithExternalRecord.mock.calls[0]?.[0] as { idempotencyKey: string }
    const second = mockSaveNoteWithExternalRecord.mock.calls[1]?.[0] as { idempotencyKey: string }
    expect(second.idempotencyKey).toBe(first.idempotencyKey)
  })

  it('sends the stated source and link and shows them verbatim', async () => {
    mockSaveNoteWithExternalRecord.mockResolvedValueOnce(
      captureWrite('原文', { platform: 'B站', sourceUrl: 'https://example.com/a' }),
    )

    render(<ExternalLearningForm mode="record" />)
    fireEvent.change(screen.getByTestId('external-learning-raw-input'), { target: { value: '原文' } })
    fireEvent.change(screen.getByLabelText('平台'), { target: { value: ' B站 ' } })
    fireEvent.change(screen.getByLabelText('原始链接'), { target: { value: 'https://example.com/a' } })
    fireEvent.click(screen.getByTestId('external-learning-save-note'))

    const saved = await screen.findByTestId('external-capture-saved')
    expect(saved).toHaveTextContent('来源：B站')
    expect(saved).toHaveTextContent('链接：https://example.com/a')
    const payload = mockSaveNoteWithExternalRecord.mock.calls[0]?.[0] as {
      platform: string | null
      sourceUrl: string | null
    }
    expect(payload.platform).toBe('B站')
    expect(payload.sourceUrl).toBe('https://example.com/a')
  })

  it('still saves the excerpt alone through the existing record entry', async () => {
    mockCreateExternalLearningRecord.mockResolvedValueOnce(captureWrite('只看原文'))

    render(<ExternalLearningForm mode="record" />)
    fireEvent.change(screen.getByTestId('external-learning-raw-input'), { target: { value: '只看原文' } })
    fireEvent.click(screen.getByTestId('external-learning-save'))

    await waitFor(() => expect(screen.getByTestId('external-learning-saved')).toBeInTheDocument())
    expect(mockCreateExternalLearningRecord).toHaveBeenCalledTimes(1)
    expect(mockSaveNoteWithExternalRecord).not.toHaveBeenCalled()
  })
})
