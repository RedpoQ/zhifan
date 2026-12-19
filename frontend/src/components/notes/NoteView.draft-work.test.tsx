/**
 * V4 A12 轻量草稿与作品：只对选中一步求提示、保存独立/看过提示的自述尝试、
 * 重开恢复，并证明私有草稿不会自动外发或写正式判定。
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NoteView } from './NoteView'
import { NoteDraftWorkPanel } from './NoteDraftWorkPanel'
import { listReviewSessions } from '@/lib/clients/review'
import type { DraftHintSnapshot } from '@/lib/agent/session-store'
import { createNoteViewAdapter, noteDraftStore } from '@/lib/notes/editor-adapter'
import type { ContentRef } from '@/lib/workspace/content-ref'

const agentSessionMock = vi.hoisted(() => {
  let snapshot: DraftHintSnapshot = { status: 'idle' }
  const listeners = new Set<() => void>()
  return {
    askDraftStep: vi.fn(),
    stopDraftHint: vi.fn(),
    subscribeDraftHint(listener: () => void) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    getDraftHint() {
      return snapshot
    },
    setDraftHint(next: DraftHintSnapshot) {
      snapshot = next
      for (const listener of listeners) listener()
    },
  }
})

vi.mock('@/lib/agent/session-store', () => ({ agentSession: agentSessionMock }))

const askDraftStepMock = agentSessionMock.askDraftStep
const stopDraftHintMock = agentSessionMock.stopDraftHint

const BODY = [
  '第一步：设 $x>0$',
  '',
  '第二步：展开 $(x+1)^2 = x^2 + 2x + 1$',
  '',
  '第三步：比较系数',
].join('\n')

const NOTE_BODY = BODY

const NOTE = {
  id: 'note-draft-1',
  title: '草稿与推导',
  bodyMarkdown: NOTE_BODY,
  revision: 1,
  createdAt: '2026-12-16T08:00:00+00:00',
  updatedAt: '2026-12-16T08:00:00+00:00',
  deletedAt: null,
}

const REF: ContentRef = { kind: 'note', id: NOTE.id, revision: NOTE.revision }

type Call = { method: string; path: string; body: Record<string, unknown> | null }
type StoredResponse = {
  id: string
  sessionId: string
  promptId: string | null
  body: string
  selfAssessment: null
  selfAssessmentSource: null
  sourceType: string
  hintUsed: boolean
  hintState: null
  occurredAt: string
  observationId: null
  createdAt: string
  feedbacks: never[]
  verification: null
  capabilityConclusion: null
  dedupeKey?: string | null
}
type StoredSession = {
  id: string
  noteId: string
  noteRevision: number
  state: 'prepared' | 'active' | 'completed' | 'abandoned'
  revision: number
  title: string
  responses: StoredResponse[]
  idempotencyKey?: string | null
}

function sessionView(session: StoredSession, includeRecords: boolean) {
  const summary = {
    id: session.id,
    scopeKind: 'note',
    scope: { noteId: session.noteId, noteRevision: session.noteRevision },
    state: session.state,
    revision: session.revision,
    activityId: null,
    title: session.title,
    createdAt: '2026-12-16T08:01:00+00:00',
    updatedAt: '2026-12-16T08:02:00+00:00',
    startedAt: session.state === 'prepared' ? null : '2026-12-16T08:01:30+00:00',
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
  }
  if (!includeRecords) return summary
  return {
    ...summary,
    records: {
      prompts: [],
      hints: [],
      responses: session.responses,
      teachingSegments: [],
    },
  }
}

function stubBackend(initial?: {
  sessions?: StoredSession[]
  failCloseAfterApply?: boolean
  failActivateBeforeApply?: number
  failResponseBeforeApply?: number
  failCloseBeforeApply?: number
}) {
  const calls: Call[] = []
  const note = { ...NOTE, bodyMarkdown: NOTE_BODY }
  const sessions: StoredSession[] = initial?.sessions ?? []
  let nextSession = sessions.length + 1
  let nextResponse = 1
  let failNextClose = initial?.failCloseAfterApply === true
  let failActivateRemaining = initial?.failActivateBeforeApply ?? 0
  let failResponseRemaining = initial?.failResponseBeforeApply ?? 0
  let failCloseRemaining = initial?.failCloseBeforeApply ?? 0
  const sessionKeys = new Map<string, StoredSession>()
  const responseKeys = new Map<string, StoredResponse>()

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input))
    const path = url.pathname
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null
    calls.push({ method, path, body })
    const json = (payload: unknown, status = 200) =>
      new Response(JSON.stringify(payload), {
        status,
        headers: { 'Content-Type': 'application/json' },
      })
    const revisionConflict = () =>
      json(
        { detail: { code: 'REVISION_CONFLICT', message: '复习会话状态已变化，请重新读取。' } },
        409,
      )
    const invalidTransition = (message: string) =>
      json({ detail: { code: 'INVALID_SESSION_TRANSITION', message } }, 409)

    if (path === '/api/notes/folders') return json({ items: [], unfiledCount: 0 })
    if (path === '/api/notes/tags') return json({ items: [] })
    if (path === '/api/goals') return json({ goals: [], total: 0 })
    if (path.endsWith('/links')) return json({ items: [], total: 0, revision: 1 })
    if (path.endsWith('/backlinks')) return json({ items: [], total: 0 })

    if (path === `/api/notes/${NOTE.id}` && method === 'GET') return json(note)
    if (path === `/api/notes/${NOTE.id}` && method === 'PUT') {
      if (body?.expectedRevision !== note.revision) {
        return json(
          { detail: { code: 'REVISION_CONFLICT', message: '笔记已在别处更新。' } },
          409,
        )
      }
      note.revision += 1
      note.bodyMarkdown = String(body?.bodyMarkdown ?? note.bodyMarkdown)
      if (typeof body?.title === 'string') note.title = body.title
      return json({ status: 'applied', note })
    }

    if (path === '/api/review-sessions' && method === 'GET') {
      const statesParam = url.searchParams.get('states')
      const states = statesParam ? statesParam.split(',') : null
      const limitParam = url.searchParams.get('limit')
      const limit = limitParam ? Number(limitParam) : null
      // 与后端排序一致：新会话在前；states 在窗口之前筛选。
      const filtered = [...sessions]
        .reverse()
        .filter((session) => !states || states.includes(session.state))
      const window = limit !== null ? filtered.slice(0, limit) : filtered
      return json({ sessions: window.map((session) => sessionView(session, false)) })
    }
    if (path === '/api/review-sessions' && method === 'POST') {
      // 幂等键重放：同一键直接返回既有会话（可能已经收尾），不建第二条。
      const key = typeof body?.idempotencyKey === 'string' ? body.idempotencyKey : null
      const prior = key ? sessionKeys.get(key) : undefined
      if (prior) {
        return json({ status: 'already_applied', session: sessionView(prior, true) })
      }
      const scope = (body?.scope ?? {}) as Record<string, unknown>
      const session: StoredSession = {
        id: `session_${nextSession++}`,
        noteId: String(scope.noteId ?? ''),
        noteRevision: Number(scope.noteRevision ?? 1),
        state: 'prepared',
        revision: 1,
        title: String(body?.title ?? ''),
        responses: [],
        idempotencyKey: key,
      }
      sessions.push(session)
      if (key) sessionKeys.set(key, session)
      return json({ status: 'applied', session: sessionView(session, true) })
    }
    const detail = path.match(/^\/api\/review-sessions\/([^/]+)$/)
    if (detail && method === 'GET') {
      const session = sessions.find((item) => item.id === detail[1])
      if (!session) return json({ detail: { code: 'RESOURCE_NOT_FOUND', message: '不存在' } }, 404)
      return json(sessionView(session, true))
    }
    const activate = path.match(/^\/api\/review-sessions\/([^/]+)\/activate$/)
    if (activate && method === 'POST') {
      const session = sessions.find((item) => item.id === activate[1])
      if (!session) return json({ detail: { code: 'RESOURCE_NOT_FOUND', message: '不存在' } }, 404)
      if (failActivateRemaining > 0) {
        failActivateRemaining -= 1
        return json({ detail: { code: 'INTERNAL_ERROR', message: '开始复习失败。' } }, 500)
      }
      if (body?.expectedRevision !== session.revision) return revisionConflict()
      if (session.state !== 'prepared') return invalidTransition('不能从当前状态开始复习。')
      session.state = 'active'
      session.revision += 1
      return json(sessionView(session, true))
    }
    const close = path.match(/^\/api\/review-sessions\/([^/]+)\/close$/)
    if (close && method === 'POST') {
      const session = sessions.find((item) => item.id === close[1])
      if (!session) return json({ detail: { code: 'RESOURCE_NOT_FOUND', message: '不存在' } }, 404)
      if (failCloseRemaining > 0) {
        failCloseRemaining -= 1
        return json({ detail: { code: 'INTERNAL_ERROR', message: '收尾请求失败。' } }, 500)
      }
      // 与后端一致：close 必须带正确 revision，且不是所有状态都能再关一次。
      if (body?.expectedRevision !== session.revision) return revisionConflict()
      const target = body?.state === 'abandoned' ? 'abandoned' : 'completed'
      const allowed = session.state === 'active' ||
        (session.state === 'prepared' && target === 'abandoned')
      if (!allowed) return invalidTransition(`不能从 ${session.state} 变为 ${target}。`)
      session.state = target
      session.revision += 1
      if (failNextClose) {
        // 模拟响应丢失：服务端已经收尾，但这一次请求以网络错误结束。
        failNextClose = false
        throw new TypeError('Failed to fetch')
      }
      return json(sessionView(session, true))
    }
    const response = path.match(/^\/api\/review-sessions\/([^/]+)\/responses$/)
    if (response && method === 'POST') {
      const session = sessions.find((item) => item.id === response[1])
      if (!session) return json({ detail: { code: 'RESOURCE_NOT_FOUND', message: '不存在' } }, 404)
      if (failResponseRemaining > 0) {
        failResponseRemaining -= 1
        return json({ detail: { code: 'INTERNAL_ERROR', message: '记录回答失败。' } }, 500)
      }
      // 与后端一致：dedupeKey 重放先于状态校验，直接返回已记录的回答。
      const dedupeKey = typeof body?.dedupeKey === 'string' ? body.dedupeKey : null
      const prior = dedupeKey ? responseKeys.get(dedupeKey) : undefined
      if (prior) return json({ status: 'already_applied', response: prior })
      if (session.state !== 'active') return invalidTransition('只有进行中的复习会话可以记录回答。')
      const stored: StoredResponse = {
        id: `response_${nextResponse++}`,
        sessionId: session.id,
        promptId: null,
        body: String(body?.body ?? ''),
        selfAssessment: null,
        selfAssessmentSource: null,
        sourceType: String(body?.sourceType ?? 'user_report'),
        hintUsed: body?.hintUsed === true,
        hintState: null,
        occurredAt: '2026-12-16T08:03:00+00:00',
        observationId: null,
        createdAt: '2026-12-16T08:03:00+00:00',
        feedbacks: [],
        verification: null,
        capabilityConclusion: null,
        dedupeKey,
      }
      session.responses.push(stored)
      if (dedupeKey) responseKeys.set(dedupeKey, stored)
      return json({ status: 'applied', response: stored })
    }
    return json({ detail: { code: 'UNEXPECTED', message: `${method} ${path}` } }, 500)
  })
  vi.stubGlobal('fetch', fetchMock)
  return { calls, note, sessions }
}

async function renderNote() {
  const adapter = createNoteViewAdapter({ paneId: 'pane_1', tabId: 'tab_1' })
  await adapter.load(REF)
  const view = render(
    <NoteView content={REF} paneId="pane_1" tabId="tab_1" active adapter={adapter} />,
  )
  const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
  await waitFor(() => expect(editor).toHaveAttribute('data-editor-ready', 'true'))
  return { view, editor }
}

async function openHintPreviewForStepTwo() {
  const rendered = await renderNote()
  const stepStart = NOTE_BODY.indexOf('第二步')
  const stepEnd = NOTE_BODY.indexOf('第三步') - 2
  rendered.editor.setSelectionRange(stepStart, stepEnd)
  fireEvent.click(screen.getByTestId('draft-hint-start'))
  await screen.findByTestId('draft-hint-preview')
  return rendered
}

beforeEach(() => {
  askDraftStepMock.mockReset()
  stopDraftHintMock.mockReset()
  stopDraftHintMock.mockResolvedValue({ ok: true })
  agentSessionMock.setDraftHint({ status: 'idle' })
  askDraftStepMock.mockImplementation(async ({ noteId }: { noteId: string }) => {
    agentSessionMock.setDraftHint({
      status: 'running',
      noteId,
      runId: 'run_hint',
      conversationId: 'conv_hint',
      runState: 'running',
      text: '',
      pollError: null,
    })
    return { ok: true }
  })
  noteDraftStore.clear(REF)
  localStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('轻量草稿与局部求助', () => {
  it('选一步求提示只发送该步；保存看过提示的自述尝试；重开草稿恢复', async () => {
    const { calls, sessions } = stubBackend()
    const first = await renderNote()

    // 打开草稿不会自动调用模型或发送任何 Agent 请求。
    expect(askDraftStepMock).not.toHaveBeenCalled()
    expect(calls.some((call) => call.path.startsWith('/api/agent'))).toBe(false)

    const stepStart = NOTE_BODY.indexOf('第二步')
    const stepEnd = NOTE_BODY.indexOf('第三步') - 2
    const editor = first.editor
    editor.setSelectionRange(stepStart, stepEnd)
    fireEvent.click(screen.getByTestId('draft-hint-start'))

    const quote = await screen.findByTestId('draft-hint-quote')
    expect(quote).toHaveTextContent('第二步：展开 $(x+1)^2 = x^2 + 2x + 1$')
    expect(quote).not.toHaveTextContent('第一步')
    expect(quote).not.toHaveTextContent('第三步')
    // 确认预览门：进入预览但还未确认发送前，不得调用 Agent client。
    expect(askDraftStepMock).not.toHaveBeenCalled()

    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await waitFor(() => expect(askDraftStepMock).toHaveBeenCalledTimes(1))
    expect(askDraftStepMock).toHaveBeenCalledWith({
      noteId: NOTE.id,
      noteRevision: 1,
      stepText: '第二步：展开 $(x+1)^2 = x^2 + 2x + 1$',
      question: expect.stringContaining('提示'),
    })
    await screen.findByTestId('draft-hint-sent')

    // 选中跨步骤会被明确拒绝，不能悄悄发出去。
    editor.setSelectionRange(0, NOTE_BODY.length)
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    expect(await screen.findByTestId('draft-hint-error')).toHaveTextContent('跨了多个步骤')
    expect(askDraftStepMock).toHaveBeenCalledTimes(1)

    // 求过提示后默认记录为「看过提示后完成」，仍可改回独立完成。
    expect(screen.getByTestId('draft-attempt-source-after-hint')).toBeChecked()
    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '我自己的完整推导：先把两边展开再比较常数项。' },
    })
    fireEvent.click(screen.getByTestId('draft-attempt-save'))

    await screen.findByTestId('draft-attempt-saved')
    const savedSession = sessions[0]
    expect(savedSession?.noteId).toBe(NOTE.id)
    expect(savedSession?.noteRevision).toBe(1)
    const savedResponse = savedSession?.responses[0]
    expect(savedResponse?.sourceType).toBe('user_report')
    expect(savedResponse?.hintUsed).toBe(true)
    expect(savedResponse?.verification).toBeNull()
    const item = await screen.findByTestId('draft-attempt-item')
    expect(item).toHaveTextContent('看过提示后完成')
    expect(item).toHaveTextContent('不是系统判定')
    expect(item).toHaveAttribute('data-source-type', 'user_report')
    expect(item).toHaveAttribute('data-hint-used', 'true')
    expect(calls.some((call) => call.path.startsWith('/api/questions'))).toBe(false)
    expect(calls.some((call) => call.path.startsWith('/api/agent'))).toBe(false)

    // 保存草稿修订并重开：正文与修订来自既有 note owner，历史修订不被覆盖。
    fireEvent.input(editor, {
      target: { value: `${NOTE_BODY}\n\n第四步：代入 $x=1$ 验证。` },
    })
    fireEvent.click(screen.getByTestId('note-save'))
    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveAttribute('data-state', 'saved'))
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '2')
    const put = calls.find((call) => call.method === 'PUT' && call.path === `/api/notes/${NOTE.id}`)
    expect(put?.body?.expectedRevision).toBe(1)
    expect(String(put?.body?.bodyMarkdown)).toContain('第四步：代入 $x=1$ 验证。')

    first.view.unmount()
    noteDraftStore.clear(REF)
    await renderNote()
    expect(await screen.findByTestId('note-view')).toHaveAttribute('data-note-revision', '2')
    const reopenedEditor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    expect(reopenedEditor.value).toContain('第四步：代入 $x=1$ 验证。')
    const reopenedItem = await screen.findByTestId('draft-attempt-item')
    expect(reopenedItem).toHaveTextContent('看过提示后完成')
    // 保存修订导致面板重挂载：求过提示的事实保留，默认不退回「独立完成」。
    expect(screen.getByTestId('draft-attempt-source-after-hint')).toBeChecked()
    expect(askDraftStepMock).toHaveBeenCalledTimes(1)
  })

  it('未看提示的独立尝试以自述来源保存，且不触发模型调用', async () => {
    const { calls } = stubBackend()
    await renderNote()

    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '独立推导：先设 $x>0$，再两边平方。' },
    })
    expect(screen.getByTestId('draft-attempt-source-independent')).toBeChecked()
    fireEvent.click(screen.getByTestId('draft-attempt-save'))

    await screen.findByTestId('draft-attempt-saved')
    expect(askDraftStepMock).not.toHaveBeenCalled()
    const item = await screen.findByTestId('draft-attempt-item')
    expect(item).toHaveAttribute('data-hint-used', 'false')
    expect(item).toHaveTextContent('未看提示独立完成')
    const sessionPost = calls.find(
      (call) => call.method === 'POST' && call.path === '/api/review-sessions',
    )
    expect(sessionPost?.body?.title).toBe('草稿与作品尝试')
    expect(sessionPost?.body?.scope).toMatchObject({ noteId: NOTE.id, noteRevision: 1 })
    const responsePost = calls.find((call) => call.path.endsWith('/responses'))
    expect(responsePost?.body?.sourceType).toBe('user_report')
    expect(responsePost?.body?.hintUsed).toBe(false)
  })

  it('保存草稿公式与步骤修订不会向 Agent 或正式作答接口发送请求', async () => {
    const { calls } = stubBackend()
    const { editor } = await renderNote()
    const nextBody = `${BODY}\n\n第四步：验算 $2x = 2$。`
    fireEvent.input(editor, { target: { value: nextBody } })
    fireEvent.click(screen.getByTestId('note-save'))

    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveAttribute('data-state', 'saved'))
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '2')
    expect(askDraftStepMock).not.toHaveBeenCalled()
    expect(calls.every((call) => !call.path.startsWith('/api/agent'))).toBe(true)
    expect(calls.every((call) => !call.path.startsWith('/api/questions'))).toBe(true)
    expect(calls.every((call) => call.path !== '/api/review-sessions' || call.method === 'GET')).toBe(true)
    const savedText = within(screen.getByTestId('note-view')).getByTestId('note-editor') as HTMLTextAreaElement
    expect(savedText.value).toBe(nextBody)
  })

  it('保存自述尝试后用既有完成语义收尾，今日窗口与笔记投影都不增加', async () => {
    const realSession: StoredSession = {
      id: 'session_real',
      noteId: NOTE.id,
      noteRevision: 1,
      state: 'active',
      revision: 2,
      title: '正式复习',
      responses: [],
    }
    const { calls, sessions } = stubBackend({ sessions: [realSession] })
    const first = await renderNote()

    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '自述尝试：先展开再比较常数项。' },
    })
    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    await screen.findByTestId('draft-attempt-saved')

    const attempt = sessions.find((session) => session.id !== 'session_real')
    expect(attempt?.state).toBe('completed')
    const closeCall = calls.find((call) => call.path.endsWith('/close'))
    expect(closeCall?.body?.state).toBe('completed')

    // 与 TodayDeskPage 相同的窗口查询：自述尝试不占位，真实待复习仍在。
    const activeWindow = await listReviewSessions({ states: ['prepared', 'active'], limit: 20 })
    expect(activeWindow.map((session) => session.id)).toEqual(['session_real'])

    // 重新打开笔记：笔记「进行中的复习」计数仍是 1，不把尝试算成待复习。
    first.view.unmount()
    await renderNote()
    expect(
      await screen.findByRole('button', { name: '有 1 个进行中的复习' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '有 2 个进行中的复习' })).toBeNull()
    expect(await screen.findByTestId('draft-attempt-item')).toHaveTextContent(
      '自述尝试：先展开再比较常数项。',
    )
  })

  it('复习会话窗口满且没有本笔记尝试时不断言没有保存的尝试', async () => {
    const otherSessions: StoredSession[] = Array.from({ length: 200 }, (_, index) => ({
      id: `session_other_${index}`,
      noteId: 'note_other',
      noteRevision: 1,
      state: 'completed',
      revision: 2,
      title: '别的笔记尝试',
      responses: [],
    }))
    stubBackend({ sessions: otherSessions })
    await renderNote()

    expect(await screen.findByTestId('draft-attempt-unknown')).toHaveTextContent(
      '无法确认这篇笔记是否已有更早的尝试',
    )
    expect(screen.queryByTestId('draft-attempt-empty')).toBeNull()
  })

  it('同一笔记超过 10 个尝试时只列最近 10 条并说明可能更早', async () => {
    const attempts: StoredSession[] = Array.from({ length: 12 }, (_, index) => ({
      id: `session_attempt_${index}`,
      noteId: NOTE.id,
      noteRevision: 1,
      state: 'completed',
      revision: 3,
      title: '草稿与作品尝试',
      responses: [
        {
          id: `response_${index}`,
          sessionId: `session_attempt_${index}`,
          promptId: null,
          body: `第 ${index} 次自述尝试`,
          selfAssessment: null,
          selfAssessmentSource: null,
          sourceType: 'user_report',
          hintUsed: index % 2 === 0,
          hintState: null,
          occurredAt: `2026-12-16T08:${String(index).padStart(2, '0')}:00+00:00`,
          observationId: null,
          createdAt: `2026-12-16T08:${String(index).padStart(2, '0')}:00+00:00`,
          feedbacks: [],
          verification: null,
          capabilityConclusion: null,
        },
      ],
    }))
    stubBackend({ sessions: attempts })
    await renderNote()

    const items = await screen.findAllByTestId('draft-attempt-item')
    expect(items).toHaveLength(10)
    expect(await screen.findByTestId('draft-attempt-more')).toHaveTextContent(
      '只列出最近 10 条尝试，可能还有更早的记录。',
    )
    expect(screen.queryByTestId('draft-attempt-empty')).toBeNull()
  })

  it('求过提示后重挂载仍默认看过提示后完成，改选独立需显式确认', async () => {
    const { sessions } = stubBackend()
    const first = await renderNote()
    const stepStart = NOTE_BODY.indexOf('第二步')
    const stepEnd = NOTE_BODY.indexOf('第三步') - 2
    first.editor.setSelectionRange(stepStart, stepEnd)
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    await screen.findByTestId('draft-hint-preview')
    expect(askDraftStepMock).not.toHaveBeenCalled()
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-sent')
    expect(screen.getByTestId('draft-attempt-source-after-hint')).toBeChecked()

    first.view.unmount()
    await renderNote()
    expect(screen.getByTestId('draft-attempt-source-after-hint')).toBeChecked()
    expect(screen.getByTestId('draft-attempt-source-independent')).not.toBeChecked()

    fireEvent.click(screen.getByTestId('draft-attempt-source-independent'))
    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '其实没看提示，自己独立完成的。' },
    })
    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    await screen.findByTestId('draft-attempt-saved')
    expect(sessions[0]?.responses[0]?.hintUsed).toBe(false)
  })

  it('提示回复回到面板：运行中不能重复确认，终态取回并展示回复', async () => {
    stubBackend()
    await openHintPreviewForStepTwo()
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-running')
    expect(askDraftStepMock).toHaveBeenCalledTimes(1)

    // 运行中再点一次求提示：预览可以打开，但确认发送被阻止，不能再烧一次调用。
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    await screen.findByTestId('draft-hint-preview')
    expect(screen.getByTestId('draft-hint-send')).toBeDisabled()
    expect(askDraftStepMock).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByTestId('draft-hint-cancel'))

    // 终态落盘后的回复真的展示出来，而不是只停在「已发送」。
    act(() => {
      agentSessionMock.setDraftHint({
        status: 'reply',
        noteId: NOTE.id,
        runId: 'run_hint',
        conversationId: 'conv_hint',
        text: '先看这一步：把 (x+1)^2 展开后比较常数项。',
      })
    })
    const reply = await screen.findByTestId('draft-hint-reply')
    expect(reply).toHaveTextContent('先看这一步：把 (x+1)^2 展开后比较常数项。')
    expect(screen.queryByTestId('draft-hint-running')).toBeNull()
    expect(screen.queryByTestId('draft-hint-stop')).toBeNull()
  })

  it('取回提示时仍可停止并重新发送', async () => {
    stubBackend()
    const { editor } = await openHintPreviewForStepTwo()
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-running')
    act(() => agentSessionMock.setDraftHint({
      status: 'reading', noteId: NOTE.id, noteRevision: 1, runId: 'r', conversationId: 'c',
    }))
    fireEvent.click(screen.getByTestId('draft-hint-stop'))
    expect(stopDraftHintMock).toHaveBeenCalledTimes(1)
    act(() => agentSessionMock.setDraftHint({
      status: 'stopped', noteId: NOTE.id, runId: 'r', conversationId: 'c', runState: 'completed',
    }))
    expect(editor.value).toBe(NOTE_BODY)
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await waitFor(() => expect(askDraftStepMock).toHaveBeenCalledTimes(2))
    expect(askDraftStepMock.mock.calls[1]).toEqual(askDraftStepMock.mock.calls[0])
  })

  it('保存正文保留未提交的尝试，旧版预览不能直接发送', async () => {
    stubBackend()
    const { editor } = await openHintPreviewForStepTwo()
    const fields = { body: '拆成两步', expected: '两类', actual: '一类' }
    for (const [field, value] of Object.entries(fields)) {
      fireEvent.change(screen.getByTestId(`draft-attempt-${field}`), { target: { value } })
    }
    fireEvent.input(editor, { target: { value: NOTE_BODY + '修订' } })
    fireEvent.click(screen.getByTestId('note-save'))
    await waitFor(() => expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '2'))
    for (const [field, value] of Object.entries(fields)) {
      expect(screen.getByTestId(`draft-attempt-${field}`)).toHaveValue(value)
    }
    expect(screen.queryByTestId('draft-hint-send')).toBeNull()
    expect(askDraftStepMock).not.toHaveBeenCalled()
    editor.setSelectionRange(0, 3)
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    expect(screen.getByTestId('draft-hint-version')).toHaveTextContent('草稿修订 2')
    expect(screen.getByTestId('draft-hint-preview-expected')).toHaveValue('两类')
  })

  it('提示运行可以停止；停止后显示已停止而不是成功回复', async () => {
    stubBackend()
    await openHintPreviewForStepTwo()
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-running')

    fireEvent.click(screen.getByTestId('draft-hint-stop'))
    await waitFor(() => expect(stopDraftHintMock).toHaveBeenCalledTimes(1))
    act(() => {
      agentSessionMock.setDraftHint({
        status: 'stopped',
        noteId: NOTE.id,
        runId: 'run_hint',
        conversationId: 'conv_hint',
        runState: 'cancelled',
      })
    })
    expect(await screen.findByTestId('draft-hint-stopped')).toHaveTextContent('已停止')
    expect(screen.queryByTestId('draft-hint-reply')).toBeNull()
    expect(screen.queryByTestId('draft-hint-running')).toBeNull()
  })

  it('停止请求没有送达时不伪装已停止', async () => {
    stubBackend()
    await openHintPreviewForStepTwo()
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-running')
    stopDraftHintMock.mockResolvedValueOnce({
      ok: false,
      message: '停止请求没有送达：网络断开。提示可能还在生成，可以再点一次停止。',
    })

    fireEvent.click(screen.getByTestId('draft-hint-stop'))

    expect(await screen.findByTestId('draft-hint-error')).toHaveTextContent('停止请求没有送达')
    expect(screen.getByTestId('draft-hint-running')).toBeInTheDocument()
    expect(screen.queryByTestId('draft-hint-stopped')).toBeNull()
  })

  it('提示运行失败时显示可读错误，不伪装成功', async () => {
    stubBackend()
    await openHintPreviewForStepTwo()
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-running')
    act(() => {
      agentSessionMock.setDraftHint({
        status: 'failed',
        noteId: NOTE.id,
        runId: 'run_hint',
        message: '模型这次没有返回任何内容，这次运行没有完成。',
      })
    })

    expect(await screen.findByTestId('draft-hint-run-error')).toHaveTextContent(
      '模型这次没有返回任何内容',
    )
    expect(screen.queryByTestId('draft-hint-reply')).toBeNull()
    expect(screen.queryByTestId('draft-hint-sent')).toBeNull()
  })

  it('发起提示被拒时保留预览与可读错误，不进入已发送状态', async () => {
    stubBackend()
    askDraftStepMock.mockResolvedValueOnce({
      ok: false,
      message: '这次请求没有开始：模型尚未配置。',
    })
    await openHintPreviewForStepTwo()

    fireEvent.click(screen.getByTestId('draft-hint-send'))

    expect(await screen.findByTestId('draft-hint-error')).toHaveTextContent(
      '这次请求没有开始：模型尚未配置。',
    )
    expect(screen.getByTestId('draft-hint-preview')).toBeInTheDocument()
    expect(screen.queryByTestId('draft-hint-sent')).toBeNull()
  })

  it('别条笔记的提示状态不在本面板冒充自己的回复', async () => {
    stubBackend()
    await renderNote()

    act(() => {
      agentSessionMock.setDraftHint({
        status: 'reply',
        noteId: 'note_other',
        runId: 'run_other',
        conversationId: 'conv_other',
        text: '另一篇笔记的提示',
      })
    })

    expect(screen.queryByTestId('draft-hint-reply')).toBeNull()
    expect(screen.queryByTestId('draft-hint-sent')).toBeNull()
  })

  it('关闭响应丢失（服务端已收尾）时认回已保存尝试，不误报保存失败', async () => {
    const { calls, sessions } = stubBackend({ failCloseAfterApply: true })
    await renderNote()

    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '自述尝试：先展开再比较常数项。' },
    })
    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    await screen.findByTestId('draft-attempt-saved')

    // 服务端已经收尾，只是响应丢失：读回事实后认回保存成功，不误报失败。
    expect(screen.queryByTestId('draft-attempt-error')).toBeNull()
    expect(sessions).toHaveLength(1)
    expect(sessions[0]?.state).toBe('completed')
    expect(sessions[0]?.responses).toHaveLength(1)
    const closeCalls = calls.filter((call) => call.path.endsWith('/close'))
    expect(closeCalls).toHaveLength(1)
    expect(closeCalls[0]?.body).toMatchObject({ expectedRevision: 2, state: 'completed' })
    const activeWindow = await listReviewSessions({ states: ['prepared', 'active'], limit: 20 })
    expect(activeWindow).toEqual([])
  })

  it('作答已保存但关闭失败时明确区分，不误报丢失；重试只补收尾不重复记录', async () => {
    const { calls, sessions } = stubBackend({ failCloseBeforeApply: 3 })
    await renderNote()

    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '自述尝试：先展开再比较常数项。' },
    })
    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    const pending = await screen.findByTestId('draft-attempt-close-pending')
    expect(pending).toHaveTextContent('尝试已记录')
    expect(screen.queryByTestId('draft-attempt-error')).toBeNull()
    // 回答已保存、会话还 active：不是「保存失败」，也不会自动写第二条回答。
    expect(sessions).toHaveLength(1)
    expect(sessions[0]?.responses).toHaveLength(1)
    expect(sessions[0]?.state).toBe('active')

    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    await screen.findByTestId('draft-attempt-saved')

    // 同一幂等键重放：还是同一条会话与同一条回答，只把收尾补完。
    expect(sessions).toHaveLength(1)
    expect(sessions[0]?.responses).toHaveLength(1)
    expect(sessions[0]?.state).toBe('completed')
    const responseWrites = calls.filter((call) => call.path.endsWith('/responses'))
    expect(responseWrites).toHaveLength(2)
    const activeWindow = await listReviewSessions({ states: ['prepared', 'active'], limit: 20 })
    expect(activeWindow).toEqual([])
  })

  it('激活失败会放弃已建会话：重挂载后无进行中，改正文再存不重复孤儿', async () => {
    const { sessions } = stubBackend({ failActivateBeforeApply: 1 })
    const first = await renderNote()

    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '会写失败的尝试' },
    })
    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    await screen.findByTestId('draft-attempt-error')
    expect(sessions).toHaveLength(1)
    expect(sessions[0]?.state).toBe('abandoned')
    expect(sessions[0]?.responses).toHaveLength(0)
    expect(
      await listReviewSessions({ states: ['prepared', 'active'], limit: 20 }),
    ).toEqual([])

    // 重挂载（保存修订 / 重开笔记）后不能遗留 active/prepared 会话。
    first.view.unmount()
    await renderNote()
    expect(
      await listReviewSessions({ states: ['prepared', 'active'], limit: 20 }),
    ).toEqual([])
    expect(
      sessions.filter((session) => session.state === 'prepared' || session.state === 'active'),
    ).toEqual([])

    // 改正文再保存：只新建一条完成的会话，旧会话仍是 abandoned。
    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '改过正文后的尝试' },
    })
    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    await screen.findByTestId('draft-attempt-saved')
    expect(sessions).toHaveLength(2)
    expect(sessions[0]?.state).toBe('abandoned')
    expect(sessions[1]?.state).toBe('completed')
    expect(
      sessions.filter((session) => session.state === 'prepared' || session.state === 'active'),
    ).toEqual([])
  })

  it('记录回答失败会放弃已建 active 会话，不留进行中', async () => {
    const { sessions } = stubBackend({ failResponseBeforeApply: 1 })
    await renderNote()

    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '记录回答会失败的尝试' },
    })
    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    await screen.findByTestId('draft-attempt-error')
    expect(sessions).toHaveLength(1)
    expect(sessions[0]?.state).toBe('abandoned')
    expect(sessions[0]?.responses).toHaveLength(0)
    expect(
      await listReviewSessions({ states: ['prepared', 'active'], limit: 20 }),
    ).toEqual([])
  })

  it('发送期有停止入口：停止后中止本次求助，不显示错误也不重复发送', async () => {
    stubBackend()
    let resolveAsk!: (result: { ok: true } | { ok: false; message: string }) => void
    askDraftStepMock.mockImplementationOnce(({ noteId }: { noteId: string }) => {
      agentSessionMock.setDraftHint({ status: 'sending', noteId })
      return new Promise((resolve) => {
        resolveAsk = resolve
      })
    })
    await openHintPreviewForStepTwo()
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-sending')
    expect(screen.getByTestId('draft-hint-send')).toBeDisabled()
    expect(screen.getByTestId('draft-hint-stop')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('draft-hint-stop'))
    await waitFor(() => expect(stopDraftHintMock).toHaveBeenCalledTimes(1))
    act(() => {
      agentSessionMock.setDraftHint({
        status: 'stopped',
        noteId: NOTE.id,
        runId: null,
        conversationId: null,
        runState: null,
      })
      resolveAsk({ ok: false, message: '这次求助已停止，没有发送。' })
    })

    expect(await screen.findByTestId('draft-hint-stopped')).toHaveTextContent('已停止')
    expect(screen.queryByTestId('draft-hint-error')).toBeNull()
    expect(askDraftStepMock).toHaveBeenCalledTimes(1)
  })

  it('发送超时/失败后给出明确状态，不自动重试也不重复发送', async () => {
    stubBackend()
    const timeoutMessage =
      '发送超时：已中止这次请求；服务端可能已经启动了这次提示，但本界面没有拿到运行标识，不会自动重试。'
    askDraftStepMock.mockImplementationOnce(async ({ noteId }: { noteId: string }) => {
      agentSessionMock.setDraftHint({
        status: 'failed',
        noteId,
        runId: null,
        message: timeoutMessage,
      })
      return { ok: false, message: timeoutMessage }
    })
    await openHintPreviewForStepTwo()

    fireEvent.click(screen.getByTestId('draft-hint-send'))

    expect(await screen.findByTestId('draft-hint-run-error')).toHaveTextContent('发送超时')
    expect(screen.queryByTestId('draft-hint-error')).toBeNull()
    expect(askDraftStepMock).toHaveBeenCalledTimes(1)
  })
  it('越界选区在面板给出明确提示，不打开预览也不发送', async () => {
    stubBackend()
    render(
      <NoteDraftWorkPanel
        noteId={NOTE.id}
        noteRevision={2}
        focusEditor={vi.fn()}
        readSelectedStep={() => ({ status: 'out-of-range' })}
      />,
    )
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    expect(await screen.findByTestId('draft-hint-error')).toHaveTextContent(
      '选区超出了草稿范围',
    )
    expect(screen.queryByTestId('draft-hint-preview')).toBeNull()
    expect(askDraftStepMock).not.toHaveBeenCalled()
  })

  it('只发送选中片段与明确填写的预期/实际结果：脱敏核对发出内容、版本回执与重开状态', async () => {
    const { calls, sessions } = stubBackend()
    const { view, editor } = await renderNote()
    const secretDraft = [
      '第一步：私有密钥 sk-secret-should-never-leave',
      '',
      '第二步：公开推导：把 (x+1)^2 展开',
    ].join('\n')
    fireEvent.input(editor, { target: { value: secretDraft } })
    const stepStart = secretDraft.indexOf('第二步')
    editor.setSelectionRange(stepStart, secretDraft.length)
    fireEvent.change(screen.getByTestId('draft-attempt-body'), {
      target: { value: '我先展开再比较常数项' },
    })
    fireEvent.change(screen.getByTestId('draft-attempt-expected'), {
      target: { value: '常数项应为 1' },
    })
    fireEvent.change(screen.getByTestId('draft-attempt-actual'), {
      target: { value: '算成了 0' },
    })
    fireEvent.click(screen.getByTestId('draft-hint-start'))

    expect(await screen.findByTestId('draft-hint-version')).toHaveTextContent('草稿修订 1')
    expect(screen.getByTestId('draft-hint-quote')).toHaveTextContent('第二步：公开推导')
    expect(screen.getByTestId('draft-hint-preview-expected')).toHaveValue('常数项应为 1')
    expect(screen.getByTestId('draft-hint-preview-actual')).toHaveValue('算成了 0')
    const preview = screen.getByTestId('draft-hint-preview')
    expect(preview).not.toHaveTextContent('sk-secret-should-never-leave')
    expect(askDraftStepMock).not.toHaveBeenCalled()

    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await waitFor(() => expect(askDraftStepMock).toHaveBeenCalledTimes(1))
    expect(askDraftStepMock).toHaveBeenCalledWith({
      noteId: NOTE.id,
      noteRevision: 1,
      stepText: '第二步：公开推导：把 (x+1)^2 展开',
      question: expect.stringContaining('提示'),
      expectedResult: '常数项应为 1',
      actualResult: '算成了 0',
    })
    expect(JSON.stringify(askDraftStepMock.mock.calls[0])).not.toContain(
      'sk-secret-should-never-leave',
    )
    expect(JSON.stringify(askDraftStepMock.mock.calls[0])).not.toContain('第一步')

    act(() => {
      agentSessionMock.setDraftHint({
        status: 'reply',
        noteId: NOTE.id,
        noteRevision: 1,
        runId: 'run_hint',
        conversationId: 'conv_hint',
        text: '先核对展开后的常数项。',
      })
    })
    const reply = await screen.findByTestId('draft-hint-reply')
    expect(reply).toHaveAttribute('data-note-revision', '1')
    expect(reply).toHaveTextContent('对应草稿修订 1')
    expect(screen.queryByTestId('draft-hint-version-mismatch')).toBeNull()

    fireEvent.click(screen.getByTestId('draft-attempt-save'))
    await screen.findByTestId('draft-attempt-saved')
    const responseBody = sessions[0]?.responses[0]?.body ?? ''
    expect(responseBody).toContain('尝试：我先展开再比较常数项')
    expect(responseBody).toContain('预期结果：常数项应为 1')
    expect(responseBody).toContain('实际结果：算成了 0')
    expect(responseBody).not.toContain('sk-secret-should-never-leave')
    expect(calls.some((call) => call.path.startsWith('/api/questions'))).toBe(false)
    expect(calls.some((call) => call.path.startsWith('/api/agent'))).toBe(false)

    view.unmount()
    noteDraftStore.clear(REF)
    await renderNote()
    const reopened = await screen.findByTestId('draft-attempt-item')
    expect(reopened).toHaveTextContent('预期结果：常数项应为 1')
    expect(reopened).toHaveTextContent('实际结果：算成了 0')
    expect(reopened).toHaveTextContent('草稿修订 1')
    expect(screen.getByTestId('draft-hint-reply')).toHaveTextContent('对应草稿修订 1')
  })

  it('保存两个草稿版本：旧版回复标明对应修订，不冒充当前版本', async () => {
    const { calls } = stubBackend()
    const { editor } = await renderNote()
    const firstStepStart = NOTE_BODY.indexOf('第二步')
    const firstStepEnd = NOTE_BODY.indexOf('第三步') - 2
    editor.setSelectionRange(firstStepStart, firstStepEnd)
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    await screen.findByTestId('draft-hint-preview')
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await waitFor(() => expect(askDraftStepMock).toHaveBeenCalledTimes(1))
    act(() => {
      agentSessionMock.setDraftHint({
        status: 'reply',
        noteId: NOTE.id,
        noteRevision: 1,
        runId: 'run_v1',
        conversationId: 'conv_v1',
        text: '这是第一版的反馈。',
      })
    })

    fireEvent.input(editor, {
      target: { value: `${NOTE_BODY}\n\n第四步：代入 $x=1$ 验证。` },
    })
    fireEvent.click(screen.getByTestId('note-save'))
    await waitFor(() =>
      expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '2'),
    )
    const reply = await screen.findByTestId('draft-hint-reply')
    expect(reply).toHaveTextContent('对应草稿修订 1')
    expect(screen.getByTestId('draft-hint-version-mismatch')).toHaveTextContent(
      '不是当前修订 2',
    )

    const reopenedEditor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    const stepStart = reopenedEditor.value.indexOf('第四步')
    reopenedEditor.setSelectionRange(stepStart, reopenedEditor.value.length)
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    expect(await screen.findByTestId('draft-hint-version')).toHaveTextContent('草稿修订 2')
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await waitFor(() => expect(askDraftStepMock).toHaveBeenCalledTimes(2))
    expect(askDraftStepMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ noteRevision: 2 }),
    )
    act(() => {
      agentSessionMock.setDraftHint({
        status: 'reply',
        noteId: NOTE.id,
        noteRevision: 2,
        runId: 'run_v2',
        conversationId: 'conv_v2',
        text: '这是第二版的反馈。',
      })
    })
    expect(await screen.findByTestId('draft-hint-reply')).toHaveTextContent('第二版的反馈')
    expect(screen.queryByTestId('draft-hint-version-mismatch')).toBeNull()
    expect(calls.some((call) => call.path.startsWith('/api/questions'))).toBe(false)
  })

  it('取消或失败保留草稿与预期/实际输入，并能用同一内容重试', async () => {
    stubBackend()
    const { editor } = await renderNote()
    fireEvent.change(screen.getByTestId('draft-attempt-expected'), {
      target: { value: '预期：分类后两类各有 2 个文件' },
    })
    fireEvent.change(screen.getByTestId('draft-attempt-actual'), {
      target: { value: '实际：全部进了同一类' },
    })
    const stepStart = NOTE_BODY.indexOf('第二步')
    const stepEnd = NOTE_BODY.indexOf('第三步') - 2
    editor.setSelectionRange(stepStart, stepEnd)
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    await screen.findByTestId('draft-hint-preview')
    fireEvent.click(screen.getByTestId('draft-hint-cancel'))
    expect(screen.queryByTestId('draft-hint-preview')).toBeNull()
    expect(editor.value).toContain('第二步：展开')
    expect(screen.getByTestId('draft-attempt-expected')).toHaveValue(
      '预期：分类后两类各有 2 个文件',
    )
    expect(screen.getByTestId('draft-attempt-actual')).toHaveValue('实际：全部进了同一类')

    askDraftStepMock.mockResolvedValueOnce({
      ok: false,
      message: '这次请求没有开始：模型尚未配置。',
    })
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    await screen.findByTestId('draft-hint-preview')
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    expect(await screen.findByTestId('draft-hint-error')).toHaveTextContent('模型尚未配置')
    expect(screen.getByTestId('draft-hint-preview')).toBeInTheDocument()
    expect(screen.getByTestId('draft-hint-preview-expected')).toHaveValue(
      '预期：分类后两类各有 2 个文件',
    )
    expect(editor.value).toContain('第二步：展开')

    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await waitFor(() => expect(askDraftStepMock).toHaveBeenCalledTimes(2))
    expect(askDraftStepMock.mock.calls[0]).toEqual(askDraftStepMock.mock.calls[1])
    await screen.findByTestId('draft-hint-sent')
  })

  it('空选区和跨步骤选区保留原稿，不允许发送', async () => {
    stubBackend()
    const { editor } = await renderNote()
    for (const [end, message] of [[0, '先在草稿正文里选中'], [NOTE_BODY.length, '跨了多个步骤']] as const) {
      editor.setSelectionRange(0, end)
      fireEvent.click(screen.getByTestId('draft-hint-start'))
      expect(screen.getByTestId('draft-hint-error')).toHaveTextContent(message)
      expect(screen.queryByTestId('draft-hint-preview')).toBeNull()
      expect(editor.value).toBe(NOTE_BODY)
    }
    expect(askDraftStepMock).not.toHaveBeenCalled()
  })

  it('Esc 返回原选区，换选区不会带上刚才预览中填写的内容', async () => {
    stubBackend()
    const { editor } = await openHintPreviewForStepTwo()
    const { selectionStart, selectionEnd } = editor
    const question = screen.getByTestId('draft-hint-question')
    question.focus()
    fireEvent.change(question, { target: { value: '上一段的问题' } })
    fireEvent.change(screen.getByTestId('draft-hint-preview-actual'), { target: { value: '上一段输出' } })
    fireEvent.keyDown(question, { key: 'Escape' })
    expect(editor).toHaveFocus()
    expect([editor.selectionStart, editor.selectionEnd]).toEqual([selectionStart, selectionEnd])
    expect(screen.queryByTestId('draft-hint-preview')).toBeNull()
    editor.setSelectionRange(0, 3)
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    expect(screen.getByTestId('draft-hint-question')).not.toHaveValue('上一段的问题')
    expect(screen.getByTestId('draft-hint-preview-actual')).toHaveValue('')
    expect(askDraftStepMock).not.toHaveBeenCalled()
  })

  it('取消与停止保留选区和求助输入，重试必须再次确认，回复不抢焦点', async () => {
    stubBackend()
    const { editor } = await openHintPreviewForStepTwo()
    const { selectionStart, selectionEnd } = editor
    const quote = editor.value.slice(selectionStart, selectionEnd)
    fireEvent.change(screen.getByTestId('draft-hint-preview-expected'), { target: { value: '两类' } })
    fireEvent.change(screen.getByTestId('draft-hint-preview-actual'), { target: { value: '一类' } })
    fireEvent.change(screen.getByTestId('draft-hint-question'), { target: { value: '为什么？' } })
    fireEvent.click(screen.getByTestId('draft-hint-cancel'))
    expect(editor).toHaveFocus()
    expect(askDraftStepMock).not.toHaveBeenCalled()
    fireEvent.click(screen.getByTestId('draft-hint-start'))
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-running')
    expect(askDraftStepMock).toHaveBeenCalledWith({
      noteId: NOTE.id, noteRevision: 1, stepText: quote, question: '为什么？',
      expectedResult: '两类', actualResult: '一类',
    })
    fireEvent.click(screen.getByTestId('draft-hint-stop'))
    act(() => agentSessionMock.setDraftHint({
      status: 'stopped', noteId: NOTE.id, runId: null, conversationId: null, runState: null,
    }))
    expect(editor).toHaveFocus()
    expect([editor.selectionStart, editor.selectionEnd]).toEqual([selectionStart, selectionEnd])
    fireEvent.click(screen.getByText('重新预览并重试'))
    expect(screen.getByTestId('draft-hint-preview-expected')).toHaveValue('两类')
    expect(askDraftStepMock).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByTestId('draft-hint-send'))
    await screen.findByTestId('draft-hint-running')
    expect(askDraftStepMock.mock.calls[1]).toEqual(askDraftStepMock.mock.calls[0])
    fireEvent.click(screen.getByText('收起'))
    editor.focus()
    act(() => agentSessionMock.setDraftHint({
      status: 'reply', noteId: NOTE.id, runId: 'r', conversationId: 'c', text: '检查条件',
    }))
    expect(editor).toHaveFocus()
    expect(screen.queryByText('检查条件')).toBeNull()
    fireEvent.click(screen.getByText('展开'))
    expect(screen.getByText('检查条件')).toBeVisible()
  })
})
