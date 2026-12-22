import { isValidElement, type ReactElement } from 'react'
import { matchRoutes, Navigate } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { GoalsPage } from '@/pages/GoalsPage'
import { NotesPage } from '@/pages/NotesPage'
import { ReadingMapAliasPage } from '@/pages/ReadingMapAliasPage'
import { MaterialsPage, PracticePage } from '@/pages/StudyCollections'
import { TodayDeskPage } from '@/pages/TodayDeskPage'
import { UploadPage } from '@/pages/UploadPage'
import { createAppRoutes } from '@/routes/index'
import {
  GOAL_DETAIL_PATH,
  PRIMARY_NAV,
  SETTINGS_NAV,
  goalDetailPath,
  dueReviewPath,
  goalIdFromPath,
  pageTitleForPath,
  primaryNavIdForPath,
  studyThreadPracticeItemPath,
  studyThreadPracticeSummaryPath,
  studyThreadQuizPath,
  studyThreadMapPath,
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
    ['/materials', MaterialsPage],
    ['/practice', PracticePage],
    ['/goals', GoalsPage],
    ['/notes', NotesPage],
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
    '/read/doc-1/unit-1',
    '/reading/doc-1/unit-1',
    '/recall/doc-1/unit-1',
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

  it('keeps the /reading deep link on the alias page', () => {
    expect(elementTypeOf('/reading/doc-1')).toBe(ReadingMapAliasPage)
  })

  it('deleted bare aliases fall through to the homepage catch-all, not a 404', () => {
    // #159 收口第二段：产品负责人 2026-12-05 裁决直接删除 6 条裸别名。
    for (const path of ['/overview', '/review', '/read', '/reading', '/recall', '/history']) {
      expect(lastMatch(path).route.path, `${path} 应当落兜底`).toBe('*')
      expect(elementTypeOf(path)).toBe(Navigate)
    }
  })

  it('keeps the catch-all fallback for genuinely unknown paths', () => {
    expect(lastMatch('/no-such-page').route.path).toBe('*')
  })
})

describe('due card deep link /review/due/:cardId', () => {
  it('registers its own route; the bare /review entry was deleted', () => {
    expect(dueReviewPath('card/1')).toBe('/review/due/card%2F1')
    expect(lastMatch('/review/due/card-1').route.path).toBe('review/due/:cardId')
    expect(lastMatch('/review').route.path).toBe('*')
    expect(pageTitleForPath('/review/due/card-1')).toBe('到期复习')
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

  it('keeps the minimal primary nav plus the goals entry, while preserving deep links', () => {
    expect(PRIMARY_NAV.map((item) => item.id)).toEqual(['threads', 'materials', 'practice', 'notes'])
    expect(PRIMARY_NAV.map((item) => item.to)).toEqual(['/', '/materials', '/practice', '/notes'])
    expect(primaryNavIdForPath('/weakness')).toBe('practice')
    expect(primaryNavIdForPath('/upload')).toBe('materials')
    expect(PRIMARY_NAV.map((item) => item.to)).not.toContain(GOAL_DETAIL_PATH)
    expect(SETTINGS_NAV.to).toBe('/settings')

    expect(primaryNavIdForPath('/')).toBe('threads')
    expect(primaryNavIdForPath('/threads/t-1')).toBe('threads')
    expect(primaryNavIdForPath('/goals')).toBe('materials')
    // 详情深链与列表同属一个分区，侧栏据此高亮。
    expect(primaryNavIdForPath('/goals/goal-1')).toBe('materials')
    expect(pageTitleForPath('/')).toBe('今日学习台')
    expect(pageTitleForPath('/threads')).toBe('学习记录')
    expect(pageTitleForPath('/threads/t-1')).toBe('学习工作台')
    expect(pageTitleForPath('/upload')).toBe('资料库')
    expect(pageTitleForPath('/notes')).toBe('笔记')
    expect(pageTitleForPath('/goals/goal-1')).toBe('目标')
  })
})


describe('study thread practice deep links (#949)', () => {
  it('keeps ?tab=challenge as the view and carries only item/summary locators', () => {
    expect(studyThreadQuizPath('t-1')).toBe('/threads/t-1?tab=challenge')
    expect(studyThreadPracticeItemPath('t-1', 'item-2')).toBe(
      '/threads/t-1?tab=challenge&item=item-2',
    )
    expect(studyThreadPracticeItemPath('t/1', 'item/a b')).toBe(
      '/threads/t%2F1?tab=challenge&item=item%2Fa+b',
    )
    expect(studyThreadPracticeSummaryPath('t-1')).toBe(
      '/threads/t-1?tab=challenge&summary=1',
    )
  })
})

describe('concept map route (#1158)', () => {
  it('registers the independent map view under the thread without changing the thread route', () => {
    expect(studyThreadMapPath('t-1')).toBe('/threads/t-1/map')
    expect(studyThreadMapPath('t/1')).toBe('/threads/t%2F1/map')
    expect(lastMatch('/threads/t-1/map').route.path).toBe('threads/:threadId/map')
    expect(lastMatch('/threads/t-1').route.path).toBe('threads/:threadId')
    expect(pageTitleForPath('/threads/t-1/map')).toBe('概念地图')
    expect(primaryNavIdForPath('/threads/t-1/map')).toBe('threads')
  })
})
