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
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'

/**
 * 状态色只引用语义 token（UX 审计 V2）：`text-gray-500` / `text-blue-600` 这类
 * Tailwind 内建色板改主题时不跟着变，也丢掉了「这是错误 / 这是成功」的语义。
 */
const STATUS_LABELS: Record<ConfigState, { text: string; color: string }> = {
  unconfigured: { text: '未配置', color: 'text-[var(--secondary)]' },
  configured: { text: '已配置', color: 'text-[var(--brand-blue)]' },
  connected: { text: '测试通过', color: 'text-[var(--success-text)]' },
  failed: { text: '测试失败', color: 'text-[var(--error-text)]' },
}

/**
 * 行内代码（本文件唯一的 Markdown 反引号去向，UX 审计 V3）：设置页正文此前把
 * `` `~/.zhifan/config.json` `` 原样渲染成反引号，读者看到的是 Markdown 语法而不是
 * 路径。这里用真正的 `<code>`，样式只引用控件层圆角与既有底色/token。
 */
const INLINE_CODE =
  'rounded-control bg-[var(--surface-soft)] px-1.5 py-0.5 font-mono text-sm text-[var(--ink)]'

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
      <div className={`${SURFACE_SECTION} px-5 py-5`}>
        <div className="animate-pulse space-y-4">
          <div className="h-4 w-24 rounded bg-[var(--surface-container)]" />
          <div className="h-8 w-48 rounded bg-[var(--surface-container)]" />
          <div className="h-32 rounded bg-[var(--surface-container)]" />
        </div>
      </div>
    )
  }

  return (
    <div className={`${SURFACE_SECTION} px-5 py-5`}>
      <div className="flex items-center justify-between gap-4">
        {/* 左列可以收缩（`min-w-0`）：内容列被 Agent 面板挤到 ≈730px 时，该换行的是
            说明文字，不是右上角的状态。 */}
        <div className="min-w-0">
          <p className="text-sm font-medium text-[var(--primary-dark)]">AI 配置</p>
          <h2 className="mt-2 text-xl font-semibold text-[var(--ink)]">选择服务商并保存本机配置</h2>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            当前仅支持 DeepSeek 与 MiMo 的 OpenAI-compatible 接口。配置保存在本机{' '}
            <code className={INLINE_CODE}>~/.zhifan/config.json</code>，不会写入仓库。
          </p>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            留空仅在提供商和请求地址未变化时保留原 Key。切换目标后请输入新 Key。
          </p>
        </div>
        {/* 状态徽标是「一眼可读的状态」：不参与 flex 收缩，也不折行。内容列窄时
            缩的是左侧文案（它有 `min-w-0` 可以换行），徽标保持在单行可读。 */}
        <span className={`shrink-0 whitespace-nowrap rounded-full px-3 py-1 text-sm font-medium ${statusInfo.color} bg-[var(--surface-soft)]`}>
          {statusInfo.text}
        </span>
      </div>

      {error && (
        <div className="mt-4 rounded-card bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]">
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
                className={`rounded-control border px-4 py-2.5 text-sm font-medium transition-colors ${
                  selectedProvider === provider.id
                    ? 'border-[var(--primary)] bg-[var(--primary)] text-[var(--on-primary)]'
                    : 'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--ink)] hover:border-[var(--primary)]'
                }`}
              >
                {provider.name}
              </button>
            ))}
          </div>
        </div>

        <div className={`${SURFACE_BLOCK} px-4 py-4 text-sm text-[var(--secondary)]`}>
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
              className="w-full rounded-control border border-[var(--border)] px-4 py-2.5 pr-20 text-sm focus:border-[var(--primary)] focus:outline-none"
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
            className="mt-2 w-full rounded-control border border-[var(--border)] px-4 py-2.5 text-sm focus:border-[var(--primary)] focus:outline-none"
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
                className="rounded-control border border-[var(--border)] px-4 py-2 text-sm font-medium text-[var(--ink)] transition-colors hover:border-[var(--primary)] disabled:opacity-50"
              >
                {loadingModels ? '获取中...' : '获取模型列表'}
              </button>
              <button
                type="button"
                onClick={handleApplyRecommendedModel}
                className="rounded-control border border-[var(--border)] px-4 py-2 text-sm font-medium text-[var(--ink)] transition-colors hover:border-[var(--primary)]"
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
              className="mt-2 w-full rounded-control border border-[var(--border)] px-4 py-2.5 text-sm focus:border-[var(--primary)] focus:outline-none"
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
              className="mt-2 w-full rounded-control border border-[var(--border)] px-4 py-2.5 text-sm focus:border-[var(--primary)] focus:outline-none"
            />
          )}

          {modelResult && (
            <div
              className={`mt-3 rounded-card px-4 py-3 text-sm ${
                modelResult.success
                  ? 'bg-[var(--success-bg)] text-[var(--success-text)]'
                  : 'bg-[var(--warning-bg)] text-[var(--warning-text)]'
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
            className="rounded-control bg-[var(--primary)] px-5 py-2.5 text-sm font-medium text-[var(--on-primary)] transition-colors hover:bg-[var(--primary-hover)] disabled:opacity-50"
          >
            {saving ? '保存中...' : '保存配置'}
          </button>
          <button
            type="button"
            onClick={handleTest}
            disabled={saving || testing || !hasFormKey}
            className="rounded-control border border-[var(--border)] px-5 py-2.5 text-sm font-medium text-[var(--ink)] transition-colors hover:border-[var(--primary)] disabled:opacity-50"
          >
            {testing ? '测试中...' : '测试连接'}
          </button>
        </div>

        {testResult && (
          <div
            className={`rounded-card px-4 py-3 text-sm ${
              testResult.success
                ? 'bg-[var(--success-bg)] text-[var(--success-text)]'
                : 'bg-[var(--error-bg)] text-[var(--error-text)]'
            }`}
          >
            {testResult.message}
          </div>
        )}
      </div>
    </div>
  )
}
