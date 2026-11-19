/**
 * 接线（PR1）：复习会话里的转教学产物 → 已注册的 `openui` / `note` 视图。
 *
 * 数据来自会话响应里真实存在的 `teachingSegments[].artifactKind/artifactId`；
 * `document` / `lesson` 是占位视图，所以只陈述原因，不给按钮。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ReviewSession, ReviewTeachingSegment } from '@/lib/clients/review'
import { workspaceStore } from '@/lib/workspace/workspace-store'

import { ReviewView } from './ReviewView'
import { ReviewSessionAdapter } from './review-session-adapter'

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function segment(overrides: Partial<ReviewTeachingSegment>): ReviewTeachingSegment {
  return {
    id: 'segment-1',
    sessionId: 'review-session-1',
    reason: '需要补学',
    state: 'closed',
    artifactKind: null,
    artifactId: null,
    draftRef: 'draft:review-session-1',
    startedAt: '2026-11-05T10:04:00+00:00',
    endedAt: '2026-11-05T10:06:00+00:00',
    ...overrides,
  }
}

function session(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return {
    id: 'review-session-1',
    scopeKind: 'note',
    scope: { noteId: 'note-1', noteRevision: 2 },
    state: 'active',
    revision: 3,
    activityId: null,
    title: '复习笔记',
    createdAt: '2026-11-05T10:00:00+00:00',
    updatedAt: '2026-11-05T10:05:00+00:00',
    startedAt: '2026-11-05T10:01:00+00:00',
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    records: {
      prompts: [],
      hints: [],
      responses: [],
      teachingSegments: [
        segment({ id: 'segment-1', artifactKind: 'openui', artifactId: 'art-1' }),
        segment({ id: 'segment-2', artifactKind: 'lesson', artifactId: 'lesson-1' }),
      ],
    },
    ...overrides,
  }
}

function respond(status: number, body: unknown) {
  return { status, contentType: 'application/json', text: JSON.stringify(body) }
}

function workspaceTabs() {
  const state = workspaceStore.getSnapshot()
  return Object.values(state.layout.panes).flatMap((pane) => pane.tabs)
}

afterEach(() => {
  vi.clearAllMocks()
  workspaceStore.reset()
})

/** fixture 的段落文本与“打开教学”这类已下线的动作入口（反向断言）。 */
const SEGMENT_TEXT = '占位'
const OPEN_TEACHING = /打开教学/

describe('复习会话 → 交互视图', () => {
  it('openui 片段给出真实按钮，点击打开 openui 标签', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session()))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    render(<ReviewView adapter={adapter} />)

    // 来源条保留既有的 review-scope 钩子（范围是真实字段）。
    expect(screen.getByTestId('source-bar')).toContainElement(screen.getByTestId('review-scope'))

    fireEvent.click(screen.getByRole('button', { name: '打开教学交互视图' }))

    await waitFor(() =>
      expect(workspaceTabs().map((tab) => tab.content)).toContainEqual({
        kind: 'openui',
        id: 'art-1',
      }),
    )
    adapter.release()
  })

  it('lesson 片段是占位视图：只说明原因，不出现假按钮', async () => {
    transport.send.mockResolvedValueOnce(
      respond(
        200,
        session({
          records: {
            prompts: [],
            hints: [],
            responses: [],
            teachingSegments: [
              segment({ id: 'segment-1', artifactKind: 'lesson', artifactId: 'lesson-1' }),
            ],
          },
        }),
      ),
    )
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    render(<ReviewView adapter={adapter} />)

    expect(screen.getByTestId('review-teaching-segments')).toHaveTextContent(SEGMENT_TEXT)
    expect(screen.queryByTestId('next-step-bar')).toBeNull()
    expect(screen.queryByRole('button', { name: OPEN_TEACHING })).toBeNull()
    adapter.release()
  })
})
