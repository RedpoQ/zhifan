/**
 * Desktop configuration API client.
 * These endpoints are only available when running in Tauri desktop mode.
 */

const isTauri = typeof window !== 'undefined' && '__TAURI__' in window
const API_BASE = 'http://127.0.0.1:8010/api/desktop'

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
    provider: ProviderId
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
  provider: ProviderId | null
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

export interface BackendStatus {
  running: boolean
  healthy: boolean
  has_child: boolean
  controlled_by_desktop: boolean
  port: number
  port_in_use: boolean
  status: 'running' | 'starting' | 'stopped' | 'error'
  message: string | null
  recent_logs: string[]
  last_error: string | null
  last_health_error: string | null
  last_exit_code: number | null
  command: string | null
  cwd: string | null
}

async function fetchWithTimeout(
  input: RequestInfo | URL,
  init?: RequestInit & { timeout?: number }
): Promise<Response> {
  const timeout = init?.timeout ?? 3000
  const controller = new AbortController()
  const { signal } = controller

  const timer = setTimeout(() => {
    controller.abort()
  }, timeout)

  try {
    const response = await fetch(input, {
      ...init,
      signal,
    })
    return response
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') {
      throw new Error(`请求超时 (${timeout}ms)`, { cause: error })
    }
    throw error
  } finally {
    clearTimeout(timer)
  }
}

async function invoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauri) {
    throw new Error('Not running in Tauri environment')
  }

  const { invoke: tauriInvoke } = await import('@tauri-apps/api/core' as string)
  return tauriInvoke(cmd, args)
}

export async function getDesktopConfig(): Promise<DesktopConfig> {
  const response = await fetchWithTimeout(`${API_BASE}/config`)
  if (!response.ok) throw new Error('获取配置失败')
  return response.json()
}

export async function updateDesktopConfig(config: DesktopConfigUpdateRequest): Promise<DesktopConfig> {
  const response = await fetchWithTimeout(`${API_BASE}/config`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(config),
  })
  if (!response.ok) throw new Error('保存配置失败')
  return response.json()
}

export async function getConfigStatus(): Promise<ConfigStatus> {
  const response = await fetchWithTimeout(`${API_BASE}/config/status`)
  if (!response.ok) throw new Error('获取配置状态失败')
  return response.json()
}

export async function updateLLMConfig(params: {
  provider?: string
  api_key?: string
  base_url?: string
  model?: string
  enabled?: boolean
}): Promise<DesktopConfig> {
  const searchParams = new URLSearchParams()
  if (params.provider !== undefined) searchParams.set('provider', params.provider)
  if (params.api_key !== undefined) searchParams.set('api_key', params.api_key)
  if (params.base_url !== undefined) searchParams.set('base_url', params.base_url)
  if (params.model !== undefined) searchParams.set('model', params.model)
  if (params.enabled !== undefined) searchParams.set('enabled', String(params.enabled))

  const response = await fetchWithTimeout(`${API_BASE}/config/llm?${searchParams}`, {
    method: 'PUT',
  })
  if (!response.ok) throw new Error('更新配置失败')
  return response.json()
}

export async function listProviders(): Promise<ProviderInfo[]> {
  const response = await fetchWithTimeout(`${API_BASE}/providers`)
  if (!response.ok) throw new Error('获取提供商列表失败')
  return response.json()
}

export async function fetchProviderModels(config: LLMProviderConfig): Promise<ModelFetchResult> {
  const response = await fetchWithTimeout(`${API_BASE}/models/fetch`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(config),
  })
  if (!response.ok) throw new Error('获取模型列表失败')
  return response.json()
}

export async function testConnection(
  config?: LLMProviderConfig,
): Promise<ConnectionTestResult> {
  const response = await fetchWithTimeout(`${API_BASE}/config/test-connection`, {
    method: 'POST',
    headers: config ? { 'Content-Type': 'application/json' } : undefined,
    body: config ? JSON.stringify(config) : undefined,
    timeout: 8000,
  })
  if (!response.ok) throw new Error('测试连接失败')
  return response.json()
}

export async function startBackend(): Promise<string> {
  if (isTauri) {
    return invoke<string>('start_backend')
  }
  throw new Error('启动后端仅在桌面模式下可用')
}

export async function stopBackend(): Promise<string> {
  if (isTauri) {
    return invoke<string>('stop_backend')
  }
  throw new Error('停止后端仅在桌面模式下可用')
}

export async function getBackendStatus(): Promise<BackendStatus> {
  if (isTauri) {
    return invoke<BackendStatus>('get_backend_status')
  }

  const healthy = await checkBackendHealth(8010)
  return {
    running: healthy,
    healthy,
    has_child: false,
    controlled_by_desktop: false,
    port: 8010,
    port_in_use: healthy,
    status: healthy ? 'running' : 'stopped',
    message: healthy ? '后端服务运行中' : '后端未运行',
    recent_logs: [],
    last_error: null,
    last_health_error: healthy ? null : '无法连接到 http://127.0.0.1:8010/health',
    last_exit_code: null,
    command: null,
    cwd: null,
  }
}

export async function checkBackendHealth(port: number = 8010): Promise<boolean> {
  if (isTauri) {
    return invoke<boolean>('check_backend_health', { port })
  }
  try {
    const response = await fetchWithTimeout(`http://127.0.0.1:${port}/health`, { timeout: 1500 })
    return response.ok
  } catch {
    return false
  }
}
