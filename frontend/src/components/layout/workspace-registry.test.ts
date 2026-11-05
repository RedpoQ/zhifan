import { describe, expect, it } from 'vitest'

import { appViewRegistry } from '@/components/layout/workspace-registry'
import { CONTENT_KINDS } from '@/lib/workspace/content-ref'

/**
 * 壳层注册表必须让七类内容都有明确归属：接入的渲染器，或可读占位。
 * OpenUI 的数据来源尚未接入，所以这里同时固定“明确失败”的行为，
 * 防止将来有人用示例 artifact 冒充真实内容。
 */
describe('appViewRegistry', () => {
  it('registers every ContentRef kind before the workspace host mounts', () => {
    for (const kind of CONTENT_KINDS) {
      expect(appViewRegistry.get(kind), `${kind} 应当已登记`).not.toBeNull()
    }
  })

  it('fails OpenUI artifact loading honestly instead of returning placeholder data', async () => {
    const entry = appViewRegistry.get('openui')
    expect(entry?.createAdapter).toBeTruthy()
    const adapter = entry!.createAdapter!({ paneId: 'pane_1', tabId: 'tab_1' })
    expect(adapter).toBeTruthy()

    await adapter.load({ kind: 'openui', id: 'artifact_1' })

    const snapshot = (adapter as unknown as { openui: { getSnapshot(): { status: string; message?: string } } }).openui.getSnapshot()
    expect(snapshot.status).toBe('error')
    expect(snapshot.message).toContain('交互内容接口尚未接入')
  })
})
