import { beforeEach, describe, expect, it, vi } from 'vitest'

import { decodeOpenUIArtifact } from '@/lib/workspace/openui/artifact'
import { OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'
import { CONTENT_KINDS } from '@/lib/workspace/content-ref'

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getArtifact: vi.fn(), submitArtifactAnswer: vi.fn() }
})

vi.mock('@/lib/agent/session-store', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/agent/session-store')>()
  return {
    ...actual,
    agentSession: {
      ...actual.agentSession,
      send: vi.fn().mockResolvedValue(true),
      startCoachReview: vi.fn(),
    },
  }
})

import { agentSession } from '@/lib/agent/session-store'
import {
  ArtifactApiError,
  getArtifact,
  submitArtifactAnswer,
  type ArtifactView,
} from '@/lib/clients/artifacts'

import { onSubmit, resolveArtifact } from './openui-host'
import { appViewRegistry } from './workspace-registry'
/** 保留的文案（唯一来源）：缺失资源标题；其余是 fixture 数据。 */
const MISSING_TITLE = '交互内容不存在'
const VIEW_TITLE = '教我二分查找'
const BLOCK_TEXT = '先看正文'

const ARTIFACT_ID = 'art_0123456789abcdef0123456789abcdef'

/**
 * 真实的后端响应形状（契约 §6.2）。测试不复制 `decodeOpenUIArtifact` 的判定逻辑：
 * 成功路径必须经真实解码器，否则这里"通过"只能说明两份实现彼此一致。
 */
const VIEW: ArtifactView = {
  artifactId: ARTIFACT_ID,
  kind: 'openui',
  title: '教我二分查找',
  rendererKind: 'openui',
  schemaVersion: 1,
  catalogVersion: OPENUI_CATALOG_VERSION,
  raw: '{"components":[{"id":"intro","component":"markdown","props":{"text":"先看正文"}}]}',
  document: {
    components: [{ id: 'intro', component: 'markdown', props: { text: '先看正文' } }],
  },
  sources: [{ kind: 'document', id: 'doc_1' }],
  ephemeral: false,
  revision: 1,
  runId: 'run_1',
  createdAt: '2026-11-06T01:00:00+00:00',
  updatedAt: '2026-11-06T01:00:00+00:00',
}

beforeEach(() => {
  vi.mocked(getArtifact).mockReset()
  vi.mocked(submitArtifactAnswer).mockReset()
  vi.mocked(agentSession.send).mockReset()
  vi.mocked(agentSession.startCoachReview).mockReset()
})

/**
 * 壳层注册表必须让每种内容都有明确归属：接入的渲染器，或可读占位。
 * OpenUI 的数据来源现在是 `GET /api/artifacts/{artifactId}`，所以这里同时固定
 * "内容来自后端、失败时诚实报错"的行为，防止有人用示例 artifact 冒充真实内容。
 */
describe('appViewRegistry', () => {
  it('registers every ContentRef kind before the workspace host mounts', () => {
    for (const kind of CONTENT_KINDS) {
      expect(appViewRegistry.get(kind), `${kind} should be registered`).not.toBeNull()
    }
  })

  it('loads OpenUI content through the artifact client, not from placeholder data', async () => {
    vi.mocked(getArtifact).mockResolvedValueOnce(VIEW)
    const entry = appViewRegistry.get('openui')
    expect(entry?.createAdapter).toBeTruthy()
    const adapter = entry!.createAdapter!({ paneId: 'pane_1', tabId: 'tab_1' })

    await adapter.load({ kind: 'openui', id: ARTIFACT_ID })

    expect(getArtifact).toHaveBeenCalledWith(ARTIFACT_ID)
    const snapshot = (adapter as unknown as { openui: { getSnapshot(): { status: string } } })
      .openui.getSnapshot()
    expect(snapshot.status).toBe('ready')
  })

  it('shows a readable failure instead of fake content when the read fails', async () => {
    vi.mocked(getArtifact).mockRejectedValueOnce(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '交互内容不存在。', 404),
    )
    const adapter = appViewRegistry.get('openui')!.createAdapter!({
      paneId: 'pane_1',
      tabId: 'tab_1',
    })

    await adapter.load({ kind: 'openui', id: ARTIFACT_ID })

    const snapshot = (adapter as unknown as { openui: { getSnapshot(): { status: string; message?: string } } })
      .openui.getSnapshot()
    expect(snapshot.status).toBe('error')
    expect(snapshot.message).toContain(MISSING_TITLE)
  })
})

describe('resolveArtifact', () => {
  it('按 id 读取 artifact，并能被真实 decodeOpenUIArtifact 解码', async () => {
    vi.mocked(getArtifact).mockResolvedValueOnce(VIEW)

    const decoded = decodeOpenUIArtifact(await resolveArtifact(ARTIFACT_ID))

    expect(getArtifact).toHaveBeenCalledWith(ARTIFACT_ID)
    expect(decoded.status).toBe('ok')
    if (decoded.status !== 'ok') return
    expect(decoded.artifact.artifactId).toBe(ARTIFACT_ID)
    expect(decoded.artifact.title).toBe(VIEW_TITLE)
    expect(decoded.artifact.revision).toBe(1)
    expect(decoded.artifact.sources).toEqual([{ kind: 'document', id: 'doc_1' }])
    // 解码后的文档是规范化结果（`nodes`），不是原样的组件树；这正是"走真实解码器"的意义。
    expect(decoded.artifact.document.nodes).toHaveLength(1)
    expect(decoded.artifact.document.nodes[0]).toMatchObject({
      id: 'intro',
      component: 'markdown',
      props: { text: BLOCK_TEXT },
    })
  })

  it('不兼容的版本由解码器降级，注册表不改写也不伪造', async () => {
    vi.mocked(getArtifact).mockResolvedValueOnce({ ...VIEW, schemaVersion: 99 })

    const decoded = decodeOpenUIArtifact(await resolveArtifact(ARTIFACT_ID))

    expect(decoded.status).toBe('incompatible')
    if (decoded.status !== 'incompatible') return
    expect(decoded.reason).toBe('schema-version')
    expect(decoded.raw).toBe(VIEW.raw)
    expect(decoded.artifactId).toBe(ARTIFACT_ID)
  })

  it('读取失败原样抛出，不返回示例内容冒充真实 artifact', async () => {
    const failure = new ArtifactApiError('RESOURCE_NOT_FOUND', '交互内容不存在。', 404)
    vi.mocked(getArtifact).mockRejectedValueOnce(failure)

    const error = await resolveArtifact(ARTIFACT_ID).catch((reason: unknown) => reason)

    expect(error).toBe(failure)
    expect(getArtifact).toHaveBeenCalledWith(ARTIFACT_ID)
  })
})

const SUBMISSION = {
  artifactId: ARTIFACT_ID,
  revision: 1,
  componentId: 'intro',
  answer: { kind: 'short-answer' as const, text: '取中点比较' },
  submittedAt: '2026-11-06T01:05:00.000Z',
}

describe('onSubmit', () => {
  it('调用 submitArtifactAnswer 持久化作答，不自动触发教练点评（#351）', async () => {
    vi.mocked(submitArtifactAnswer).mockResolvedValueOnce({
      status: 'applied',
      observation: { id: 'obs_1' },
      activityId: `activity-openui-${ARTIFACT_ID}-r1`,
    })

    await expect(onSubmit?.(SUBMISSION)).resolves.toBeUndefined()

    expect(submitArtifactAnswer).toHaveBeenCalledWith(SUBMISSION)
    expect(agentSession.send).not.toHaveBeenCalled()
    expect(agentSession.startCoachReview).not.toHaveBeenCalled()
  })

  it('把后端反馈与 observationId 解码后交给视图，解码不了就不交', async () => {
    vi.mocked(submitArtifactAnswer).mockResolvedValueOnce({
      status: 'applied',
      observation: { id: 'obs_1' },
      activityId: `activity-openui-${ARTIFACT_ID}-r1`,
      feedback: {
        judgement: { result: 'wrong', source: 'app_judged', errorReason: '未覆盖要点' },
        blindSpot: { kind: 'wrong_answer', recorded: true, weaknessItemId: 'weakness-1' },
        review: { sessionId: 'review-session-1', dueAt: null, reasons: [], scopeKind: 'concept' },
        notes: [],
      },
    })

    const feedback = await onSubmit?.(SUBMISSION)

    expect(feedback).toMatchObject({
      observationId: 'obs_1',
      judgement: { result: 'wrong', source: 'app_judged' },
      blindSpot: { kind: 'wrong_answer', recorded: true },
      review: { sessionId: 'review-session-1' },
    })

    vi.mocked(submitArtifactAnswer).mockResolvedValueOnce({
      status: 'applied',
      observation: { id: 'obs_2' },
      activityId: `activity-openui-${ARTIFACT_ID}-r1`,
      feedback: { judgement: 'not-an-object' },
    })

    await expect(onSubmit?.(SUBMISSION)).resolves.toBeUndefined()
  })

  it('submitArtifactAnswer 失败时原样抛出错误，不触发教练点评', async () => {
    const failure = new ArtifactApiError('REVISION_CONFLICT', '交互内容版本已变化。', 409)
    vi.mocked(submitArtifactAnswer).mockRejectedValueOnce(failure)

    await expect(onSubmit?.(SUBMISSION)).rejects.toBe(failure)

    expect(agentSession.send).not.toHaveBeenCalled()
    expect(agentSession.startCoachReview).not.toHaveBeenCalled()
  })
})
