import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import {
  type ConfigState,
  type ConfigStatus,
  type ConnectionTestResult,
  type DesktopConfig,
  type DesktopConfigUpdateRequest,
  type LLMProviderConfig,
  type ModelFetchResult,
  type ProviderId,
  type ProviderInfo,
  fetchProviderModels,
  getDesktopConfig,
  listProviders,
  testConnection,
  updateDesktopConfig,
} from '@/lib/desktop-api'

const STATUS_LABELS: Record<ConfigState, { text: string; color: string }> = {
  unconfigured: { text: '未配置', color: 'text-gray-500' },
  configured: { text: '已配置', color: 'text-blue-600' },
  connected: { text: '测试通过', color: 'text-green-600' },
  failed: { text: '测试失败', color: 'text-red-600' },
}

interface DesktopSettingsCardProps {
  onConfigSaved?: (status: ConfigStatus) => void
}

function providerTitle(provider: ProviderId) {
  return provider === 'deepseek' ? 'DeepSeek' : 'MiMo'
}

function normalizeBaseUrl(baseUrl: string) {
  return baseUrl.trim().replace(/\/+$/, '')
}

function statusFromConfig(config: DesktopConfig): ConfigStatus {
  const { llm } = config
  const configured = llm.has_api_key
  const state: ConfigState = !configured
    ? 'unconfigured'
    : llm.last_test_success === true
      ? 'connected'
      : llm.last_test_success === false
        ? 'failed'
        : 'configured'

  return {
    configured,
    provider: configured ? llm.provider : null,
    has_api_key: configured,
    base_url: configured ? llm.base_url : null,
    model: configured ? llm.model : null,
    llm_enabled: llm.enabled,
    state,
    last_test_message: llm.last_test_message ?? null,
  }
}

export function DesktopSettingsCard({ onConfigSaved }: DesktopSettingsCardProps) {
  const [config, setConfig] = useState<DesktopConfig | null>(null)
  const [status, setStatus] = useState<ConfigStatus | null>(null)
  // Cached test status may only describe the form until its identity is edited.
  const [statusApplicable, setStatusApplicable] = useState(false)
  const [providers, setProviders] = useState<ProviderInfo[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [loadingModels, setLoadingModels] = useState(false)
  const [testResult, setTestResult] = useState<ConnectionTestResult | null>(null)
  const connectionTestGeneration = useRef(0)
  const modelEditGeneration = useRef(0)
  const [modelResult, setModelResult] = useState<ModelFetchResult | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [selectedProvider, setSelectedProvider] = useState<ProviderId>('deepseek')
  const [apiKey, setApiKey] = useState('')
  const [clearApiKey, setClearApiKey] = useState(false)
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [showApiKey, setShowApiKey] = useState(false)
  const [availableModels, setAvailableModels] = useState<string[]>([])

  const loadData = useCallback(async () => {
    try {
      setLoading(true)
      const [configData, providersData] = await Promise.all([
        getDesktopConfig(),
        listProviders(),
      ])

      setConfig(configData)
      setStatus(statusFromConfig(configData))
      setStatusApplicable(true)
      setProviders(providersData)

      const savedProvider = configData.llm.provider || 'deepseek'
      const providerInfo = providersData.find((item) => item.id === savedProvider) ?? providersData[0]
      if (!providerInfo) {
        return
      }

      setSelectedProvider(savedProvider)
      setApiKey('')
      setClearApiKey(false)
      setBaseUrl(configData.llm.base_url || providerInfo.default_base_url)
      setModel(configData.llm.model || providerInfo.default_model)
      setAvailableModels(providerInfo.models)
    } catch {
      setError('加载配置失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadData()
    }, 0)

    return () => window.clearTimeout(timer)
  }, [loadData])

  const currentProvider = useMemo(
    () => providers.find((provider) => provider.id === selectedProvider) ?? null,
    [providers, selectedProvider],
  )

  const canRetainSavedKey = Boolean(
    config?.llm.has_api_key &&
      config.llm.provider === selectedProvider &&
      normalizeBaseUrl(config.llm.base_url) ===
        normalizeBaseUrl(baseUrl.trim() || config.llm.base_url),
  )
  const hasFormKey = !clearApiKey && Boolean(apiKey.trim() || canRetainSavedKey)

  const currentFormConfig = useMemo<LLMProviderConfig>(
    () => ({
      provider: selectedProvider,
      api_key: clearApiKey ? null : apiKey.trim() || undefined,
      base_url: baseUrl.trim(),
      model: model.trim(),
      enabled: hasFormKey,
    }),
    [apiKey, baseUrl, clearApiKey, hasFormKey, model, selectedProvider],
  )

  const statusState: ConfigState =
    testResult?.success === true
      ? 'connected'
      : testResult?.success === false
        ? 'failed'
        : statusApplicable
          ? status?.state ?? 'unconfigured'
          : hasFormKey ? 'configured' : 'unconfigured'
  const statusInfo = STATUS_LABELS[statusState]

  function invalidateConnectionTest() {
    connectionTestGeneration.current += 1
    setTestResult(null)
    setStatusApplicable(false)
    setTesting(false)
  }

  function handleProviderChange(provider: ProviderId) {
    const providerInfo = providers.find((item) => item.id === provider)
    if (!providerInfo) {
      return
    }

    invalidateConnectionTest()
    setSelectedProvider(provider)
    setApiKey('')
    setBaseUrl(providerInfo.default_base_url)
    setModel(providerInfo.default_model)
    setAvailableModels(providerInfo.models)
    setModelResult(null)
    setError(null)
  }

  function handleApplyRecommendedModel() {
    if (!currentProvider) {
      return
    }
    modelEditGeneration.current += 1
    setModel(currentProvider.default_model)
  }

  async function handleLoadModels() {
    setLoadingModels(true)
    setError(null)
    setModelResult(null)

    try {
      const result = await fetchProviderModels(currentFormConfig)
      setAvailableModels(result.models)
      if (!model || !result.models.includes(model)) {
        modelEditGeneration.current += 1
        setModel(result.models[0] ?? model)
      }
      setModelResult(result)
    } catch {
      setError('获取模型列表失败')
    } finally {
      setLoadingModels(false)
    }
  }

  async function handleSave() {
    if (!config) {
      return
    }

    try {
      setSaving(true)
      setError(null)
      // Saving owns the next persisted state, even if an older test is waiting.
      invalidateConnectionTest()
      const generation = connectionTestGeneration.current

      const updated = await updateDesktopConfig({
        ...config,
        llm: currentFormConfig,
      } satisfies DesktopConfigUpdateRequest)
      if (generation !== connectionTestGeneration.current) return
      invalidateConnectionTest()
      setConfig(updated)
      setApiKey('')
      setClearApiKey(false)

      const nextStatus = statusFromConfig(updated)
      setStatus(nextStatus)
      setStatusApplicable(true)
      onConfigSaved?.(nextStatus)
    } catch {
      setError('保存配置失败')
    } finally {
      setSaving(false)
    }
  }

  async function handleTest() {
    const generation = ++connectionTestGeneration.current
    const testedConfig = currentFormConfig
    const testedBaseUrl = testedConfig.base_url || (
      config?.llm.provider === testedConfig.provider
        ? config.llm.base_url
        : currentProvider?.default_base_url ?? ''
    )
    const testedModelEditGeneration = modelEditGeneration.current
    try {
      setTesting(true)
      setError(null)
      setTestResult(null)
      const result = await testConnection(testedConfig)
      if (generation !== connectionTestGeneration.current) return

      const nextConfig = await getDesktopConfig()
      // A save or credential edit can also invalidate a test during refresh.
      if (generation !== connectionTestGeneration.current) return
      const sameCredentialTarget =
        nextConfig.llm.provider === testedConfig.provider &&
        normalizeBaseUrl(nextConfig.llm.base_url) === normalizeBaseUrl(testedBaseUrl)
      const resultIsPersisted =
        result.applied &&
        sameCredentialTarget &&
        result.provider === testedConfig.provider &&
        nextConfig.llm.last_test_success === result.success &&
        nextConfig.llm.last_test_message === result.message

      setTestResult(resultIsPersisted ? result : null)
      setConfig(nextConfig)
      setApiKey('')
      setClearApiKey(false)
      if (!sameCredentialTarget) {
        // The target changed after the test began. Always rebase the form onto
        // the authoritative target, even if its persisted result looks identical.
        setSelectedProvider(nextConfig.llm.provider)
        setBaseUrl(nextConfig.llm.base_url)
        setModel(nextConfig.llm.model)
        setAvailableModels(providers.find((item) => item.id === nextConfig.llm.provider)?.models ?? [])
        setModelResult(null)
      } else if (modelEditGeneration.current === testedModelEditGeneration) {
        // GET /models is model-agnostic, so keep a local model edit made while
        // the request was pending. Otherwise use the refreshed persisted model.
        setModel(nextConfig.llm.model)
      }
      const nextStatus = statusFromConfig(nextConfig)
      setStatus(nextStatus)
      setStatusApplicable(true)
      onConfigSaved?.(nextStatus)
    } catch {
      if (generation === connectionTestGeneration.current) setError('测试连接失败')
    } finally {
      if (generation === connectionTestGeneration.current) setTesting(false)
    }
  }

  if (loading) {
    return (
      <div className="rounded-[28px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)]">
        <div className="animate-pulse space-y-4">
          <div className="h-4 w-24 rounded bg-gray-200" />
          <div className="h-8 w-48 rounded bg-gray-200" />
          <div className="h-32 rounded bg-gray-200" />
        </div>
      </div>
    )
  }

  return (
    <div className="rounded-[28px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
      <div className="flex items-center justify-between gap-4">
        <div>
          <p className="text-sm font-medium text-[var(--primary-dark)]">AI 配置</p>
          <h2 className="mt-2 text-xl font-semibold text-[var(--ink)]">选择服务商并保存本机配置</h2>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            当前仅支持 DeepSeek 与 MiMo 的 OpenAI-compatible 接口。配置保存在本机
            `~/.zhifan/config.json`，不会写入仓库。
          </p>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            留空仅在提供商和请求地址未变化时保留原 Key。切换目标后请输入新 Key。
          </p>
        </div>
        <span className={`rounded-full px-3 py-1 text-sm font-medium ${statusInfo.color} bg-gray-50`}>
          {statusInfo.text}
        </span>
      </div>

      {error && (
        <div className="mt-4 rounded-2xl bg-red-50 px-4 py-3 text-sm text-red-600">
          {error}
        </div>
      )}

      <div className="mt-6 space-y-5">
        <div>
          <label className="block text-sm font-medium text-[var(--ink)]">提供商</label>
          <div className="mt-2 flex flex-wrap gap-3">
            {providers.map((provider) => (
              <button
                key={provider.id}
                type="button"
                onClick={() => handleProviderChange(provider.id)}
                className={`rounded-2xl border px-4 py-2.5 text-sm font-medium transition-all ${
                  selectedProvider === provider.id
                    ? 'border-[var(--primary)] bg-[var(--primary)] text-white'
                    : 'border-[var(--border)] bg-white text-[var(--ink)] hover:border-[var(--primary)]'
                }`}
              >
                {provider.name}
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-2xl bg-[var(--surface-soft)] px-4 py-4 text-sm text-[var(--secondary)]">
          <p className="font-medium text-[var(--ink)]">{providerTitle(selectedProvider)} 推荐配置</p>
          <p className="mt-1">默认地址：{currentProvider?.default_base_url}</p>
          <p className="mt-1">推荐模型：{currentProvider?.default_model}</p>
          {selectedProvider === 'mimo' && (
            <p className="mt-2 text-xs leading-6 text-[var(--secondary)]">
              当前知返后端按 OpenAI-compatible 调用 MiMo，不支持 Anthropic Messages 配置流。
            </p>
          )}
        </div>

        <div>
          <label className="block text-sm font-medium text-[var(--ink)]">API Key</label>
          {status?.has_api_key && (
            <p className="mt-2 text-xs text-[var(--secondary)]">
              当前已保存：{config?.llm.masked_api_key ?? '••••••••'}
            </p>
          )}
          <div className="relative mt-2">
            <input
              type={showApiKey ? 'text' : 'password'}
              value={apiKey}
              onChange={(event) => {
                invalidateConnectionTest()
                setApiKey(event.target.value)
                setClearApiKey(false)
              }}
              disabled={clearApiKey}
              aria-label="API Key"
              placeholder={canRetainSavedKey ? '留空以保留原 Key' : '输入 API Key'}
              className="w-full rounded-2xl border border-[var(--border)] px-4 py-2.5 pr-20 text-sm focus:border-[var(--primary)] focus:outline-none"
            />
            <button
              type="button"
              onClick={() => setShowApiKey((value) => !value)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-sm text-[var(--secondary)] hover:text-[var(--ink)]"
            >
              {showApiKey ? '隐藏' : '显示'}
            </button>
          </div>
          {config?.llm.has_api_key && (
            <label className="mt-2 flex items-center gap-2 text-xs text-[var(--secondary)]">
              <input
                type="checkbox"
                checked={clearApiKey}
                onChange={(event) => {
                  invalidateConnectionTest()
                  setClearApiKey(event.target.checked)
                  setApiKey('')
                }}
              />
              清除已保存的 API Key（保存后生效）
            </label>
          )}
        </div>

        <div>
          <label className="block text-sm font-medium text-[var(--ink)]">请求地址</label>
          <input
            type="text"
            value={baseUrl}
            onChange={(event) => {
              invalidateConnectionTest()
              setBaseUrl(event.target.value)
            }}
            className="mt-2 w-full rounded-2xl border border-[var(--border)] px-4 py-2.5 text-sm focus:border-[var(--primary)] focus:outline-none"
          />
        </div>

        <div>
          <div className="flex items-center justify-between gap-3">
            <label className="block text-sm font-medium text-[var(--ink)]">
              模型
              <span className="ml-2 text-xs text-[var(--secondary)]">
                {modelResult?.source === 'remote' ? '远端模型列表' : '内置推荐模型'}
              </span>
            </label>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={handleLoadModels}
                disabled={loadingModels}
                className="rounded-2xl border border-[var(--border)] px-4 py-2 text-sm font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)] disabled:opacity-50"
              >
                {loadingModels ? '获取中...' : '获取模型列表'}
              </button>
              <button
                type="button"
                onClick={handleApplyRecommendedModel}
                className="rounded-2xl border border-[var(--border)] px-4 py-2 text-sm font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)]"
              >
                一键设置推荐模型
              </button>
            </div>
          </div>

          {availableModels.length > 0 ? (
            <select
              value={model}
              onChange={(event) => {
                modelEditGeneration.current += 1
                setModel(event.target.value)
              }}
              className="mt-2 w-full rounded-2xl border border-[var(--border)] px-4 py-2.5 text-sm focus:border-[var(--primary)] focus:outline-none"
            >
              {availableModels.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          ) : (
            <input
              type="text"
              value={model}
              onChange={(event) => {
                modelEditGeneration.current += 1
                setModel(event.target.value)
              }}
              placeholder="输入模型名称"
              className="mt-2 w-full rounded-2xl border border-[var(--border)] px-4 py-2.5 text-sm focus:border-[var(--primary)] focus:outline-none"
            />
          )}

          {modelResult && (
            <div
              className={`mt-3 rounded-2xl px-4 py-3 text-sm ${
                modelResult.success ? 'bg-green-50 text-green-700' : 'bg-amber-50 text-amber-700'
              }`}
            >
              {modelResult.message}
            </div>
          )}
        </div>

        <div className="flex flex-wrap gap-3 pt-2">
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="rounded-2xl bg-[var(--primary)] px-5 py-2.5 text-sm font-medium text-white transition-all hover:bg-[var(--primary-dark)] disabled:opacity-50"
          >
            {saving ? '保存中...' : '保存配置'}
          </button>
          <button
            type="button"
            onClick={handleTest}
            disabled={saving || testing || !hasFormKey}
            className="rounded-2xl border border-[var(--border)] px-5 py-2.5 text-sm font-medium text-[var(--ink)] transition-all hover:border-[var(--primary)] disabled:opacity-50"
          >
            {testing ? '测试中...' : '测试连接'}
          </button>
        </div>

        {testResult && (
          <div
            className={`rounded-2xl px-4 py-3 text-sm ${
              testResult.success ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-700'
            }`}
          >
            {testResult.message}
          </div>
        )}
      </div>
    </div>
  )
}
