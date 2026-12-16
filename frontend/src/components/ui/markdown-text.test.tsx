import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { MarkdownText } from './markdown-text'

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
})
