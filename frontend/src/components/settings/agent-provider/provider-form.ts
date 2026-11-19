import type {
  AgentProvider,
  AgentProviderAuthMode,
  AgentProviderKind,
  AgentProviderModel,
  AgentProviderProtocol,
  AgentProviderRequest,
} from '@/lib/api-types'
import { isLoopbackUrl } from './vendor-presets'

/**
 * Provider 表单的纯逻辑：解析、校验、组装请求体。
 *
 * 放在组件外面有两个理由：校验规则可以被单测直接钉住（不渲染 DOM），而且
 * 「表单值 → 请求体」只有这一份实现——编辑与新增用同一个函数，不会一个提交
 * `models: [{id}]`、另一个把旧的 `maxTokens` 丢了。
 *
 * 密钥只在 `apiKey` 一个字段里，进请求体后立即丢弃；这里没有读回已存密钥的路径。
 */

export type ProviderFormValues = {
  name: string
  kind: AgentProviderKind
  protocol: AgentProviderProtocol
  authMode: AgentProviderAuthMode
  baseUrl: string
  /** 每行一个模型 id；解析后去重保序。 */
  modelsText: string
  currentModelId: string
  /** 用户刚输入的明文值；空字符串表示「不改动已保存的凭据」。 */
  apiKey: string
  clearCredential: boolean
}

export type ProviderFormField = 'name' | 'baseUrl' | 'models' | 'currentModelId'
export type ProviderFormErrors = Partial<Record<ProviderFormField, string>>

export const PROVIDER_KIND_LABELS: Record<AgentProviderKind, string> = {
  api_key: 'API Key',
  subscription: '订阅账号',
}

export const PROVIDER_PROTOCOL_LABELS: Record<AgentProviderProtocol, string> = {
  'openai-compatible': 'OpenAI 兼容',
  'dsh-adapter': 'DSH 适配器',
}

export function emptyProviderForm(): ProviderFormValues {
  return {
    name: '',
    kind: 'api_key',
    protocol: 'openai-compatible',
    authMode: 'api_key',
    baseUrl: '',
    modelsText: '',
    currentModelId: '',
    apiKey: '',
    clearCredential: false,
  }
}

/** 编辑既有 Provider：不回填任何密钥，只标记「已配置凭据」。 */
export function formValuesFromProvider(provider: AgentProvider): ProviderFormValues {
  const inferredAuthMode: AgentProviderAuthMode =
    provider.authMode ?? (isLoopbackUrl(provider.baseUrl) ? 'local_no_key' : 'api_key')
  return {
    name: provider.name,
    kind: provider.kind,
    protocol: provider.protocol,
    authMode: inferredAuthMode,
    baseUrl: provider.baseUrl,
    modelsText: provider.models.map((model) => model.id).join('\n'),
    currentModelId: provider.currentModelId ?? '',
    apiKey: '',
    clearCredential: false,
  }
}

/** 列表项用「名称 + 域名」区分同名的不同网关/账号；地址不合法时退回原文。 */
export function providerDomain(baseUrl: string): string {
  try {
    return new URL(baseUrl).host || baseUrl
  } catch {
    return baseUrl
  }
}

/** 行分隔（逗号也认，粘贴常见），去空白、去空行、去重并保留顺序。 */
export function parseModelIds(text: string): string[] {
  const seen = new Set<string>()
  const ids: string[] = []
  for (const raw of text.split(/[\n,]/)) {
    const id = raw.trim()
    if (!id || seen.has(id)) continue
    seen.add(id)
    ids.push(id)
  }
  return ids
}

export function validateProviderForm(values: ProviderFormValues): ProviderFormErrors {
  const errors: ProviderFormErrors = {}
  if (!values.name.trim()) {
    errors.name = '请填写 Provider 名称'
  }
  const baseUrl = values.baseUrl.trim()
  if (!baseUrl) {
    errors.baseUrl = '请填写 API 地址'
  } else if (!/^https?:\/\/\S+$/i.test(baseUrl)) {
    errors.baseUrl = 'API 地址需要以 http:// 或 https:// 开头'
  }
  const ids = parseModelIds(values.modelsText)
  if (ids.length === 0) {
    errors.models = '至少填写一个模型 ID'
  }
  const current = values.currentModelId.trim()
  if (current && !ids.includes(current)) {
    errors.currentModelId = '当前模型必须在模型列表中'
  }
  return errors
}

/**
 * `existingModels` 只在编辑时传入：用户没动过的模型保留原有 `name`/`maxTokens`，
 * 不会因为表单只编辑 id 就把这些字段清空。
 */
export function toProviderRequest(
  values: ProviderFormValues,
  existingModels: AgentProviderModel[] = [],
): AgentProviderRequest {
  const ids = parseModelIds(values.modelsText)
  const known = new Map(existingModels.map((model) => [model.id, model]))
  const models = ids.map((id) => known.get(id) ?? { id })
  const current = values.currentModelId.trim()
  const apiKey = values.apiKey.trim()

  return {
    name: values.name.trim(),
    kind: values.kind,
    protocol: values.protocol,
    authMode: values.authMode,
    baseUrl: values.baseUrl.trim(),
    models,
    currentModelId: current && ids.includes(current) ? current : (ids[0] ?? null),
    // 空密钥 = 保留原凭据：省略字段，而不是提交一个空字符串。
    ...(apiKey ? { apiKey } : {}),
    ...(values.clearCredential && !apiKey ? { clearCredential: true } : {}),
  }
}
