import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'

import { importFolderMaterials } from '@/components/workspace/import-material'
import type { BatchImportResponse } from '@/lib/api-types'
import { UploadCard } from './UploadCard'

vi.mock('@/components/workspace/import-material', async () => {
  const actual = await vi.importActual<typeof import('@/components/workspace/import-material')>(
    '@/components/workspace/import-material',
  )
  return { ...actual, importFolderMaterials: vi.fn() }
})

beforeEach(() => {
  vi.resetAllMocks()
})

function setup() {
  const callbacks = {
    onUploadStart: vi.fn(),
    onUploadSuccess: vi.fn(),
    onUploadError: vi.fn(),
    onBatchImportSettled: vi.fn(),
  }
  render(<UploadCard {...callbacks} />)
  return {
    ...callbacks,
    folderInput: screen.getByLabelText('导入资料文件夹') as HTMLInputElement,
    folderButton: screen.getByRole('button', { name: /^(导入文件夹|导入中)$/ }),
  }
}

function md(name: string, text = '# 标题\n\n正文\n') {
  return new File([text], name)
}

function response(overrides: Partial<BatchImportResponse> = {}): BatchImportResponse {
  return {
    imported: [],
    failed: [],
    importedCount: 0,
    createdCount: 0,
    existingCount: 0,
    failedCount: 0,
    unitCount: 0,
    ...overrides,
  }
}

const CREATED = {
  fileName: '笔记一.md',
  relativePath: '方法与工作流/笔记一.md',
  sourcePath: null,
  documentId: 'doc-1',
  title: '笔记一',
  status: 'created' as const,
  chunkCount: 3,
  unitCount: 2,
  unitTitles: ['甲', '乙'],
  organization: { status: 'organized' as const, code: null, message: null },
}

it('offers a folder picker that is a real directory input', () => {
  const { folderInput } = setup()
  expect(folderInput).toHaveAttribute('multiple')
  // webkitdirectory is what makes the browser pick a folder, on both web and the
  // desktop webview, so no separate native dialog command is needed.
  expect(folderInput).toHaveAttribute('webkitdirectory')
  expect(folderInput).toHaveAttribute('accept', expect.stringContaining('.md'))
})

it('sends one batch for a folder and reports per-file results', async () => {
  const { folderInput, folderButton, onBatchImportSettled } = setup()
  let resolve!: (value: Awaited<ReturnType<typeof importFolderMaterials>>) => void
  vi.mocked(importFolderMaterials).mockReturnValue(
    new Promise((done) => {
      resolve = done
    }),
  )

  fireEvent.change(folderInput, {
    target: { files: [md('笔记一.md'), md('笔记二.md')] },
  })

  expect(folderButton).toHaveAttribute('data-state', 'importing')
  expect(folderButton).toBeDisabled()
  await waitFor(() => expect(vi.mocked(importFolderMaterials)).toHaveBeenCalledOnce())
  const [files] = vi.mocked(importFolderMaterials).mock.calls[0]
  expect(files.map((file) => file.name)).toEqual(['笔记一.md', '笔记二.md'])

  await act(async () => {
    resolve({
      onDemand: false,
      response: response({
        imported: [CREATED],
        failed: [
          {
            fileName: '坏文件.md',
            relativePath: null,
            sourcePath: null,
            code: 'NO_TEXT_EXTRACTED',
            message: '文档解析结果未生成任何可入库 chunk。',
          },
        ],
        importedCount: 1,
        createdCount: 1,
        failedCount: 1,
        unitCount: 2,
      }),
    })
  })

  const report = document.querySelector('[data-batch-status]') as HTMLElement
  expect(report).toHaveAttribute('data-batch-status', 'done')
  // The success stays visible next to the failure: partial success is not an error.
  expect(report).toHaveAttribute('data-batch-imported', '1')
  expect(report).toHaveAttribute('data-batch-failed', '1')
  expect(report).toHaveAttribute('data-batch-units', '2')
  expect(screen.getByText('方法与工作流/笔记一.md')).toBeInTheDocument()
  expect(report).toHaveTextContent('新建资料')
  expect(document.querySelector('[data-batch-failure-code="NO_TEXT_EXTRACTED"]')).not.toBeNull()
  expect(onBatchImportSettled).toHaveBeenCalledWith({ importedCount: 1, failedCount: 1 })
  expect(folderButton).toHaveAttribute('data-state', 'done')
  expect(folderButton).toBeEnabled()
  expect(folderInput.value).toBe('')
})

it('explains that an on-demand import produces readable material first', async () => {
  const { folderInput } = setup()
  vi.mocked(importFolderMaterials).mockResolvedValue({
    onDemand: true,
    response: response({
      imported: [{ ...CREATED, unitCount: 0, unitTitles: [], organization: { status: 'skipped', code: null, message: null } }],
      importedCount: 1,
      createdCount: 1,
    }),
  })

  fireEvent.change(folderInput, { target: { files: [md('笔记一.md')] } })

  await waitFor(() => expect(document.querySelector('[data-batch-status="done"]')).not.toBeNull())
  expect(screen.getByText(/只产生可读资料/)).toBeInTheDocument()
  expect(document.querySelector('[data-batch-item-units="0"]')).not.toBeNull()
})

it('rejects unsupported files locally instead of uploading them', async () => {
  const { folderInput, onBatchImportSettled } = setup()

  fireEvent.change(folderInput, {
    target: { files: [new File(['x'], '压缩包.zip'), new File(['y'], '旧文稿.doc')] },
  })

  await waitFor(() =>
    expect(document.querySelector('[data-batch-status="failed"]')).not.toBeNull(),
  )
  expect(importFolderMaterials).not.toHaveBeenCalled()
  expect(document.querySelectorAll('[data-batch-failure-code="CLIENT_REJECTED"]')).toHaveLength(2)
  expect(onBatchImportSettled).toHaveBeenCalledWith({ importedCount: 0, failedCount: 2 })
})

it('reports a transport failure without claiming any material landed', async () => {
  const { folderInput, onBatchImportSettled } = setup()
  vi.mocked(importFolderMaterials).mockRejectedValue(new Error('无法连接本地后端服务'))

  fireEvent.change(folderInput, { target: { files: [md('笔记一.md')] } })

  await waitFor(() =>
    expect(document.querySelector('[data-batch-status="failed"]')).not.toBeNull(),
  )
  expect(screen.getByRole('alert')).toHaveTextContent('无法连接本地后端服务')
  expect(screen.queryByText(/新建资料/)).toBeNull()
  expect(onBatchImportSettled).toHaveBeenCalledWith({ importedCount: 0, failedCount: 1 })
})

it('locks a second folder selection while the first is in flight', async () => {
  const { folderInput } = setup()
  let resolve!: (value: Awaited<ReturnType<typeof importFolderMaterials>>) => void
  vi.mocked(importFolderMaterials).mockReturnValue(
    new Promise((done) => {
      resolve = done
    }),
  )

  fireEvent.change(folderInput, { target: { files: [md('笔记一.md')] } })
  fireEvent.change(folderInput, { target: { files: [md('笔记二.md')] } })
  expect(importFolderMaterials).toHaveBeenCalledOnce()

  await act(async () => {
    resolve({ onDemand: false, response: response() })
  })
})

it('keeps the folder button keyboard operable', async () => {
  const { folderInput, folderButton } = setup()
  const picker = vi.spyOn(folderInput, 'click')

  await userEvent.tab()
  await userEvent.tab()
  expect(folderButton).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(picker).toHaveBeenCalledOnce()
})
