import { beforeEach, describe, expect, it, vi } from 'vitest'

import { decodeOpenUIArtifact } from '@/lib/workspace/openui/artifact'
import { OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'
import { CONTENT_KINDS } from '@/lib/workspace/content-ref'

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getArtifact: vi.fn() }
})

import { ArtifactApiError, getArtifact, type ArtifactView } from '@/lib/clients/artifacts'

import { appViewRegistry, onSubmit, resolveArtifact } from './workspace-registry'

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
})

/**
 * 壳层注册表必须让七类内容都有明确归属：接入的渲染器，或可读占位。
 * OpenUI 的数据来源现在是 `GET /api/artifacts/{artifactId}`，所以这里同时固定
 * "内容来自后端、失败时诚实报错"的行为，防止有人用示例 artifact 冒充真实内容。
 */
describe('appViewRegistry', () => {
  it('registers every ContentRef kind before the workspace host mounts', () => {
    for (const kind of CONTENT_KINDS) {
      expect(appViewRegistry.get(kind), `${kind} 应当已登记`).not.toBeNull()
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
    expect(snapshot.message).toContain('交互内容不存在')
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
    expect(decoded.artifact.title).toBe('教我二分查找')
    expect(decoded.artifact.revision).toBe(1)
    expect(decoded.artifact.sources).toEqual([{ kind: 'document', id: 'doc_1' }])
    // 解码后的文档是规范化结果（`nodes`），不是原样的组件树；这正是"走真实解码器"的意义。
    expect(decoded.artifact.document.nodes).toHaveLength(1)
    expect(decoded.artifact.document.nodes[0]).toMatchObject({
      id: 'intro',
      component: 'markdown',
      props: { text: '先看正文' },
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
  it('仍然明确拒绝：Attempt 提交不在本切片', async () => {
    await expect(onSubmit?.(SUBMISSION)).rejects.toThrow('交互内容提交接口尚未接入')
  })
})
