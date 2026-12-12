// Pure-logic tests for the UI control sweep.
//
// They pin the two things a reviewer cannot check by reading a report: that a
// control keeps the same id between runs, and that the four buckets mean what the
// Feature Map says. No browser, no backend, no app code.

import { describe, expect, it } from 'vitest'

import { CATEGORIES, classifyOutcome, describeOutcome, pickCategory } from './classify.mjs'
import { controlId, fnv1a, guardReason, normalizeControlName } from './identity.mjs'
import { diffRuns, renderMarkdown, summarize } from './report.mjs'
import { genericIdSegments, registeredRoutePaths, routeKey, stripQuery } from './routes.mjs'

const ROUTE = '/threads/:threadId'

function idFor(overrides = {}) {
  return controlId({
    routeKey: ROUTE,
    role: 'button',
    name: '开始学习',
    index: 0,
    ...overrides,
  })
}

describe('control identity', () => {
  it('returns the same id for the same control twice', () => {
    expect(idFor().id).toBe(idFor().id)
    expect(fnv1a('same input')).toBe(fnv1a('same input'))
  })

  it('prefers data-testid over role and name', () => {
    const identity = idFor({ testId: 'workbench-view-quiz' })
    expect(identity.source).toBe('data-testid')
    expect(identity.id).toBe(`${ROUTE}#testid:workbench-view-quiz`)
  })

  it('separates the same label on different routes and at different positions', () => {
    expect(idFor().id).not.toBe(idFor({ routeKey: '/analysis/:documentId' }).id)
    expect(idFor().id).not.toBe(idFor({ index: 1 }).id)
    expect(idFor().id).not.toBe(idFor({ role: 'link' }).id)
  })

  it('scopes a nested control by the control that opens it', () => {
    expect(idFor({ opener: 'testid:panel' }).id).toBe(`${ROUTE}~testid:panel#${idFor().id.split('#')[1]}`)
  })

  it('strips seeded ids and counters out of the name', () => {
    expect(normalizeControlName('thread 8f3a1b2c 删除判据文本 2')).toBe('thread :id 删除判据文本 2')
    expect(normalizeControlName('第 12345 条')).toBe('第 :n 条')
    expect(normalizeControlName('  多个   空白  ')).toBe('多个 空白')
    expect(idFor({ name: 'thread 8f3a1b2c' }).id).toBe(idFor({ name: 'thread 9c2d4e6f' }).id)
  })

  it('keeps an empty name stable instead of throwing', () => {
    expect(idFor({ name: '' }).id).toBe(idFor({ name: '' }).id)
    expect(idFor({ name: undefined }).source).toBe('role-name-path-index')
  })
})

describe('guarded controls', () => {
  it('marks the controls whose effect leaves the isolated run', () => {
    expect(guardReason({ tag: 'input', type: 'file' })?.code).toBe('file-dialog')
    expect(guardReason({ tag: 'button', name: '选择文件' })?.code).toBe('file-dialog')
    expect(guardReason({ name: '导出学习记录' })?.code).toBe('export')
    expect(guardReason({ name: '创建备份' })?.code).toBe('backup')
    expect(guardReason({ name: '恢复快照' })?.code).toBe('restore')
    expect(guardReason({ name: '退出应用' })?.code).toBe('quit')
    expect(guardReason({ name: '卸载知返' })?.code).toBe('uninstall')
    expect(guardReason({ name: '最小化到托盘' })?.code).toBe('tray')
    expect(guardReason({ name: '打开文件夹' })?.code).toBe('system-dir')
    expect(guardReason({ name: '生成讲解' })?.code).toBe('model-generation')
    expect(guardReason({ tag: 'button', name: '导入资料' })?.code).toBe('file-dialog')
  })

  it('marks text fields, which have no click outcome to observe', () => {
    expect(guardReason({ tag: 'input', type: 'text', name: '输入想学的主题' })?.code).toBe('text-input')
    expect(guardReason({ tag: 'input', type: '', name: '' })?.code).toBe('text-input')
    expect(guardReason({ tag: 'textarea', name: '笔记正文' })?.code).toBe('text-input')
    // A checkbox, radio or button input is still clicked.
    expect(guardReason({ tag: 'input', type: 'checkbox', name: '显示已隐藏章节' })).toBeNull()
    expect(guardReason({ tag: 'input', type: 'range', name: '间距' })).toBeNull()
  })

  it('does not guard ordinary local buttons, deletes included', () => {
    expect(guardReason({ name: '开始学习' })).toBeNull()
    expect(guardReason({ name: '删除' })).toBeNull()
    expect(guardReason({ name: '生成仪器' })).toBeNull()
    expect(guardReason({ name: '保存' })).toBeNull()
    expect(guardReason({ tag: 'input', type: 'checkbox', name: '显示已隐藏章节' })).toBeNull()
  })
})

describe('classification', () => {
  it('keeps the four categories fixed', () => {
    expect([...CATEGORIES]).toEqual([
      'needs-provider',
      'error-unreadable',
      'layout-suspicious',
      'no-response',
    ])
  })

  it('reports a provider-only control as needs-provider', () => {
    const outcome = classifyOutcome({
      enabled: true,
      stateChanged: true,
      locationChanged: false,
      alerts: ['Agent 暂不可用'],
    })
    expect(outcome.category).toBe('needs-provider')
    expect(outcome.signals).toContain('provider-unavailable')
  })

  it('does not blame a navigation target provider notice on the link', () => {
    const outcome = classifyOutcome({
      enabled: true,
      stateChanged: true,
      locationChanged: true,
      added: ['Agent 暂不可用'],
    })
    expect(outcome.category).toBeNull()
  })

  it('keeps ordinary settings copy out of needs-provider', () => {
    expect(classifyOutcome({
      enabled: true,
      stateChanged: true,
      added: ['知返是本地优先的学习工作台；未配置模型时，本地阅读仍可使用。'],
    }).category).toBeNull()
    expect(classifyOutcome({
      enabled: true,
      stateChanged: true,
      added: ['服务商未配置'],
    }).category).toBe('needs-provider')
  })

  it('treats a generic or bare-code error as unreadable', () => {
    expect(classifyOutcome({ enabled: true, stateChanged: true, alerts: ['错误'] }).signals).toContain('alert-generic')
    expect(classifyOutcome({ enabled: true, stateChanged: true, alerts: ['失败'] }).signals).toContain('alert-generic')
    expect(classifyOutcome({ enabled: true, stateChanged: true, alerts: ['THREAD_HAS_SOURCE'] }).signals)
      .toContain('alert-bare-code')
    expect(classifyOutcome({ enabled: true, stateChanged: true, alerts: ['THREAD_HAS_SOURCE'] }).category)
      .toBe('error-unreadable')
  })

  it('treats a 5xx with nothing on screen as unreadable', () => {
    const outcome = classifyOutcome({
      enabled: true,
      stateChanged: false,
      failedResponses: [{ method: 'GET', url: '/api/documents', status: 500 }],
    })
    expect(outcome.signals).toContain('silent-5xx')
    expect(outcome.category).toBe('error-unreadable')
  })

  it('keeps a 4xx with its own message out of the unreadable bucket', () => {
    const outcome = classifyOutcome({
      enabled: true,
      stateChanged: true,
      added: ['这条资料还没有组织教学'],
      failedResponses: [{ method: 'POST', url: '/api/threads', status: 409 }],
    })
    expect(outcome.category).toBeNull()
  })

  it('flags success wording next to a failed request', () => {
    expect(classifyOutcome({
      enabled: true,
      stateChanged: true,
      alerts: ['已保存'],
      failedResponses: [{ method: 'PUT', url: '/api/config', status: 401 }],
    }).signals).toContain('alert-contradicts-response')
  })

  it('leaves a local validation message alone: it needs no request to be readable', () => {
    const outcome = classifyOutcome({
      enabled: true,
      stateChanged: true,
      alerts: ['问题不能为空。'],
    })
    expect(outcome.signals).not.toContain('alert-contradicts-response')
    expect(outcome.category).toBeNull()
  })

  it('reports a visible layout issue as layout-suspicious', () => {
    const outcome = classifyOutcome({
      enabled: true,
      stateChanged: true,
      layoutIssues: [{ code: 'overflow', detail: 'scrollWidth 1600 > viewport 1440' }],
    })
    expect(outcome.category).toBe('layout-suspicious')
    expect(outcome.signals).toContain('layout-overflow')
  })

  it('reports an enabled control that changed nothing as no-response', () => {
    const outcome = classifyOutcome({ enabled: true, stateChanged: false, locationChanged: false })
    expect(outcome.category).toBe('no-response')
    expect(outcome.signals).toEqual(['no-visible-change'])
  })

  it('does not call a changed page or a disabled control no-response', () => {
    expect(classifyOutcome({ enabled: true, stateChanged: true }).category).toBeNull()
    expect(classifyOutcome({ enabled: true, stateChanged: false, locationChanged: true }).category).toBeNull()
    expect(classifyOutcome({ enabled: true, stateChanged: false, removed: ['旧的一行'] }).category).toBeNull()
    expect(classifyOutcome({ enabled: false, stateChanged: false }).category).toBeNull()
  })

  it('orders the buckets by priority', () => {
    expect(pickCategory(['no-visible-change', 'layout-overflow'])).toBe('layout-suspicious')
    expect(pickCategory(['alert-generic', 'layout-overflow'])).toBe('error-unreadable')
    expect(pickCategory(['provider-unavailable', 'alert-generic'])).toBe('needs-provider')
    expect(pickCategory([])).toBeNull()
    expect(describeOutcome({ category: null, signals: [] })).toBe('ok')
    expect(describeOutcome({ category: 'no-response', signals: ['no-visible-change'] }))
      .toBe('no-response: no-visible-change')
  })
})

describe('route identity', () => {
  it('replaces seeded parameters with route keys', () => {
    expect(routeKey('/threads/thread-123', { threadId: 'thread-123' })).toBe('/threads/:threadId')
    expect(routeKey('/history/doc-1/attempt-2', { documentId: 'doc-1', attemptId: 'attempt-2' }))
      .toBe('/history/:documentId/:attemptId')
    expect(routeKey('/settings', {})).toBe('/settings')
  })

  it('drops query strings and fragments', () => {
    expect(stripQuery('/threads/t1?tab=challenge&objective=o1')).toBe('/threads/t1')
    expect(stripQuery('/notes#top')).toBe('/notes')
  })

  it('replaces unclaimed id segments but keeps words', () => {
    expect(genericIdSegments('/threads/8f3a1b2c9d')).toBe('/threads/:id')
    expect(genericIdSegments('/settings')).toBe('/settings')
    expect(genericIdSegments('/analysis')).toBe('/analysis')
    expect(genericIdSegments('/reading/doc-1234')).toBe('/reading/:id')
  })

  it('reads every registered path out of the route table', () => {
    const source = `
      { index: true, element: <TodayDeskPage /> },
      { path: 'goals', element: <GoalsPage /> },
      { path: 'goals/:goalId', element: <GoalsPage /> },
      { path: 'threads/:threadId', element: <LazyRoute><StudyThreadPage /></LazyRoute> },
      { path: '*', element: <Navigate to='/' replace /> },
    `
    expect(registeredRoutePaths(source)).toEqual([
      '/',
      '/goals',
      '/goals/:goalId',
      '/threads/:threadId',
      '/*',
    ])
  })

  it('the UI sweep manifest covers the production route table', async () => {
    const { readFile } = await import('node:fs/promises')
    const { resolve } = await import('node:path')
    const [source, driver] = await Promise.all([
      readFile(resolve(process.cwd(), 'src/routes/app-routes.tsx'), 'utf8'),
      readFile(resolve(process.cwd(), 'scripts/sweep-controls.mjs'), 'utf8'),
    ])
    const routes = registeredRoutePaths(source)
    const manifest = new Set([...driver.matchAll(/key: '([^']+)'/g)].map((match) => match[1]))
    expect(routes).toContain('/threads/:threadId')
    expect(routes).toContain('/review/due/:cardId')
    expect(routes).toContain('/*')
    expect(routes.filter((route) => !manifest.has(route))).toEqual([])
  })
})

describe('run diff and report', () => {
  const control = (id, category = null, status = 'clicked', extra = {}) => ({
    id,
    route: ROUTE,
    role: 'button',
    name: id,
    status,
    category,
    signals: category ? [category] : [],
    ...extra,
  })
  const previous = {
    runId: 'previous',
    routes: [{ key: ROUTE, status: 'swept' }],
    controls: [
      control('a', 'no-response'),
      control('b', 'no-response'),
      control('c'),
      control('gone'),
    ],
  }
  const current = {
    runId: 'current',
    routes: [{ key: ROUTE, status: 'swept' }],
    controls: [
      control('a'),
      control('b', 'no-response'),
      control('c', 'layout-suspicious'),
      control('d', 'error-unreadable'),
      control('e', null, 'skipped-guarded', { guard: { code: 'export', reason: 'writes a file' } }),
    ],
  }

  it('names new failures, fixed controls and everything never clicked', () => {
    const diff = diffRuns(previous, current)
    expect(diff.previousRunId).toBe('previous')
    expect(diff.newFailures).toEqual(['c', 'd'])
    expect(diff.fixed).toEqual(['a'])
    expect(diff.neverClicked).toEqual([
      { id: 'e', reason: 'writes a file' },
      { id: 'gone', reason: 'not discovered in this run' },
    ])
  })

  it('counts totals per category and per status', () => {
    expect(summarize(current)).toEqual({
      routes: 1,
      controls: 5,
      clicked: 4,
      categories: {
        'needs-provider': 0,
        'error-unreadable': 1,
        'layout-suspicious': 1,
        'no-response': 1,
      },
      skippedGuarded: 1,
      notClicked: 1,
    })
  })

  it('renders one markdown row per control with its screenshot', () => {
    const markdown = renderMarkdown({
      ...current,
      candidate: { sha: 'abc123', dirty: false },
      diff: diffRuns(previous, current),
      controls: [
        control('a', 'no-response', 'clicked', {
          signals: ['no-visible-change'],
          screenshot: 'screens/root/001-a.png',
        }),
      ],
    })
    expect(markdown).toContain('# UI control sweep current')
    expect(markdown).toContain('| no-response | 1 |')
    expect(markdown).toContain('[png](screens/root/001-a.png)')
    expect(markdown).toContain('new-failures: 2')
  })
})
