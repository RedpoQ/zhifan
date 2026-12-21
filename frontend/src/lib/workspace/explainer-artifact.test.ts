/**
 * 讲解 artifact 解码：不可信输入不抛错、不冒充内容。
 */

import { describe, expect, it } from 'vitest'

import {
  decodeExplainerArtifact,
  interactiveFrameSrcDoc,
  isExplainerTextCovered,
} from './explainer-artifact'

const INTERACTIVE = {
  artifactId: 'art_html_1',
  kind: 'interactive_html',
  title: '二分查找的收敛过程',
  revision: 3,
  schemaVersion: 2,
  catalogVersion: 1,
  document: {
    kind: 'interactive_html',
    complexity: 'interactive',
    title: '二分查找的收敛过程',
    summaryMarkdown: '每次把区间折半。',
    html: '<html><body><p>演示</p></body></html>',
    fallbackBlocks: [{ kind: 'markdown', text: '折半后区间长度减半' }],
    provenance: 'generated',
  },
}

const STATIC = {
  artifactId: 'art_html_2',
  kind: 'interactive_html',
  title: '静态讲解',
  revision: 1,
  document: {
    complexity: 'static_card',
    summaryMarkdown: '静态摘要',
    html: '',
    fallbackBlocks: [],
    provenance: 'generated',
  },
}

describe('可渲染的讲解', () => {
  it('读出版本、标题与可交互 HTML', () => {
    const decoded = decodeExplainerArtifact(INTERACTIVE)
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact).toMatchObject({
      artifactId: 'art_html_1',
      title: '二分查找的收敛过程',
      revision: 3,
      complexity: 'interactive',
      summaryMarkdown: '每次把区间折半。',
      provenance: 'generated',
    })
    expect(decoded.artifact.html).toContain('演示')
    expect(decoded.artifact.fallbackBlocks).toEqual([
      { kind: 'markdown', text: '折半后区间长度减半' },
    ])
  })

  it('静态卡没有 HTML 也算有效内容（摘要兜底）', () => {
    const decoded = decodeExplainerArtifact(STATIC)
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.complexity).toBe('static_card')
    expect(decoded.artifact.html).toBe('')
    expect(decoded.artifact.summaryMarkdown).toBe('静态摘要')
  })

  it('声明 interactive 但没有 HTML 时按静态卡显示，不放一个空 iframe', () => {
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: { ...INTERACTIVE.document, html: '' },
    })
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.complexity).toBe('static_card')
    expect(decoded.artifact.html).toBe('')
  })

  it('保留服务端记录的演示降级原因，缺失时为 null', () => {
    const degraded = decodeExplainerArtifact({
      ...STATIC,
      document: { ...STATIC.document, demoFallbackReason: 'mechanism:participants' },
    })
    expect(degraded.ok).toBe(true)
    if (!degraded.ok) throw new Error(degraded.detail)
    expect(degraded.artifact.demoFallbackReason).toBe('mechanism:participants')

    const clean = decodeExplainerArtifact(STATIC)
    expect(clean.ok).toBe(true)
    if (!clean.ok) throw new Error(clean.detail)
    expect(clean.artifact.demoFallbackReason).toBeNull()
  })

  it('标题缺失时给通用标签，不用内部 id 顶替可见文字', () => {
    const decoded = decodeExplainerArtifact({ ...STATIC, title: '' })
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.title).toBe('讲解')
  })

  it('从服务端 sources 提取重新生成目标（优先 study_thread，其次 learning_unit，缺失为 null）', () => {
    const fromThread = decodeExplainerArtifact({
      ...STATIC,
      sources: [
        { kind: 'learning_unit', id: 'lu_1' },
        { kind: 'study_thread', id: 'th_1' },
      ],
    })
    expect(fromThread.ok && fromThread.artifact.regenerateTarget).toEqual({
      studyThreadId: 'th_1',
    })

    const fromUnit = decodeExplainerArtifact({
      ...STATIC,
      sources: [{ kind: 'learning_unit', id: 'lu_2' }],
    })
    expect(fromUnit.ok && fromUnit.artifact.regenerateTarget).toEqual({
      learningUnitId: 'lu_2',
    })

    const none = decodeExplainerArtifact({ ...STATIC, sources: [] })
    expect(none.ok && none.artifact.regenerateTarget).toBeNull()
  })
})

describe('结构化降级字段（#1144）', () => {
  it('读取 degraded、reason 与 textAlternative，缺失 demoFallbackReason 时仍判为降级', () => {
    const decoded = decodeExplainerArtifact({
      ...STATIC,
      document: {
        ...STATIC.document,
        degraded: true,
        reason: 'fallback:incomplete',
        textAlternative: '区间每次折半。',
      },
    })
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.degraded).toBe(true)
    expect(decoded.artifact.degradationReason).toBe('fallback:incomplete')
    expect(decoded.artifact.textAlternative).toBe('区间每次折半。')
    expect(decoded.artifact.demoFallbackReason).toBeNull()
  })

  it('只有旧 demoFallbackReason 时也派生出统一降级字段', () => {
    const decoded = decodeExplainerArtifact({
      ...STATIC,
      document: { ...STATIC.document, demoFallbackReason: 'param:family' },
    })
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.degraded).toBe(true)
    expect(decoded.artifact.degradationReason).toBe('param:family')
    expect(decoded.artifact.textAlternative).toBeNull()
  })

  it('文字替代已出现在摘要或降级块中时视为已覆盖，避免重复展示', () => {
    expect(isExplainerTextCovered('区间每次折半。', '区间每次折半。', [])).toBe(true)
    expect(
      isExplainerTextCovered('区间每次折半。', '摘要', [
        { kind: 'markdown', text: '区间每次折半。' },
      ]),
    ).toBe(true)
    expect(
      isExplainerTextCovered('区间每次折半。', '摘要', [{ kind: 'markdown', text: '其他内容' }]),
    ).toBe(false)
    expect(isExplainerTextCovered(null, '摘要', [])).toBe(true)
  })
})

describe('不可渲染的输入', () => {
  it('非对象与缺 id 是显式失败', () => {
    expect(decodeExplainerArtifact(null)).toMatchObject({ ok: false, reason: 'not-an-object' })
    expect(decodeExplainerArtifact({ kind: 'interactive_html' })).toMatchObject({
      ok: false,
      reason: 'missing-id',
    })
  })

  it('别的 artifact 类型不会被当成讲解', () => {
    const decoded = decodeExplainerArtifact({ ...INTERACTIVE, kind: 'openui' })
    expect(decoded).toMatchObject({ ok: false, reason: 'wrong-kind' })
    if (decoded.ok) throw new Error('unexpected success')
    expect(decoded.detail).toContain('交互卡')
  })

  it('没有任何可显示内容时失败，而不是渲染空白讲解', () => {
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: { complexity: 'static_card', summaryMarkdown: '   ', html: '', fallbackBlocks: [] },
    })
    expect(decoded).toMatchObject({ ok: false, reason: 'malformed-document' })
  })

  it('document 不是对象时失败', () => {
    expect(decodeExplainerArtifact({ ...INTERACTIVE, document: 'oops' })).toMatchObject({
      ok: false,
      reason: 'malformed-document',
    })
  })

  it('第一块与 summary 同文时不再单独给出，正文只出现一次', () => {
    const summary = '导数描述的是某一点的局部变化率。'
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: {
        complexity: 'static_card',
        summaryMarkdown: summary,
        html: '',
        fallbackBlocks: [
          { kind: 'markdown', text: summary },
          { kind: 'steps', text: '1. 平均变化率\n2. 取极限' },
        ],
      },
    })
    if (!decoded.ok) throw new Error('unexpected failure')
    expect(decoded.artifact.fallbackBlocks.map((block) => block.text)).toEqual(['1. 平均变化率\n2. 取极限'])
    expect(decoded.artifact.summaryMarkdown).toBe(summary)
  })

  it('只有 summary 一块且同文时，正文仍保留在 summaryMarkdown 里', () => {
    const summary = '只有一段。'
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: {
        complexity: 'static_card',
        summaryMarkdown: summary,
        html: '',
        fallbackBlocks: [{ kind: 'markdown', text: summary }],
      },
    })
    if (!decoded.ok) throw new Error('unexpected failure')
    expect(decoded.artifact.fallbackBlocks).toEqual([])
    expect(decoded.artifact.summaryMarkdown).toBe(summary)
  })

  it('summary 与首个 fallback 段落只差 Markdown 包装或空白时也只保留一份', () => {
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: {
        complexity: 'static_card',
        summaryMarkdown: '**导数** 描述的是 `某一点` 的局部变化率。\n\n第二段。',
        html: '',
        fallbackBlocks: [
          { kind: 'text', text: '  **导数** 描述的是 `某一点` 的局部变化率。\n\n第二段。  ' },
          { kind: 'steps', text: '1. 平均变化率\n2. 取极限' },
        ],
      },
    })
    if (!decoded.ok) throw new Error('unexpected failure')
    expect(decoded.artifact.fallbackBlocks).toEqual([{ kind: 'steps', text: '1. 平均变化率\n2. 取极限' }])
  })

  it('读取服务端存储的 OpenUI v2 fallbackBlocks 形状', () => {
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: {
        ...INTERACTIVE.document,
        complexity: 'static_card',
        html: '',
        summaryMarkdown: '正文。',
        fallbackBlocks: [
          { id: 'el_summary', component: 'markdown', props: { text: '正文。' } },
          {
            id: 'el_steps',
            component: 'steps',
            props: {
              title: '要点',
              steps: [
                { label: '一', text: '第一步。' },
                { label: '二', text: '第二步。' },
              ],
            },
          },
        ],
      },
    })
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.fallbackBlocks).toEqual([
      { kind: 'steps', text: '第一步。\n第二步。' },
    ])
  })

  it('与 summary 不同的块仍然保留', () => {
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: {
        complexity: 'static_card',
        summaryMarkdown: '正文',
        html: '',
        fallbackBlocks: [{ kind: 'markdown', text: '另一段完全不同的说明' }],
      },
    })
    if (!decoded.ok) throw new Error('unexpected failure')
    expect(decoded.artifact.fallbackBlocks).toHaveLength(1)
  })
})

const TEMPLATE_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>.explainer{color:#111}</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<button type="button" id="snapshot">记录当前步骤到笔记</button>
</div>
<script type="application/json" id="explainer-data">{"shape":"mechanism","steps":["a","b"]}</script>
<script>window.__frozen = true</script>
</body>
</html>`

describe('iframe 嵌入的 srcDoc（#788）', () => {
  it('在 </head> 前注入隐藏模板头部并去掉内层重复边框/边距的纯样式', () => {
    const srcDoc = interactiveFrameSrcDoc(TEMPLATE_HTML)
    const rule = '.explainer > h1,.explainer > .summary{display:none}'
    expect(srcDoc.split(rule)).toHaveLength(2)
    expect(srcDoc.indexOf(rule)).toBeLessThan(srcDoc.indexOf('</head>'))
    expect(srcDoc).toContain('body{background:transparent;padding:0}')
    expect(srcDoc).toContain('#snapshot{display:none}')
    expect(srcDoc).toContain('.explainer{max-width:none;border:0;border-radius:0;padding:16px}')
    expect(srcDoc).not.toContain('<script data-')
  })

  it('保留原模板的控件、数据节点、脚本与 CSP meta', () => {
    const srcDoc = interactiveFrameSrcDoc(TEMPLATE_HTML)
    expect(srcDoc).toContain('id="snapshot"')
    expect(srcDoc).toContain('id="explainer-data"')
    expect(srcDoc).toContain('"shape":"mechanism"')
    expect(srcDoc).toContain('window.__frozen = true')
    expect(srcDoc).toContain('http-equiv="Content-Security-Policy"')
    expect(srcDoc).toContain("default-src 'none'")
    // 注入的样式只多出一条 style 标签。
    expect(srcDoc.match(/<style/g)).toHaveLength(2)
  })

  it('空串或没有 </head> 的输入原样返回', () => {
    expect(interactiveFrameSrcDoc('')).toBe('')
    const headless = '<html><body><p>旧数据</p></body></html>'
    expect(interactiveFrameSrcDoc(headless)).toBe(headless)
  })
})

const TREE_SVG_PLAN = {
  needed: true,
  type: 'inline_svg',
  medium: 'inline_svg',
  genre: '树/层级关系图',
  rationale: '二叉树结构用节点连线更清楚。',
  learningIntent: '看懂根结点与左右子树的关系。',
}

describe('模型显性可视化计划与静态 SVG（#1017/#1026）', () => {
  it('从 document.visualization 解码计划元数据，缺失或畸形时为 null', () => {
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: {
        ...INTERACTIVE.document,
        demoShape: 'svg',
        visualization: TREE_SVG_PLAN,
      },
    })
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.visualization).toEqual(TREE_SVG_PLAN)

    const legacy = decodeExplainerArtifact(INTERACTIVE)
    expect(legacy.ok && legacy.artifact.visualization).toBeNull()

    const malformed = decodeExplainerArtifact({
      ...INTERACTIVE,
      document: {
        ...INTERACTIVE.document,
        visualization: { needed: 'yes', type: 'svg' },
      },
    })
    expect(malformed.ok && malformed.artifact.visualization).toBeNull()
  })

  it('树/层级 SVG 按 interactive HTML 保留并附带计划元数据', () => {
    const svgHtml = TEMPLATE_HTML.replace(
      '<div class="explainer">',
      '<div class="explainer"><div class="panel" role="img" aria-label="二叉树"><svg viewBox="0 0 720 420"><rect x="290" y="20" width="140" height="44"/><text x="360" y="48">根结点 8</text></svg></div>',
    )
    const decoded = decodeExplainerArtifact({
      ...INTERACTIVE,
      revision: 2,
      document: {
        ...INTERACTIVE.document,
        demoShape: 'svg',
        html: svgHtml,
        visualization: TREE_SVG_PLAN,
      },
    })
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.complexity).toBe('interactive')
    expect(decoded.artifact.html).toContain('<svg viewBox="0 0 720 420">')
    expect(decoded.artifact.html).toContain('根结点 8')
    expect(decoded.artifact.visualization?.genre).toBe('树/层级关系图')
    expect(decoded.artifact.demoFallbackReason).toBeNull()
  })

  it('模型选择不做图时保留 needed=false 的理由，并按静态文字讲解渲染', () => {
    const noVisualPlan = {
      needed: false,
      type: 'none',
      medium: 'none',
      genre: '纯文字定义',
      rationale: '只有一条定义，文字已经足够说明。',
      learningIntent: '记住定义本身。',
    }
    const decoded = decodeExplainerArtifact({
      ...STATIC,
      document: {
        ...STATIC.document,
        demoShape: 'steps',
        visualization: noVisualPlan,
      },
    })
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.complexity).toBe('static_card')
    expect(decoded.artifact.html).toBe('')
    expect(decoded.artifact.visualization).toEqual(noVisualPlan)
  })

  it('非法 SVG 载荷降级为文字讲解时仍可读且不保留 SVG 计划', () => {
    const decoded = decodeExplainerArtifact({
      ...STATIC,
      document: {
        ...STATIC.document,
        demoShape: 'steps',
        demoFallbackReason: 'svg:rejected',
        visualization: null,
      },
    })
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.detail)
    expect(decoded.artifact.complexity).toBe('static_card')
    expect(decoded.artifact.html).toBe('')
    expect(decoded.artifact.demoFallbackReason).toBe('svg:rejected')
    expect(decoded.artifact.visualization).toBeNull()
  })
})
