import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it } from 'vitest'
import { extractDocumentId, useCurrentDocumentId } from './use-current-document-id'

function Context() { return <p>{useCurrentDocumentId()}</p> }
beforeEach(() => {
  localStorage.setItem('zhifan.current-document', JSON.stringify({ id: 'stale-A' }))
})
describe('URL-first document context', () => {
  it.each(['/read/B/unit', '/recall/B/unit?mode=ai', '/history/B/attempt', '/study/B', '/analysis/B', '/weakness/document/B'])('uses B instead of stale session A on %s', (path) => {
    render(<MemoryRouter initialEntries={[path]}><Context /></MemoryRouter>)
    expect(screen.getByText('B')).toBeInTheDocument()
    expect(screen.queryByText('stale-A')).not.toBeInTheDocument()
  })
  it('decodes route identity without throwing on malformed escapes', () => {
    expect(extractDocumentId('/read/doc%20B/unit')).toBe('doc B')
    expect(extractDocumentId('/recall/%ZZ/unit')).toBe('%ZZ')
    expect(extractDocumentId('/history/')).toBeNull()
  })
  it('retains the session fallback for non-document routes', () => {
    render(<MemoryRouter initialEntries={['/']}><Context /></MemoryRouter>)
    expect(screen.getByText('stale-A')).toBeInTheDocument()
  })
  it('uses weakness detail state before session context', () => {
    render(<MemoryRouter initialEntries={[{ pathname: '/weakness/detail/item', state: { documentId: 'B' } }]}><Context /></MemoryRouter>)
    expect(screen.getByText('B')).toBeInTheDocument()
  })
})
