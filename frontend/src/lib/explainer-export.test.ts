import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  desktop: false,
  open: vi.fn(),
}))

vi.mock('./desktop-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./desktop-api')>()
  return {
    ...actual,
    canOpenGeneratedHtmlPreview: () => mocks.desktop,
    openGeneratedHtmlPreview: mocks.open,
  }
})

import {
  MAX_GENERATED_HTML_BYTES,
  GeneratedHtmlPreviewFailure,
} from './desktop-api'
import {
  downloadExplainerHtml,
  explainerDownloadFileName,
  exportExplainerHtml,
} from './explainer-export'

const HTML = '<!doctype html><html lang="zh-CN"><body><p>图解</p></body></html>'

let createdUrls: string[]
let revokedUrls: string[]
let downloads: { href: string; fileName: string }[]

/** jsdom ships no object-URL support, so the two statics are installed per test. */
const objectUrlApi = URL as unknown as {
  createObjectURL?: (blob: Blob) => string
  revokeObjectURL?: (url: string) => void
}

beforeEach(() => {
  mocks.desktop = false
  mocks.open.mockReset()
  createdUrls = []
  revokedUrls = []
  downloads = []

  objectUrlApi.createObjectURL = (blob: Blob) => {
    expect(blob.type).toBe('text/html;charset=utf-8')
    const url = `blob:zhifan/${createdUrls.length}`
    createdUrls.push(url)
    return url
  }
  objectUrlApi.revokeObjectURL = (url: string) => {
    revokedUrls.push(url)
  }

  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    downloads.push({ href: this.href, fileName: this.download })
  })
})

afterEach(() => {
  delete objectUrlApi.createObjectURL
  delete objectUrlApi.revokeObjectURL
  vi.restoreAllMocks()
})

describe('exportExplainerHtml', () => {
  it('桌面模式把 HTML 原文交给壳，且不传任何路径/URL/文件名', async () => {
    mocks.desktop = true
    mocks.open.mockResolvedValue({ fileName: 'zhifan-explainer-abc.html', bytes: HTML.length })

    const outcome = await exportExplainerHtml({ html: HTML, title: '第 3 课 / 图解' })

    expect(outcome).toEqual({
      surface: 'browser',
      fileName: 'zhifan-explainer-abc.html',
      bytes: HTML.length,
    })
    // Single argument, and it is the document itself: the shell owns the path.
    expect(mocks.open).toHaveBeenCalledTimes(1)
    expect(mocks.open.mock.calls[0]).toEqual([HTML])
    expect(downloads).toEqual([])
  })

  it('浏览器模式退化为本地下载，不改动 HTML 内容', async () => {
    const outcome = await exportExplainerHtml({ html: HTML, title: '第 3 课 / 图解' })

    expect(outcome).toEqual({ surface: 'download', fileName: '第-3-课-图解-explainer.html' })
    expect(mocks.open).not.toHaveBeenCalled()
    expect(downloads).toEqual([
      { href: createdUrls[0], fileName: '第-3-课-图解-explainer.html' },
    ])
  })

  it('空文档在触碰任何交付面之前就被拒绝', async () => {
    await expect(exportExplainerHtml({ html: '' })).rejects.toMatchObject({
      code: 'EXPLAINER_HTML_EMPTY',
    })
    expect(mocks.open).not.toHaveBeenCalled()
    expect(downloads).toEqual([])
  })

  it('明显超限的文档不发往壳（Rust 仍持最终字节上限）', async () => {
    mocks.desktop = true
    const oversized = 'x'.repeat(MAX_GENERATED_HTML_BYTES + 1)

    await expect(exportExplainerHtml({ html: oversized })).rejects.toMatchObject({
      code: 'EXPLAINER_HTML_TOO_LARGE',
    })
    expect(mocks.open).not.toHaveBeenCalled()
  })

  it('壳返回的结构化失败原样上抛，调用方可据此回退下载', async () => {
    mocks.desktop = true
    mocks.open.mockRejectedValue(
      new GeneratedHtmlPreviewFailure('EXPLAINER_PREVIEW_UNAVAILABLE', '无法在默认浏览器中打开图解预览。'),
    )

    await expect(exportExplainerHtml({ html: HTML, title: 't' })).rejects.toMatchObject({
      code: 'EXPLAINER_PREVIEW_UNAVAILABLE',
      message: '无法在默认浏览器中打开图解预览。',
    })

    // The documented fallback still works after a shell failure.
    downloadExplainerHtml(HTML, explainerDownloadFileName('t'))
    expect(downloads).toHaveLength(1)
    expect(downloads[0].fileName).toBe('t-explainer.html')
  })
})

describe('explainerDownloadFileName', () => {
  it('清洗分隔符与保留字，长度有界', () => {
    expect(explainerDownloadFileName('../../etc/passwd')).toBe('etc-passwd-explainer.html')
    expect(explainerDownloadFileName('a b\tc')).toBe('a-b-c-explainer.html')
    expect(explainerDownloadFileName('  ')).toBe('study-thread-explainer.html')
    expect(explainerDownloadFileName(null)).toBe('study-thread-explainer.html')
    expect(explainerDownloadFileName(undefined)).toBe('study-thread-explainer.html')

    const long = explainerDownloadFileName('学'.repeat(200))
    expect(long).toBe(`${'学'.repeat(80)}-explainer.html`)
    expect(long).not.toContain('/')
    expect(long).not.toContain('\\')
  })
})

describe('downloadExplainerHtml', () => {
  it('下载后延迟释放 object URL', () => {
    vi.useFakeTimers()
    downloadExplainerHtml(HTML, 'demo-explainer.html')

    expect(createdUrls).toHaveLength(1)
    expect(revokedUrls).toEqual([])
    vi.advanceTimersByTime(1000)
    expect(revokedUrls).toEqual([createdUrls[0]])
    vi.useRealTimers()
  })
})
