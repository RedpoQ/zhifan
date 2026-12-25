import type {
  AgentProvider,
  AgentProviderAuthMode,
  AgentProviderAuthStatus,
  AgentProviderKind,
} from '@/lib/api-types'

export type VendorGroup = '国内主流' | '国际主流' | '本地模型' | '自定义'

export interface VendorPreset {
  id: string
  group: Exclude<VendorGroup, '自定义'>
  name: string
  kind?: AgentProviderKind
  baseUrl: string
  protocol: 'openai-compatible' | 'dsh-adapter'
  authMode: AgentProviderAuthMode
  /**
   * 推荐候选模型 id：**只用于展示**，新建服务商时一个都不会自动启用。
   * 语义是「这家厂商通常能用到这些」而不是「默认启用」。启用是用户的动作，
   * 已有服务商的模型配置永远以已保存配置为准（#170）。
   *
   * **只写已经核对过的 id**（官方文档或该服务商 `/models` 的真实返回）。
   * 猜一个 id 写在这里的代价不是「多一个按钮」：用户按预设保存后第一次对话就是
   * 404，而他看到的是自己刚配好的服务商（#75/#153）。没有核对过的厂商就留空——
   * 真实候选由「测试连接并获取模型」按 `/models` 返回，那才是可验证的来源。
   */
  recommendedModels?: readonly string[]
}

export const VENDOR_GROUP_ORDER: ReadonlyArray<VendorGroup> = [
  '国内主流',
  '国际主流',
  '本地模型',
  '自定义',
]

export const VENDOR_PRESETS: ReadonlyArray<VendorPreset> = [
  {
    id: 'deepseek',
    group: '国内主流',
    name: 'DeepSeek',
    baseUrl: 'https://api.deepseek.com/v1',
    protocol: 'openai-compatible',
    authMode: 'api_key',
    // 官方模型列表：deepseek-chat / deepseek-reasoner。其余厂商不写未核对过的 id。
    recommendedModels: ['deepseek-chat', 'deepseek-reasoner'],
  },
  {
    id: 'qwen',
    group: '国内主流',
    name: '通义千问 (Qwen)',
    baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    protocol: 'openai-compatible',
    authMode: 'api_key',
  },
  {
    id: 'zhipu',
    group: '国内主流',
    name: '智谱 GLM',
    baseUrl: 'https://open.bigmodel.cn/api/paas/v4',
    protocol: 'openai-compatible',
    authMode: 'api_key',
  },
  {
    id: 'moonshot',
    group: '国内主流',
    name: 'Moonshot (Kimi)',
    baseUrl: 'https://api.moonshot.cn/v1',
    protocol: 'openai-compatible',
    authMode: 'api_key',
  },
  {
    id: 'siliconflow',
    group: '国内主流',
    name: '硅基流动 (SiliconFlow)',
    baseUrl: 'https://api.siliconflow.cn/v1',
    protocol: 'openai-compatible',
    authMode: 'api_key',
  },
  {
    id: 'opencode-go',
    group: '国际主流',
    name: 'OpenCode Go',
    kind: 'subscription',
    baseUrl: 'https://opencode.ai/inference/go/openai/v1',
    protocol: 'openai-compatible',
    authMode: 'api_key',
  },
  {
    id: 'openai',
    group: '国际主流',
    name: 'OpenAI',
    baseUrl: 'https://api.openai.com/v1',
    protocol: 'openai-compatible',
    authMode: 'api_key',
  },
  {
    id: 'anthropic',
    group: '国际主流',
    name: 'Anthropic (Claude)',
    baseUrl: 'https://api.anthropic.com/v1',
    protocol: 'openai-compatible',
    authMode: 'api_key',
  },
  {
    id: 'gemini',
    group: '国际主流',
    name: 'Google Gemini',
    baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai',
    protocol: 'openai-compatible',
    authMode: 'api_key',
  },
  {
    id: 'ollama',
    group: '本地模型',
    name: 'Ollama (本地)',
    baseUrl: 'http://127.0.0.1:11434/v1',
    protocol: 'openai-compatible',
    authMode: 'local_no_key',
  },
  {
    id: 'lmstudio',
    group: '本地模型',
    name: 'LM Studio (本地)',
    baseUrl: 'http://127.0.0.1:1234/v1',
    protocol: 'openai-compatible',
    authMode: 'local_no_key',
  },
]

function normalizeBaseUrl(url: string): string {
  return url.trim().replace(/\/+$/, '').toLowerCase()
}

export function isLoopbackUrl(url: string): boolean {
  try {
    const parsed = new URL(url)
    const host = parsed.hostname.toLowerCase()
    return host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]'
  } catch {
    return false
  }
}

export function matchVendorPreset(provider: AgentProvider): VendorPreset | null {
  const byId = VENDOR_PRESETS.find((v) => v.id === provider.providerId)
  if (byId) return byId
  const normalized = normalizeBaseUrl(provider.baseUrl)
  const byUrl = VENDOR_PRESETS.find((v) => normalizeBaseUrl(v.baseUrl) === normalized)
  if (byUrl) return byUrl
  const lowerName = provider.name.trim().toLowerCase()
  return VENDOR_PRESETS.find((v) => v.name.toLowerCase() === lowerName) ?? null
}

export function resolveProviderAuthStatus(provider: AgentProvider): {
  ready: boolean
  status: AgentProviderAuthStatus
  label: string
  tone: 'ok' | 'warn' | 'muted'
} {
  if (provider.authStatus) {
    switch (provider.authStatus) {
      case 'ready':
        return { ready: true, status: 'ready', label: '已配置', tone: 'ok' }
      case 'ready_keyless_local':
        return { ready: true, status: 'ready_keyless_local', label: '本地已配置', tone: 'ok' }
      case 'credential_unreadable':
        return {
          ready: false,
          status: 'credential_unreadable',
          label: '密钥不可读 · 请重填',
          tone: 'warn',
        }
      case 'missing_credential':
        return { ready: false, status: 'missing_credential', label: '未填写密钥', tone: 'warn' }
      case 'disabled':
        return { ready: false, status: 'disabled', label: '未启用', tone: 'muted' }
    }
  }

  const isLocal =
    provider.authMode === 'local_no_key' ||
    (provider.authMode !== 'api_key' && isLoopbackUrl(provider.baseUrl))

  if (provider.credentialConfigured) {
    if (provider.credentialReadable === false) {
      return {
        ready: false,
        status: 'credential_unreadable',
        label: '密钥不可读 · 请重填',
        tone: 'warn',
      }
    }
    return { ready: true, status: 'ready', label: '已配置', tone: 'ok' }
  }

  if (isLocal) {
    return { ready: true, status: 'ready_keyless_local', label: '本地已配置', tone: 'ok' }
  }

  return { ready: false, status: 'missing_credential', label: '未填写密钥', tone: 'warn' }
}
