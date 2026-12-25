import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { FileUp, Plus, Search } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Disclosure } from '@/components/ui/collapse'
import { Icon } from '@/components/ui/icon'
import { Select } from '@/components/ui/select'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { SUBSECTION_TITLE } from '@/components/ui/typography'
import { getAgentCapability, listAgentProviders, setAgentActiveProvider } from '@/lib/api'
import { agentCredentialFacts, agentReadiness } from '@/lib/agent-status'
import { modelGuidance } from '@/lib/model-guidance'
import { useAgentSession } from '@/lib/agent/use-agent-session'
import type {
  AgentCapability,
  AgentProvider,
  AgentProviderConnectionTest,
  AgentProviderListResponse,
} from '@/lib/api-types'
import { describeConnectionTest } from './format'
import { ProviderDetailForm } from './ProviderDetailForm'
import { ProviderImportDialog } from './ProviderImportDialog'
import { ProviderPriceEditor } from './ProviderPriceEditor'
import { ProviderUsagePanel } from './ProviderUsagePanel'
import {
  VENDOR_GROUP_ORDER,
  VENDOR_PRESETS,
  matchVendorPreset,
  resolveProviderAuthStatus,
  type VendorGroup,
  type VendorPreset,
} from './vendor-presets'
import { failedRunProvider, suggestProviderSwitch } from '@/lib/provider-selection'

type ProvidersState =
  | { status: 'loading' }
  | { status: 'ready'; providers: AgentProvider[] }
  | { status: 'error'; message: string }

type CapabilityState =
  | { status: 'loading' }
  | { status: 'ready'; capability: AgentCapability }
  | { status: 'error'; message: string }

type DialogState = { kind: 'import' } | null

interface CatalogEntry {
  key: string
  group: VendorGroup
  name: string
  preset: VendorPreset | null
  provider: AgentProvider | null
  ready: boolean
  tone: 'ok' | 'warn' | 'muted'
}

interface AgentProviderSettingsProps {
  className?: string
  onChanged?: () => void
}

function describeError(reason: unknown): string {
  return reason instanceof Error ? reason.message : '读取模型服务商失败，请稍后重试'
}

function capabilitySummary(
  capability: AgentCapability,
  activeProbe: AgentProviderConnectionTest | null,
  latestRun: {
    state: string
    errorMessage: string | null
    /** 那次失败属于的服务商（从错误信息的上下文里读），没写明就是 `null`。 */
    providerName: string | null
    providerId: string | null
  } | null,
  activeProviderId: string | null,
): {
  label: string
  detail: string
  tone: 'ok' | 'pending' | 'error'
  /** 失败归属：渲染成一个可被点名的元素，不埋在长句话里。 */
  failedProviderName: string | null
} {
  const summary = (
    label: string,
    detail: string,
    tone: 'ok' | 'pending' | 'error',
    failedProviderName: string | null = null,
  ) => ({ label, detail, tone, failedProviderName })

  // 就绪判据只在 `lib/agent-status.ts`：本页与面板、线程页必须对同一条
  // 服务端事实给出同一句结论（D-30）。这里只负责把它说成设置页的话。
  const readiness = agentReadiness(capability)
  const credentials = agentCredentialFacts(capability)

  switch (readiness.status) {
    case 'runtime-loading': {
      // 装配中的那一次读早了：它不是「配了也没用」，所以不说「暂不可用」。
      const guidance = modelGuidance('runtime_loading')
      return summary(guidance.title, guidance.detail, 'pending')
    }
    case 'no-runtime':
      return summary(
        'AI 对话暂不可用',
        '当前版本尚未启用 AI 对话引擎，模型配置仍可先保存；资料阅读、笔记与手动复习不受影响。',
        'pending',
      )
    case 'no-profile':
      return summary(
        '未配置模型',
        '在下方选择一家模型服务商并填写密钥（或选用本地免密模型），即可开启 AI 教练。未配置时本地功能不受影响。',
        'pending',
      )
    case 'no-active-provider':
      return summary('未指定默认服务商', '已有可用配置，请在右侧点击「启用并保存」。', 'pending')
    case 'no-credential':
      // 「存了凭证但读不出来」与「压根没填」是两回事：前者重填密钥才有用。
      return credentials.unreadable
        ? summary('密钥不可读', '当前默认服务商的本机密钥无法读取，请在下方重新填写并保存。', 'pending')
        : summary(
            '未填写密钥',
            '未配置密钥时，资料阅读、笔记记录与手动复习不受影响；填写密钥后即可开启 AI 教练。',
            'pending',
          )
    case 'ready':
      break
    default: {
      // 新增 blocker 时这里编译失败：设置页必须为它说一句话。
      const exhaustive: never = readiness
      return exhaustive
    }
  }

  if (activeProbe?.reachable && activeProbe.chatVerified === true) {
    return summary('对话已验证', '已通过轻量对话验证，当前默认模型可正常对话。', 'ok')
  }
  // 启动探测说的是「配置齐了，但这家答不答」——与「缺配置」是两件事（#413）。
  // 只认当前默认服务商的那一份结论：用户切换后，上一个服务商的探测不得冒充新状态。
  const connectivity = capability.providerConnectivity
  const connectivityAboutActive =
    connectivity !== undefined &&
    (connectivity.providerId == null || connectivity.providerId === activeProviderId)
  if (connectivityAboutActive && connectivity.status === 'unreachable') {
    const who = connectivity.providerName?.trim() || '当前默认服务商'
    const status = connectivity.httpStatus != null ? `（${connectivity.httpStatus}）` : ''
    return summary(
      `「${who}」连接失败${status}`,
      connectivity.message?.trim() ||
        `${who} 的配置齐全，但启动时读取模型列表失败；请核对密钥与服务地址，或切换到另一个可用的服务商。`,
      'error',
    )
  }

  // 失败归因：这次失败属于哪个服务商就说哪个。属于别人时不要把它挂在当前
  // 默认服务商名下，否则用户会去修一个本来没问题的配置（#413）。
  const runBelongsToActive =
    latestRun !== null &&
    (latestRun.providerId === null || latestRun.providerId === activeProviderId)
  if (latestRun?.state === 'failed' && runBelongsToActive) {
    const who = latestRun.providerName?.trim() || activeProviderId
    return summary(
      '最近运行失败',
      latestRun.errorMessage?.trim() ||
        '最近一次对话运行失败，请检查模型、凭据或服务地址并重新验证对话。',
      'error',
      who,
    )
  }
  if (activeProbe && (!activeProbe.reachable || activeProbe.chatErrorCode)) {
    return summary(
      activeProbe.reachable ? '对话验证失败' : '连接测试失败',
      describeConnectionTest(activeProbe),
      'error',
    )
  }
  if (activeProbe?.reachable) {
    return summary(
      '模型列表可访问（未验证对话）',
      activeProbe.chatMessage?.trim() ||
        '模型列表可访问，尚未验证对话可用性；可使用下方「验证对话」确认（可能产生少量模型用量）。',
      'pending',
    )
  }
  if (capability.authStatus === 'ready_keyless_local') {
    return summary(
      '已配置本地模型（未验证对话）',
      '已配置本机免密模型；可使用下方「验证对话」确认可正常对话（可能产生少量模型用量）。',
      'pending',
    )
  }
  if (connectivityAboutActive && connectivity.status === 'reachable') {
    return summary(
      '已配置 · 模型列表可访问（未验证对话）',
      '启动时成功读取了模型列表；可使用下方「验证对话」确认是否可正常对话（可能产生少量模型用量）。',
      'pending',
    )
  }
  return summary(
    '已配置（未验证对话）',
    '模型服务与凭据已配置；可使用下方「验证对话」确认是否可正常对话（可能产生少量模型用量）。',
    'pending',
  )
}

export function AgentProviderSettings({ className, onChanged }: AgentProviderSettingsProps) {
  const [providers, setProviders] = useState<ProvidersState>({ status: 'loading' })
  const [capability, setCapability] = useState<CapabilityState>({ status: 'loading' })
  const [activeProviderId, setActiveProviderId] = useState<string | null>(null)
  const [selectedKey, setSelectedKey] = useState<string>('preset:deepseek')
  const [creatingCustom, setCreatingCustom] = useState(false)
  const [vendorQuery, setVendorQuery] = useState('')
  const [dialog, setDialog] = useState<DialogState>(null)
  // 表单里的未保存改动（由详情页上报）。只存名字，不存表单内容。
  const [dirtyForm, setDirtyForm] = useState<{ name: string } | null>(null)
  // 被打断的那次切换：留着目标键，等用户选「丢弃」或「留下」。
  const [pendingSelection, setPendingSelection] = useState<string | null>(null)
  const [probeByProvider, setProbeByProvider] = useState<
    Record<string, AgentProviderConnectionTest>
  >({})
  const session = useAgentSession()
  const requestToken = useRef(0)
  const capabilityToken = useRef(0)
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const applyProviders = useCallback((response: AgentProviderListResponse) => {
    setProviders({ status: 'ready', providers: response.providers })
    setActiveProviderId(response.activeProviderId ?? null)
    if (response.activeProviderId) {
      const activeRow = response.providers.find((p) => p.providerId === response.activeProviderId)
      if (activeRow) {
        const preset = matchVendorPreset(activeRow)
        setSelectedKey(preset ? `preset:${preset.id}` : `provider:${activeRow.providerId}`)
        return
      }
    }
    if (response.providers.length > 0) {
      const first = response.providers[0]
      const preset = matchVendorPreset(first)
      setSelectedKey(preset ? `preset:${preset.id}` : `provider:${first.providerId}`)
    }
  }, [])

  const loadProviders = useCallback(async () => {
    const token = ++requestToken.current
    try {
      const response = await listAgentProviders()
      if (token === requestToken.current) {
        applyProviders(response)
      }
    } catch (reason) {
      if (token === requestToken.current) {
        setProviders({ status: 'error', message: describeError(reason) })
      }
    }
  }, [applyProviders])

  const loadCapability = useCallback(async () => {
    const token = ++capabilityToken.current
    try {
      const result = await getAgentCapability()
      if (!mounted.current || token !== capabilityToken.current) return
      setCapability({ status: 'ready', capability: result })
      if (result.activeProviderId !== undefined) {
        setActiveProviderId(result.activeProviderId ?? null)
      }
    } catch (reason) {
      if (!mounted.current || token !== capabilityToken.current) return
      setCapability((current) =>
        current.status === 'loading'
          ? { status: 'error', message: describeError(reason) }
          : current,
      )
    }
  }, [])

  useEffect(() => {
    const token = ++requestToken.current
    let cancelled = false
    listAgentProviders()
      .then((response) => {
        if (!cancelled && token === requestToken.current) {
          applyProviders(response)
        }
      })
      .catch((reason: unknown) => {
        if (!cancelled && token === requestToken.current) {
          setProviders({ status: 'error', message: describeError(reason) })
        }
      })
    return () => {
      cancelled = true
    }
  }, [applyProviders])

  useEffect(() => {
    void loadCapability()
  }, [loadCapability])

  function clearProbe(providerId: string) {
    setProbeByProvider((current) => {
      if (!(providerId in current)) return current
      const next = { ...current }
      delete next[providerId]
      return next
    })
  }

  function applySaved(provider: AgentProvider) {
    setProviders((current) => {
      if (current.status !== 'ready') return current
      const exists = current.providers.some((item) => item.providerId === provider.providerId)
      return {
        status: 'ready',
        providers: exists
          ? current.providers.map((item) => (item.providerId === provider.providerId ? provider : item))
          : [...current.providers, provider],
      }
    })
    clearProbe(provider.providerId)
    setCreatingCustom(false)
    const preset = matchVendorPreset(provider)
    setSelectedKey(preset ? `preset:${preset.id}` : `provider:${provider.providerId}`)
    onChanged?.()
    void loadCapability()
  }

  function applyDeleted(providerId: string) {
    setProviders((current) => {
      if (current.status !== 'ready') return current
      return {
        status: 'ready',
        providers: current.providers.filter((item) => item.providerId !== providerId),
      }
    })
    clearProbe(providerId)
    setCreatingCustom(false)
    onChanged?.()
    void loadCapability()
  }

  function applyImported(created: AgentProvider[]) {
    if (created.length === 0) return
    setProviders((current) => {
      if (current.status !== 'ready') return current
      const known = new Set(current.providers.map((item) => item.providerId))
      return {
        status: 'ready',
        providers: [...current.providers, ...created.filter((item) => !known.has(item.providerId))],
      }
    })
    setCreatingCustom(false)
    const preset = matchVendorPreset(created[0])
    setSelectedKey(preset ? `preset:${preset.id}` : `provider:${created[0].providerId}`)
    onChanged?.()
    void loadCapability()
  }

  async function handleSetActive(providerId: string): Promise<boolean> {
    try {
      const res = await setAgentActiveProvider(providerId)
      setActiveProviderId(res.activeProviderId)
      onChanged?.()
      void loadCapability()
      return true
    } catch {
      // 保留当前选中态，由后续刷新的 capability 体现真实状态
      return false
    }
  }

  /**
   * 表单上报「有没保存的改动」。回调身份必须稳定，否则子层的上报动画会在
   * 每次渲染重新触发一次，变成无限重渲染；值相同时也不写新对象。
   */
  const reportDirty = useCallback((dirty: boolean, name: string) => {
    setDirtyForm((current) => {
      if (!dirty) return current === null ? current : null
      return current?.name === name ? current : { name }
    })
  }, [])

  /**
   * 切到另一家服务商「看」，但不丢下没保存的改动。
   *
   * 先拦一次：表单已上报有未保存改动时只记下想去的目标，等用户明选
   * 「丢弃」或「留下」；否则直接切（#413）。
   */
  function requestSelection(key: string) {
    if (dirtyForm !== null && key !== selectedKey) {
      setPendingSelection(key)
      return
    }
    setCreatingCustom(false)
    setSelectedKey(key)
    setPendingSelection(null)
  }

  const list = useMemo(
    () => (providers.status === 'ready' ? providers.providers : []),
    [providers],
  )

  const catalogEntries = useMemo<CatalogEntry[]>(() => {
    const matchedProviderIds = new Set<string>()
    const presetEntries: CatalogEntry[] = VENDOR_PRESETS.map((preset) => {
      const matched =
        list.find((p) => matchVendorPreset(p)?.id === preset.id) ?? null
      if (matched) matchedProviderIds.add(matched.providerId)
      const auth = matched ? resolveProviderAuthStatus(matched) : null
      return {
        key: `preset:${preset.id}`,
        group: preset.group,
        name: matched?.name ?? preset.name,
        preset,
        provider: matched,
        ready: auth ? auth.ready : false,
        tone: auth ? auth.tone : 'muted',
      }
    })

    const customEntries: CatalogEntry[] = list
      .filter((p) => !matchedProviderIds.has(p.providerId))
      .map((p) => {
        const auth = resolveProviderAuthStatus(p)
        return {
          key: `provider:${p.providerId}`,
          group: '自定义',
          name: p.name,
          preset: null,
          provider: p,
          ready: auth.ready,
          tone: auth.tone,
        }
      })

    return [...presetEntries, ...customEntries]
  }, [list])

  const filteredCatalog = useMemo(() => {
    const q = vendorQuery.trim().toLowerCase()
    if (!q) return catalogEntries
    return catalogEntries.filter(
      (item) =>
        item.name.toLowerCase().includes(q) ||
        item.group.toLowerCase().includes(q),
    )
  }, [catalogEntries, vendorQuery])

  const selectedEntry =
    catalogEntries.find((item) => item.key === selectedKey) ?? catalogEntries[0] ?? null
  const activeInList = list.some((provider) => provider.providerId === activeProviderId)
  const resolvedActiveProviderId = activeInList ? activeProviderId : null
  const activeProviderName =
    list.find((provider) => provider.providerId === resolvedActiveProviderId)?.name ?? null
  const activeProbe = resolvedActiveProviderId ? (probeByProvider[resolvedActiveProviderId] ?? null) : null
  const runError = session.run ? (session.run.run?.errorMessage ?? session.run.error) : null
  // 一次失败属于哪个服务商：错误信息里的 `[provider=名称/id, …]` 是唯一在场证据。
  const runProvider = failedRunProvider(runError)
  const latestRun = session.run
    ? {
        state: session.run.state,
        errorMessage: runError,
        providerId: runProvider?.providerId ?? null,
        providerName: runProvider?.providerName ?? null,
      }
    : null
  const capSummary =
    capability.status === 'ready'
      ? capabilitySummary(
          capability.capability,
          activeProbe,
          latestRun,
          resolvedActiveProviderId,
        )
      : null
  // 默认服务商缺凭据、但另一个已经能用时，把「切换」直接放在这里。
  // 用户刚给新服务商填完密钥、却没有改默认，就是这条提示要拦的情况。
  const switchSuggestion =
    capability.status === 'ready'
      ? suggestProviderSwitch(capability.capability, list)
      : null

  return (
    <section
      aria-labelledby="agent-provider-heading"
      data-testid="agent-provider-settings"
      className={className}
    >
      {switchSuggestion ? (
        <div
          role="status"
          data-testid="agent-switch-suggestion"
          data-reason={switchSuggestion.reason}
          className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-card border border-[var(--warning-border)] bg-[var(--warning-bg)] px-4 py-3 text-sm text-[var(--warning-text)]"
        >
          <span>
            {switchSuggestion.reason === 'unreachable'
              ? `当前默认服务商是「${switchSuggestion.activeName}」，启动时它没能回应（不是缺配置）；「${switchSuggestion.candidate.name}」已经配置好了。`
              : `当前默认服务商是「${switchSuggestion.activeName}」，它没有可用密钥；「${switchSuggestion.candidate.name}」已经配置好了。`}
          </span>
          <Button
            type="button"
            variant="secondary"
            onClick={() => void handleSetActive(switchSuggestion.candidate.providerId)}
          >
            设为默认并启用
          </Button>
        </div>
      ) : null}

      {/* 顶部诚实状态条（紧凑单行） */}
      <div
        data-testid="agent-runtime-row"
        className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-[var(--border)] bg-[var(--surface-soft)]/70 px-4 py-3 text-sm"
      >
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <h3 id="agent-provider-heading" className={SUBSECTION_TITLE}>
              AI 服务状态
            </h3>
            {capSummary ? (
              <span
                className="rounded-control px-2 py-0.5 text-xs font-medium"
                style={{
                  background:
                    capSummary.tone === 'ok'
                      ? 'var(--success-bg)'
                      : capSummary.tone === 'error'
                        ? 'var(--error-bg)'
                        : 'var(--warning-bg)',
                  color:
                    capSummary.tone === 'ok'
                      ? 'var(--success-text)'
                      : capSummary.tone === 'error'
                        ? 'var(--error-text)'
                        : 'var(--warning-text)',
                }}
              >
                {capSummary.label}
              </span>
            ) : null}
          </div>
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            {capability.status === 'loading'
              ? '正在检查 AI 服务状态…'
              : capability.status === 'error'
                ? `无法读取 AI 服务状态：${capability.message}`
                : (
                    <>
                      {capSummary!.failedProviderName ? (
                        <strong data-testid="run-failure-provider">
                          「{capSummary!.failedProviderName}」
                        </strong>
                      ) : null}
                      {capSummary!.detail}
                    </>
                  )}
          </p>
        </div>
      </div>

      {providers.status === 'loading' ? (
        <p className="mt-4 text-sm text-[var(--secondary)]">正在读取模型服务商列表…</p>
      ) : providers.status === 'error' ? (
        <div role="alert" className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-card bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]">
          <span>{providers.message}</span>
          <Button type="button" variant="secondary" className="h-8 min-h-8 text-xs" onClick={() => void loadProviders()}>
            重试
          </Button>
        </div>
      ) : (
        /* C + A：顶部轻服务商选择条 + 下方全宽单栏配置卡（释放完整 820px 宽度） */
        <div className={`${SURFACE_SECTION} mt-4 flex flex-col overflow-hidden`}>
          {/* 窄屏折叠下拉选择器 */}
          <div className="flex flex-wrap items-center gap-2 border-b border-[var(--border-soft)] bg-[var(--surface)] p-3 lg:hidden">
            <label className="flex min-w-0 flex-1 items-center gap-2 text-xs font-medium">
              <span className="shrink-0 text-[var(--secondary)]">选择服务商</span>
              <div className="min-w-0 flex-1">
                <Select
                  aria-label="选择模型服务商"
                  value={creatingCustom ? '__custom__' : (selectedEntry?.key ?? '')}
                  onChange={(event) => {
                    const val = event.target.value
                    if (val === '__custom__') {
                      setCreatingCustom(true)
                    } else {
                      requestSelection(val)
                    }
                  }}
                  className="text-xs leading-5"
                >
                  {VENDOR_GROUP_ORDER.map((grp) => {
                    const items = catalogEntries.filter((item) => item.group === grp)
                    if (items.length === 0) return null
                    return (
                      <optgroup key={grp} label={grp}>
                        {items.map((item) => (
                          <option key={item.key} value={item.key}>
                            {item.name}
                            {item.provider?.providerId === resolvedActiveProviderId ? ' (默认)' : ''}
                          </option>
                        ))}
                      </optgroup>
                    )
                  })}
                  <option value="__custom__">+ 自定义服务商</option>
                </Select>
              </div>
            </label>
          </div>

          {/* 桌面宽屏顶部服务商胶囊条（替代占宽度的左侧 220px 目录） */}
          <div
            data-testid="provider-catalog-sidebar"
            className="hidden flex-col gap-2 border-b border-[var(--border-soft)] bg-[var(--surface)] p-3 lg:flex"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 flex-1 items-center gap-2 rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-2.5 py-1.5 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-[var(--ring)] sm:max-w-xs">
                <Icon icon={Search} className="h-4 w-4 shrink-0 text-[var(--outline)]" />
                <input
                  value={vendorQuery}
                  onChange={(event) => setVendorQuery(event.target.value)}
                  placeholder="搜索服务商…"
                  aria-label="搜索服务商"
                  className="w-full bg-transparent text-xs text-[var(--ink)] focus-visible:outline-none"
                />
              </div>
              <button
                type="button"
                data-testid="add-custom-provider"
                onClick={() => setCreatingCustom(true)}
                className="inline-flex h-8 items-center gap-1.5 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--primary)] transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
              >
                <Icon icon={Plus} className="h-4 w-4" />
                自定义服务商
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              {VENDOR_GROUP_ORDER.map((grp) => {
                const items = filteredCatalog.filter((item) => item.group === grp)
                if (items.length === 0) return null
                return (
                  <div key={grp} className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-medium text-[var(--secondary)]">{grp}</span>
                    {items.map((item) => {
                      const active = !creatingCustom && selectedEntry?.key === item.key
                      const isDefault =
                        item.provider !== null && item.provider.providerId === resolvedActiveProviderId
                      const dotColor =
                        item.tone === 'ok'
                          ? 'var(--success-text)'
                          : item.tone === 'warn'
                            ? 'var(--warning-text)'
                            : 'var(--outline-variant)'
                      return (
                        <button
                          key={item.key}
                          type="button"
                          aria-pressed={active}
                          onClick={() => requestSelection(item.key)}
                          className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                          style={{
                            borderColor: active ? 'var(--primary)' : 'var(--border)',
                            background: active ? 'var(--brand-blue-soft)' : 'var(--panel-bg)',
                            color: active ? 'var(--primary)' : 'var(--ink)',
                            fontWeight: active ? 600 : 400,
                          }}
                        >
                          <span
                            className="h-1.5 w-1.5 shrink-0 rounded-full"
                            style={{ background: dotColor }}
                            aria-hidden="true"
                          />
                          <span>
                            {item.name}
                            {isDefault ? ' · 默认' : ''}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                )
              })}
            </div>
          </div>

          {/* 下方全宽单张服务商配置区 */}
          <div className="min-w-0 flex-1 p-5 sm:p-6">
            {pendingSelection !== null ? (
              <div
                role="alert"
                data-testid="unsaved-switch-guard"
                className="mb-3 space-y-3 rounded-card bg-[var(--warning-bg)] px-4 py-3 text-sm text-[var(--warning-text)]"
              >
                <p>「{dirtyForm?.name ?? '当前服务商'}」有未保存的改动，切走会丢掉它们。</p>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => {
                      setPendingSelection(null)
                      setCreatingCustom(false)
                      setSelectedKey(pendingSelection)
                    }}
                  >
                    丢弃改动并切换
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => setPendingSelection(null)}
                  >
                    留下继续编辑
                  </Button>
                </div>
              </div>
            ) : null}
            {creatingCustom ? (
              <ProviderDetailForm
                key="new-custom"
                provider={null}
                preset={null}
                onDirtyChange={reportDirty}
                onSaved={applySaved}
                onDeleted={applyDeleted}
                onCancelNew={() => {
                  setCreatingCustom(false)
                  setDirtyForm(null)
                }}
              />
            ) : selectedEntry ? (
              <ProviderDetailForm
                key={selectedEntry.provider?.providerId ?? selectedEntry.key}
                provider={selectedEntry.provider}
                preset={selectedEntry.preset}
                isActiveProvider={
                  selectedEntry.provider !== null &&
                  selectedEntry.provider.providerId === resolvedActiveProviderId
                }
                activeProviderName={activeProviderName}
                onSetActive={(id) => handleSetActive(id)}
                onProbeResult={(id, result) =>
                  setProbeByProvider((current) => ({ ...current, [id]: result }))
                }
                onDirtyChange={reportDirty}
                onSaved={applySaved}
                onDeleted={applyDeleted}
              />
            ) : null}
          </div>
        </div>
      )}

      {/* 低干扰高级折叠区：费用、用量与配置文件导入 */}
      <div className={`${SURFACE_SECTION} mt-4 divide-y divide-[var(--border-soft)]`}>
        <Disclosure
          title="费用与单价"
          className="px-6 py-4"
          summaryClassName={SUBSECTION_TITLE}
          contentClassName="mt-3 border-t border-[var(--border-soft)] pt-3"
        >
          <ProviderPriceEditor
            key={selectedEntry?.provider?.providerId ?? 'none'}
            provider={selectedEntry?.provider ?? undefined}
          />
        </Disclosure>

        <Disclosure
          title="最近 7 天用量"
          className="px-6 py-4"
          summaryClassName={SUBSECTION_TITLE}
          contentClassName="mt-3 border-t border-[var(--border-soft)] pt-3"
        >
          <ProviderUsagePanel />
        </Disclosure>

        <Disclosure
          title="高级：从配置文件批量导入"
          data-testid="provider-advanced-import"
          className="px-6 py-4"
          summaryClassName={SUBSECTION_TITLE}
          contentClassName="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-soft)] pt-3"
        >
          <p className="text-sm text-[var(--secondary)]">
            如果你已有兼容格式的模型配置文件，可在此批量导入服务商与模型列表，不会覆盖已有配置。
          </p>
          <Button
            type="button"
            variant="secondary"
            onClick={() => setDialog({ kind: 'import' })}
          >
            <Icon icon={FileUp} />
            从文件批量导入
          </Button>
        </Disclosure>
      </div>

      {dialog?.kind === 'import' ? (
        <ProviderImportDialog onCancel={() => setDialog(null)} onImported={applyImported} />
      ) : null}
    </section>
  )
}
