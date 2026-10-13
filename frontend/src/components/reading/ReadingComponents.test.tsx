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

describe('ReadingNav component', () => {
  it('renders navigation links and titles correctly', () => {
    render(
      <MemoryRouter>
        <ReadingNav documentId="doc-1" unitId="unit-1" reading={mockReading} />
      </MemoryRouter>
    )

    expect(screen.getByRole('link', { name: /返回学习地图/ })).toHaveAttribute(
      'href',
      '/analysis/doc-1'
    )
    expect(screen.getByRole('link', { name: /旧版训练/ })).toHaveAttribute(
      'href',
      '/study/doc-1'
    )
    expect(screen.getByRole('link', { name: /开始无 Key 主动回忆/ })).toHaveAttribute(
      'href',
      '/recall/doc-1/unit-1'
    )
    expect(screen.getByRole('link', { name: /AI 学习任务/ })).toHaveAttribute(
      'href',
      '/recall/doc-1/unit-1?mode=ai'
    )
    expect(screen.getByRole('link', { name: /资料学习历史/ })).toHaveAttribute(
      'href',
      '/history/doc-1'
    )

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      '测试教材：知返架构设计'
    )
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(
      '单元 1：核心学习语义与模型边界'
    )
    expect(screen.getByText('来源已定位')).toBeInTheDocument()
    expect(screen.getByText(/内容修订：rev-42 · RESOLVED/)).toBeInTheDocument()
    expect(screen.getByText('文本型阅读，不还原版面排版。')).toBeInTheDocument()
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
    expect(screen.getByText('页级范围提取')).toBeInTheDocument()

    rerender(
      <MemoryRouter>
        <ReadingNav
          documentId="doc-1"
          unitId="unit-1"
          reading={{ ...mockReading, status: 'UNLOCATABLE' }}
        />
      </MemoryRouter>
    )
    expect(screen.getByText('无法定位原文')).toBeInTheDocument()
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

    expect(screen.getByText('持久化正文（非规则摘要）')).toBeInTheDocument()
    expect(screen.getByText('第一节：语义边界')).toBeInTheDocument()
    expect(screen.getByText('第二节：持久化保证')).toBeInTheDocument()
    expect(screen.getByText('PDF 页 4')).toBeInTheDocument()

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

  it('renders alert when chunkId does not belong to any block', () => {
    render(<ReadingBlocks reading={mockReading} chunkId="unknown-chunk" />)
    expect(screen.getByRole('alert')).toHaveTextContent('该引用不属于此单元修订，无法定位。')
  })

  it('renders empty blocks placeholder when no blocks are present', () => {
    render(
      <ReadingBlocks
        reading={{ ...mockReading, blocks: [] }}
        chunkId={null}
      />
    )
    expect(screen.getByText('该单元修订暂无正文段落')).toBeInTheDocument()
  })
})

describe('ReadingSourcePanel component', () => {
  it('renders sources with location labels and quotes', () => {
    render(<ReadingSourcePanel reading={mockReading} />)
    expect(screen.getByText('原文依据与逻辑位置')).toBeInTheDocument()
    expect(screen.getByText('Markdown 行 12–24')).toBeInTheDocument()
    expect(screen.getByText('DOCX 正文块 3 · 行 1 / 单元格 2 / 段落 1')).toBeInTheDocument()
    expect(screen.getByText('Activity != Evidence != Verified Progress')).toBeInTheDocument()
  })

  it('renders page scope disclaimer when status is PAGE_SCOPE', () => {
    render(
      <ReadingSourcePanel reading={{ ...mockReading, status: 'PAGE_SCOPE' }} />
    )
    expect(
      screen.getByText(/页级提取文本；不是精确字符引用，未验证原始字节定位。/)
    ).toBeInTheDocument()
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

    expect(screen.getAllByText(longUnbrokenTitle).length).toBeGreaterThan(0)
    const cardWrappers = view.container.querySelectorAll('.min-w-0.break-all')
    expect(cardWrappers.length).toBeGreaterThan(0)
  })
})

describe('ReadingSkeleton component', () => {
  it('renders accessible loading text and skeleton container', () => {
    render(<ReadingSkeleton />)
    expect(screen.getByText('正在读取正文…')).toBeInTheDocument()
    expect(screen.getByTestId('reading-skeleton')).toBeInTheDocument()
  })
})

describe('ReadingErrorAlert component', () => {
  it('renders error message with retry and return button', () => {
    const onRetry = vi.fn()
    render(
      <MemoryRouter>
        <ReadingErrorAlert
          error="网络连接超时，无法加载正文"
          documentId="doc-1"
          onRetry={onRetry}
        />
      </MemoryRouter>
    )

    expect(screen.getByRole('alert')).toHaveTextContent('网络连接超时，无法加载正文')
    fireEvent.click(screen.getByRole('button', { name: /重新尝试/ }))
    expect(onRetry).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('link', { name: /返回学习地图/ })).toHaveAttribute(
      'href',
      '/analysis/doc-1'
    )
  })
})

describe('ReadingUnlocatableAlert component', () => {
  it('renders unlocatable status text and navigation links', () => {
    render(
      <MemoryRouter>
        <ReadingUnlocatableAlert documentId="doc-1" />
      </MemoryRouter>
    )

    expect(screen.getByRole('status')).toHaveTextContent(
      '无法可靠定位原文；此处没有已验证引用。'
    )
    expect(screen.getByRole('link', { name: /返回学习地图/ })).toHaveAttribute(
      'href',
      '/analysis/doc-1'
    )
    expect(screen.getByRole('link', { name: /查看资料历史/ })).toHaveAttribute(
      'href',
      '/history/doc-1'
    )
  })
})
