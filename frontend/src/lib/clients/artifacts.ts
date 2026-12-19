/**
 * 教学 artifact HTTP client（契约 `DESKTOP_V1_CONTRACTS.md` §6.2 / §6.6）。
 *
 * 只有一个读接口：`GET /api/artifacts/{artifactId}`。
 *
 * 边界：
 * - 只经 `lib/transport.ts` 的 `getTransport()`（浏览器走 HTTP，桌面走 IPC），
 *   本文件不 `fetch`、不 `invoke`（gate G9 / 架构契约 §2.2）；
 * - 错误码到文案的映射留在 `lib/api-errors.ts`，这里只负责把后端的
 *   `{ detail: { code, message } }` 取出来，不另建一套错误分类；
 * - **不做** artifact 内容校验。`document` 是后端原样存回的组件树，
 *   合法性、白名单与降级由 `decodeOpenUIArtifact` / `validateOpenUIDocument`
 *   负责（§6.1）。这里若"顺便"校验一遍，就成了第二个解码器，前端会出现两套
 *   互不相同的判定。
 *
 * 由使用方直接从 `@/lib/clients/artifacts` 引入；`lib/api.ts` 是旧域模块，
 * 不是桶文件。
 */
import { createApiError, MODEL_NOT_CONFIGURED_CODE } from '@/lib/api-errors'
import { EXPLAINER_GENERATION_TIMEOUT_MS } from '@/lib/request-timeouts'
import { getTransport, type TransportResponse } from '@/lib/transport'
import type { ContentRef } from '@/lib/workspace/content-ref'
import type { OpenUISubmission } from '@/lib/workspace/openui/actions'

export type ArtifactKind = 'openui' | 'lesson' | 'interactive_html'

export interface UnitExplainerDocument {
  kind: 'interactive_html'
  complexity: 'interactive' | 'static_card'
  /**
   * 讲解依据：`material` 表示对照了绑定的学习单元（可引用原文、页码），
   * `none` 表示这条线程没有资料，讲解来自一般知识（不是来自用户资料）。
   * 由后端单一所有者写入（`interactive_explainer_service.material_scope_of`）。
   */
  materialScope?: 'material' | 'none'
  title: string
  summaryMarkdown: string
  html: string
  fallbackBlocks: Array<{ kind: string; text: string }>
  provenance: string
  /** 生成时把请求的演示形态降级为文字/步骤的稳定原因；正常渲染时为空。 */
  demoFallbackReason?: string | null
  /** 模型回应选择的受信形态（steps/mechanism/param/process/trace/relation/vector/svg）。 */
  demoShape?: string
  /** 生成时的形态契约版本。 */
  demoShapeVersion?: number
  /** 模型显性给出的可视化计划；旧工件缺失。 */
  visualization?: {
    needed: boolean
    type: string
    medium: string
    genre: string
    rationale: string
    learningIntent: string
  } | null
}

export interface UnitExplainerResponse {
  status: 'generated' | 'reused' | 'cached' | string
  complexity: 'interactive' | 'static_card'
  provenance: string
  /** 信封层的同一标记（`document.materialScope` 的投影），方便直接判读。 */
  materialScope?: 'material' | 'none'
  artifact: Omit<ArtifactView, 'document'> & {
    document: UnitExplainerDocument
  }
}

export type ArtifactRevisionSummary = {
  revision: number
  title: string
  kind: ArtifactKind
  rendererKind: string
  schemaVersion: number
  catalogVersion: number
  createdAt: string
  updatedAt: string
}

export type ArtifactRevisionList = {
  artifactId: string
  currentRevision: number
  revisions: ArtifactRevisionSummary[]
}

export interface ArtifactSubmissionResult {
  status: 'applied' | 'already_applied'
  observation: Record<string, unknown>
  activityId: string
  /**
   * 本次提交的后端反馈（判定 / 盲区 / 复习跟进）。字段是原样透传的不可信输入，
   * 由 `decodePracticeFeedback` 解码；这里不重复校验，也不建第二套判定。
   */
  feedback?: unknown
}

/**
 * 契约 §6.2 的响应形状（camelCase）。
 *
 * 字段按契约声明，但读到之前没有校验：`decodeOpenUIArtifact` 才是唯一解码器，
 * 它面对不可信输入也不抛错。
 */
export type ArtifactView = {
  artifactId: string
  kind: ArtifactKind
  title: string
  /** 由哪个渲染器解释；本切片 `kind` 与它一一对应。 */
  rendererKind: string
  /**
   * 这张卡绑定的练习题（可选）。绑定时本次作答/提示使用才能成为盲区证据；
   * 未绑定时后端只记观察与复习跟进，不伪造弱点。
   */
  practiceQuestionId?: string | null
  /**
   * 后端验证过的选项绑定（迁移 0019）：`{interactionMode, options:[{key,text}]}`，
   * 不含任何答案信息。这里原样透传（不可信输入），由 `decodePracticeChoice` 校验。
   */
  practiceChoice?: unknown
  /** artifact 外层结构版本，创建时写入，读取时原样返回。 */
  schemaVersion: number
  /** 组件目录版本，同上。 */
  catalogVersion: number
  /** 模型原文，原样保留，用于降级展示与追查。 */
  raw: string
  /** 组件树原样往返，不含任何后端"已验证"的承诺。 */
  document: unknown
  /** 真实来源；没有来源就是空数组，不伪造。 */
  sources: ContentRef[]
  /** 临时教学产物；本切片只存标记，不实现清理。 */
  ephemeral: boolean
  /** 从 1 开始。重新生成讲解会保存一个新版本。 */
  revision: number
  runId: string | null
  createdAt: string
  updatedAt: string
}

/** 领域错误：`code` 是后端冻结错误码，`status` 是 HTTP 状态。 */
export class ArtifactApiError extends Error {
  readonly code: string | null
  readonly status: number

  constructor(code: string | null, message: string, status: number) {
    super(message)
    this.name = 'ArtifactApiError'
    this.code = code
    this.status = status
  }
}

type ErrorEnvelope = {
  detail?: string | { code?: unknown; message?: unknown; reason?: unknown }
  code?: unknown
  message?: unknown
  reason?: unknown
}

export function artifactPath(artifactId: string): string {
  return `/api/artifacts/${encodeURIComponent(artifactId)}`
}

export async function getArtifact(
  artifactId: string,
  signal?: AbortSignal,
  revision?: number,
): Promise<ArtifactView> {
  const response = await getTransport().send({
    method: 'GET',
    path: artifactPath(artifactId),
    ...(revision === undefined ? {} : { query: { revision: String(revision) } }),
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseJsonResponse<ArtifactView>(response, '交互内容')
}

export async function submitArtifactAnswer(
  submission: OpenUISubmission,
  signal?: AbortSignal,
): Promise<ArtifactSubmissionResult> {
  const response = await getTransport().send({
    method: 'POST',
    path: `${artifactPath(submission.artifactId)}/submissions`,
    json: {
      revision: submission.revision,
      componentId: submission.componentId,
      answer: submission.answer,
      hintUsed: Boolean(submission.hintUsed),
      submittedAt: submission.submittedAt,
    },
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseJsonResponse<ArtifactSubmissionResult>(response, '提交')
}

export async function listArtifactRevisions(
  artifactId: string,
  signal?: AbortSignal,
): Promise<ArtifactRevisionList> {
  const response = await getTransport().send({
    method: 'GET',
    path: `${artifactPath(artifactId)}/revisions`,
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseJsonResponse<ArtifactRevisionList>(response, '修订历史')
}

export async function editArtifactRevision(
  artifactId: string,
  input: {
    expectedRevision: number
    document: unknown
    title?: string
    raw?: string
  },
  signal?: AbortSignal,
): Promise<ArtifactView> {
  const response = await getTransport().send({
    method: 'POST',
    path: `${artifactPath(artifactId)}/revisions`,
    json: {
      expectedRevision: input.expectedRevision,
      document: input.document,
      ...(input.title === undefined ? {} : { title: input.title }),
      ...(input.raw === undefined ? {} : { raw: input.raw }),
    },
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseJsonResponse<ArtifactView>(response, '保存新修订')
}

export async function restoreArtifactRevision(
  artifactId: string,
  sourceRevision: number,
  expectedRevision: number,
  signal?: AbortSignal,
): Promise<ArtifactView> {
  const response = await getTransport().send({
    method: 'POST',
    path: `${artifactPath(artifactId)}/revisions/${sourceRevision}/restore`,
    json: { expectedRevision },
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseJsonResponse<ArtifactView>(response, '恢复旧修订')
}

export async function listArtifactSubmissions(
  artifactId: string,
  revision: number,
  signal?: AbortSignal,
): Promise<unknown> {
  const response = await getTransport().send({
    method: 'GET',
    path: `${artifactPath(artifactId)}/submissions`,
    query: { revision: String(revision) },
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseJsonResponse<unknown>(response, '历史作答')
}

export async function getUnitExplanation(
  params: { learningUnitId?: string; studyThreadId?: string; checkModel?: boolean },
  signal?: AbortSignal,
): Promise<UnitExplainerResponse> {
  const query: Record<string, string> = {}
  if (params.learningUnitId) query.learningUnitId = params.learningUnitId
  if (params.studyThreadId) query.studyThreadId = params.studyThreadId
  if (params.checkModel) query.checkModel = 'true'

  const response = await getTransport().send({
    method: 'GET',
    path: '/api/artifacts/explainers',
    query,
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseJsonResponse<UnitExplainerResponse>(response, '读取章节讲解')
}

export async function generateUnitExplanation(
  input: {
    learningUnitId?: string
    studyThreadId?: string
    forceInteractive?: boolean
    regenerate?: boolean
  },
  signal?: AbortSignal,
): Promise<UnitExplainerResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: '/api/artifacts/explainers',
    json: {
      ...(input.learningUnitId ? { learningUnitId: input.learningUnitId } : {}),
      ...(input.studyThreadId ? { studyThreadId: input.studyThreadId } : {}),
      forceInteractive: Boolean(input.forceInteractive),
      regenerate: Boolean(input.regenerate),
    },
    // 这一步要跑一次模型调用（后端 120 s），不能吃传输层默认上限：前端先判死会
    // 变成「报错但后台仍在生成」（#149 R-02）。
    timeoutMs: EXPLAINER_GENERATION_TIMEOUT_MS,
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseJsonResponse<UnitExplainerResponse>(response, '生成章节讲解')
}

function readError(response: TransportResponse): Error {
  let code: string | null = null
  let message: string | undefined
  let reason: string | undefined

  try {
    const body = JSON.parse(response.text) as ErrorEnvelope | null
    const detail = body?.detail
    if (typeof detail === 'string') {
      message = detail
    } else if (detail) {
      if (typeof detail.code === 'string') code = detail.code
      if (typeof detail.message === 'string') message = detail.message
      if (typeof detail.reason === 'string') reason = detail.reason
    } else {
      if (typeof body?.code === 'string') code = body.code
      if (typeof body?.message === 'string') message = body.message
      if (typeof body?.reason === 'string') reason = body.reason
    }
  } catch {
    // 非 JSON 错误体：只带 HTTP 状态，不回显原始文本（可能含内部细节）。
  }

  // 文案映射复用既有的 `createApiError`，不在这里写第二份 code -> 文案表。
  const text = message ?? `交互内容请求失败（HTTP ${response.status}）。`
  const error = createApiError(code ?? undefined, text, reason)
  return code === MODEL_NOT_CONFIGURED_CODE
    ? error
    : new ArtifactApiError(code, error.message, response.status)
}

function parseJsonResponse<T>(response: TransportResponse, label: string): T {
  if (!response.text) {
    throw new ArtifactApiError(null, `${label}响应为空。`, response.status)
  }
  try {
    return JSON.parse(response.text) as T
  } catch {
    throw new ArtifactApiError(null, `${label}响应不是合法 JSON。`, response.status)
  }
}
