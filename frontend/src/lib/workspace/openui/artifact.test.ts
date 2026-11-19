import { describe, expect, it } from 'vitest'

import {
  decodeOpenUIArtifact,
  OPENUI_ARTIFACT_SCHEMA_VERSION,
  OPENUI_MAX_RAW_LENGTH,
} from './artifact'
import { OPENUI_CATALOG_VERSION } from './catalog'

function artifactInput(overrides: Record<string, unknown> = {}) {
  return {
    artifactId: 'art_1',
    rendererKind: 'openui',
    schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
    catalogVersion: OPENUI_CATALOG_VERSION,
    raw: '{"components":[{"component":"markdown"}]}',
    document: {
      components: [{ id: 'a1', component: 'markdown', props: { text: '正文' } }],
    },
    sources: [{ kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }],
    revision: 3,
    title: '二分查找入门',
    ephemeral: true,
    ...overrides,
  }
}

describe('artifact 解码', () => {
  it('保留契约要求的全部字段', () => {
    const result = decodeOpenUIArtifact(artifactInput())
    expect(result.status).toBe('ok')
    if (result.status !== 'ok') throw new Error(result.status)

    expect(result.artifact).toMatchObject({
      artifactId: 'art_1',
      rendererKind: 'openui',
      schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
      catalogVersion: OPENUI_CATALOG_VERSION,
      revision: 3,
      ephemeral: true,
      title: '二分查找入门',
    })
    expect(result.artifact.sources).toEqual([
      { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' },
    ])
    expect(result.artifact.document.nodes.map((node) => node.id)).toEqual(['a1'])
  })

  it('未知 schemaVersion 降级为只读原始文本，不猜结构', () => {
    const raw = '{"components":[{"component":"markdown"}]}'
    const result = decodeOpenUIArtifact(
      artifactInput({ schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION + 1, raw }),
    )

    expect(result.status).toBe('incompatible')
    if (result.status !== 'incompatible') throw new Error(result.status)
    expect(result.reason).toBe('schema-version')
    expect(result.message).toContain(String(OPENUI_ARTIFACT_SCHEMA_VERSION + 1))
    expect(result.raw).toBe(raw)
    expect(result.title).toBe('二分查找入门')
    expect(result.revision).toBe(3)
  })

  it('v1 旧数据继续解码，并保留它自己的目录版本', () => {
    const result = decodeOpenUIArtifact(artifactInput({ catalogVersion: 1 }))
    expect(result.status).toBe('ok')
    if (result.status !== 'ok') throw new Error(result.status)
    expect(result.artifact.catalogVersion).toBe(1)
    expect(result.artifact.document.nodes.map((node) => node.id)).toEqual(['a1'])
  })

  it('未知 catalogVersion 同样降级', () => {
    const result = decodeOpenUIArtifact(artifactInput({ catalogVersion: 99 }))
    expect(result.status).toBe('incompatible')
    if (result.status !== 'incompatible') throw new Error(result.status)
    expect(result.reason).toBe('catalog-version')
    // 提示里列出的是“支持的版本”，不是“当前版本”。
    expect(result.message).toContain('1 / 2')
  })

  it('文档非法时返回可读错误', () => {
    const result = decodeOpenUIArtifact(artifactInput({ document: { components: [] } }))
    expect(result.status).toBe('invalid')
    if (result.status !== 'invalid') throw new Error(result.status)
    expect(result.reason).toBe('invalid-document')
    expect(result.message).toContain('交互内容')
    expect(result.diagnostics.length).toBeGreaterThan(0)
  })

  it('缺少 artifactId / revision 视为元数据损坏', () => {
    for (const overrides of [{ artifactId: undefined }, { artifactId: '../etc/passwd' }, { revision: -1 }]) {
      const result = decodeOpenUIArtifact(artifactInput(overrides))
      expect(result.status).toBe('invalid')
      if (result.status !== 'invalid') throw new Error(result.status)
      expect(result.reason).toBe('invalid-meta')
    }
  })

  it('非对象输入不抛错', () => {
    for (const input of [null, 42, 'openui', [1, 2]]) {
      const result = decodeOpenUIArtifact(input)
      expect(result.status).toBe('invalid')
    }
  })
})

describe('来源与原始文本', () => {
  it('不可识别的来源被丢弃并告警，其余保留', () => {
    const result = decodeOpenUIArtifact(
      artifactInput({
        sources: [
          { kind: 'note', id: 'note_1' },
          { kind: 'plan', id: 'plan_1' },
          { kind: 'document', id: '../etc/passwd' },
        ],
      }),
    )

    expect(result.status).toBe('ok')
    if (result.status !== 'ok') throw new Error(result.status)
    expect(result.artifact.sources).toEqual([{ kind: 'note', id: 'note_1' }])
    expect(
      result.diagnostics.filter((diagnostic) => diagnostic.code === 'invalid-source'),
    ).toHaveLength(2)
  })

  it('来源不是数组时忽略并告警', () => {
    const result = decodeOpenUIArtifact(artifactInput({ sources: 'note_1' }))
    expect(result.status).toBe('ok')
    if (result.status !== 'ok') throw new Error(result.status)
    expect(result.artifact.sources).toEqual([])
    expect(result.diagnostics).toContainEqual(
      expect.objectContaining({ level: 'warning', code: 'invalid-source' }),
    )
  })

  it('缺少显式 raw 时把 document 序列化为降级文本', () => {
    const result = decodeOpenUIArtifact(artifactInput({ raw: undefined }))
    expect(result.status).toBe('ok')
    if (result.status !== 'ok') throw new Error(result.status)
    expect(result.artifact.raw).toContain('markdown')
  })

  it('超长原始文本被截断', () => {
    const raw = 'x'.repeat(OPENUI_MAX_RAW_LENGTH + 500)
    const result = decodeOpenUIArtifact(artifactInput({ raw }))
    expect(result.status).toBe('ok')
    if (result.status !== 'ok') throw new Error(result.status)
    expect(result.artifact.raw.length).toBe(OPENUI_MAX_RAW_LENGTH + 1)
    expect(result.artifact.raw.endsWith('…')).toBe(true)
  })

  it('未知组件在 artifact 层同样只降级该块', () => {
    const result = decodeOpenUIArtifact(
      artifactInput({
        document: {
          components: [
            { id: 'a1', component: 'markdown', props: { text: '正文' } },
            { id: 'a2', component: 'spreadsheet', props: {} },
          ],
        },
      }),
    )

    expect(result.status).toBe('ok')
    if (result.status !== 'ok') throw new Error(result.status)
    expect(result.artifact.document.nodes).toHaveLength(2)
    expect(result.artifact.document.nodes[1].component).toBe('unsupported')
  })
})
