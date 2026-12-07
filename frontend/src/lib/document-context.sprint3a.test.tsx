import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it } from 'vitest'

import {
  clearCurrentLearningUnit,
  getCurrentDocumentFromStorage,
  getCurrentLearningUnit,
  mapUploadToCurrentDocument,
  saveCurrentDocument,
  saveCurrentDocumentId,
  saveCurrentLearningUnit,
} from './document-session'
import { extractDocumentId, useCurrentDocumentId } from './use-current-document-id'

// The resolved id is data, not interface copy: expose it as an attribute so these
// assertions keep holding when the surrounding UI wording changes.
function DocumentContextDisplay() {
  const documentId = useCurrentDocumentId()
  return (
    <div data-testid="current-document-id" data-document-id={documentId ?? 'none'}>
      {documentId ?? 'none'}
    </div>
  )
}

function renderWithRoute(initialPath: string | { pathname: string; state?: unknown }) {
  const initialEntries = [initialPath]
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <Routes>
        <Route path="*" element={<DocumentContextDisplay />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('Sprint 3A Document Context & Source/Route Relationships', () => {
  beforeEach(() => {
    localStorage.clear()
    // Stale session A in storage
    saveCurrentDocumentId('stale-doc-A')
  })

  describe('URL B priority over stale session A (isolated synthetic doc A/B)', () => {
    it.each([
      ['/analysis/synthetic-doc-B', 'synthetic-doc-B'],
      ['/analysis/synthetic-doc-B/', 'synthetic-doc-B'],
      ['/read/synthetic-doc-B/unit-01', 'synthetic-doc-B'],
      ['/recall/synthetic-doc-B/unit-01', 'synthetic-doc-B'],
      ['/recall/synthetic-doc-B/unit-01?mode=ai', 'synthetic-doc-B'],
      ['/history/synthetic-doc-B', 'synthetic-doc-B'],
      ['/history/synthetic-doc-B/attempt-999', 'synthetic-doc-B'],
      ['/study/synthetic-doc-B', 'synthetic-doc-B'],
      ['/weakness/document/synthetic-doc-B', 'synthetic-doc-B'],
    ])('resolves URL document ID %s over stale session storage', (path, expectedId) => {
      renderWithRoute(path)
      const el = screen.getByTestId('current-document-id')
      expect(el).toHaveAttribute('data-document-id', expectedId)
      expect(el).not.toHaveAttribute('data-document-id', 'stale-doc-A')
    })

    it('resolves document ID from weakness detail router state over session storage', () => {
      renderWithRoute({
        pathname: '/weakness/detail/item-42',
        state: { documentId: 'synthetic-doc-B' },
      })
      const el = screen.getByTestId('current-document-id')
      expect(el).toHaveAttribute('data-document-id', 'synthetic-doc-B')
      expect(el).not.toHaveAttribute('data-document-id', 'stale-doc-A')
    })

    it('falls back to session storage when weakness detail state lacks documentId', () => {
      renderWithRoute({
        pathname: '/weakness/detail/item-42',
        state: { somethingElse: 'value' },
      })
      const el = screen.getByTestId('current-document-id')
      expect(el).toHaveAttribute('data-document-id', 'stale-doc-A')
    })
  })

  describe('Route extraction and decoding robustness', () => {
    it('decodes encoded URL components and handles spaces and unicode', () => {
      expect(extractDocumentId('/analysis/doc%20with%20spaces')).toBe('doc with spaces')
      expect(extractDocumentId('/read/%E7%9F%A5%E8%BF%94%E6%B5%8B%E8%AF%95/unit-1')).toBe('知返测试')
      expect(extractDocumentId('/history/special-doc-123/attempt-1')).toBe('special-doc-123')
    })

    it('gracefully handles malformed percent-encoded sequences without throwing', () => {
      expect(extractDocumentId('/recall/%ZZ-invalid/unit-1')).toBe('%ZZ-invalid')
      expect(extractDocumentId('/analysis/%A/overview')).toBe('%A')
    })

    it('returns null for route prefixes missing a document ID segment', () => {
      expect(extractDocumentId('/analysis/')).toBeNull()
      expect(extractDocumentId('/read/')).toBeNull()
      expect(extractDocumentId('/recall/')).toBeNull()
      expect(extractDocumentId('/history/')).toBeNull()
      expect(extractDocumentId('/study/')).toBeNull()
      expect(extractDocumentId('/weakness/document/')).toBeNull()
    })

    it('returns null for non-document routes', () => {
      expect(extractDocumentId('/')).toBeNull()
      expect(extractDocumentId('/settings')).toBeNull()
      expect(extractDocumentId('/analysis')).toBeNull()
      expect(extractDocumentId('/study')).toBeNull()
      expect(extractDocumentId('/weakness')).toBeNull()
    })
  })

  describe('Session storage fallback semantics', () => {
    it('falls back to session storage when on non-document routes', () => {
      renderWithRoute('/')
      expect(screen.getByTestId('current-document-id')).toHaveAttribute('data-document-id', 'stale-doc-A')
    })

    it('returns null when on non-document routes and session storage is empty', () => {
      localStorage.clear()
      renderWithRoute('/')
      expect(screen.getByTestId('current-document-id')).toHaveAttribute('data-document-id', 'none')
    })

    it('returns null when storage contains corrupted JSON or invalid data', () => {
      localStorage.setItem('zhifan.current-document', '{ corrupted json ...')
      renderWithRoute('/')
      expect(screen.getByTestId('current-document-id')).toHaveAttribute('data-document-id', 'none')
    })
  })

  describe('Document session helpers contract', () => {
    it('saves and retrieves document session correctly', () => {
      saveCurrentDocument({
        id: 'doc-session-test',
        title: 'Session Test Doc',
        fileName: 'test.pdf',
        totalPages: 5,
        parsedPages: 5,
        chunkCount: 12,
        status: 'ready',
      })

      const stored = getCurrentDocumentFromStorage()
      expect(stored).not.toBeNull()
      expect(stored?.id).toBe('doc-session-test')
      expect(stored?.title).toBe('Session Test Doc')
    })

    it('saves, retrieves, and clears learning unit selection for a document', () => {
      saveCurrentLearningUnit('doc-session-test', 'unit-abc')
      expect(getCurrentLearningUnit('doc-session-test')).toBe('unit-abc')
      expect(getCurrentLearningUnit('different-doc')).toBeNull()

      clearCurrentLearningUnit('different-doc')
      expect(getCurrentLearningUnit('doc-session-test')).toBe('unit-abc')

      clearCurrentLearningUnit('doc-session-test')
      expect(getCurrentLearningUnit('doc-session-test')).toBeNull()
    })

    it('maps upload response to ready document representation', () => {
      const doc = mapUploadToCurrentDocument({
        documentId: 'uploaded-123',
        title: 'New Document',
        fileName: 'new.pdf',
        pageCount: 10,
        chunkCount: 25,
        status: 'ready',
        errorMessage: null,
      })
      if (!doc) throw new Error('a ready upload must produce a session record')

      expect(doc.id).toBe('uploaded-123')
      expect(doc.totalPages).toBe(10)
      expect(doc.parsedPages).toBe(10)
      expect(doc.chunkCount).toBe(25)
      expect(doc.status).toBe('ready')
    })

    it('does not force an unparseable upload status into processing', () => {
      const doc = mapUploadToCurrentDocument({
        documentId: 'uploaded-456',
        title: 'Broken Document',
        fileName: 'broken.pdf',
        pageCount: 10,
        chunkCount: 0,
        status: 'failed',
        errorMessage: 'parse failed',
      })

      expect(doc).toBeNull()
    })
  })
})
