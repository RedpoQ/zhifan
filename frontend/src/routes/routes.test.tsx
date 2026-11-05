import { isValidElement, type ReactElement } from 'react'
import { matchRoutes, Navigate } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { GoalsPage } from '@/pages/GoalsPage'
import { LearningPage } from '@/pages/LearningPage'
import { NotesPage } from '@/pages/NotesPage'
import { OverviewPage } from '@/pages/OverviewPage'
import { ReadingMapAliasPage } from '@/pages/ReadingMapAliasPage'
import { ReviewPage } from '@/pages/ReviewPage'
import { UploadPage } from '@/pages/UploadPage'
import { createAppRoutes } from '@/routes/index'

vi.mock('@/lib/version', () => ({
  APP_VERSION: 'v-test',
  APP_CHANNEL: 'alpha',
  APP_DISPLAY_VERSION: 'v-test',
}))

function lastMatch(path: string) {
  const matches = matchRoutes(createAppRoutes(), path)
  expect(matches, `${path} 应当匹配到路由`).not.toBeNull()
  return matches!.at(-1)!
}

function elementTypeOf(path: string) {
  const element = lastMatch(path).route.element
  expect(isValidElement(element), `${path} 应当有元素`).toBe(true)
  return (element as ReactElement).type
}

describe('five-item navigation routes', () => {
  it.each([
    ['/', OverviewPage],
    ['/goals', GoalsPage],
    ['/learning', LearningPage],
    ['/notes', NotesPage],
    ['/review', ReviewPage],
    ['/upload', UploadPage],
  ])('mounts %s in the shell', (path, expected) => {
    const matches = matchRoutes(createAppRoutes(), path)!
    expect(matches[0].route.path).toBe('/')
    expect(elementTypeOf(path)).toBe(expected)
  })
})

describe('legacy links stay reachable (no 404)', () => {
  it.each([
    '/',
    '/upload',
    '/analysis',
    '/analysis/doc-1',
    '/read',
    '/read/doc-1/unit-1',
    '/reading/doc-1/unit-1',
    '/recall',
    '/recall/doc-1/unit-1',
    '/history',
    '/history/doc-1',
    '/history/doc-1/attempt-1',
    '/study',
    '/study/doc-1',
    '/weakness',
    '/weakness/document/doc-1',
    '/weakness/detail/weakness-1',
  ])('%s resolves to its own route instead of the catch-all', (path) => {
    const target = lastMatch(path)
    expect(target.route.path).not.toBe('*')
  })

  it('redirects the older /reading entry points to the learning map', () => {
    expect(elementTypeOf('/reading')).toBe(Navigate)
    expect(elementTypeOf('/reading/doc-1')).toBe(ReadingMapAliasPage)
  })

  it('keeps the catch-all fallback for genuinely unknown paths', () => {
    expect(lastMatch('/no-such-page').route.path).toBe('*')
  })
})
