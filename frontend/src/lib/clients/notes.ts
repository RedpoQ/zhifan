/**
 * 笔记 HTTP client（正文、组织、搜索）。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2）：页面与组件不直接 `fetch`/`invoke`，
 * 只经 `lib/transport.ts` 的 `getTransport()` 发请求。本文件是 notes 领域的 client，
 * 不改 `lib/api.ts`（W0 持有）——集成时由 W0 决定是否在 facade 上转出。
 *
 * 契约（DESKTOP_V1_CONTRACTS §1.3，plan §5.4）：
 * - 写入正文必须带 `idempotencyKey`：重放同一请求得到 `already_applied`，不会新增
 *   revision；`expectedRevision` 不匹配时后端返回 409 `REVISION_CONFLICT`，这里把它
 *   转成带 `code` 与 `details.currentRevision` 的错误，**不**自动重试、不静默覆盖；
 * - 组织操作（移动文件夹、标签、目标关联）是集合语义，不需要幂等键：重复执行是同一
 *   状态，也不会改动正文与 revision；
 * - 搜索区分「空查询（422）」「无结果（200 + total=0）」「请求失败（错误）」，
 *   `mode` 说明答案来自 FTS 还是短查询的子串匹配。
 */
import { getTransport, type TransportRequest, type TransportResponse } from '@/lib/transport'
import type { ExternalReportRecord } from '@/lib/clients/goals'

/** 笔记上的标签引用（只读投影，不含标签的笔记计数）。 */
export type NoteTagRef = { id: string; name: string }

/** 笔记关联的外部学习来源引用（只返回引用与状态，不复制原文）。 */
export type NoteExternalSourceStatus = 'available' | 'missing'
export type NoteExternalSource = {
  recordId: string
  status: NoteExternalSourceStatus
}

export type NoteExternalSourceWriteResult = {
  recordId: string
  status: 'applied' | 'already_applied'
}

/**
 * 「这一条笔记的原文在哪」的派生状态（#1186）。
 *
 * 只有 `ready` 能回跳；其余都是「锚点还在，但那个位置读不到了」，各自给出原因，
 * 不用当前版本顶替。判定归后端（`note_source_anchor`），这里只带类型。
 */
export type NoteSourceAnchorStatus =
  | 'ready'
  | 'stale-revision'
  | 'missing'
  | 'unlocatable'
  | 'block-missing'
  | 'quote-mismatch'

/** 摘录时冻结的阅读位置；资料名与单元名是摘录当时的标签。 */
export type NoteSourceAnchor = {
  documentId: string
  learningUnitId: string
  contentRevisionId: string
  blockId: string
  charStart: number
  charEnd: number
  quote: string
  chunkIds: string[]
  pageNumber: number | null
  section: string | null
  documentTitle: string
  unitTitle: string
  createdAt: string
  status: NoteSourceAnchorStatus
  reason: string | null
}

export type NoteStudyThreadRef = {
  id: string
  title: string
}

export type NoteRecord = {
  id: string
  title: string
  bodyMarkdown: string
  /** 整数 revision；每次保存 +1，历史版本不被改写。 */
  revision: number
  createdAt: string
  updatedAt: string
  deletedAt: string | null
  /** `null` 表示“未整理”；不存在名为“未整理”的文件夹。 */
  folderId: string | null
  tags?: NoteTagRef[]
  goalIds?: string[]
  externalSources?: NoteExternalSource[]
  /** 摘录自资料的笔记才有；普通笔记为 `null`（读接口总是给出这个键）。 */
  sourceAnchor?: NoteSourceAnchor | null
  /** 绑定为学习线程「坑点笔记」的来源线程；独立笔记为 `null`。 */
  studyThread?: NoteStudyThreadRef | null
}

/** `WriteResult` 的笔记切片（actionId 属 W1 的 action log，尚未提供）。 */
export type NoteWriteResult = {
  status: 'applied' | 'already_applied'
  resourceIds: string[]
  revisions: Record<string, number>
  note: NoteRecord
}

export type NoteListResult = {
  items: NoteRecord[]
  total: number
  limit: number
  offset: number
}

export type NoteFolder = {
  id: string
  name: string
  parentId: string | null
  createdAt: string
  updatedAt: string
  deletedAt: string | null
  noteCount: number
}

export type NoteFolderList = {
  items: NoteFolder[]
  /** “未整理”（`folderId IS NULL`）的笔记数，由后端算出，不在前端重复定义。 */
  unfiledCount: number
}

export type NoteTag = {
  id: string
  name: string
  createdAt: string
  noteCount: number
}

export type NoteTagList = { items: NoteTag[] }

export type NoteSearchHit = {
  id: string
  revision: number
  title: string
  excerpt: string
  folderId: string | null
  updatedAt: string
}

export type NoteSearchMode = 'fts' | 'substring'

export type NoteSearchResult = {
  items: NoteSearchHit[]
  total: number
  limit: number
  offset: number
  /** `substring` 表示查询短于 FTS 的三字符门槛，走了显式的子串路径。 */
  mode: NoteSearchMode
}

/** 一条出链的状态。`deleted` 是**派生**状态：行里只记录解析结果，删除由读取时判断。 */
export type NoteLinkStatus = 'resolved' | 'unresolved' | 'ambiguous' | 'deleted'

export type NoteLinkCandidate = { id: string; title: string }

export type NoteLink = {
  /** 正文里写下的 `[[label]]`，保留原样用于显示。 */
  label: string
  status: NoteLinkStatus
  /** 稳定目标 id；未解析与重名时为 `null`（不会静默选第一条）。 */
  targetNoteId: string | null
  targetTitle: string | null
  targetRevision: number | null
  /** 产生这条链接的 revision。 */
  sourceRevision: number
  /** 重名时的候选；其余情况为空数组。 */
  candidates: NoteLinkCandidate[]
  hint: string
}

export type NoteLinkList = { items: NoteLink[]; total: number; revision: number }

export type NoteBacklink = {
  sourceNoteId: string
  sourceTitle: string
  sourceRevision: number
  label: string
  updatedAt: string
}

export type NoteBacklinkList = { items: NoteBacklink[]; total: number }

export type NoteLinkCandidates = {
  label: string
  candidates: { id: string; title: string; updatedAt: string }[]
  count: number
}

export type DeleteNoteFolderResult = {
  status: 'applied'
  folder: NoteFolder
  movedNoteCount: number
}

export type DeleteNoteTagResult = {
  status: 'applied'
  tagId: string
  detachedNoteCount: number
}

export type NoteErrorDetails = {
  noteId?: string
  folderId?: string
  tagId?: string
  goalId?: string
  childFolderIds?: string[]
  currentRevision?: number
  revision?: number
}

/** 领域错误：`code` 是后端冻结错误码，`status` 是 HTTP 状态。 */
export class NotesApiError extends Error {
  readonly code: string | undefined
  readonly status: number
  readonly details: NoteErrorDetails | undefined

  constructor(
    code: string | undefined,
    message: string,
    status: number,
    details?: NoteErrorDetails,
  ) {
    super(message)
    this.name = 'NotesApiError'
    this.code = code
    this.status = status
    this.details = details
  }
}

export type ListNotesParams = {
  includeDeleted?: boolean
  limit?: number
  offset?: number
  /** 只看这个文件夹。 */
  folderId?: string
  /** 只看“未整理”（`folderId IS NULL`）；与 `folderId` 互斥。 */
  unfiled?: boolean
}

export type CreateNoteInput = {
  title: string
  bodyMarkdown?: string
  /** 可选：重试同一次创建时复用同一个 key；带 externalRecordId 时必传。 */
  idempotencyKey?: string
  /** 可选：由调用方指定稳定 id（例如从 Agent 产物创建时）。 */
  noteId?: string
  /** 可选：在同一事务内原子关联的外部学习记录 ID。 */
  externalRecordId?: string | null
}

export type UpdateNoteInput = {
  expectedRevision: number
  idempotencyKey: string
  title?: string
  bodyMarkdown?: string
  /** 可选：在同一事务内追加关联的外部学习记录 ID。 */
  externalRecordId?: string | null
}

/**
 * 「把这一段原文摘录成笔记」的请求（#1186）。
 *
 * `selection` 只带定位字段：服务端用既有的选段核对把文本与修订重验一遍，客户端
 * 说什么不算。`bodyMarkdown` 省略时正文就是选中的原文；标题由笔记域派生。
 */
export type CreateNoteExcerptInput = {
  idempotencyKey: string
  selection: {
    documentId: string
    learningUnitId: string
    contentRevisionId: string
    blockId: string
    charStart: number
    charEnd: number
    quote: string
  }
  bodyMarkdown?: string
}

/**
 * 「保存为笔记」单条命令的请求体（#1184）。
 *
 * 后端在同一个事务内写外部学习记录、写用户确认的笔记并建立来源关联；
 * 同一个 `idempotencyKey` 重放返回同一组事实，任一步失败整体回滚。
 */
export type SaveNoteWithExternalRecordInput = {
  rawText: string
  idempotencyKey: string
  title: string
  /** 可选：不传时后端用 rawText 作为笔记初始正文（原样保留换行与首尾空白）。 */
  bodyMarkdown?: string
  /** 可选来源名称；留空即「未知」，不推断。 */
  platform?: string | null
  /** 可选原文链接；留空即「未知」，不推断。 */
  sourceUrl?: string | null
}

/** 单条命令的结果：一条外部学习记录 + 一条已关联的笔记。 */
export type SaveNoteWithExternalRecordResult = {
  status: 'applied' | 'already_applied'
  record: ExternalReportRecord
  note: NoteRecord
}

type ErrorEnvelope = {
  detail?: string | { code?: string; message?: string; details?: NoteErrorDetails }
  code?: string
  message?: string
}

const BASE = '/api/notes'

function isSuccess(status: number): boolean {
  return status >= 200 && status < 300
}

function readError(response: TransportResponse): NotesApiError {
  let code: string | undefined
  let message: string | undefined
  let details: NoteErrorDetails | undefined
  try {
    const body = JSON.parse(response.text) as ErrorEnvelope | null
    const detail = body?.detail
    if (typeof detail === 'string') {
      message = detail
    } else if (detail) {
      code = detail.code
      message = detail.message
      details = detail.details
    } else {
      code = body?.code
      message = body?.message
    }
  } catch {
    // 非 JSON 错误体：保底文案只带 HTTP 状态，不回显原始文本。
  }
  return new NotesApiError(
    code,
    message ?? `笔记请求失败（HTTP ${response.status}）。`,
    response.status,
    details,
  )
}

async function request<T>(req: TransportRequest): Promise<T> {
  const response = await getTransport().send(req)
  if (!isSuccess(response.status)) {
    throw readError(response)
  }
  return JSON.parse(response.text) as T
}

function toQuery(params: Record<string, string | number | boolean | undefined>): Record<string, string> {
  const query: Record<string, string> = {}
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query[key] = String(value)
  }
  return query
}

function notePath(noteId: string): string {
  return `${BASE}/${encodeURIComponent(noteId)}`
}

// ---------------------------------------------------------------------------
// Notes
// ---------------------------------------------------------------------------

export async function listNotes(params: ListNotesParams = {}): Promise<NoteListResult> {
  return request<NoteListResult>({
    method: 'GET',
    path: BASE,
    query: toQuery({
      includeDeleted: params.includeDeleted,
      limit: params.limit,
      offset: params.offset,
      folderId: params.folderId,
      unfiled: params.unfiled,
    }),
  })
}

export async function getNote(
  noteId: string,
  params: { includeDeleted?: boolean } = {},
): Promise<NoteRecord> {
  return request<NoteRecord>({
    method: 'GET',
    path: notePath(noteId),
    query: toQuery({ includeDeleted: params.includeDeleted }),
  })
}

export async function createNote(input: CreateNoteInput): Promise<NoteWriteResult> {
  return request<NoteWriteResult>({
    method: 'POST',
    path: BASE,
    json: {
      title: input.title,
      bodyMarkdown: input.bodyMarkdown ?? '',
      ...(input.idempotencyKey !== undefined ? { idempotencyKey: input.idempotencyKey } : {}),
      ...(input.noteId !== undefined ? { noteId: input.noteId } : {}),
      ...(input.externalRecordId !== undefined ? { externalRecordId: input.externalRecordId } : {}),
    },
  })
}

/** 「摘录到笔记」：一段已核对的原文变成一条带来源锚点的笔记（#1186）。 */
export async function createNoteExcerpt(
  input: CreateNoteExcerptInput,
): Promise<NoteWriteResult> {
  return request<NoteWriteResult>({
    method: 'POST',
    path: `${BASE}/from-selection`,
    json: {
      idempotencyKey: input.idempotencyKey,
      selection: input.selection,
      ...(input.bodyMarkdown !== undefined ? { bodyMarkdown: input.bodyMarkdown } : {}),
    },
  })
}

/** 「保存为笔记」：一条命令同时写原文记录、写笔记并关联（#1184）。 */
export async function saveNoteWithExternalRecord(
  input: SaveNoteWithExternalRecordInput,
): Promise<SaveNoteWithExternalRecordResult> {
  return request<SaveNoteWithExternalRecordResult>({
    method: 'POST',
    path: `${BASE}/with-external-record`,
    json: {
      rawText: input.rawText,
      idempotencyKey: input.idempotencyKey,
      title: input.title,
      ...(input.bodyMarkdown !== undefined ? { bodyMarkdown: input.bodyMarkdown } : {}),
      ...(input.platform !== undefined ? { platform: input.platform } : {}),
      ...(input.sourceUrl !== undefined ? { sourceUrl: input.sourceUrl } : {}),
    },
  })
}

export async function updateNote(
  noteId: string,
  input: UpdateNoteInput,
): Promise<NoteWriteResult> {
  return request<NoteWriteResult>({
    method: 'PUT',
    path: notePath(noteId),
    json: {
      expectedRevision: input.expectedRevision,
      idempotencyKey: input.idempotencyKey,
      ...(input.title !== undefined ? { title: input.title } : {}),
      ...(input.bodyMarkdown !== undefined ? { bodyMarkdown: input.bodyMarkdown } : {}),
      ...(input.externalRecordId !== undefined ? { externalRecordId: input.externalRecordId } : {}),
    },
  })
}

export async function attachNoteExternalSource(
  noteId: string,
  recordId: string,
  expectedRevision: number,
): Promise<NoteExternalSourceWriteResult> {
  return request<NoteExternalSourceWriteResult>({
    method: 'PUT',
    path: `${notePath(noteId)}/external-sources/${encodeURIComponent(recordId)}`,
    json: { expectedRevision },
  })
}

export async function detachNoteExternalSource(
  noteId: string,
  recordId: string,
  expectedRevision: number,
): Promise<NoteExternalSourceWriteResult> {
  return request<NoteExternalSourceWriteResult>({
    method: 'DELETE',
    path: `${notePath(noteId)}/external-sources/${encodeURIComponent(recordId)}`,
    query: toQuery({ expectedRevision }),
  })
}

export async function deleteNote(
  noteId: string,
  params: { expectedRevision?: number } = {},
): Promise<NoteWriteResult> {
  return request<NoteWriteResult>({
    method: 'DELETE',
    path: notePath(noteId),
    query: toQuery({ expectedRevision: params.expectedRevision }),
  })
}

// ---------------------------------------------------------------------------
// Folders
// ---------------------------------------------------------------------------

export async function listNoteFolders(): Promise<NoteFolderList> {
  return request<NoteFolderList>({ method: 'GET', path: `${BASE}/folders` })
}

export async function createNoteFolder(input: {
  name: string
  parentId?: string | null
  folderId?: string
}): Promise<NoteFolder> {
  return request<NoteFolder>({
    method: 'POST',
    path: `${BASE}/folders`,
    json: {
      name: input.name,
      ...(input.parentId !== undefined ? { parentId: input.parentId } : {}),
      ...(input.folderId !== undefined ? { folderId: input.folderId } : {}),
    },
  })
}

export async function renameNoteFolder(folderId: string, name: string): Promise<NoteFolder> {
  return request<NoteFolder>({
    method: 'PUT',
    path: `${BASE}/folders/${encodeURIComponent(folderId)}`,
    json: { name },
  })
}

export async function deleteNoteFolder(folderId: string): Promise<DeleteNoteFolderResult> {
  return request<DeleteNoteFolderResult>({
    method: 'DELETE',
    path: `${BASE}/folders/${encodeURIComponent(folderId)}`,
  })
}

/**
 * 把笔记放进文件夹；`folderId = null` 是显式的“移到未整理”。
 * 这不是正文写入：不改 revision，也不需要 `expectedRevision`。
 */
export async function moveNoteToFolder(
  noteId: string,
  folderId: string | null,
): Promise<NoteRecord> {
  return request<NoteRecord>({
    method: 'PUT',
    path: `${notePath(noteId)}/folder`,
    json: { folderId },
  })
}

// ---------------------------------------------------------------------------
// Tags
// ---------------------------------------------------------------------------

export async function listNoteTags(): Promise<NoteTagList> {
  return request<NoteTagList>({ method: 'GET', path: `${BASE}/tags` })
}

export async function createNoteTag(name: string, tagId?: string): Promise<NoteTag> {
  return request<NoteTag>({
    method: 'POST',
    path: `${BASE}/tags`,
    json: { name, ...(tagId !== undefined ? { tagId } : {}) },
  })
}

export async function deleteNoteTag(tagId: string): Promise<DeleteNoteTagResult> {
  return request<DeleteNoteTagResult>({
    method: 'DELETE',
    path: `${BASE}/tags/${encodeURIComponent(tagId)}`,
  })
}

/** 覆盖式设置标签集合；同样的集合重复提交是同一状态。 */
export async function setNoteTags(noteId: string, tagIds: string[]): Promise<NoteRecord> {
  return request<NoteRecord>({
    method: 'PUT',
    path: `${notePath(noteId)}/tags`,
    json: { tagIds },
  })
}

// ---------------------------------------------------------------------------
// Goal links
// ---------------------------------------------------------------------------

/** 覆盖式设置目标关联；多个目标共享同一份正文（A16）。 */
export async function setNoteGoals(noteId: string, goalIds: string[]): Promise<NoteRecord> {
  return request<NoteRecord>({
    method: 'PUT',
    path: `${notePath(noteId)}/goals`,
    json: { goalIds },
  })
}

// ---------------------------------------------------------------------------
// Links
// ---------------------------------------------------------------------------

/** 出链：正文里的 `[[label]]` 按保存时的解析结果显示状态与提示。 */
export async function listNoteLinks(noteId: string): Promise<NoteLinkList> {
  return request<NoteLinkList>({
    method: 'GET',
    path: `${notePath(noteId)}/links`,
  })
}

/** 反链：当前修订里链接到这篇笔记的来源。 */
export async function listNoteBacklinks(noteId: string): Promise<NoteBacklinkList> {
  return request<NoteBacklinkList>({
    method: 'GET',
    path: `${notePath(noteId)}/backlinks`,
  })
}

/**
 * 重名消歧候选：返回**全部**同名笔记，而不是“最合适的一条”。
 * 由用户显式选择，避免静默连接到错的笔记（A17）。
 */
export async function getNoteLinkCandidates(label: string): Promise<NoteLinkCandidates> {
  return request<NoteLinkCandidates>({
    method: 'GET',
    path: `${BASE}/link-candidates`,
    query: toQuery({ label }),
  })
}

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

export async function searchNotes(input: {
  query: string
  limit?: number
  offset?: number
}): Promise<NoteSearchResult> {
  return request<NoteSearchResult>({
    method: 'GET',
    path: `${BASE}/search`,
    query: toQuery({ q: input.query, limit: input.limit, offset: input.offset }),
  })
}

/**
 * 幂等键：一次用户可见的保存动作对应一个 key。超时重试应复用同一个 key，
 * 而不是换一个（换 key 重试会追加第二个 revision）。
 */
export function createIdempotencyKey(): string {
  const cryptoApi = globalThis.crypto
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    return `note-save-${cryptoApi.randomUUID()}`
  }
  return `note-save-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export function isRevisionConflict(error: unknown): error is NotesApiError {
  return error instanceof NotesApiError && error.code === 'REVISION_CONFLICT'
}
