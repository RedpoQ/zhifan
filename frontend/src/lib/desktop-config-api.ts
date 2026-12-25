/**
 * Desktop configuration API client.
 * These endpoints are only available when running in Tauri desktop mode.
 * Business traffic goes through the shared Transport, so desktop builds use IPC
 * without binding an HTTP port.
 */

import { notifyModelConfigChanged } from './model-config-events'
import { getTransport } from './transport'

/**
 * Legacy built-in provider catalog ids. Since the provider unification this is
 * only the *write/catalog* enum (`ProviderInfo.id`, `ConnectionTestResult`,
 * `LLMProviderConfig.provider`); the projected read surface below reports the
 * user-chosen provider id as a plain string, exactly like the backend's
 * `MaskedLLMProviderConfig.provider` / `ConfigStatus.provider` (which were
 * widened by the projection commit). Do not narrow those back to this union.
 */
export type ProviderId = 'deepseek' | 'mimo'
export type ConfigState = 'unconfigured' | 'configured' | 'connected' | 'failed'

export interface LLMProviderConfig {
  provider: ProviderId
  // Omitted/blank retains only at the same provider + URL; null explicitly clears.
  api_key?: string | null
  base_url: string
  model: string
  enabled: boolean
  last_test_success?: boolean | null
  last_test_message?: string | null
}

export interface DesktopConfig {
  llm: {
    /** Projected from the selected Agent provider: any user-chosen id. */
    provider: string
    base_url: string
    model: string
    enabled: boolean
    has_api_key: boolean
    masked_api_key?: string | null
    last_test_success?: boolean | null
    last_test_message?: string | null
  }
  backend_port: number
}

export interface DesktopConfigUpdateRequest {
  llm: LLMProviderConfig
  backend_port: number
}

export interface ConfigStatus {
  configured: boolean
  /** Projected provider id (user-chosen, not limited to the built-in catalog). */
  provider: string | null
  has_api_key: boolean
  base_url: string | null
  model: string | null
  llm_enabled: boolean
  state: ConfigState
  last_test_message: string | null
}

export interface ConnectionTestResult {
  success: boolean
  // Remote success validates the current config only when completion was applied.
  applied: boolean
  message: string
  provider: ProviderId | null
  model: string | null
}

export interface ProviderInfo {
  id: ProviderId
  name: string
  default_base_url: string
  default_model: string
  models: string[]
  models_source: 'builtin'
  api_format: 'openai-compatible'
  auth_header: 'Authorization: Bearer'
  supports_remote_models: boolean
}

export interface ModelFetchResult {
  provider: ProviderId
  models: string[]
  source: 'remote' | 'builtin'
  success: boolean
  message: string
}

type RequestOptions = {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
  query?: Record<string, string>
  json?: unknown
  timeoutMs?: number
}

async function requestJson<T>(
  path: string,
  failureMessage: string,
  options: RequestOptions = {},
): Promise<T> {
  const response = await getTransport().send({
    method: options.method ?? 'GET',
    path,
    ...(options.query ? { query: options.query } : {}),
    ...(options.json !== undefined ? { json: options.json } : {}),
    timeoutMs: options.timeoutMs ?? 3000,
  })

  if (response.status < 200 || response.status >= 300) {
    throw new Error(failureMessage)
  }
  return JSON.parse(response.text) as T
}

export function getDesktopConfig(): Promise<DesktopConfig> {
  return requestJson<DesktopConfig>('/api/desktop/config', '获取配置失败')
}

export async function updateDesktopConfig(
  config: DesktopConfigUpdateRequest,
): Promise<DesktopConfig> {
  const result = await requestJson<DesktopConfig>('/api/desktop/config', '保存配置失败', {
    method: 'PUT',
    json: config,
  })
  notifyModelConfigChanged()
  return result
}

export function getConfigStatus(): Promise<ConfigStatus> {
  return requestJson<ConfigStatus>('/api/desktop/config/status', '获取配置状态失败')
}

export async function updateLLMConfig(params: {
  provider?: string
  api_key?: string
  base_url?: string
  model?: string
  enabled?: boolean
}): Promise<DesktopConfig> {
  const query: Record<string, string> = {}
  if (params.provider !== undefined) query.provider = params.provider
  if (params.api_key !== undefined) query.api_key = params.api_key
  if (params.base_url !== undefined) query.base_url = params.base_url
  if (params.model !== undefined) query.model = params.model
  if (params.enabled !== undefined) query.enabled = String(params.enabled)

  const result = await requestJson<DesktopConfig>('/api/desktop/config/llm', '更新配置失败', {
    method: 'PUT',
    query,
  })
  notifyModelConfigChanged()
  return result
}

export function listProviders(): Promise<ProviderInfo[]> {
  return requestJson<ProviderInfo[]>('/api/desktop/providers', '获取提供商列表失败')
}

export function fetchProviderModels(config: LLMProviderConfig): Promise<ModelFetchResult> {
  return requestJson<ModelFetchResult>('/api/desktop/models/fetch', '获取模型列表失败', {
    method: 'POST',
    json: config,
  })
}

export function testConnection(
  config?: LLMProviderConfig,
): Promise<ConnectionTestResult> {
  return requestJson<ConnectionTestResult>('/api/desktop/config/test-connection', '测试连接失败', {
    method: 'POST',
    ...(config ? { json: config } : {}),
    timeoutMs: 8000,
  })
}
