import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it } from 'vitest'
import { extractDocumentId, useCurrentDocumentId } from './use-current-document-id'

// The resolved id is data, not interface copy: expose it as an attribute so these
// assertions keep holding when the surrounding UI wording changes.
function Context() {
  const documentId = useCurrentDocumentId()
  return (
    <p data-testid="current-document-id" data-document-id={documentId ?? 'none'}>
      {documentId}
    </p>
  )
}
beforeEach(() => {
  localStorage.setItem('zhifan.current-document', JSON.stringify({ id: 'stale-A' }))
})
describe('URL-first document context', () => {
  it.each(['/read/B/unit', '/recall/B/unit?mode=ai', '/history/B/attempt', '/study/B', '/analysis/B', '/weakness/document/B'])('uses B instead of stale session A on %s', (path) => {
    render(<MemoryRouter initialEntries={[path]}><Context /></MemoryRouter>)
    expect(screen.getByTestId('current-document-id')).toHaveAttribute('data-document-id', 'B')
    expect(screen.getByTestId('current-document-id')).not.toHaveAttribute('data-document-id', 'stale-A')
  })
  it('decodes route identity without throwing on malformed escapes', () => {
    expect(extractDocumentId('/read/doc%20B/unit')).toBe('doc B')
    expect(extractDocumentId('/recall/%ZZ/unit')).toBe('%ZZ')
    expect(extractDocumentId('/history/')).toBeNull()
  })
  it('retains the session fallback for non-document routes', () => {
    render(<MemoryRouter initialEntries={['/']}><Context /></MemoryRouter>)
    expect(screen.getByTestId('current-document-id')).toHaveAttribute('data-document-id', 'stale-A')
  })
  it('uses weakness detail state before session context', () => {
    render(<MemoryRouter initialEntries={[{ pathname: '/weakness/detail/item', state: { documentId: 'B' } }]}><Context /></MemoryRouter>)
    expect(screen.getByTestId('current-document-id')).toHaveAttribute('data-document-id', 'B')
  })
})
