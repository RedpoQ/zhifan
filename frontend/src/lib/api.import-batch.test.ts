import { afterEach, expect, it, vi } from 'vitest'

import { importDocumentsBatch } from './api'

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

const BATCH_BODY = {
  imported: [],
  failed: [],
  importedCount: 0,
  createdCount: 0,
  existingCount: 0,
  failedCount: 0,
  unitCount: 0,
}

it('sends one request carrying every file and its folder-relative label', async () => {
  const fetch = vi.fn().mockResolvedValue(jsonResponse(BATCH_BODY))
  vi.stubGlobal('fetch', fetch)

  await importDocumentsBatch([
    { fileName: '笔记.md', relativePath: '方法与工作流/笔记.md', file: new File(['# 甲\n'], '笔记.md') },
    { fileName: '附录.md', relativePath: '方法与工作流/附录.md', file: new File(['## 乙\n'], '附录.md') },
  ])

  expect(fetch).toHaveBeenCalledOnce()
  const [url, init] = fetch.mock.calls[0]
  expect(url).toBe('http://127.0.0.1:8010/api/documents/import-batch')
  const payload = JSON.parse(init.body as string) as {
    files: { fileName: string; relativePath: string | null; contentBase64: string }[]
    organizeUnits?: boolean
  }
  expect(payload.files.map((file) => file.relativePath)).toEqual([
    '方法与工作流/笔记.md',
    '方法与工作流/附录.md',
  ])
  expect(payload.files.map((file) => file.fileName)).toEqual(['笔记.md', '附录.md'])
  const decoded = new TextDecoder().decode(
    Uint8Array.from(atob(payload.files[0].contentBase64), (char) => char.charCodeAt(0)),
  )
  expect(decoded).toBe('# 甲\n')
  // Omitted means "the request does not ask for organization".
  expect(payload.organizeUnits).toBeUndefined()
})

it('states organizeUnits=false when the caller does not want chapters yet', async () => {
  const fetch = vi.fn().mockResolvedValue(jsonResponse(BATCH_BODY))
  vi.stubGlobal('fetch', fetch)

  await importDocumentsBatch([{ fileName: '笔记.md', file: new File(['# 甲\n'], '笔记.md') }], {
    organizeUnits: false,
  })

  const payload = JSON.parse(fetch.mock.calls[0][1].body as string) as { organizeUnits?: boolean }
  expect(payload.organizeUnits).toBe(false)
})

it('reports real per-file read progress instead of a guessed percentage', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(BATCH_BODY)))
  const onProgress = vi.fn()

  await importDocumentsBatch(
    [
      { fileName: 'a.md', file: new File(['a'], 'a.md') },
      { fileName: 'b.md', file: new File(['b'], 'b.md') },
    ],
    { onProgress },
  )

  expect(onProgress.mock.calls).toEqual([
    [1, 2],
    [2, 2],
  ])
})

it('surfaces the backend message when the request itself is refused', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({ detail: { code: 'NO_IMPORTABLE_FILES', message: '这个目录下没有可导入的文件。' } }),
        { status: 422, headers: { 'content-type': 'application/json' } },
      ),
    ),
  )

  await expect(
    importDocumentsBatch([{ fileName: 'a.md', file: new File(['a'], 'a.md') }]),
  ).rejects.toThrow('这个目录下没有可导入的文件。')
})
