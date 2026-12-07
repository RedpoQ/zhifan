import { createOperationGate } from '@/lib/single-flight'
import {
  generateLearningUnits,
  getDocumentById,
  importDocumentsBatch,
  uploadDocument,
} from '@/lib/api'
import type { BatchImportResponse } from '@/lib/api-types'
import {
  createStudyThread,
  listStudyThreads,
  notifyStudyThreadsChanged,
} from '@/lib/clients/study-threads'
import { saveCurrentDocumentId } from '@/lib/document-session'
import { studyThreadPath } from '@/lib/routes'
import { readUnitsPolicy } from '@/lib/units-policy'

export const IMPORT_MAX_FILE_SIZE = 10 * 1024 * 1024

export const IMPORT_ALLOWED_EXTENSIONS = [
  '.pdf',
  '.md',
  '.markdown',
  '.pptx',
  '.docx',
] as const

export const IMPORT_ACCEPT_ATTRIBUTE =
  'application/pdf,.pdf,.md,.markdown,application/vnd.openxmlformats-officedocument.presentationml.presentation,.pptx,application/vnd.openxmlformats-officedocument.wordprocessingml.document,.docx'

export type FileValidationResult =
  | { allowed: true }
  | { allowed: false; message: string }

/**
 * 统一文件格式与大小校验（与后端 `documents.py` 及 `UploadCard.tsx` 对齐）：
 * 支持 `.pdf` / `.md` / `.markdown` / `.pptx` / `.docx`，上限 10MB，不支持 `.txt` / `.ppt` / `.doc`。
 */
export function validateImportFile(file: File): FileValidationResult {
  const name = file.name.toLowerCase()

  if (name.endsWith('.ppt')) {
    return { allowed: false, message: '暂不支持旧版 .ppt 格式，请转换为 .pptx 后上传' }
  }
  if (name.endsWith('.doc')) {
    return { allowed: false, message: '暂不支持 .doc，请转换为 .docx 后上传' }
  }

  const ext = IMPORT_ALLOWED_EXTENSIONS.find((e) => name.endsWith(e))
  if (!ext) {
    return { allowed: false, message: '支持的格式：PDF / Markdown / PPTX / DOCX' }
  }

  if (file.size > IMPORT_MAX_FILE_SIZE) {
    return { allowed: false, message: '文件过大，当前最大支持 10MB' }
  }

  return { allowed: true }
}

const PROCESSING_POLL_INTERVAL_MS = 2000
const PROCESSING_POLL_MAX_ATTEMPTS = 15

function delay(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    function onAbort() {
      window.clearTimeout(timer)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

async function waitForDocumentReady(documentId: string, signal?: AbortSignal): Promise<void> {
  for (let attempt = 0; attempt < PROCESSING_POLL_MAX_ATTEMPTS; attempt += 1) {
    await delay(PROCESSING_POLL_INTERVAL_MS, signal)
    const detail = await getDocumentById(documentId)
    if (detail.status === 'ready') return
    if (detail.status === 'failed') {
      throw new Error('后端报告解析失败，请检查文件后重新上传。')
    }
    if (detail.status !== 'processing') {
      throw new Error('后端未返回可识别的解析状态，请前往资料库确认。')
    }
  }
  throw new Error('资料仍在解析中，已停止自动等待，请稍后前往资料库继续。')
}

export type WorkbenchEntryTarget = {
  path: string
  threadId: string | null
  learningUnitId: string | null
}

/**
 * 资料解析就绪后进入下一步：教学组织打开时只落到学习地图（资料已可读，教学组织是
 * 显式动作）；关闭时保留旧行为——直达第 1 个学习单元的工作台。
 *
 * 「导入只产生可读资料」在这里落地：不预生成教学单元，也不创建学习线程（Issue #287
 * P1）。开关的关闭态只作为回退保留，不是第二条产品路径。
 */
const importOperations = createOperationGate()

export function enterFirstUnitWorkbench(
  documentId: string,
  options?: { reuseExistingThread?: boolean },
): Promise<WorkbenchEntryTarget> {
  const intent = JSON.stringify([documentId, options?.reuseExistingThread === true])
  return importOperations.run('import-workbench', intent, async () => {
    const target = await openImportedWorkbench(documentId, options?.reuseExistingThread === true)
    importOperations.retire('import-workbench', intent)
    return target
  })
}

async function openImportedWorkbench(
  documentId: string,
  reuseExistingThread: boolean,
): Promise<WorkbenchEntryTarget> {
  const policy = await readUnitsPolicy()
  if (policy.onDemand) {
    saveCurrentDocumentId(documentId)
    notifyStudyThreadsChanged()
    return {
      path: `/analysis/${encodeURIComponent(documentId)}`,
      threadId: null,
      learningUnitId: null,
    }
  }

  const generated = await generateLearningUnits(documentId)
  const firstUnit =
    generated.units.find((unit) => unit.status !== 'hidden' && unit.status !== 'merged') ??
    generated.units[0]

  if (!firstUnit) {
    saveCurrentDocumentId(documentId)
    notifyStudyThreadsChanged()
    return {
      path: `/analysis/${encodeURIComponent(documentId)}`,
      threadId: null,
      learningUnitId: null,
    }
  }

  if (reuseExistingThread) {
    const existingList = await listStudyThreads({ limit: 40 }).catch(() => null)
    const existing = existingList?.threads.find(
      (thread) => thread.sourceRef?.learningUnitId === firstUnit.id,
    )
    if (existing) {
      saveCurrentDocumentId(documentId)
      notifyStudyThreadsChanged()
      return {
        path: studyThreadPath(existing.id),
        threadId: existing.id,
        learningUnitId: firstUnit.id,
      }
    }
  }

  const input = {
    title: firstUnit.title,
    problemStatement: firstUnit.summary || firstUnit.title,
    sourceRef: { documentId, learningUnitId: firstUnit.id },
  }
  const intent = JSON.stringify(input)
  const created = await importOperations.run('import-unit', intent, (idempotencyKey) =>
    createStudyThread({ ...input, idempotencyKey }),
  )
  importOperations.retire('import-unit', intent)

  saveCurrentDocumentId(documentId)
  notifyStudyThreadsChanged()

  return {
    path: studyThreadPath(created.bundle.thread.id),
    threadId: created.bundle.thread.id,
    learningUnitId: firstUnit.id,
  }
}

export type ImportPhase = 'uploading' | 'processing' | 'preparing'

/**
 * 校验文件 → 上传 →（若仍在解析则轮询至 ready）→ 进入下一步。
 *
 * 「下一步」由教学组织开关决定：按需组织时进入学习地图（资料已可读、没有单元也
 * 没有线程），关闭时保留旧行为准备第 1 个学习单元并进入工作台。
 */
export async function importMaterialToWorkbench(
  file: File,
  options?: {
    onPhase?: (phase: ImportPhase) => void
    signal?: AbortSignal
  },
): Promise<WorkbenchEntryTarget> {
  const check = validateImportFile(file)
  if (!check.allowed) {
    throw new Error(check.message)
  }

  options?.onPhase?.('uploading')
  const uploaded = await uploadDocument(file)
  if (!uploaded.documentId) {
    throw new Error('上传成功但未返回资料 ID')
  }

  if (uploaded.status === 'processing') {
    options?.onPhase?.('processing')
    await waitForDocumentReady(uploaded.documentId, options?.signal)
  } else if (uploaded.status !== 'ready') {
    throw new Error(uploaded.errorMessage || '资料解析未就绪，请前往资料库确认。')
  }

  options?.onPhase?.('preparing')
  return enterFirstUnitWorkbench(uploaded.documentId)
}


export type FolderImportOutcome = {
  response: BatchImportResponse
  /**
   * The switch this request was decided under. `true` means this import only
   * produced readable material and organizing chapters is still the reader's
   * explicit action (#287 P4), so a zero unit count is the honest answer.
   */
  onDemand: boolean
}

function folderRelativePath(file: File): string | null {
  if (!('webkitRelativePath' in file)) return null
  const value: unknown = file.webkitRelativePath
  return typeof value === 'string' && value.length > 0 ? value : null
}

/**
 * 把一个目录（或多选）里的文件一次性交给批量入口。
 *
 * 一份文件 = 一份资料由后端决定，单元由教学组织的所有者决定；这里只把
 * 目录选择的结果转成请求，并按开关说明「本次有没有组织章节」。部分失败
 * 不抛异常：响应里 `imported` 与 `failed` 都是要展示的事实。
 */
export async function importFolderMaterials(
  files: File[],
  options?: { onProgress?: (prepared: number, total: number) => void },
): Promise<FolderImportOutcome> {
  const policy = await readUnitsPolicy()
  const response = await importDocumentsBatch(
    files.map((file) => ({
      fileName: file.name,
      relativePath: folderRelativePath(file),
      file,
    })),
    { organizeUnits: !policy.onDemand, onProgress: options?.onProgress },
  )
  return { response, onDemand: policy.onDemand }
}
