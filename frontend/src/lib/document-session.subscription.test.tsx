import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { CurrentDocumentResponse } from './api-types'
import {
  clearCurrentDocument,
  getCurrentDocumentFromStorage,
  saveCurrentDocument,
  saveCurrentDocumentId,
  subscribeCurrentDocument,
} from './document-session'
import { useCurrentDocumentId } from './use-current-document-id'

const STORAGE_KEY = 'zhifan.current-document'

const documentA: CurrentDocumentResponse = {
  id: 'doc-A',
  title: '资料 A',
  fileName: 'a.pdf',
  totalPages: 5,
  parsedPages: 5,
  chunkCount: 12,
  status: 'ready',
}

function storedSession() {
  return JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null')
}

// The resolved id is data, not interface copy: expose it as an attribute so these
// assertions keep holding when the surrounding UI wording changes.
function ContextProbe() {
  const documentId = useCurrentDocumentId()
  return (
    <p data-testid="context" data-document-id={documentId ?? 'none'}>
      {documentId ?? 'none'}
    </p>
  )
}

function renderProbe(path: string | { pathname: string; state?: unknown } = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ContextProbe />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  window.localStorage.clear()
})

describe('saveCurrentDocumentId keeps the session record honest', () => {
  it('keeps the cached metadata when the same document id is saved again', () => {
    saveCurrentDocument(documentA)

    saveCurrentDocumentId('doc-A')

    expect(storedSession()).toEqual(documentA)
    expect(getCurrentDocumentFromStorage()?.title).toBe('资料 A')
    expect(getCurrentDocumentFromStorage()?.status).toBe('ready')
  })

  it('writes a clean placeholder instead of inheriting the previous document', () => {
    saveCurrentDocument(documentA)

    saveCurrentDocumentId('doc-B')

    // Assert the object actually written to storage, not a re-read helper.
    expect(storedSession()).toEqual({
      id: 'doc-B',
      title: '',
      totalPages: 0,
      parsedPages: 0,
      chunkCount: 0,
      status: 'processing',
    })
    expect(storedSession().title).not.toBe(documentA.title)
    expect(storedSession().status).not.toBe(documentA.status)
    expect(storedSession()).not.toHaveProperty('fileName')
  })

  it('writes the same clean placeholder when no session exists yet', () => {
    saveCurrentDocumentId('doc-First')

    expect(storedSession()).toEqual({
      id: 'doc-First',
      title: '',
      totalPages: 0,
      parsedPages: 0,
      chunkCount: 0,
      status: 'processing',
    })
  })
})

describe('clearCurrentDocument only clears what it was pointed at', () => {
  it('clears a matching pointer and notifies subscribers', () => {
    saveCurrentDocument(documentA)
    const listener = vi.fn()
    const unsubscribe = subscribeCurrentDocument(listener)

    clearCurrentDocument('doc-A')

    expect(getCurrentDocumentFromStorage()).toBeNull()
    expect(listener).toHaveBeenCalledTimes(1)
    unsubscribe()
  })

  it('does not clear another document pointer when the id does not match', () => {
    saveCurrentDocument(documentA)
    const listener = vi.fn()
    const unsubscribe = subscribeCurrentDocument(listener)

    // 读到另一份资料的 DOCUMENT_NOT_FOUND 不能顺手清掉当前的会话。
    clearCurrentDocument('doc-B')

    expect(getCurrentDocumentFromStorage()?.id).toBe('doc-A')
    expect(listener).not.toHaveBeenCalled()
    unsubscribe()
  })

  it('the no-argument form is the explicit "start over": it drops any pointer', () => {
    saveCurrentDocument(documentA)

    clearCurrentDocument()

    expect(getCurrentDocumentFromStorage()).toBeNull()
    // 固定住的第二个语义：无参分支不做身份判断，也不会因为“本来就没指针”
    // 而静默跳过（仍通知一次；store 快照未变，React 侧不会重渲染）。
    const listener = vi.fn()
    const unsubscribe = subscribeCurrentDocument(listener)
    clearCurrentDocument()
    expect(listener).toHaveBeenCalledTimes(1)
    expect(getCurrentDocumentFromStorage()).toBeNull()
    unsubscribe()
  })
})

describe('current-document notification', () => {
  it('notifies subscribers on every write and stops after unsubscribe', () => {
    const listener = vi.fn()
    const unsubscribe = subscribeCurrentDocument(listener)

    saveCurrentDocument(documentA)
    expect(listener).toHaveBeenCalledTimes(1)

    saveCurrentDocumentId('doc-B')
    expect(listener).toHaveBeenCalledTimes(2)

    unsubscribe()
    saveCurrentDocumentId('doc-C')
    expect(listener).toHaveBeenCalledTimes(2)
  })

  it('re-renders useCurrentDocumentId consumers after a write', () => {
    renderProbe('/')
    expect(screen.getByTestId('context')).toHaveAttribute('data-document-id', 'none')

    act(() => {
      saveCurrentDocumentId('doc-live')
    })
    expect(screen.getByTestId('context')).toHaveAttribute('data-document-id', 'doc-live')

    act(() => {
      saveCurrentDocument(documentA)
    })
    expect(screen.getByTestId('context')).toHaveAttribute('data-document-id', 'doc-A')

    act(() => {
      saveCurrentDocumentId('doc-replaced')
    })
    // The id moved on; the stored title must not have followed it.
    expect(screen.getByTestId('context')).toHaveAttribute('data-document-id', 'doc-replaced')
    expect(storedSession().title).toBe('')
  })
})

describe('route identity still wins over the session', () => {
  it('returns the URL document id even when storage holds another id', () => {
    act(() => {
      saveCurrentDocumentId('stored-doc')
    })

    renderProbe('/analysis/route-doc')

    expect(screen.getByTestId('context')).toHaveAttribute('data-document-id', 'route-doc')
    expect(screen.getByTestId('context')).not.toHaveAttribute('data-document-id', 'stored-doc')
  })

  it('updates a consumer on a non-document route without changing route priority', () => {
    renderProbe('/')
    act(() => {
      saveCurrentDocumentId('doc-from-write')
    })
    expect(screen.getByTestId('context')).toHaveAttribute('data-document-id', 'doc-from-write')
  })
})
