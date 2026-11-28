import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SelectionToolbar } from '@/components/study-thread/SelectionToolbar'

function selectText(element: Element) {
  const range = document.createRange()
  range.selectNodeContents(element)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
}

function Harness({ onAskCoach = vi.fn(), onSavePitfall = vi.fn() }) {
  return (
    <SelectionToolbar
      sourceTitle="相关性与因果"
      onAskCoach={onAskCoach}
      onSavePitfall={onSavePitfall}
    >
      <article>
        <section>
          <span id="chunk-chunk-2" />
          <h3 data-block-location-status="page:5">PDF 页 5</h3>
          <pre>相关性不等于因果性，混杂因素会让两者同时变化。</pre>
        </section>
      </article>
    </SelectionToolbar>
  )
}

beforeEach(() => {
  window.getSelection()?.removeAllRanges()
})

describe('SelectionToolbar（划词微浮条）', () => {
  it('没有选区时不渲染浮条', () => {
    render(<Harness />)
    expect(screen.queryByTestId('selection-toolbar')).not.toBeInTheDocument()
  })

  it('选中正文后出现两个按钮，并带出处（页码）', async () => {
    render(<Harness />)
    selectText(screen.getByText(/相关性不等于因果性/))
    fireEvent.mouseUp(document)

    const toolbar = await screen.findByTestId('selection-toolbar')
    expect(toolbar).toHaveAttribute('role', 'toolbar')
    expect(screen.getByTestId('selection-ask-coach')).toHaveTextContent('问教练')
    expect(screen.getByTestId('selection-save-pitfall')).toHaveTextContent('记进坑点')
    expect(toolbar).toHaveTextContent('原文第 5 页 · 段落 chunk-2')
  })

  it('问教练把引文和锚点交给调用方，然后收起浮条', async () => {
    const onAskCoach = vi.fn()
    render(<Harness onAskCoach={onAskCoach} />)
    selectText(screen.getByText(/相关性不等于因果性/))
    fireEvent.mouseUp(document)
    await screen.findByTestId('selection-toolbar')

    fireEvent.click(screen.getByTestId('selection-ask-coach'))

    expect(onAskCoach).toHaveBeenCalledWith({
      quote: expect.stringContaining('相关性不等于因果性'),
      anchor: { page: 5, chunkId: 'chunk-2' },
    })
    await waitFor(() => {
      expect(screen.queryByTestId('selection-toolbar')).not.toBeInTheDocument()
    })
  })

  it('记进坑点把引文交给调用方；Esc 收起浮条', async () => {
    const onSavePitfall = vi.fn()
    render(<Harness onSavePitfall={onSavePitfall} />)
    selectText(screen.getByText(/相关性不等于因果性/))
    fireEvent.mouseUp(document)
    await screen.findByTestId('selection-toolbar')

    fireEvent.click(screen.getByTestId('selection-save-pitfall'))
    expect(onSavePitfall).toHaveBeenCalledWith({
      quote: expect.stringContaining('相关性不等于因果性'),
      anchor: { page: 5, chunkId: 'chunk-2' },
    })
    await waitFor(() => {
      expect(screen.queryByTestId('selection-toolbar')).not.toBeInTheDocument()
    })

    selectText(screen.getByText(/相关性不等于因果性/))
    fireEvent.mouseUp(document)
    await screen.findByTestId('selection-toolbar')
    fireEvent.keyUp(document, { key: 'Escape' })
    await waitFor(() => {
      expect(screen.queryByTestId('selection-toolbar')).not.toBeInTheDocument()
    })
  })
})
