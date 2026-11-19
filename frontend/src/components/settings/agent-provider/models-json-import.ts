import type { AgentProviderModel, AgentProviderProtocol } from '@/lib/api-types'

/**
 * 从 pi 的 `models.json` 形状生成 Provider 草稿。
 *
 * 只读用户选中的文件内容或粘贴的文本，不去读 `~/.pi/agent/models.json` 本身：
 * 那个文件里有真实密钥，测试与页面都不该碰到。
 *
 * 结构（只认这一种，多一层少一层都算非法，避免「看起来导入成功其实全空」）：
 *
 * ```json
 * { "providers": { "<name>": { "apiKey": "…", "baseUrl": "…", "api": "openai-completions",
 *   "models": ["model-id", { "id": "model-id", "name": "…", "maxTokens": 64000 }] } } }
 * ```
 *
 * 每个 Provider 独立成败：一个非法条目不会让其他条目消失，也不会产生半成品
 * （真正写库的是后端 `POST /api/agent/providers`，它自己是原子的）。
 */

export type ImportedProviderDraft = {
  name: string
  baseUrl: string
  protocol: AgentProviderProtocol
  models: AgentProviderModel[]
  /** 只在提交瞬间使用，UI 只展示 `hasApiKey`，永远不展示值。 */
  apiKey?: string
  hasApiKey: boolean
}

export type ImportedProviderEntry =
  | { name: string; draft: ImportedProviderDraft; problem?: undefined }
  | { name: string; draft?: undefined; problem: string }

export type ModelsJsonParseResult =
  | { ok: true; entries: ImportedProviderEntry[] }
  | { ok: false; error: string }

const API_PROTOCOLS: Record<string, AgentProviderProtocol> = {
  'openai-completions': 'openai-compatible',
  'openai-compatible': 'openai-compatible',
  'openai-responses': 'openai-compatible',
  'dsh-adapter': 'dsh-adapter',
  dsh: 'dsh-adapter',
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function readBaseUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  return /^https?:\/\/\S+$/i.test(trimmed) ? trimmed : null
}

function readProtocol(value: unknown): AgentProviderProtocol | null {
  if (value === undefined || value === null || value === '') return 'openai-compatible'
  if (typeof value !== 'string') return null
  return API_PROTOCOLS[value.trim().toLowerCase()] ?? null
}

function readModels(value: unknown): AgentProviderModel[] | null {
  if (!Array.isArray(value)) return null
  const seen = new Set<string>()
  const models: AgentProviderModel[] = []
  for (const item of value) {
    const id =
      typeof item === 'string'
        ? item.trim()
        : isRecord(item) && typeof item.id === 'string'
          ? item.id.trim()
          : ''
    if (!id || seen.has(id)) continue
    seen.add(id)
    if (isRecord(item)) {
      const model: AgentProviderModel = { id }
      if (typeof item.name === 'string' && item.name.trim()) model.name = item.name.trim()
      if (typeof item.maxTokens === 'number' && Number.isFinite(item.maxTokens) && item.maxTokens > 0) {
        model.maxTokens = item.maxTokens
      }
      models.push(model)
    } else {
      models.push({ id })
    }
  }
  return models.length > 0 ? models : null
}

export function parseModelsJson(text: string): ModelsJsonParseResult {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return { ok: false, error: 'JSON 无法解析，请检查是否复制完整' }
  }
  if (!isRecord(parsed) || !isRecord(parsed.providers)) {
    return { ok: false, error: '没有找到 providers 字段（需要 pi 的 models.json 结构）' }
  }

  const entries: ImportedProviderEntry[] = []
  for (const [name, raw] of Object.entries(parsed.providers)) {
    if (!isRecord(raw)) {
      entries.push({ name, problem: '这个 Provider 不是对象' })
      continue
    }
    const baseUrl = readBaseUrl(raw.baseUrl)
    if (!baseUrl) {
      entries.push({ name, problem: '缺少合法的 baseUrl（需要 http:// 或 https://）' })
      continue
    }
    const protocol = readProtocol(raw.api)
    if (!protocol) {
      entries.push({ name, problem: `不支持的 api 协议：${String(raw.api)}` })
      continue
    }
    const models = readModels(raw.models)
    if (!models) {
      entries.push({ name, problem: '缺少可用的 models 列表' })
      continue
    }
    const apiKey = typeof raw.apiKey === 'string' && raw.apiKey.trim() ? raw.apiKey.trim() : undefined
    entries.push({
      name,
      draft: {
        name,
        baseUrl,
        protocol,
        models,
        hasApiKey: apiKey !== undefined,
        ...(apiKey ? { apiKey } : {}),
      },
    })
  }

  if (entries.length === 0) {
    return { ok: false, error: 'providers 是空的，没有可导入的内容' }
  }
  return { ok: true, entries }
}
