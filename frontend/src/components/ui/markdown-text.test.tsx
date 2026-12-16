import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { MarkdownText } from './markdown-text'
import { MATH_FALLBACK_SAMPLE, MATH_MIXED_SAMPLE } from './math-rendering.samples'

describe('MarkdownText', () => {
  it('renders headings by level while keeping incomplete or space-less markers as text', () => {
    const { rerender } = render(<MarkdownText text="# 标" />)
    expect(screen.getByRole('heading', { level: 1, name: '标' })).toBeInTheDocument()

    rerender(
      <MarkdownText
        text={'# 一级\n\n## 二级\n\n###### 六级\n\n#没有空格\n\n###'}
      />,
    )
    expect(screen.getByRole('heading', { level: 1, name: '一级' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: '二级' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 6, name: '六级' })).toBeInTheDocument()
    expect(screen.getByText('#没有空格')).toBeInTheDocument()
    expect(screen.getByText('###')).toBeInTheDocument()
  })

  it('keeps partial and complete lists readable without dropping items', () => {
    const { rerender } = render(<MarkdownText text={'- 第一项\n- 第二'} />)
    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      '第一项',
      '第二',
    ])

    rerender(<MarkdownText text={'- **第一项**\n- 第二项\n\n1. 有序甲\n2. 有序乙'} />)
    const lists = screen.getAllByRole('list')
    expect(lists).toHaveLength(2)
    expect(within(lists[0]).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      '第一项',
      '第二项',
    ])
    expect(within(lists[0]).getByText('第一项').tagName).toBe('STRONG')
    expect(within(lists[1]).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      '有序甲',
      '有序乙',
    ])
  })

  it('upgrades an incomplete table only once its delimiter arrives and never drops extra cells', () => {
    const { rerender, container } = render(<MarkdownText text={'| 名称 | 数值 |'} />)
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(container).toHaveTextContent('| 名称 | 数值 |')

    rerender(
      <MarkdownText
        text={'| 名称 | 数值 | 备注 |\n| :--- | ---: | :---: |\n| 甲 | 1 |'}
      />,
    )
    const table = screen.getByRole('table')
    expect(screen.getByTestId('markdown-table')).toHaveClass('min-w-0', 'max-w-full', 'overflow-x-auto')
    const headers = within(table).getAllByRole('columnheader')
    expect(headers.map((cell) => cell.textContent)).toEqual(['名称', '数值', '备注'])
    expect(within(headers[0]).getByText('名称')).toHaveClass('text-left')
    expect(within(headers[1]).getByText('数值')).toHaveClass('text-right')
    expect(within(headers[2]).getByText('备注')).toHaveClass('text-center')
    expect(within(table).getAllByRole('row')).toHaveLength(2)
    expect(within(table).getByRole('cell', { name: '甲' })).toBeInTheDocument()
    expect(within(table).getByRole('cell', { name: '1' })).toBeInTheDocument()

    rerender(
      <MarkdownText
        text={'| 名称 | 数值 |\n| --- | --- |\n| 甲 | 1 | 额外内容 |'}
      />,
    )
    const widened = screen.getByRole('table')
    expect(within(widened).getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      '名称',
      '数值',
      '',
    ])
    expect(within(widened).getByRole('cell', { name: '额外内容' })).toBeInTheDocument()
  })

  it('renders an unclosed code fence as code and keeps indentation and newlines exact when closed', () => {
    const { rerender } = render(
      <MarkdownText text={'前文\n```python\ndef f(x):\n\treturn x + 1'} />,
    )
    const partial = screen.getByTestId('markdown-code-block')
    expect(screen.getByText('前文')).toBeInTheDocument()
    expect(partial.textContent).toBe('def f(x):\n\treturn x + 1')

    rerender(
      <MarkdownText
        text={
          '前文\n```python\n# 注释\ndef f(x):\n\ttext = "值"\n\treturn x + 1\n\nprint(2)\n```\n后文'
        }
      />,
    )
    const codeBlock = screen.getByTestId('markdown-code-block')
    expect(codeBlock.textContent).toBe(
      '# 注释\ndef f(x):\n\ttext = "值"\n\treturn x + 1\n\nprint(2)',
    )
    expect(codeBlock).toHaveAttribute('data-language', 'python')
    expect(codeBlock).toHaveClass('overflow-x-auto')
    expect(codeBlock.parentElement).toHaveClass('min-w-0', 'max-w-full', 'overflow-hidden')
    expect(within(codeBlock).getByText('# 注释')).toHaveClass('text-[var(--muted)]')
    expect(within(codeBlock).getByText('def')).toHaveClass('text-[var(--primary)]')
    expect(within(codeBlock).getByText('f')).toHaveClass('font-medium')
    expect(within(codeBlock).getByText('"值"')).toHaveClass('text-[var(--success-text)]')
    expect(within(codeBlock).getByText('1')).toHaveClass('text-[var(--info-text)]')
    expect(screen.getByText('后文')).toBeInTheDocument()
  })

  it('shows untrusted markers as text without executing HTML or creating links', () => {
    const raw =
      '<script>alert(1)</script>\n\n<img src=x onerror="alert(2)">\n\n[点我](javascript:alert(3))\n\n**<b>粗</b>**'
    const { container } = render(<MarkdownText text={raw} />)

    expect(container.querySelector('script, img, b, iframe')).toBeNull()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(container.textContent).toContain('<script>alert(1)</script>')
    expect(container.textContent).toContain('<img src=x onerror="alert(2)">')
    expect(container.textContent).toContain('[点我](javascript:alert(3))')
    expect(screen.getByText('<b>粗</b>').tagName).toBe('STRONG')
  })

  it('keeps unfinished inline markers literal until their closing marker arrives', () => {
    const { rerender } = render(<MarkdownText text={'**未闭合 `代码'} />)
    expect(screen.getByText('**未闭合 `代码')).toBeInTheDocument()

    rerender(<MarkdownText text={'**已闭合** 与 `行内代码`'} />)
    expect(screen.getByText('已闭合').tagName).toBe('STRONG')
    expect(screen.getByText('行内代码').tagName).toBe('CODE')
  })

  it('renders inline and block formulas as their closing delimiters arrive without dropping partial text', () => {
    const { rerender, container } = render(<MarkdownText text={'结论 $a'} />)
    expect(container.textContent).toBe('结论 $a')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'结论 $a^2 + b^2'} />)
    expect(container.textContent).toBe('结论 $a^2 + b^2')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'结论 $a^2 + b^2 = c^2$'} />)
    const inline = screen.getByTestId('math-inline')
    expect(inline).toHaveAttribute('data-math-source', 'a^2 + b^2 = c^2')
    expect(inline.querySelectorAll('sup')).toHaveLength(3)
    expect(container.textContent).not.toContain('$a^2')

    rerender(<MarkdownText text={'前文\n$$'} />)
    expect(container.textContent).toBe('前文\n$$')
    expect(screen.queryByTestId('math-block')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'前文\n$$\n\\frac{1}{2}'} />)
    expect(container.textContent).toBe('前文\n$$\n\\frac{1}{2}')
    expect(screen.queryByTestId('math-block')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'前文\n$$\n\\frac{1}{2}\n$$'} />)
    const block = screen.getByTestId('math-block')
    expect(block).toHaveAttribute('data-math-source', '\\frac{1}{2}')
    expect(within(block).getByTestId('math-fraction').textContent).toBe('12')
    expect(container.textContent).toContain('前文')

    rerender(<MarkdownText text={'前文\n$$x^2$$'} />)
    expect(screen.getByTestId('math-block')).toHaveAttribute('data-math-source', 'x^2')

    rerender(<MarkdownText text={'前文\n\\[y^2\\]'} />)
    expect(screen.getByTestId('math-block')).toHaveAttribute('data-math-source', 'y^2')
  })

  it('keeps ordinary currency symbols literal instead of treating them as math', () => {
    const text = '价格 $12.50，两本 $25.00；跨度 $5-$10；$5 and $10 仍按原文。'
    const { container } = render(<MarkdownText text={text} />)

    expect(container.textContent).toBe(text)
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()
    expect(screen.queryByTestId('math-block')).not.toBeInTheDocument()
  })

  it('falls back to the original text for unclosed or malformed formulas without losing later content', () => {
    const { rerender, container } = render(<MarkdownText text={'公式 $x + 1 未结束'} />)
    expect(container.textContent).toBe('公式 $x + 1 未结束')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'异常 $\\frac{1}$ 与 **粗体** 继续'} />)
    expect(container.textContent).toContain('$\\frac{1}$')
    expect(screen.getByText('粗体').tagName).toBe('STRONG')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'公式 $x^$ 与 $x^{2$ 仍可读'} />)
    expect(container.textContent).toBe('公式 $x^$ 与 $x^{2$ 仍可读')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'前文\n$$\n\\frac{a}{b\n$$\n后文'} />)
    expect(container.textContent).toContain('$$\n\\frac{a}{b\n$$')
    expect(container.textContent).toContain('后文')
    expect(screen.queryByTestId('math-block')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'环境 $\\begin{aligned}a &= b\\end{aligned}$ 保留原文'} />)
    expect(container.textContent).toBe('环境 $\\begin{aligned}a &= b\\end{aligned}$ 保留原文')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()
  })

  it('leaves math symbols inside inline code and fenced code blocks untouched', () => {
    const { container } = render(
      <MarkdownText
        text={'行内 `$x^2$` 与\n\n```latex\n$$\n\\frac{1}{2}\n$$\nx^2 + $y$\n```'}
      />,
    )

    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()
    expect(screen.queryByTestId('math-block')).not.toBeInTheDocument()
    expect(screen.getByText('$x^2$').tagName).toBe('CODE')
    const block = screen.getByTestId('markdown-code-block')
    expect(block).toHaveAttribute('data-language', 'latex')
    expect(block.textContent).toBe('$$\n\\frac{1}{2}\n$$\nx^2 + $y$')
    expect(container.querySelector('[role="math"]')).toBeNull()
  })

  it('renders supported math commands as readable symbols, fractions, roots and scripts', () => {
    render(
      <MarkdownText
        text={'$\\alpha \\le \\frac{a}{b}$ 与 $\\sqrt[3]{x}$ 以及 \\(y_1\\)'}
      />,
    )
    const formulas = screen.getAllByTestId('math-inline')
    expect(formulas).toHaveLength(3)
    expect(formulas[0]).toHaveTextContent('α')
    expect(formulas[0]).toHaveTextContent('≤')
    expect(within(formulas[0]).getByTestId('math-fraction').textContent).toBe('ab')
    expect(formulas[1].textContent).toContain('√')
    expect(formulas[1].textContent).toContain('3')
    expect(formulas[2].querySelector('sub')?.textContent).toBe('1')
  })

  it('treats ungrouped superscript and subscript arguments as a single TeX token', () => {
    const cases: {
      source: string
      tag: 'sup' | 'sub'
      script: string
      text: string
    }[] = [
      { source: 'x^12', tag: 'sup', script: '1', text: 'x12' },
      { source: 'x_12', tag: 'sub', script: '1', text: 'x12' },
      { source: 'x^1 2', tag: 'sup', script: '1', text: 'x12' },
      { source: 'x_1 2', tag: 'sub', script: '1', text: 'x12' },
      { source: 'x^{12}', tag: 'sup', script: '12', text: 'x12' },
      { source: 'x_{12}', tag: 'sub', script: '12', text: 'x12' },
      { source: 'x^ab', tag: 'sup', script: 'a', text: 'xab' },
      { source: 'x_ab', tag: 'sub', script: 'a', text: 'xab' },
      { source: 'x^{ab}', tag: 'sup', script: 'ab', text: 'xab' },
      { source: 'x^\\alpha', tag: 'sup', script: 'α', text: 'xα' },
      { source: 'x_\\pi', tag: 'sub', script: 'π', text: 'xπ' },
      { source: 'x^\\frac{1}{2}', tag: 'sup', script: '12', text: 'x12' },
      { source: 'x^\\sqrt{2}', tag: 'sup', script: '√2', text: 'x√2' },
      { source: '\\sqrt{x^12}', tag: 'sup', script: '1', text: '√x12' },
      { source: '\\sqrt[3]{x_12}', tag: 'sub', script: '1', text: '3√x12' },
      { source: 'x^{\\sqrt{y_12}}', tag: 'sub', script: '1', text: 'x√y12' },
    ]

    for (const item of cases) {
      const { unmount } = render(<MarkdownText text={`$${item.source}$`} />)
      const formula = screen.getByTestId('math-inline')
      expect(formula).toHaveAttribute('data-math-source', item.source)
      expect(formula.textContent).toBe(item.text)
      expect(formula.querySelector(item.tag)?.textContent).toBe(item.script)
      unmount()
    }
  })

  it('keeps currency and code verbatim around single-token script sources', () => {
    const { container, rerender } = render(
      <MarkdownText text={'价格 $12.50，两本 $25.00；跨度 $5-$10。'} />,
    )
    expect(container.textContent).toBe('价格 $12.50，两本 $25.00；跨度 $5-$10。')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()

    rerender(<MarkdownText text={'行内 `$x^12$` 与 $x^12$'} />)
    expect(screen.getByText('$x^12$').tagName).toBe('CODE')
    const formulas = screen.getAllByTestId('math-inline')
    expect(formulas).toHaveLength(1)
    expect(formulas[0]).toHaveAttribute('data-math-source', 'x^12')
    expect(formulas[0].querySelector('sup')?.textContent).toBe('1')

    rerender(<MarkdownText text={'```latex\n$x_12$\n```'} />)
    expect(screen.getByTestId('markdown-code-block').textContent).toBe('$x_12$')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()
  })

  it('falls back to the complete raw formula when a script argument is unsupported or malformed', () => {
    const raws = [
      '$x^\\unknown 2$',
      '$x^{12$',
      '$\\sqrt{x^12$',
      '$x^2 + \\begin{matrix}1\\end{matrix}$',
    ]

    for (const raw of raws) {
      const text = `前文 ${raw} 后文`
      const { container, unmount } = render(<MarkdownText text={text} />)
      expect(container.textContent).toBe(text)
      expect(
        container.querySelector('[data-testid="math-inline"], [data-testid="math-block"]'),
      ).toBeNull()
      unmount()
    }
  })

  it('renders the committed mixed sample without HTML injection or network requests', () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    try {
      const { container } = render(<MarkdownText text={MATH_MIXED_SAMPLE} />)

      expect(screen.getByRole('heading', { level: 2, name: '配方与求根' })).toBeInTheDocument()
      expect(screen.getAllByTestId('math-inline')).toHaveLength(5)
      const block = screen.getByTestId('math-block')
      expect(within(block).getAllByTestId('math-fraction')).toHaveLength(2)
      expect(container.textContent).toContain('单价 $12.50，三本共 $37.50；跨度 $5-$10 保持原文。')
      expect(screen.getByTestId('markdown-code-block').textContent).toBe(
        'price = "$12.50"\nformula = "$x^2 + y^2$"',
      )
      expect(screen.getByText('$e^{i\\pi} + 1 = 0$').tagName).toBe('CODE')
      expect(container.querySelector('script, img, link, iframe')).toBeNull()
      expect(fetchMock).not.toHaveBeenCalled()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('keeps the committed fallback sample readable as raw text with no math elements', () => {
    const { container } = render(<MarkdownText text={MATH_FALLBACK_SAMPLE} />)

    expect(container.textContent).toContain('未闭合的行内公式：$E = mc^2 后面继续说明')
    expect(container.textContent).toContain('错误的分式：$\\frac{1}$ 仍可读')
    expect(container.textContent).toContain('未闭合的分组：$x^{2$ 也是原文')
    expect(container.textContent).toContain('$$\n\\frac{a}{b\n$$')
    expect(container.textContent).toContain('$$\n\\int_0^1 x^2 dx')
    expect(screen.queryByTestId('math-inline')).not.toBeInTheDocument()
    expect(screen.queryByTestId('math-block')).not.toBeInTheDocument()
  })

  it('renders blockquotes, italic spans, horizontal rules, and code block copy header', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })

    const { container } = render(
      <MarkdownText
        text={'> 原子性：*要么全做*，要么全不做。\n\n---\n\n```python\nprint("ok")\n```'}
      />,
    )

    const quote = container.querySelector('blockquote')
    expect(quote).not.toBeNull()
    expect(quote?.textContent).toContain('原子性：要么全做，要么全不做。')
    expect(container.querySelector('em')?.textContent).toBe('要么全做')
    expect(container.querySelector('hr')).not.toBeNull()

    const copyButton = screen.getByRole('button', { name: '复制代码' })
    fireEvent.click(copyButton)
    expect(writeText).toHaveBeenCalledWith('print("ok")')
  })
})
