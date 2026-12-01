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
 * 服务商表单的纯逻辑：解析、校验、组装请求体。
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

export type ProviderFormField = 'name' | 'baseUrl' | 'models'
export type ProviderFormErrors = Partial<Record<ProviderFormField, string>>

export const PROVIDER_KIND_LABELS: Record<AgentProviderKind, string> = {
  api_key: '按量密钥',
  subscription: '订阅账号',
}

export const PROVIDER_PROTOCOL_LABELS: Record<AgentProviderProtocol, string> = {
  'openai-compatible': 'OpenAI 兼容接口',
  'dsh-adapter': '内置适配接口',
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

/** 编辑既有服务商：不回填任何密钥。 */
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
    errors.name = '请填写服务商名称'
  }
  const baseUrl = values.baseUrl.trim()
  if (!baseUrl) {
    errors.baseUrl = '请填写服务地址'
  } else if (!/^https?:\/\/\S+$/i.test(baseUrl)) {
    errors.baseUrl = '服务地址需要以 http:// 或 https:// 开头'
  }
  const ids = parseModelIds(values.modelsText)
  if (ids.length === 0) {
    errors.models = '请至少添加一个模型'
  }
  return errors
}

/** 被自动改选的默认模型：旧 id 与新 id，用来告诉用户「从 X 改为 Y」。 */
export type DefaultModelAdjustment = { readonly from: string; readonly to: string }

/**
 * 默认模型被从「模型清单」里删掉时，保存不拦人，而是改选清单里的第一个
 * （2026-11-29 裁决，#212）。
 *
 * 返回的就是保存后会生效的表单值：界面读数、提示文案与提交体都用这一份结果，
 * 不再各自复制「取第一个」的兜底规则。清单为空时不改选——那种情况由
 * `errors.models` 拦下，没有可选的第一个。
 */
export function settleDefaultModel(
  values: ProviderFormValues,
  savedDefault?: string,
): {
  values: ProviderFormValues
  adjustment: DefaultModelAdjustment | null
} {
  const ids = parseModelIds(values.modelsText)
  const current = values.currentModelId.trim()
  const next = ids.includes(current) ? current : (ids[0] ?? '')
  const baseline = (savedDefault ?? current).trim()
  const adjustedFromBaseline =
    baseline !== '' && !ids.includes(baseline) && next !== '' && next !== baseline
  return {
    values: next === values.currentModelId ? values : { ...values, currentModelId: next },
    adjustment: adjustedFromBaseline ? { from: baseline, to: next } : null,
  }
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
