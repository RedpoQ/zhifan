import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'

import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { MarkdownText } from './markdown-text'
import { renderKaTeXHtml } from './math-katex'

const FRONTEND_ROOT = path.resolve(process.cwd())

function katexDistFile(name: string): string {
  return path.join(FRONTEND_ROOT, 'node_modules', 'katex', 'dist', name)
}

describe('MarkdownText KaTeX 离线公式', () => {
  it('用本地 KaTeX 渲染行内与块级公式，并保留可读文字替代', () => {
    const { container } = render(
      <MarkdownText
        text={'配方 $y = ax^2 + bx + c$ 与\n\n$$\n\\frac{-b}{2a}\n$$'}
      />,
    )

    const formulas = screen.getAllByTestId('math-inline')
    expect(formulas).toHaveLength(1)
    expect(formulas[0]).toHaveAttribute('data-math-source', 'y = ax^2 + bx + c')
    const inlineVisual = container.querySelector('.katex')
    expect(inlineVisual).not.toBeNull()
    expect(inlineVisual?.textContent).toContain('y')

    const block = screen.getByTestId('math-block')
    expect(block).toHaveAttribute('data-math-source', '\\frac{-b}{2a}')
    expect(within(block).getByTestId('math-fraction').textContent).toBe('−b2a')
    expect(container.querySelector('.katex-display')).not.toBeNull()
    expect(container.querySelectorAll('.katex')).toHaveLength(2)

    const roles = container.querySelectorAll('[role="math"]')
    expect(roles).toHaveLength(2)
    expect(roles[0]?.textContent).toContain('y')
  })

  it('渲染不发起网络请求，也不生成外部链接或可执行节点', () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    try {
      const { container } = render(
        <MarkdownText text={'$\\sqrt{\\Delta}$ 与 $\\href{https://example.com/x}{点我}$'} />,
      )
      expect(container.querySelector('.katex')).not.toBeNull()
      expect(container.querySelector('script, link, img, iframe, a')).toBeNull()
      expect(container.querySelector('[src], [href]')).toBeNull()
      expect(container.innerHTML).not.toMatch(/\b(?:src|href)=/i)
      expect(fetchMock).not.toHaveBeenCalled()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('KaTeX 样式表引用的字体全部是本地随包文件', () => {
    const css = readFileSync(katexDistFile('katex.min.css'), 'utf8')
    expect(css).toContain('@font-face')
    const urls = [...css.matchAll(/url\(([^)]+)\)/g)].map((match) => match[1].replaceAll('"', '').replaceAll("'", ''))
    expect(urls.length).toBeGreaterThan(0)
    for (const url of urls) {
      expect(url).toMatch(/^fonts\/KaTeX_[A-Za-z0-9_-]+\.(?:woff2|woff|ttf)$/)
      expect(readdirSync(katexDistFile('fonts'))).toContain(path.basename(url))
    }
    expect(readFileSync(path.join(FRONTEND_ROOT, 'src/components/ui/math-katex.ts'), 'utf8')).toContain(
      "import 'katex/dist/katex.min.css'",
    )
    const packageJson = JSON.parse(
      readFileSync(path.join(FRONTEND_ROOT, 'node_modules/katex/package.json'), 'utf8'),
    ) as { version: string; license: string; dependencies: Record<string, string> }
    expect(packageJson.version).toBe('0.19.1')
    expect(packageJson.license).toBe('MIT')
    expect(Object.keys(packageJson.dependencies)).toEqual(['commander'])
    expect(readFileSync(path.join(FRONTEND_ROOT, 'node_modules/katex/LICENSE'), 'utf8')).toContain(
      'The MIT License (MIT)',
    )
  })

  it('无法解析的公式保留原文，KaTeX 不受信命令不渲染为链接', () => {
    const raw = '坏公式 $\\frac{1}$ 与 $x^{2$ 保留，\\href 不生效：$\\href{https://example.com}{点我}$'
    const { container } = render(<MarkdownText text={raw} />)
    expect(container.querySelector('.katex')).toBeNull()
    expect(container.textContent).toBe(raw)
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()
    expect(screen.queryByTestId('math-block')).not.toBeInTheDocument()
    const untrusted = renderKaTeXHtml('\\href{https://example.com}{点我}', { displayMode: false })
    expect(untrusted).not.toBeNull()
    expect(untrusted).not.toMatch(/href=|https?:\/\//i)
  })
})
