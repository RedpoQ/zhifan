import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ReviewSession } from '@/lib/clients/review'

import { ReviewView } from './ReviewView'
import { reviewViewRegistryEntry } from './review-registry'
import { ReviewSessionAdapter } from './review-session-adapter'

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function session(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return {
    id: 'review-session-1',
    scopeKind: 'note',
    scope: { noteId: 'note-1', noteRevision: 2 },
    state: 'active',
    revision: 3,
    activityId: 'activity-1',
    title: '复习笔记',
    createdAt: '2026-11-05T10:00:00+00:00',
    updatedAt: '2026-11-05T10:05:00+00:00',
    startedAt: '2026-11-05T10:01:00+00:00',
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    records: {
      prompts: [
        {
          id: 'prompt-1',
          sessionId: 'review-session-1',
          sequence: 1,
          interaction: 'recall',
          body: '复述要点。',
          origin: 'user',
          originRef: null,
          createdAt: '2026-11-05T10:02:00+00:00',
        },
      ],
      hints: [
        {
          id: 'hint-1',
          sessionId: 'review-session-1',
          promptId: 'prompt-1',
          level: 1,
          body: '先想适用条件。',
          revealedAt: '2026-11-05T10:02:30+00:00',
          createdAt: '2026-11-05T10:02:30+00:00',
        },
      ],
      responses: [
        {
          id: 'response-1',
          sessionId: 'review-session-1',
          promptId: 'prompt-1',
          body: '需要有序数组。',
          selfAssessment: 'partial',
          sourceType: 'user_report',
          hintUsed: true,
          occurredAt: '2026-11-05T10:03:00+00:00',
          observationId: null,
          createdAt: '2026-11-05T10:03:00+00:00',
          verification: null,
          capabilityConclusion: null,
        },
      ],
      teachingSegments: [],
    },
    ...overrides,
  }
}

function respond(status: number, body: unknown) {
  return { status, contentType: 'application/json', text: JSON.stringify(body) }
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('ReviewSessionAdapter', () => {
  it('loads a review ref and exposes the revision as the context revision', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session()))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })

    await adapter.load({ kind: 'review', id: 'review-session-1' })

    expect(adapter.getSnapshot()).toMatchObject({ status: 'ready' })
    expect(adapter.readContext()).toEqual({
      paneId: 'pane-1',
      tabId: 'tab-1',
      resource: { kind: 'review', id: 'review-session-1' },
      expectedRevision: 3,
    })
    adapter.release()
  })

  it('does not write a late response into a released adapter', async () => {
    let resolve: (value: unknown) => void = () => {}
    transport.send.mockReturnValueOnce(
      new Promise((settle) => {
        resolve = settle
      }),
    )
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })

    const loading = adapter.load({ kind: 'review', id: 'review-session-1' })
    adapter.release()
    resolve(respond(200, session()))
    await loading

    expect(adapter.getSnapshot().status).toBe('loading')
  })

  it('tracks the local draft so a tab close can ask about unsaved text', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session()))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    expect(adapter.isDirty()).toBe(false)
    adapter.setDraft('先写一半的回答')
    expect(adapter.isDirty()).toBe(true)

    const restored = new ReviewSessionAdapter({ paneId: 'pane-2', tabId: 'tab-2' })
    restored.restoreState(adapter.serializeState())
    expect(restored.getViewState().draft).toBe('先写一半的回答')
    expect(restored.serializeState()).toMatchObject({ schemaVersion: 1 })
    adapter.release()
  })

  it('refuses a non-review content ref instead of loading the wrong resource', async () => {
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })

    await adapter.load({ kind: 'note', id: 'note-1' })

    expect(transport.send).not.toHaveBeenCalled()
    expect(adapter.getSnapshot()).toMatchObject({ status: 'error' })
    adapter.release()
  })
})

describe('ReviewView', () => {
  it('renders hints and responses apart and never claims mastery on completion', async () => {
    const completed = session({
      state: 'completed',
      endedAt: '2026-11-05T10:10:00+00:00',
      revision: 4,
    })
    transport.send.mockResolvedValueOnce(respond(200, completed))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    render(<ReviewView adapter={adapter} />)

    expect(screen.getByTestId('review-completion-notice').textContent).toContain('不代表已经掌握')
    expect(screen.getByTestId('review-hints').textContent).toContain('先想适用条件。')
    expect(screen.getByTestId('review-responses').textContent).toContain('需要有序数组。')
    expect(screen.queryByText(/已掌握/)).toBeNull()
    adapter.release()
  })

  it('shows a scoped error instead of an empty review', async () => {
    transport.send.mockResolvedValueOnce(
      respond(404, { detail: { code: 'RESOURCE_NOT_FOUND', message: '复习会话不存在。' } }),
    )
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-absent' })

    render(<ReviewView adapter={adapter} />)

    expect(screen.getByTestId('review-view-error').textContent).toContain('复习会话不存在。')
    adapter.release()
  })

  it('registers a review adapter factory for the workspace host', () => {
    expect(reviewViewRegistryEntry.rendererKey).toBe('review')
    const adapter = reviewViewRegistryEntry.createAdapter?.({ paneId: 'p', tabId: 't' })
    expect(adapter?.rendererKey).toBe('review')
    adapter?.release()
  })
})
