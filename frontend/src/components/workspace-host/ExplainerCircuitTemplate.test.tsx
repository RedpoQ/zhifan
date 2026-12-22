import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ExplainerView } from './ExplainerView'
import * as artifacts from '@/lib/clients/artifacts'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import type { ContentRef } from '@/lib/workspace/content-ref'

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getArtifact: vi.fn(), generateUnitExplanation: vi.fn() }
})

const getArtifact = vi.mocked(artifacts.getArtifact)

/**
 * 受控电路模板的服务端 HTML 切片（#1174）。
 *
 * 这里只保留前端能观察到的事实：模板标记、CSP meta、滑杆、读数单元格与
 * `explainer-data` 数据节点。它是服务端字节的形状，不是服务端的替代实现；
 * 模板自身的渲染断言留在 `backend/tests/test_controlled_circuit_template.py`。
 */
const CIRCUIT_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'none'; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'">
<style>.explainer{}</style>
</head>
<body>
<div class="explainer" data-circuit-template="controlled-circuit-template/v1">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<div class="controls"><input type="range" id="sweep" min="5" max="100" step="5" value="10" aria-label="电阻 R（R1）"></div>
<div class="panel"><ul class="states"><li><strong>节点 A 电势</strong><span id="reading-node-A" data-reading="节点 A 电势">12 V</span></li></ul></div>
<button type="button" id="snapshot">记录当前读数到笔记</button>
</div>
<script type="application/json" id="explainer-data">{"template":"controlled-circuit-template/v1","status":"valid","sweep":{"resistorId":"R1"}}</script>
<script>(function () { "use strict"; })();</script>
</body>
</html>`

const DEGRADED_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>.explainer{}</style>
</head>
<body>
<div class="explainer" data-circuit-template="controlled-circuit-template/v1">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<div class="panel"><h2 data-tone="warn">状态 invalid：存在开路支路</h2><p class="page">原因码：OPEN_CIRCUIT</p></div>
</div>
<script type="application/json" id="explainer-data">{"template":"controlled-circuit-template/v1","status":"invalid"}</script>
<script>(function () { "use strict"; })();</script>
</body>
</html>`

const TEXT_ALTERNATIVE =
  '电路边界状态与安全降级（离线确定性静态原型）\n状态：invalid\n原因码：OPEN_CIRCUIT'

const ARTIFACT = {
  artifactId: 'art_circuit_1',
  kind: 'interactive_html',
  title: '分压网络的多支路读数',
  revision: 1,
  schemaVersion: 2,
  catalogVersion: 1,
  rendererKind: 'interactive_html',
  raw: '',
  document: {
    kind: 'interactive_html',
    complexity: 'interactive',
    title: '分压网络的多支路读数',
    summaryMarkdown: 'R1 与 R3 并联后与 R2 分压。',
    html: CIRCUIT_HTML,
    fallbackBlocks: [],
    provenance: 'deterministic_circuit_template',
    degraded: false,
  },
  sources: [],
  ephemeral: true,
  runId: null,
  createdAt: '2026-12-22T00:00:00Z',
  updatedAt: '2026-12-22T00:00:00Z',
}

function renderView(content: ContentRef) {
  return render(
    <ExplainerView
      content={content}
      paneId="pane_1"
      tabId="tab_1"
      active
      adapter={null}
      reportTitle={vi.fn()}
    />,
  )
}

beforeEach(() => {
  paneContentStore.resetForTests()
  getArtifact.mockReset()
  getArtifact.mockResolvedValue(ARTIFACT as never)
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('受控电路模板走既有讲解路径', () => {
  it('模板 HTML 只进 allow-scripts 沙箱 iframe，原样保留模板标记与读数单元格', async () => {
    renderView({ kind: 'explainer', id: 'art_circuit_1', revision: 1 })

    const frame = (await screen.findByTestId('explainer-view-frame')) as HTMLIFrameElement
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin')
    expect(frame.getAttribute('sandbox')).not.toContain('allow-top-navigation')
    expect(frame.getAttribute('sandbox')).not.toContain('allow-popups')

    const srcDoc = frame.getAttribute('srcdoc') ?? ''
    expect(srcDoc).toContain('data-circuit-template="controlled-circuit-template/v1"')
    expect(srcDoc).toContain('id="explainer-data"')
    expect(srcDoc).toContain('id="reading-node-A"')
    expect(srcDoc).toContain('id="sweep"')
    expect(srcDoc).toContain("default-src 'none'")
    expect(srcDoc).not.toContain('allow-same-origin')
    expect(screen.queryByTestId('explainer-view-degraded')).toBeNull()
  })

  it('非法状态退回既有降级说明与文字替代，不渲染交互 iframe', async () => {
    getArtifact.mockResolvedValue({
      ...ARTIFACT,
      document: {
        ...ARTIFACT.document,
        complexity: 'static_card',
        html: DEGRADED_HTML,
        degraded: true,
        reason: 'circuit:OPEN_CIRCUIT',
        textAlternative: TEXT_ALTERNATIVE,
        fallbackBlocks: [{ kind: 'text', text: TEXT_ALTERNATIVE }],
      },
    } as never)

    renderView({ kind: 'explainer', id: 'art_circuit_1', revision: 1 })

    const notice = await screen.findByTestId('explainer-view-degraded')
    expect(notice).toHaveTextContent('电路状态不支持读数')
    expect(notice).toHaveTextContent('不给出节点电势、电流或功率')
    expect(screen.queryByTestId('explainer-view-frame')).toBeNull()
    expect(screen.queryByTestId('reading-node-A')).toBeNull()
    expect(screen.getByTestId('explainer-view-blocks')).toHaveTextContent('OPEN_CIRCUIT')
  })
})
