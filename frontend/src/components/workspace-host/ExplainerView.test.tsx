import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ExplainerView } from './ExplainerView'
import {
  EXPLAINER_FRAME_DEFAULT_HEIGHT,
  EXPLAINER_FRAME_MAX_HEIGHT,
  EXPLAINER_FRAME_MIN_HEIGHT,
} from './explainer-frame-protocol'
import * as artifacts from '@/lib/clients/artifacts'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import type { ContentRef } from '@/lib/workspace/content-ref'

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getArtifact: vi.fn(), generateUnitExplanation: vi.fn() }
})

const getArtifact = vi.mocked(artifacts.getArtifact)
const generateUnitExplanation = vi.mocked(artifacts.generateUnitExplanation)

const ARTIFACT = {
  artifactId: 'art_html_1',
  kind: 'interactive_html',
  title: '二分查找的收敛过程',
  revision: 3,
  schemaVersion: 2,
  catalogVersion: 1,
  rendererKind: 'interactive_html',
  raw: '',
  document: {
    kind: 'interactive_html',
    complexity: 'interactive',
    title: '二分查找的收敛过程',
    summaryMarkdown: '每次把区间折半。',
    html: '<html><body><p>演示</p></body></html>',
    fallbackBlocks: [{ kind: 'markdown', text: '折半后区间长度减半' }],
    provenance: 'generated',
  },
  sources: [],
  ephemeral: true,
  runId: null,
  createdAt: '2026-11-24T00:00:00Z',
  updatedAt: '2026-11-24T00:00:00Z',
}

function renderView(content: ContentRef, onTitle = vi.fn()) {
  return render(
    <ExplainerView
      content={content}
      paneId="pane_1"
      tabId="tab_1"
      active
      adapter={null}
      reportTitle={onTitle}
    />,
  )
}

beforeEach(() => {
  paneContentStore.resetForTests()
  getArtifact.mockReset()
  generateUnitExplanation.mockReset()
  getArtifact.mockResolvedValue(ARTIFACT as never)
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('讲解标签页', () => {
  it('显示服务端标题/版本，HTML 只进沙箱 iframe（不给 allow-same-origin）', async () => {
    const onTitle = vi.fn()
    renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 }, onTitle)

    expect(await screen.findByTestId('explainer-view')).toHaveAttribute(
      'data-artifact-id',
      'art_html_1',
    )
    expect(getArtifact).toHaveBeenCalledWith('art_html_1', expect.any(AbortSignal), 3)
    expect(screen.getByTestId('explainer-view-meta')).toHaveTextContent('版本 3')
    expect(screen.getByTestId('explainer-view-summary')).toHaveTextContent('每次把区间折半。')

    const frame = screen.getByTestId('explainer-view-frame') as HTMLIFrameElement
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(frame.getAttribute('srcdoc')).toContain('演示')

    // 标题登记给标签条（这是标签显示标题的唯一来源）。
    expect(onTitle).toHaveBeenCalledWith('二分查找的收敛过程')
    // 没有版本漂移就不提示。
    expect(screen.queryByTestId('explainer-view-revision-notice')).toBeNull()
  })

  it('交互 iframe 的 srcDoc 隐藏模板头部标题与摘要，外层摘要只显示一份', async () => {
    const template = `<!DOCTYPE html>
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
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      document: {
        ...ARTIFACT.document,
        summaryMarkdown: '**重点**：`O(log n)` 收敛。',
        html: template,
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })

    const frame = (await screen.findByTestId('explainer-view-frame')) as HTMLIFrameElement
    const srcDoc = frame.getAttribute('srcdoc') ?? ''
    const rule = '.explainer > h1,.explainer > .summary{display:none}'
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(srcDoc.indexOf(rule)).toBeGreaterThanOrEqual(0)
    expect(srcDoc.indexOf(rule)).toBeLessThan(srcDoc.indexOf('</head>'))
    expect(srcDoc).toContain('id="snapshot"')
    expect(srcDoc).toContain('id="explainer-data"')
    expect(srcDoc).toContain('Content-Security-Policy')
    expect(screen.getAllByTestId('explainer-view-summary')).toHaveLength(1)
    expect(document.body.textContent ?? '').not.toContain('**')
  })

  it('演示被降级时给出可读提示，不把降级内容当成正常演示', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      revision: 1,
      document: {
        ...ARTIFACT.document,
        complexity: 'static_card',
        html: '',
        fallbackBlocks: [{ kind: 'steps', text: '第一步' }],
        demoFallbackReason: 'mechanism:participants',
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    const notice = await screen.findByTestId('explainer-view-degraded')
    expect(notice).toHaveTextContent('已降级为可读内容')
    expect(notice).toHaveAttribute('data-degraded-reason', 'mechanism:participants')
    expect(screen.queryByTestId('explainer-view-frame')).toBeNull()
  })

  it('静态讲解不渲染 iframe，只显示摘要与降级块', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      revision: 1,
      document: {
        complexity: 'static_card',
        summaryMarkdown: '静态摘要',
        html: '',
        fallbackBlocks: [],
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    expect(await screen.findByTestId('explainer-view-summary')).toHaveTextContent('静态摘要')
    expect(screen.queryByTestId('explainer-view-frame')).toBeNull()
  })

  it('服务端版本前进时说明「这个标签打开的是哪一版」，不冒充最新版', async () => {
    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    const notice = await screen.findByTestId('explainer-view-revision-notice')
    expect(notice).toHaveTextContent('版本 3')
    expect(notice).toHaveTextContent('版本 1')
  })

  it('读取失败给出可行动的失败态，并把标签标题清空（不编一个标题）', async () => {
    getArtifact.mockRejectedValue(new Error('内容加载失败'))
    const onTitle = vi.fn()
    renderView({ kind: 'explainer', id: 'art_missing', revision: 1 }, onTitle)

    const error = await screen.findByTestId('explainer-view-error')
    expect(error).toHaveTextContent('这次讲解打不开')
    expect(error).toHaveTextContent('内容加载失败')
    expect(onTitle).toHaveBeenCalledWith(null)
  })

  it('不是讲解的 artifact 明确说不行，而不是渲一张空白卡', async () => {
    getArtifact.mockResolvedValue({ ...ARTIFACT, kind: 'openui' } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    await waitFor(() =>
      expect(screen.getByTestId('explainer-view-error')).toHaveTextContent('不是讲解'),
    )
  })

  it('摘要与降级块按 Markdown 渲染，重复段落不显示两次', async () => {
    const summary = '**重点**：`O(log n)` 收敛。'
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      revision: 1,
      document: {
        ...ARTIFACT.document,
        complexity: 'static_card',
        html: '',
        summaryMarkdown: summary,
        fallbackBlocks: [
          { kind: 'markdown', text: summary },
          { kind: 'markdown', text: '第二块 **加粗**' },
        ],
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    const bold = await screen.findByText('重点')
    expect(bold.tagName).toBe('STRONG')
    const code = screen.getByText('O(log n)')
    expect(code.tagName).toBe('CODE')
    expect(document.body.textContent).not.toContain('**')
    expect((document.body.textContent ?? '').split('重点')).toHaveLength(2)
    expect(screen.getByTestId('explainer-view-blocks')).toHaveTextContent('第二块')
    expect(screen.getByTestId('explainer-view-blocks')).not.toHaveTextContent('收敛')
  })

  it('服务端存储形状的 fallbackBlocks 也显示，不丢要点块', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      document: {
        ...ARTIFACT.document,
        complexity: 'static_card',
        html: '',
        summaryMarkdown: '静态摘要',
        fallbackBlocks: [
          {
            id: 'el_steps',
            component: 'steps',
            props: { title: '要点', steps: ['第一步。', '第二步。'] },
          },
        ],
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })

    const blocks = await screen.findByTestId('explainer-view-blocks')
    expect(blocks).toHaveTextContent('第一步。')
    expect(blocks).toHaveTextContent('第二步。')
    expect(screen.queryByTestId('explainer-view-frame')).toBeNull()
  })

  it('旧版本写入的占位讲解标出来源，正式讲解不标', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      document: {
        ...ARTIFACT.document,
        complexity: 'static_card',
        html: '',
        provenance: 'deterministic_fallback',
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })

    const notice = await screen.findByTestId('explainer-view-provenance')
    expect(notice).toHaveTextContent('没有调用 AI 模型')
  })

  it('正式生成的讲解不显示占位来源提示', async () => {
    renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })

    await screen.findByTestId('explainer-view')
    expect(screen.queryByTestId('explainer-view-provenance')).toBeNull()
  })
})

describe('讲解标签页：动态高度、降级前置与容器自适应（#884）', () => {
  function attachFakeWindow(frame: HTMLIFrameElement) {
    const fakeWin = { postMessage: vi.fn() } as unknown as Window
    Object.defineProperty(frame, 'contentWindow', {
      configurable: true,
      get: () => fakeWin,
    })
    return fakeWin
  }

  function dispatchFrameMessage(data: unknown, source: MessageEventSource | null, origin = 'null') {
    act(() => {
      window.dispatchEvent(new MessageEvent('message', { data, source, origin }))
    })
  }

  it('消费来自当前沙箱 iframe（不透明 null origin）的 zhifan:explainer-height 并动态调整高度，忽略错误来源与畸形消息', async () => {
    const { unmount } = renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })

    const frame = (await screen.findByTestId('explainer-view-frame')) as HTMLIFrameElement
    const fakeWin = attachFakeWindow(frame)
    const otherWin = { postMessage: vi.fn() } as unknown as Window

    // 默认高度不再写死 720px。
    expect(frame.className).not.toContain('h-[720px]')
    expect(frame.className).not.toContain('min-h-[720px]')
    expect(frame.style.height).toBe(`${EXPLAINER_FRAME_DEFAULT_HEIGHT}px`)

    // 合法消息（sandbox iframe 的不透明 origin === 'null'）更新高度。
    dispatchFrameMessage({ type: 'zhifan:explainer-height', height: 540 }, fakeWin, 'null')
    expect(frame.style.height).toBe('540px')
    expect(frame).toHaveAttribute('data-frame-clamped', 'false')

    // 其他窗口或空 source 的消息必须被忽略。
    dispatchFrameMessage({ type: 'zhifan:explainer-height', height: 900 }, otherWin, 'null')
    dispatchFrameMessage({ type: 'zhifan:explainer-height', height: 900 }, null, 'null')
    expect(frame.style.height).toBe('540px')

    // 畸形 payload 必须被忽略。
    for (const bad of [
      null,
      'height',
      { type: 'other', height: 800 },
      { type: 'zhifan:explainer-height', height: '800' },
      { type: 'zhifan:explainer-height', height: 0 },
      { type: 'zhifan:explainer-height', height: -50 },
      { type: 'zhifan:explainer-height', height: Number.NaN },
      { type: 'zhifan:explainer-height', height: Number.POSITIVE_INFINITY },
    ]) {
      dispatchFrameMessage(bad, fakeWin, 'null')
    }
    expect(frame.style.height).toBe('540px')

    // 低于下限钳制到最小高度，高于上限钳制到最大高度并标记超限。
    dispatchFrameMessage({ type: 'zhifan:explainer-height', height: 80 }, fakeWin, 'null')
    expect(frame.style.height).toBe(`${EXPLAINER_FRAME_MIN_HEIGHT}px`)
    expect(frame).toHaveAttribute('data-frame-clamped', 'false')

    dispatchFrameMessage({ type: 'zhifan:explainer-height', height: 2400 }, fakeWin, 'null')
    expect(frame.style.height).toBe(`${EXPLAINER_FRAME_MAX_HEIGHT}px`)
    expect(frame).toHaveAttribute('data-frame-clamped', 'true')

    // 卸载时清理 message 监听。
    const removeSpy = vi.spyOn(window, 'removeEventListener')
    unmount()
    expect(removeSpy).toHaveBeenCalledWith('message', expect.any(Function))
    removeSpy.mockRestore()
  })

  it('切换不同修订/讲解时复位 iframe 高度，交互容器宽屏加宽且摘要保持 68ch', async () => {
    const { rerender } = renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })
    const frame = (await screen.findByTestId('explainer-view-frame')) as HTMLIFrameElement
    const fakeWin = attachFakeWindow(frame)

    dispatchFrameMessage({ type: 'zhifan:explainer-height', height: 960 }, fakeWin, 'null')
    expect(frame.style.height).toBe('960px')

    // 容器允许在桌面宽屏加宽（max-w-[56rem]），摘要保持 68ch 可读宽度。
    const summary = screen.getByTestId('explainer-view-summary')
    expect(summary.className).toContain('max-w-[68ch]')
    expect(summary.parentElement?.className).toContain('max-w-[56rem]')
    expect(summary.parentElement?.className).toContain('w-full')
    expect(summary.parentElement?.className).toContain('min-w-0')

    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      artifactId: 'art_html_2',
      revision: 1,
      document: {
        ...ARTIFACT.document,
        html: '<html><body><p>短内容演示</p></body></html>',
      },
    } as never)

    rerender(
      <ExplainerView
        content={{ kind: 'explainer', id: 'art_html_2', revision: 1 }}
        paneId="pane_1"
        tabId="tab_1"
        active
        adapter={null}
        reportTitle={vi.fn()}
      />,
    )

    await waitFor(() =>
      expect(screen.getByTestId('explainer-view')).toHaveAttribute('data-artifact-id', 'art_html_2'),
    )
    const nextFrame = screen.getByTestId('explainer-view-frame') as HTMLIFrameElement
    expect(nextFrame.style.height).toBe(`${EXPLAINER_FRAME_DEFAULT_HEIGHT}px`)
  })

  it('降级演示把降级提示前置到 iframe 上方，给出可读原因并在摘要前提示控件差异', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      revision: 1,
      document: {
        ...ARTIFACT.document,
        complexity: 'interactive',
        html: '<html><body><p>分步文字卡</p></body></html>',
        summaryMarkdown: '在下面的参数图里拖动 x、y 两个滑块观察变化。',
        demoFallbackReason: 'scene:relation:plot',
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    const notice = await screen.findByTestId('explainer-view-degraded')
    const frame = screen.getByTestId('explainer-view-frame')
    expect(notice).toHaveTextContent('二维图示未生成')
    expect(notice).toHaveTextContent('已降级为可读内容')
    expect(notice).toHaveAttribute('data-degraded-reason', 'scene:relation:plot')
    // 降级提示在 DOM 中位于 iframe 之前。
    expect(
      notice.compareDocumentPosition(frame) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()

    const summaryHint = screen.getByTestId('explainer-view-summary-degraded-hint')
    expect(summaryHint).toHaveTextContent('以当前界面实际可见控件为准')
    // 没有线程/章节来源时不展示无效的重新生成按钮。
    expect(screen.queryByTestId('explainer-view-degraded-regenerate')).toBeNull()
  })

  it('降级演示携带服务端线程来源时，工作区标签页提供「重新生成演示」入口并原地更新版本与 paneContentStore', async () => {
    const onTitle = vi.fn()
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      revision: 1,
      sources: [{ kind: 'study_thread', id: 'th_workspace_1' }],
      document: {
        ...ARTIFACT.document,
        complexity: 'interactive',
        html: '<html><body><p>降级步骤卡</p></body></html>',
        summaryMarkdown: '降级前摘要',
        demoFallbackReason: 'scene:relation:plot',
      },
    } as never)

    generateUnitExplanation.mockResolvedValue({
      status: 'generated',
      complexity: 'interactive',
      provenance: 'model',
      artifact: {
        ...ARTIFACT,
        kind: 'lesson',
        rendererKind: 'interactive_html',
        title: '重新生成后的二维图示',
        revision: 2,
        sources: [{ kind: 'study_thread', id: 'th_workspace_1' }],
        document: {
          ...ARTIFACT.document,
          title: '重新生成后的二维图示',
          complexity: 'interactive',
          html: '<html><body><p>完整参数图</p></body></html>',
          summaryMarkdown: '重新生成后的完整摘要',
          demoFallbackReason: null,
        },
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 }, onTitle)

    const regenBtn = await screen.findByTestId('explainer-view-degraded-regenerate')
    expect(regenBtn.closest('[role="status"]')).toBeNull()
    fireEvent.click(regenBtn)

    await waitFor(() =>
      expect(screen.getByTestId('explainer-view-summary')).toHaveTextContent(
        '重新生成后的完整摘要',
      ),
    )
    expect(generateUnitExplanation).toHaveBeenCalledWith({
      studyThreadId: 'th_workspace_1',
      regenerate: true,
    })
    expect(screen.getByTestId('explainer-view-meta')).toHaveTextContent('版本 2')
    expect(screen.queryByTestId('explainer-view-degraded')).toBeNull()
    expect(onTitle).toHaveBeenLastCalledWith('重新生成后的二维图示')
    expect(paneContentStore.read('th_workspace_1').explain.phase).toBe('ready')
  })

  it('结构化降级字段驱动统一提示、文字替代、继续阅读与重新生成入口（#1144）', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      revision: 1,
      sources: [{ kind: 'study_thread', id: 'th_1144' }],
      document: {
        ...ARTIFACT.document,
        complexity: 'static_card',
        html: '',
        summaryMarkdown: '区间每次折半。',
        fallbackBlocks: [],
        degraded: true,
        reason: 'fallback:incomplete',
        textAlternative: '区间折半后长度减半，可继续阅读。',
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    const view = await screen.findByTestId('explainer-view')
    expect(view).toHaveAttribute('data-degraded', 'true')
    const notice = screen.getByTestId('explainer-view-degraded')
    expect(notice).toHaveAttribute('data-degraded-reason', 'fallback:incomplete')
    expect(notice).toHaveTextContent('文字替代覆盖不完整')
    expect(notice).not.toHaveTextContent('fallback:incomplete')
    expect(
      screen.getByTestId('explainer-view-degraded-text-alternative'),
    ).toHaveTextContent('区间折半后长度减半，可继续阅读。')

    const summary = screen.getByTestId('explainer-view-summary')
    fireEvent.click(screen.getByTestId('explainer-view-degraded-continue'))
    expect(document.activeElement).toBe(summary)
    expect(screen.getByTestId('explainer-view-degraded-regenerate')).toBeInTheDocument()
  })

  it('工作区降级重新生成失败时保留已有内容并展示清晰告警', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      revision: 1,
      sources: [{ kind: 'learning_unit', id: 'lu_workspace_1' }],
      document: {
        ...ARTIFACT.document,
        summaryMarkdown: '降级前保留内容',
        demoFallbackReason: 'param:family',
      },
    } as never)
    generateUnitExplanation.mockRejectedValue(new Error('network timeout'))

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    fireEvent.click(await screen.findByTestId('explainer-view-degraded-regenerate'))

    const alert = await screen.findByTestId('explainer-view-regenerate-error')
    expect(alert).toHaveTextContent('重新生成讲解失败，已有内容已保留，可重试。')
    expect(generateUnitExplanation).toHaveBeenCalledWith({
      learningUnitId: 'lu_workspace_1',
      regenerate: true,
    })
    expect(screen.getByTestId('explainer-view-summary')).toHaveTextContent('降级前保留内容')
  })
})

const SVG_TREE_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>.explainer{}</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<div class="panel" role="img" aria-label="二叉搜索树">
<svg class="flow" viewBox="0 0 720 420" width="100%"><rect x="290" y="20" width="140" height="44"></rect><text x="360" y="48">根结点 8</text></svg>
</div>
</div>
<script type="application/json" id="explainer-data">{"shape":"svg_visualization","title":"二叉搜索树","summary":"根结点与左右子树。","snapshotTemplate":"## {title}"}</script>
<script>window.__svgBridge = true</script>
</body>
</html>`

const SVG_TREE_PLAN = {
  needed: true,
  type: 'inline_svg',
  medium: 'inline_svg',
  genre: '树/层级关系图',
  rationale: '节点连线比纯文字更适合展示层级。',
  learningIntent: '看懂根结点与左右子树。',
}

describe('讲解标签页：能力缺口降级（#1111）', () => {
  it('服务端返回 capability 原因时前置既有降级提示与摘要提示', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      revision: 1,
      document: {
        ...ARTIFACT.document,
        complexity: 'interactive',
        html: '<html><body><p>分步文字卡</p></body></html>',
        summaryMarkdown: '拖动滑块观察参数变化。',
        demoFallbackReason: 'capability:capability_unavailable',
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 1 })

    const notice = await screen.findByTestId('explainer-view-degraded')
    expect(notice).toHaveAttribute('data-degraded-reason', 'capability:capability_unavailable')
    expect(notice).toHaveTextContent('当前渲染能力不支持这次图解')
    expect(screen.getByTestId('explainer-view-summary-degraded-hint')).toHaveTextContent(
      '以当前界面实际可见控件为准',
    )
  })
})

describe('讲解标签页：模型显性 SVG 图解（#1017）', () => {
  it('树/层级 SVG 走同一沙箱 iframe 并保留计划元数据', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      title: '二叉搜索树',
      revision: 2,
      document: {
        ...ARTIFACT.document,
        title: '二叉搜索树',
        summaryMarkdown: '根结点 8 分出左右子树。',
        html: SVG_TREE_HTML,
        demoShape: 'svg',
        visualization: SVG_TREE_PLAN,
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 2 })

    const view = await screen.findByTestId('explainer-view')
    expect(view).toHaveAttribute('data-visualization-needed', 'true')
    expect(view).toHaveAttribute('data-visualization-genre', '树/层级关系图')
    expect(view).toHaveAttribute('data-visualization-medium', 'inline_svg')

    const frame = screen.getByTestId('explainer-view-frame') as HTMLIFrameElement
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin')
    expect(frame.getAttribute('srcdoc')).toContain('<svg class="flow" viewBox="0 0 720 420"')
    expect(frame.getAttribute('srcdoc')).toContain('根结点 8')
    expect(screen.getByTestId('explainer-view-summary')).toHaveTextContent('根结点 8 分出左右子树。')
  })

  it('显示当前步骤读数，且未关联线程笔记时点击记录会诚实提示未写入（#1062）', async () => {
    renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })
    const frame = (await screen.findByTestId('explainer-view-frame')) as HTMLIFrameElement
    const fakeWin = {} as Window
    Object.defineProperty(frame, 'contentWindow', { value: fakeWin, configurable: true })

    window.dispatchEvent(
      new MessageEvent('message', {
        source: fakeWin,
        origin: 'null',
        data: {
          type: 'zhifan:explainer:state',
          snapshot: {
            title: '二分查找',
            step: 2,
            total: 4,
            label: '缩小区间',
            text: '保留左半段。',
            page: 3,
          },
        },
      }),
    )

    expect(await screen.findByTestId('explainer-view-step')).toHaveTextContent('步骤 2 / 4 · 缩小区间')
    fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到关联笔记' }))
    expect(await screen.findByTestId('explainer-view-snapshot-notice')).toHaveTextContent(
      '未关联学习线程笔记',
    )
  })

  it('把选中的 renderer 与整条降级链写成可断言的值（受控 HTML）', async () => {
    renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })

    const view = await screen.findByTestId('explainer-view')
    expect(view).toHaveAttribute('data-renderer', 'controlled_html')
    expect(view).toHaveAttribute('data-renderer-chain', 'controlled_html')
    expect(view).not.toHaveAttribute('data-renderer-reason')
    expect(view).not.toHaveAttribute('data-renderer-degradation-reason')
  })

  it('没有 HTML 的静态卡显示 OpenUI 块，并标出它跳过了受控 HTML', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      document: {
        ...ARTIFACT.document,
        complexity: 'static_card',
        html: '',
        summaryMarkdown: '每次把区间折半。',
        fallbackBlocks: [{ kind: 'steps', text: '折半后区间长度减半' }],
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_html_1', revision: 3 })

    const view = await screen.findByTestId('explainer-view')
    expect(view).toHaveAttribute('data-renderer', 'openui')
    expect(view).toHaveAttribute('data-renderer-chain', 'controlled_html>openui')
    expect(view).toHaveAttribute('data-renderer-reason', 'no-renderable-content')
    expect(screen.queryByTestId('explainer-view-frame')).not.toBeInTheDocument()
    expect(screen.getByTestId('explainer-view-blocks')).toHaveTextContent(
      '折半后区间长度减半',
    )
  })
})
