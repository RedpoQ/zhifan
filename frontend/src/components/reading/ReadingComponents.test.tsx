import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import {
  ReadingBlocks,
  ReadingErrorAlert,
  ReadingNav,
  ReadingSkeleton,
  ReadingSourcePanel,
  ReadingUnlocatableAlert,
  sourceLabel,
} from './index'
import type { ReadingResponse } from '@/lib/api-types'


/**
 * 保留的文案（唯一来源）：错误/状态提示原文、空态关键句、加载状态句、以及
 * `sourceLabel` 这类格式化入口的固定句式。断言引用这里，不再各自写死。
 */
const COPY = {
  networkError: '网络连接超时，无法加载正文',
  unlocatable: '无法可靠定位原文；此处没有已验证引用。',
  unlocatableAlert: '该引用不属于此单元修订，无法定位。',
  emptyBlocks: '该单元修订暂无正文段落',
  loading: '正在读取正文…',
  pageScopeNotice: '页级提取文本；不是精确字符引用，未验证原始字节定位。',
  panelTitle: '原文依据与逻辑位置',
  blocksTitle: '持久化正文（非规则摘要）',
}

const mockReading: ReadingResponse = {
  documentId: 'doc-1',
  learningUnitId: 'unit-1',
  contentRevisionId: 'rev-42',
  documentTitle: '测试教材：知返架构设计',
  unitTitle: '单元 1：核心学习语义与模型边界',
  status: 'RESOLVED',
  limitations: ['文本型阅读，不还原版面排版。', '保留原始代码缩进与等宽字体。'],
  blocks: [
    {
      id: 'blk-1',
      text: "def verify_boundary():\n    return 'Activity != Evidence != Verified Progress'\n",
      section: '第一节：语义边界',
      chunkIds: ['chunk-a', 'chunk-b'],
      locationType: 'logical',
      sources: [
        {
          quote: 'Activity != Evidence != Verified Progress',
          locator: {
            format: 'markdown',
            lines1BasedHalfOpen: [12, 25],
          },
        },
      ],
    },
    {
      id: 'blk-2',
      text: '表格与长行数据测试：\nName | Description | Score\nlearning_session | full persisted record without truncation | 100',
      section: '第二节：持久化保证',
      chunkIds: ['chunk-c'],
      locationType: 'page',
      number: 4,
      sources: [
        {
          quote: 'learning_session | full persisted record without truncation',
          locator: {
            format: 'docx',
            bodyChildOrdinal: 3,
            rowOrdinal: 1,
            cellOrdinal: 2,
            paragraphOrdinal: 1,
          },
        },
      ],
    },
  ],
}

describe('sourceLabel formatting', () => {
  it('formats markdown line ranges accurately', () => {
    expect(
      sourceLabel({
        quote: '',
        locator: { format: 'markdown', lines1BasedHalfOpen: [10, 20] },
      })
    ).toBe('Markdown 行 10–19')
  })

  it('formats single-line markdown accurately', () => {
    expect(
      sourceLabel({
        quote: '',
        locator: { format: 'markdown', lines1BasedHalfOpen: [5, 5] },
      })
    ).toBe('Markdown 行 5–5')
  })

  it('formats missing markdown line ranges as logical position', () => {
    expect(
      sourceLabel({
        quote: '',
        locator: { format: 'markdown' },
      })
    ).toBe('Markdown 逻辑位置')
  })

  it('formats docx body child and cell coordinates accurately', () => {
    expect(
      sourceLabel({
        quote: '',
        locator: {
          format: 'docx',
          bodyChildOrdinal: 2,
          rowOrdinal: 3,
          cellOrdinal: 4,
          paragraphOrdinal: 1,
        },
      })
    ).toBe('DOCX 正文块 2 · 行 3 / 单元格 4 / 段落 1')
  })

  it('formats simple docx body child without row coordinates', () => {
    expect(
      sourceLabel({
        quote: '',
        locator: { format: 'docx', bodyChildOrdinal: 5 },
      })
    ).toBe('DOCX 正文块 5')
  })
})

/**
 * 阅读头部的状态徽标：标题行里 h2 之后的那一格。状态是三态合同，不是某个词。
 */
function statusBadge(): HTMLElement {
  const h2 = screen.getByRole('heading', { level: 2 })
  const badge = h2.parentElement?.lastElementChild
  if (!(badge instanceof HTMLElement) || badge === h2) throw new Error('status badge not rendered')
  return badge
}

/** 头部元信息块（内容修订 + 限制说明）：`<header>` 的最后一块。 */
function headerMeta(): HTMLElement {
  const element = document.querySelector('header')?.lastElementChild
  if (!(element instanceof HTMLElement)) throw new Error('header metadata not rendered')
  return element
}

describe('ReadingNav component', () => {
  it('renders navigation links and titles correctly', () => {
    render(
      <MemoryRouter>
        <ReadingNav documentId="doc-1" unitId="unit-1" reading={mockReading} />
      </MemoryRouter>
    )

    // 导航链接按 href 定位：入口文案由 nav 提供，不是断言对象。
    const hrefs = screen.getAllByRole('link').map((link) => link.getAttribute('href'))
    expect(hrefs).toContain('/analysis/doc-1')
    expect(hrefs).toContain('/study/doc-1')
    expect(hrefs).toContain('/recall/doc-1/unit-1')
    expect(hrefs).toContain('/recall/doc-1/unit-1?mode=ai')
    expect(hrefs).toContain('/history/doc-1')

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(mockReading.documentTitle)
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(mockReading.unitTitle)
    // 状态徽标读 `data-state`（值就是后端给的 reading.status）。
    expect(statusBadge()).toHaveAttribute('data-state', mockReading.status)
    expect(headerMeta()).toHaveTextContent(mockReading.contentRevisionId as string)
    expect(headerMeta()).toHaveTextContent(mockReading.limitations[0] as string)
  })

  it('renders page scope and unlocatable status badges', () => {
    const { rerender } = render(
      <MemoryRouter>
        <ReadingNav
          documentId="doc-1"
          unitId="unit-1"
          reading={{ ...mockReading, status: 'PAGE_SCOPE' }}
        />
      </MemoryRouter>
    )
    expect(statusBadge()).toHaveAttribute('data-state', 'PAGE_SCOPE')

    rerender(
      <MemoryRouter>
        <ReadingNav
          documentId="doc-1"
          unitId="unit-1"
          reading={{ ...mockReading, status: 'UNLOCATABLE' }}
        />
      </MemoryRouter>
    )
    expect(statusBadge()).toHaveAttribute('data-state', 'UNLOCATABLE')
  })

  it('wraps long unbroken document and unit titles without truncation', () => {
    const longUnbrokenTitle = '2026-03-31-long-corporate-governance-deck-v2-final-unbroken-slug-identifier.pdf'
    const longUnbrokenUnit = 'unit-chapter-01-super-long-unbroken-slug-title-identifier-for-layout-testing'
    render(
      <MemoryRouter>
        <ReadingNav
          documentId="doc-1"
          unitId="unit-1"
          reading={{
            ...mockReading,
            documentTitle: longUnbrokenTitle,
            unitTitle: longUnbrokenUnit,
          }}
        />
      </MemoryRouter>
    )

    const h1 = screen.getByRole('heading', { level: 1 })
    expect(h1).toHaveTextContent(longUnbrokenTitle)
    expect(h1.className).toContain('break-all')
    expect(h1.className).toContain('break-words')

    const h2 = screen.getByRole('heading', { level: 2 })
    expect(h2).toHaveTextContent(longUnbrokenUnit)
    expect(h2.className).toContain('break-all')
    expect(h2.className).toContain('break-words')
  })
})

describe('ReadingBlocks component', () => {
  it('renders blocks, headings, chunk anchors, and code indentation untruncated', () => {
    const view = render(
      <ReadingBlocks reading={mockReading} chunkId="chunk-a" />
    )

    expect(screen.getByRole('article')).toHaveTextContent(COPY.blocksTitle)
    const sectionHeadings = screen.getAllByRole('heading', { level: 3 })
    expect(sectionHeadings).toHaveLength(mockReading.blocks.length + 1)
    expect(sectionHeadings[0]).toHaveTextContent(mockReading.blocks[0]?.section as string)
    expect(sectionHeadings[1]).toHaveTextContent(mockReading.blocks[1]?.section as string)
    // 页级定位行只由 locationType + number 渲染：断言数字，不钉死“PDF 页”这个措辞。
    expect(sectionHeadings[2]).toHaveTextContent(String(mockReading.blocks[1]?.number as number))

    const pres = view.container.querySelectorAll('pre')
    expect(pres).toHaveLength(2)
    expect(pres[0].textContent).toContain("def verify_boundary():\n    return 'Activity != Evidence != Verified Progress'")
    expect(pres[0].className).toContain('whitespace-pre-wrap')
    expect(pres[0].className).toContain('break-words')
    expect(pres[0].className).toContain('break-all')
    expect(pres[0].className).toContain('min-w-0')
    expect(pres[0].className).toContain('max-w-full')

    expect(document.getElementById('chunk-chunk-a')).toHaveClass('scroll-mt-24')
    expect(document.getElementById('chunk-chunk-b')).toHaveClass('scroll-mt-24')
    expect(document.getElementById('chunk-chunk-c')).toHaveClass('scroll-mt-24')
  })

  it('renders blocks as flat sections without nested bordered cards', () => {
    const view = render(<ReadingBlocks reading={mockReading} chunkId="chunk-a" />)
    expect(screen.getByRole('article').className).not.toMatch(/(^|\s)border(\s|$)/)
    const blocks = view.container.querySelectorAll('[data-reading-block]')
    expect(blocks).toHaveLength(mockReading.blocks.length)
    for (const block of blocks) {
      expect(block.className).not.toMatch(/(^|\s)border(\s|$)/)
    }
    const targeted = view.container.querySelector('[data-reading-block="blk-1"]')
    expect(targeted?.className).toContain('bg-[var(--primary-fixed)]/50')
  })

  it('renders alert when chunkId does not belong to any block', () => {
    render(<ReadingBlocks reading={mockReading} chunkId="unknown-chunk" />)
    expect(screen.getByRole('alert')).toHaveTextContent(COPY.unlocatableAlert)
  })

  it('renders empty blocks placeholder when no blocks are present', () => {
    render(
      <ReadingBlocks
        reading={{ ...mockReading, blocks: [] }}
        chunkId={null}
      />
    )
    expect(screen.getByRole('article')).toHaveTextContent(COPY.emptyBlocks)
  })
})

describe('ReadingSourcePanel component', () => {
  it('renders sources with location labels and quotes', () => {
    render(<ReadingSourcePanel reading={mockReading} />)
    const panel = screen.getByRole('complementary')
    expect(panel).toHaveTextContent(COPY.panelTitle)
    expect(panel.className).not.toMatch(/(^|\s)border(\s|$)/)
    const cards = screen.getAllByRole('article')
    for (const card of cards) expect(card.className).not.toMatch(/(^|\s)border(\s|$)/)
    expect(cards).toHaveLength(2)
    // 定位标签由唯一入口 `sourceLabel` 产出：测试调用同一个入口，不复制措辞。
    expect(cards[0]).toHaveTextContent(sourceLabel(mockReading.blocks[0]!.sources[0]!))
    expect(cards[1]).toHaveTextContent(sourceLabel(mockReading.blocks[1]!.sources[0]!))
    expect(cards[0]).toHaveTextContent(mockReading.blocks[0]!.sources[0]!.quote)
  })

  it('renders page scope disclaimer when status is PAGE_SCOPE', () => {
    render(
      <ReadingSourcePanel reading={{ ...mockReading, status: 'PAGE_SCOPE' }} />
    )
    expect(screen.getByRole('complementary')).toHaveTextContent(COPY.pageScopeNotice)
  })

  it('wraps long unbroken source document titles without truncation', () => {
    const longUnbrokenTitle = '2026-03-31-long-corporate-governance-deck-v2-final-unbroken-slug-identifier.pdf'
    const view = render(
      <ReadingSourcePanel
        reading={{
          ...mockReading,
          documentTitle: longUnbrokenTitle,
        }}
      />
    )

    expect(screen.getByRole('complementary')).toHaveTextContent(longUnbrokenTitle)
    const cardWrappers = view.container.querySelectorAll('.min-w-0.break-all')
    expect(cardWrappers.length).toBeGreaterThan(0)
  })
})

describe('ReadingSkeleton component', () => {
  it('renders accessible loading text and skeleton container', () => {
    render(<ReadingSkeleton />)
    expect(screen.getByTestId('reading-skeleton')).toHaveTextContent(COPY.loading)
    expect(screen.getByTestId('reading-skeleton')).toBeInTheDocument()
  })
})

describe('ReadingErrorAlert component', () => {
  it('renders error message with retry and return button', () => {
    const onRetry = vi.fn()
    render(
      <MemoryRouter>
        <ReadingErrorAlert
          error={COPY.networkError}
          documentId="doc-1"
          onRetry={onRetry}
        />
      </MemoryRouter>
    )

    expect(screen.getByRole('alert')).toHaveTextContent(COPY.networkError)
    fireEvent.click(screen.getByRole('button', { name: /重新尝试/ }))
    expect(onRetry).toHaveBeenCalledTimes(1)
    expect(
      screen.getAllByRole('link').map((link) => link.getAttribute('href')),
    ).toContain('/analysis/doc-1')
  })
})

describe('ReadingUnlocatableAlert component', () => {
  it('renders unlocatable status text and navigation links', () => {
    render(
      <MemoryRouter>
        <ReadingUnlocatableAlert documentId="doc-1" />
      </MemoryRouter>
    )

    expect(screen.getByRole('status')).toHaveTextContent(COPY.unlocatable)
    const hrefs = screen.getAllByRole('link').map((link) => link.getAttribute('href'))
    expect(hrefs).toContain('/analysis/doc-1')
    expect(hrefs).toContain('/history/doc-1')
  })
})
