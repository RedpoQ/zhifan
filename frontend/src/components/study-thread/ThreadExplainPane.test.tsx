import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import {
  ArtifactApiError,
  generateUnitExplanation,
  getUnitExplanation,
  type UnitExplainerResponse,
} from '@/lib/clients/artifacts'
import type { StudyThread } from '@/lib/clients/study-threads'
import { MODEL_GUIDANCE_SETTINGS_TAB } from '@/lib/model-guidance'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return {
    ...actual,
    getUnitExplanation: vi.fn(),
    generateUnitExplanation: vi.fn(),
  }
})

const getExplanationMock = vi.mocked(getUnitExplanation)
const generateExplanationMock = vi.mocked(generateUnitExplanation)

const THREAD: StudyThread = {
  id: 'thread-explain-1',
  title: '相关性与因果',
  problemStatement: '说明相关性为什么不能直接推出因果',
  checkpointSummary: null,
  nextAction: null,
  revision: 1,
  sourceRef: null,
  noteId: 'note-1',
  conversationId: 'conv-1',
  reviewSessionId: null,
  createdAt: '2026-11-28T00:00:00Z',
  updatedAt: '2026-11-28T00:00:00Z',
}

function explainerResponse(summary: string): UnitExplainerResponse {
  return {
    status: 'generated',
    complexity: 'static_card',
    provenance: 'test',
    materialScope: 'none',
    artifact: {
      artifactId: `artifact-${summary}`,
      kind: 'lesson',
      title: '本节精讲',
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'static_card',
        materialScope: 'none',
        title: '本节精讲',
        summaryMarkdown: summary,
        html: '',
        fallbackBlocks: [],
        provenance: 'test',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
    },
  } as UnitExplainerResponse
}

function renderPane() {
  return render(
    <MemoryRouter>
      <ThreadExplainPane
        thread={THREAD}
        sourceState={{ status: 'none', source: null, detail: null }}
        onBindSource={vi.fn().mockResolvedValue(undefined)}
        onAppendToNote={vi.fn()}
      />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  paneContentStore.resetForTests()
  getExplanationMock.mockReset()
  generateExplanationMock.mockReset()
})

describe('ThreadExplainPane 内容状态（#189）', () => {
  it('未生成时只给一个主操作，生成成功后进入已就绪', async () => {
    getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))
    generateExplanationMock.mockResolvedValue(explainerResponse('新生成的讲解'))

    renderPane()

    const generate = await screen.findByRole('button', { name: '生成本节讲解' })
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('idle')

    fireEvent.click(generate)

    expect(await screen.findByText('新生成的讲解')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('ready')
  })

  it('生成中保留旧内容，并在窗格内说明正在生成新版本', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    let resolveGenerate: (value: UnitExplainerResponse) => void = () => undefined
    generateExplanationMock.mockReturnValue(
      new Promise<UnitExplainerResponse>((resolve) => {
        resolveGenerate = resolve
      }),
    )

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    expect(await screen.findByTestId('explainer-regenerating')).toBeInTheDocument()
    // 旧内容没有被清空
    expect(screen.getByText('旧讲解')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('generating')

    resolveGenerate(explainerResponse('新讲解'))
    expect(await screen.findByText('新讲解')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-regenerating')).not.toBeInTheDocument()
  })

  it('失败时保留已有讲解、给出重试，且不显示原始 HTTP 文案', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('已经生成的讲解'))
    generateExplanationMock.mockRejectedValueOnce(new Error('请求超时 (15000ms)'))
    generateExplanationMock.mockResolvedValueOnce(explainerResponse('重试后的讲解'))

    renderPane()
    expect(await screen.findByText('已经生成的讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    const alert = await screen.findByTestId('explainer-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'message')
    expect(alert).toHaveTextContent('生成讲解失败，已有内容已保留，可重试。')
    expect(alert).not.toHaveTextContent('15000')
    expect(screen.getByText('已经生成的讲解')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('failed')

    fireEvent.click(screen.getByRole('button', { name: '重试生成' }))
    expect(await screen.findByText('重试后的讲解')).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.queryByTestId('explainer-failure')).not.toBeInTheDocument()
    })
  })

  it('模型未配置时复用 ModelGuidance 的文案与设置入口', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('已经生成的讲解'))
    generateExplanationMock.mockRejectedValue(
      new ArtifactApiError('MODEL_NOT_CONFIGURED', '还没有可用的模型。', 503),
    )

    renderPane()
    expect(await screen.findByText('已经生成的讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    const alert = await screen.findByTestId('explainer-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'model')
    expect(alert).toHaveTextContent('还没有可用的模型')
    const link = screen.getByRole('link', { name: /去设置/ })
    expect(link).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
  })

  it('读缓存期间只显示读取中，不把未生成当结果', async () => {
    getExplanationMock.mockReturnValue(new Promise<UnitExplainerResponse>(() => undefined))

    renderPane()

    expect(await screen.findByText('正在读取本节讲解…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('loading')
  })
})
