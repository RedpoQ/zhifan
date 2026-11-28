import { isValidElement, type ReactElement } from 'react'
import { matchRoutes, Navigate } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { GoalsPage } from '@/pages/GoalsPage'
import { LearningPage } from '@/pages/LearningPage'
import { NotesPage } from '@/pages/NotesPage'
import { OverviewPage } from '@/pages/OverviewPage'
import { ReadingMapAliasPage } from '@/pages/ReadingMapAliasPage'
import { ReviewPage } from '@/pages/ReviewPage'
import { TodayDeskPage } from '@/pages/TodayDeskPage'
import { UploadPage } from '@/pages/UploadPage'
import { createAppRoutes } from '@/routes/index'
import {
  GOAL_DETAIL_PATH,
  OVERVIEW_PATH,
  PRIMARY_NAV,
  SETTINGS_NAV,
  UTILITY_NAV,
  goalDetailPath,
  goalIdFromPath,
  pageTitleForPath,
  primaryNavIdForPath,
} from '@/lib/routes'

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

describe('navigation routes', () => {
  it.each([
    ['/', TodayDeskPage],
    [OVERVIEW_PATH, OverviewPage],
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
    '/threads',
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

describe('goal detail deep link /goals/:goalId (C2-GOALDETAIL-01)', () => {
  it('registers the detail path as its own route, not the catch-all', () => {
    expect(GOAL_DETAIL_PATH).toBe('/goals/:goalId')
    expect(lastMatch('/goals/goal-1').route.path).toBe('goals/:goalId')
    expect(elementTypeOf('/goals/goal-1')).toBe(GoalsPage)
    // 列表自身仍然可达，仍是同一个页面。
    expect(lastMatch('/goals').route.path).toBe('goals')
    expect(elementTypeOf('/goals')).toBe(GoalsPage)
  })

  it('keeps the id in the URL as the only identity source', () => {
    expect(goalDetailPath('goal-1')).toBe('/goals/goal-1')
    expect(goalIdFromPath('/goals/goal-1')).toBe('goal-1')
    // 需要转义的 id 能往返。
    expect(goalIdFromPath(goalDetailPath('goal/with space'))).toBe('goal/with space')
    // 不是详情形状的路径不冒充详情。
    expect(goalIdFromPath('/goals')).toBeNull()
    expect(goalIdFromPath('/goals/')).toBeNull()
    expect(goalIdFromPath('/goals/a/b')).toBeNull()
    expect(goalIdFromPath('/review/goal-1')).toBeNull()
  })

  it('keeps the minimal study-thread primary nav while preserving deep links', () => {
    expect(PRIMARY_NAV.map((item) => item.id)).toEqual(['threads'])
    expect(PRIMARY_NAV.map((item) => item.to)).toEqual(['/'])
    expect(UTILITY_NAV.map((item) => item.to)).toEqual(['/upload', '/notes'])
    expect(PRIMARY_NAV.map((item) => item.to)).not.toContain(GOAL_DETAIL_PATH)
    expect(SETTINGS_NAV.to).toBe('/settings')

    expect(primaryNavIdForPath('/')).toBe('threads')
    expect(primaryNavIdForPath('/threads/t-1')).toBe('threads')
    expect(primaryNavIdForPath('/goals/goal-1')).toBeNull()
    expect(pageTitleForPath('/')).toBe('正在做的事')
    expect(pageTitleForPath('/goals/goal-1')).toBe('目标')
  })
})
