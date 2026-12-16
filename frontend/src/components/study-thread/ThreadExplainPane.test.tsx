import { useState } from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import {
  ArtifactApiError,
  generateUnitExplanation,
  getArtifact,
  getUnitExplanation,
  type UnitExplainerResponse,
} from '@/lib/clients/artifacts'
import { listConversationArtifacts } from '@/lib/clients/agent'
import type { StudyThread } from '@/lib/clients/study-threads'
import { MODEL_GUIDANCE_SETTINGS_TAB } from '@/lib/model-guidance'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { useExplainerCache } from '@/lib/study-thread/use-explainer-cache'

// 中央的渲染器分派是本组件的职责；交互卡内部渲染（OpenUI 运行时）不在本文件范围。
vi.mock('@/components/study-thread/ThreadOpenUICard', () => ({
  ThreadOpenUICard: ({ artifactId }: { artifactId: string }) => (
    <div data-testid="thread-openui-card" data-artifact-id={artifactId} />
  ),
}))

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return {
    ...actual,
    getUnitExplanation: vi.fn(),
    generateUnitExplanation: vi.fn(),
    getArtifact: vi.fn(),
  }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, listConversationArtifacts: vi.fn() }
})

const getExplanationMock = vi.mocked(getUnitExplanation)
const generateExplanationMock = vi.mocked(generateUnitExplanation)
const getArtifactMock = vi.mocked(getArtifact)
const listArtifactsMock = vi.mocked(listConversationArtifacts)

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
  objectiveVersionId: null,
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

function PaneHarness({ hasMaterial = false }: { hasMaterial?: boolean }) {
  // 原文对照的开合由宿主持有（线程页 / 工作区标签各一份），这里模拟宿主。
  const [sourceOpen, setSourceOpen] = useState(false)
  useExplainerCache(THREAD.id)
  return (
    <ThreadExplainPane
      sourceOpen={sourceOpen}
      onSourceOpenChange={setSourceOpen}
      thread={THREAD}
      sourceState={
        hasMaterial
          ? {
              status: 'ready',
              source: { documentId: 'doc-1', learningUnitId: 'lu-1', chunkId: null },
              detail: null,
            }
          : { status: 'none', source: null, detail: null }
      }
      onBindSource={vi.fn().mockResolvedValue(undefined)}
      onAppendToNote={vi.fn()}
    />
  )
}

function renderPane(hasMaterial = false) {
  return render(
    <MemoryRouter>
      <PaneHarness hasMaterial={hasMaterial} />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  paneContentStore.resetForTests()
  threadWorkbenchBridge.resetForTests()
  getExplanationMock.mockReset()
  generateExplanationMock.mockReset()
  getArtifactMock.mockReset()
  listArtifactsMock.mockReset()
  listArtifactsMock.mockResolvedValue([])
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

  it('有绑定资料且未生成 AI 讲解时提供「查看原文对照」次按钮，点后展开并收起次按钮', async () => {
    getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))

    renderPane(true)

    expect(
      await screen.findByText('尚未生成 AI 讲解；你可以先展开「原文对照」直接阅读，或在配置模型后生成讲解。'),
    ).toBeInTheDocument()
    const generateBtn = screen.getByRole('button', { name: '生成本节讲解' })
    expect(generateBtn).toBeEnabled()
    const viewSourceBtn = screen.getByRole('button', { name: '查看原文对照' })
    expect(viewSourceBtn.className).not.toContain('bg-[var(--primary)]')

    fireEvent.click(viewSourceBtn)
    expect(screen.getByRole('region', { name: '原文对照' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看原文对照' })).not.toBeInTheDocument()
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

  it('首次生成没有可用模型：给出设置入口，不显示任何讲解内容', async () => {
    // #391：后端不再写入替代工件，所以第一次生成就是一次失败 + 引导。
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )
    generateExplanationMock.mockRejectedValue(
      new ArtifactApiError(
        'MODEL_NOT_CONFIGURED',
        '还没有可用的模型：请到设置的「AI 与模型」添加并选中一个可用的提供商，再回到这里重试。',
        503,
      ),
    )

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: '生成本节讲解' }))

    const alert = await screen.findByTestId('explainer-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'model')
    const link = screen.getByRole('link', { name: /去设置/ })
    expect(link).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
    // 没有任何内容被造出来冒充讲解。
    expect(paneContentStore.read(THREAD.id).explain.explainer).toBeNull()
    expect(screen.queryByTestId('explainer-legacy-fallback')).not.toBeInTheDocument()
    expect(screen.getByText('未绑定资料，讲解基于一般知识，不是来自你的资料。')).toBeInTheDocument()
  })

  it('讲解正文渲染加粗与行内代码，且 summary 与首个降级块同文时只显示一次', async () => {
    const summary = '**一句话定义**：DNS 把 `www.example.com` 翻译成 IP。'
    const response = explainerResponse(summary)
    response.artifact.document.fallbackBlocks = [
      { kind: 'markdown', text: `  ${summary}  ` },
      { kind: 'text', text: '另一段要点。' },
    ]
    getExplanationMock.mockResolvedValue(response)

    renderPane()

    const bold = await screen.findByText('一句话定义')
    expect(bold.tagName).toBe('STRONG')
    const code = screen.getByText('www.example.com')
    expect(code.tagName).toBe('CODE')
    expect(document.body.textContent).not.toContain('**')
    expect((document.body.textContent ?? '').split('一句话定义')).toHaveLength(2)
    expect(await screen.findByText('另一段要点。')).toBeInTheDocument()
  })

  it('旧版本写入的占位讲解仍可读，并如实标出来源', async () => {
    const legacy = explainerResponse('旧版占位讲解正文')
    legacy.provenance = 'deterministic_fallback'
    legacy.artifact.document.provenance = 'deterministic_fallback'
    getExplanationMock.mockResolvedValue(legacy)

    renderPane()

    expect(await screen.findByText('旧版占位讲解正文')).toBeInTheDocument()
    const notice = screen.getByTestId('explainer-legacy-fallback')
    expect(notice).toHaveTextContent('没有调用 AI 模型')
    // 下一步就在工具栏上；不需要用户去猜怎么换掉占位内容。
    expect(screen.getByRole('button', { name: '重新生成' })).toBeInTheDocument()
  })

  it('正式生成的讲解不标占位来源', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('正式讲解'))

    renderPane()

    expect(await screen.findByText('正式讲解')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-legacy-fallback')).not.toBeInTheDocument()
  })

  it('演示被降级时在正文给出提示，不伪装成正常演示', async () => {
    const degraded = explainerResponse('降级后的可读正文')
    degraded.artifact.document.demoFallbackReason = 'param:family'
    getExplanationMock.mockResolvedValue(degraded)

    renderPane()

    expect(await screen.findByText('降级后的可读正文')).toBeInTheDocument()
    const notice = screen.getByTestId('explainer-degraded')
    expect(notice).toHaveTextContent('已降级为可读内容')
    expect(notice).toHaveAttribute('data-degraded-reason', 'param:family')
  })
})

describe('交互讲解 iframe 头部去重（#788）', () => {
  const INTERACTIVE_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>.explainer{}</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<button type="button" id="snapshot">记录当前步骤到笔记</button>
</div>
<script type="application/json" id="explainer-data">{"shape":"mechanism"}</script>
</body>
</html>`

  it('iframe 的 srcDoc 隐藏模板头部，外层 Markdown 摘要仍只有一份', async () => {
    const summary = '**说明**：这条线程没有绑定任何资料，用 `www.example.com` 演示。\n\n第二段。'
    const response = explainerResponse(summary)
    response.complexity = 'interactive'
    response.artifact.document.complexity = 'interactive'
    response.artifact.document.html = INTERACTIVE_HTML
    response.artifact.document.fallbackBlocks = [
      { kind: 'markdown', text: summary },
      { kind: 'steps', text: '1. 查缓存\n2. 问递归服务器' },
    ]
    getExplanationMock.mockResolvedValue(response)

    renderPane()

    const bold = await screen.findByText('说明')
    expect(bold.tagName).toBe('STRONG')
    expect(screen.getByText('www.example.com').tagName).toBe('CODE')
    const frame = document.querySelector('iframe') as HTMLIFrameElement
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    const srcDoc = frame.getAttribute('srcdoc') ?? ''
    const rule = '.explainer > h1,.explainer > .summary{display:none}'
    expect(srcDoc.indexOf(rule)).toBeGreaterThanOrEqual(0)
    expect(srcDoc.indexOf(rule)).toBeLessThan(srcDoc.indexOf('</head>'))
    expect(srcDoc).toContain('id="snapshot"')
    expect(srcDoc).toContain('id="explainer-data"')
    // 外层标题与摘要都保留，且同文的首个降级块没有重复显示。
    expect(screen.getByRole('heading', { name: '本节精讲' })).toBeInTheDocument()
    expect((document.body.textContent ?? '').split('说明').length).toBe(2)
    expect(screen.getByText('查缓存')).toBeInTheDocument()
    expect(document.body.textContent ?? '').not.toContain('**')
  })
})

describe('建模理解视图：步进式讲解', () => {
  it('只显示当前讲解块，块末最多一道可重试的本地微题', async () => {
    const response = explainerResponse('本节概述')
    response.artifact.document.fallbackBlocks = [
      { kind: 'text', text: '批大小 = 16\n迭代次数 = 20' },
      { kind: 'text', text: '相关性不能直接证明因果关系。' },
    ]
    getExplanationMock.mockResolvedValue(response)
    renderPane()

    const check = await screen.findByRole('textbox', { name: /批大小/ })
    expect(screen.getAllByRole('textbox')).toEqual([check])
    expect(screen.queryByText('相关性不能直接证明因果关系。')).not.toBeInTheDocument()
    fireEvent.change(check, { target: { value: '16' } })
    fireEvent.click(screen.getByRole('button', { name: '核对答案' }))
    expect(screen.getByText('答对了')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: '下一步' }))
    expect(screen.getByText('相关性不能直接证明因果关系。')).toBeVisible()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.queryByText('答对了')).not.toBeInTheDocument()
    expect(generateExplanationMock).not.toHaveBeenCalled()
  })
})

describe('建模理解视图：原文对照、68ch 与多模型胶囊（#216 S2）', () => {
  function artifactView(artifactId: string, title: string, summaryMarkdown: string) {
    return {
      artifactId,
      kind: 'interactive_html' as const,
      title,
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'static_card',
        title,
        summaryMarkdown,
        html: '',
        fallbackBlocks: [],
        provenance: 'model',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
    }
  }

  it('只有一个已缓存讲解时不显示胶囊条', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'artifact-本节讲解', artifactKind: 'interactive_html', title: '本节精讲' },
    ])

    renderPane()

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-model-capsule')).not.toBeInTheDocument()
  })

  it('多份讲解 artifact 时给出胶囊条，可切到另一份再切回来', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'artifact-本节讲解', artifactKind: 'interactive_html', title: '本节精讲' },
      { artifactId: 'art-old', artifactKind: 'interactive_html', title: '旧版模型' },
      // 非讲解内容不进候选
      { artifactId: 'art-card', artifactKind: 'openui', title: '交互卡' },
    ])
    getArtifactMock.mockResolvedValue(artifactView('art-old', '旧版模型', '旧版讲解正文'))

    renderPane()

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    const capsule = await screen.findByTestId('explainer-model-capsule')
    expect(screen.getByTestId('explainer-model-1')).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('explainer-model-2')).toHaveAttribute('aria-selected', 'false')
    expect(screen.queryByTestId('explainer-model-3')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-model-2'))

    expect(await screen.findByText('旧版讲解正文')).toBeInTheDocument()
    expect(getArtifactMock).toHaveBeenCalledWith('art-old', expect.anything())
    expect(screen.getByTestId('explainer-model-2')).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByText('本节讲解')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-model-1'))
    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(capsule).toBeInTheDocument()
  })

  it('历史模型读不到时说清楚并可回到本节讲解（不白屏）', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'artifact-本节讲解', artifactKind: 'interactive_html' },
      { artifactId: 'art-gone', artifactKind: 'interactive_html' },
    ])
    getArtifactMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有这份讲解', 404))

    renderPane()
    await screen.findByText('本节讲解')
    fireEvent.click(await screen.findByTestId('explainer-model-2'))

    const alert = await screen.findByTestId('explainer-model-failure')
    expect(alert).toHaveTextContent('没有这份讲解')

    fireEvent.click(screen.getByRole('button', { name: '回到本节讲解' }))
    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
  })

  it('原文对照可展开/收起，正文保持 68ch 阅读宽度', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))

    renderPane()

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    const toggle = screen.getByRole('button', { name: '原文对照' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('region', { name: '原文对照' })).not.toBeInTheDocument()

    fireEvent.click(toggle)

    expect(screen.getByRole('region', { name: '原文对照' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '收起原文对照' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    // 对照是并排信息，不是把讲解换掉
    expect(screen.getByText('本节讲解')).toBeInTheDocument()

    const article = screen.getByText('本节讲解').closest('article')
    expect(article?.className).toContain('max-w-[68ch]')

    fireEvent.click(screen.getByRole('button', { name: '收起原文对照' }))
    expect(screen.queryByRole('region', { name: '原文对照' })).not.toBeInTheDocument()
  })
})

describe('建模理解视图：右栏图解锚点（#217）', () => {
  function anchoredExplainer(artifactId: string, title: string, summaryMarkdown: string) {
    return {
      artifactId,
      kind: 'interactive_html' as const,
      title,
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'static_card',
        title,
        summaryMarkdown,
        html: '',
        fallbackBlocks: [],
        provenance: 'model',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
    }
  }

  function openUiCard(artifactId: string, title: string) {
    return {
      ...anchoredExplainer(artifactId, title, ''),
      kind: 'openui' as const,
      rendererKind: 'openui',
      document: { kind: 'openui', nodes: [] },
    }
  }

  it('锚到交互卡时交给 OpenUI 渲染器，而不是报「这是一张交互卡」', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    getArtifactMock.mockResolvedValue(openUiCard('art-card', '二级页表对比'))
    threadWorkbenchBridge.openArtifact(THREAD.id, 'art-card')

    renderPane()

    const card = await screen.findByTestId('thread-openui-card')
    expect(card).toHaveAttribute('data-artifact-id', 'art-card')
    expect(screen.getByTestId('explainer-openui-anchor')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-model-failure')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-back-to-current'))

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(threadWorkbenchBridge.getArtifactAnchor(THREAD.id)).toBeNull()
  })

  it('锚到讲解工件时直接显示那一份，不必先点胶囊', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'artifact-本节讲解', artifactKind: 'interactive_html', title: '本节精讲' },
      { artifactId: 'art-anchored', artifactKind: 'interactive_html', title: '上一版模型' },
    ])
    getArtifactMock.mockResolvedValue(anchoredExplainer('art-anchored', '上一版模型', '上一版正文'))
    threadWorkbenchBridge.openArtifact(THREAD.id, 'art-anchored')

    renderPane()

    expect(await screen.findByText('上一版正文')).toBeInTheDocument()
    expect(getArtifactMock).toHaveBeenCalledWith('art-anchored', expect.anything())
    // 胶囊跟着锚点走：同一份选中状态，不出现第二套选择。
    expect(await screen.findByTestId('explainer-model-2')).toHaveAttribute('aria-selected', 'true')
  })

  it('锚点工件读不到时说清楚原因，并保留回到本节讲解', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    getArtifactMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '这份图解不在了', 404))
    threadWorkbenchBridge.openArtifact(THREAD.id, 'art-gone')

    renderPane()

    const alert = await screen.findByTestId('explainer-model-failure')
    expect(alert).toHaveTextContent('这份图解不在了')

    fireEvent.click(screen.getByRole('button', { name: '回到本节讲解' }))
    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
  })

  it('别的线程的锚点不会串到这一条线程', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    threadWorkbenchBridge.openArtifact('thread-other', 'art-other')

    renderPane()

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(getArtifactMock).not.toHaveBeenCalled()
    expect(screen.queryByTestId('explainer-openui-anchor')).not.toBeInTheDocument()
  })

  it('重新生成本节讲解后回到本节讲解，不停在旧模型上', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    getArtifactMock.mockResolvedValue(anchoredExplainer('art-old', '旧模型', '旧模型正文'))
    generateExplanationMock.mockResolvedValue(explainerResponse('新讲解'))
    threadWorkbenchBridge.openArtifact(THREAD.id, 'art-old')

    renderPane()
    expect(await screen.findByText('旧模型正文')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    expect(await screen.findByText('新讲解')).toBeInTheDocument()
    expect(threadWorkbenchBridge.getArtifactAnchor(THREAD.id)).toBeNull()
  })
})
