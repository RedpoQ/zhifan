import { useEffect, useRef, useState } from 'react'
import { CheckCircle2, ChevronDown, ChevronRight, Eye, EyeOff, RefreshCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { SUBSECTION_TITLE } from '@/components/ui/typography'
import {
  createAgentProvider,
  deleteAgentProvider,
  probeAgentProviderDraft,
  testAgentProvider,
  updateAgentProvider,
} from '@/lib/api'
import type { AgentProvider, AgentProviderAuthMode, AgentProviderConnectionTest } from '@/lib/api-types'
import { connectionTone, describeConnectionTest } from './format'
import { ProviderModelEditor } from './ProviderModelEditor'
import {
  PROVIDER_KIND_LABELS,
  PROVIDER_PROTOCOL_LABELS,
  emptyProviderForm,
  formValuesFromProvider,
  parseModelIds,
  settleDefaultModel,
  toProviderRequest,
  validateProviderForm,
  type DefaultModelAdjustment,
  type ProviderFormErrors,
  type ProviderFormValues,
} from './provider-form'
import { resolveProviderAuthStatus, type VendorPreset } from './vendor-presets'

const CONTROL =
  'min-h-10 w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

const FIELD_ERROR = 'mt-1 text-xs text-[var(--error-text)]'

type ProbeState =
  | { status: 'testing'; mode: 'models' | 'chat'; endpoint: string }
  | { status: 'done'; result: AgentProviderConnectionTest; endpoint: string }
  | { status: 'error'; message: string; endpoint: string }

/**
 * 填完地址与密钥后自动读一次模型列表的防抖窗口。够短到不用等，够长到连续
 * 输入不会每个字符都发一次请求（#413）。
 */
export const AUTO_PROBE_DELAY_MS = 450

/** 两个地址是否同一个端点：协议大小写与末尾斜杠不算改动。 */
function sameEndpoint(left: string, right: string): boolean {
  const normalize = (url: string) => url.trim().replace(/\/+$/, '').toLowerCase()
  return normalize(left) === normalize(right)
}

interface ProviderDetailFormProps {
  /** `null` = 尚未保存过配置（可基于 `preset` 一键填写保存，或空白自定义）。 */
  provider: AgentProvider | null
  preset?: VendorPreset | null
  isActiveProvider?: boolean
  /** 当前启用的服务商名称：编辑区要说清「测这个」与「用那个」不是同一件事。 */
  activeProviderName?: string | null
  /**
   * 把默认服务商改成这一个。返回是否成功：主按钮把「保存」和「启用」合成
   * 一件事，所以失败不能默默吞掉（#413）。
   */
  onSetActive?: (providerId: string) => Promise<boolean>
  onProbeResult?: (providerId: string, result: AgentProviderConnectionTest) => void
  /** 表单里有没保存的改动；父层靠它拦一次切走。 */
  onDirtyChange?: (dirty: boolean, providerName: string) => void
  onSaved: (provider: AgentProvider) => void
  onDeleted: (providerId: string) => void
  onCancelNew?: () => void
}

function initialValues(provider: AgentProvider | null, preset?: VendorPreset | null): ProviderFormValues {
  if (provider) return formValuesFromProvider(provider)
  if (preset) {
    // 预设只填连接参数：推荐模型不是「默认启用」的模型（#170）。
    return {
      ...emptyProviderForm(),
      name: preset.name,
      kind: preset.kind ?? 'api_key',
      protocol: preset.protocol,
      authMode: preset.authMode,
      baseUrl: preset.baseUrl,
    }
  }
  return emptyProviderForm()
}

/**
 * 「有没有没保存的改动」的唯一判定。
 *
 * 密钥只比「填没填新的」，不把它的值复制到第二处：这里的目的只是知道表单
 * 与已保存状态是否一致，不是记住密钥。
 */
function formSignature(values: ProviderFormValues): string {
  return JSON.stringify({
    name: values.name.trim(),
    kind: values.kind,
    protocol: values.protocol,
    authMode: values.authMode,
    baseUrl: values.baseUrl.trim(),
    models: parseModelIds(values.modelsText),
    currentModelId: values.currentModelId,
    typedKey: values.apiKey.trim() !== '',
    clearCredential: values.clearCredential,
  })
}

/**
 * 自动探测的输入指纹；`null` = 现在没有值得探查的草稿。
 *
 * 只在「问的就是用户刚填的东西」时返回：已保存且未改动的服务商用下面那个
 * 「测试连接并获取模型」按钮，不在这里重复请求（#413）。
 */
function draftProbeSignature(
  values: ProviderFormValues,
  provider: AgentProvider | null,
): string | null {
  const baseUrl = values.baseUrl.trim()
  if (!baseUrl) return null
  const keyless = values.authMode === 'local_no_key'
  if (!keyless && values.apiKey.trim() === '') return null
  if (provider && sameEndpoint(provider.baseUrl, baseUrl) && keyless) return null
  return `${baseUrl}|${values.authMode}|${values.apiKey.trim()}`
}

export function ProviderDetailForm({
  provider,
  preset = null,
  isActiveProvider = false,
  activeProviderName = null,
  onSetActive,
  onProbeResult,
  onDirtyChange,
  onSaved,
  onDeleted,
  onCancelNew,
}: ProviderDetailFormProps) {
  const [values, setValues] = useState<ProviderFormValues>(() => initialValues(provider, preset))
  const [persistedDefault, setPersistedDefault] = useState(() => provider?.currentModelId ?? '')
  const [errors, setErrors] = useState<ProviderFormErrors>({})
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [savedNotice, setSavedNotice] = useState<{ adjusted: DefaultModelAdjustment | null } | null>(
    null,
  )
  const [showKey, setShowKey] = useState(false)
  const [probe, setProbe] = useState<ProbeState | null>(null)
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  // 已保存（或刚打开）时的基线：有未保存改动就是「与它不同」。保存成功后重设，
  // 否则保存完还会报「有未保存的改动」。用 state 而不是 ref：它影响渲染。
  const [savedSignature, setSavedSignature] = useState(() =>
    formSignature(initialValues(provider, preset)),
  )
  // 已自动探测过的输入指纹：同一份草稿只问一次，改动后才再问。
  const lastAutoProbe = useRef<string | null>(null)
  const fieldId = `provider-${provider?.providerId ?? preset?.id ?? 'new'}`

  function update<K extends keyof ProviderFormValues>(key: K, value: ProviderFormValues[K]) {
    setValues((current) => ({ ...current, [key]: value }))
    setSavedNotice(null)
    const field = key as keyof ProviderFormErrors
    if (errors[field]) setErrors((current) => ({ ...current, [field]: undefined }))
  }

  const dirty = formSignature(values) !== savedSignature
  const draftName = provider?.name ?? preset?.name ?? '新建服务商'
  // 「启用并保存」只对「已保存但还不是默认」的服务商出现。新建的第一个服务商
  // 由后端在同一次事务里成为默认（set_active_provider_if_unset）；已经启用的
  // 不需要再写一次选择。
  const shouldActivate = provider !== null && !isActiveProvider && onSetActive !== undefined
  const primaryLabel = shouldActivate ? '启用并保存' : '保存配置'

  useEffect(() => {
    onDirtyChange?.(dirty, draftName)
  }, [dirty, draftName, onDirtyChange])

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (saving) return
    const settled = settleDefaultModel(values, persistedDefault)
    if (settled.values !== values) setValues(settled.values)
    const found = validateProviderForm(settled.values)
    setErrors(found)
    if (Object.keys(found).length > 0) return

    setSaving(true)
    setSubmitError(null)
    const request = toProviderRequest(settled.values, provider?.models ?? [])
    try {
      const saved = provider
        ? await updateAgentProvider(provider.providerId, request)
        : await createAgentProvider(request)
      const nextDefault = saved.currentModelId ?? ''
      setPersistedDefault(nextDefault)
      const nextValues = { ...settled.values, currentModelId: nextDefault }
      setValues(nextValues)
      setSavedSignature(formSignature(nextValues))
      lastAutoProbe.current = null
      setSavedNotice({ adjusted: settled.adjustment })
      onSaved(saved)
      if (shouldActivate) {
        const activated = await onSetActive?.(saved.providerId)
        if (activated === false) {
          setSubmitError('配置已保存，但切换默认服务商失败，请重试「启用并保存」。')
        }
      }
    } catch (reason) {
      setSubmitError(reason instanceof Error ? reason.message : '保存失败，请稍后重试')
    } finally {
      setSaving(false)
    }
  }

  async function runProbe(verifyChat: boolean) {
    if (!provider || probe?.status === 'testing') return
    setProbe({ status: 'testing', mode: verifyChat ? 'chat' : 'models', endpoint: provider.baseUrl })
    try {
      const result = await testAgentProvider(provider.providerId, { verifyChat })
      setProbe({ status: 'done', result, endpoint: provider.baseUrl })
      onProbeResult?.(provider.providerId, result)
    } catch (reason) {
      setProbe({
        status: 'error',
        message: reason instanceof Error ? reason.message : '测试失败，请稍后重试',
        endpoint: provider.baseUrl,
      })
    }
  }

  /**
   * 探一份「还没保存的配置」：地址 + 刚填的密钥（或免密声明）。
   *
   * 读模型列表不花词元，所以自动探测是付得起的；但它探的不是已保存的那一份，
   * 所以结论**不**回写给顶部状态卡（#413）。
   */
  async function runDraftProbe(current: ProviderFormValues) {
    const endpoint = current.baseUrl.trim()
    setProbe({ status: 'testing', mode: 'models', endpoint })
    try {
      const result = await probeAgentProviderDraft({
        baseUrl: endpoint,
        name: current.name.trim(),
        protocol: current.protocol,
        authMode: current.authMode,
        apiKey: current.apiKey.trim() || undefined,
        currentModelId: current.currentModelId || undefined,
      })
      setProbe({ status: 'done', result, endpoint })
    } catch (reason) {
      setProbe({
        status: 'error',
        message: reason instanceof Error ? reason.message : '获取模型列表失败，请稍后重试',
        endpoint,
      })
    }
  }

  /**
   * 要探的到底是哪一份配置。
   *
   * 已保存且没动过地址与密钥 → 探「已保存的那份」（用它自己的凭据）；否则
   * 探用户刚写下的草稿，否则结论会答非所问。
   */
  function probeTarget(): 'draft' | 'stored' {
    if (!provider) return 'draft'
    if (values.apiKey.trim() !== '') return 'draft'
    if (!sameEndpoint(provider.baseUrl, values.baseUrl)) return 'draft'
    return 'stored'
  }

  // 填好地址与密钥后自动试一次 `/models`（#413）。防抖 + 同一份输入只探一次：
  // 连续输入不会变成请求轰炸，被拒之后也不会自己重试（重试是用户的事）。
  useEffect(() => {
    const signature = draftProbeSignature(values, provider)
    if (signature === null) return
    if (probeTarget() === 'stored') return
    if (signature === lastAutoProbe.current) return
    const timer = setTimeout(() => {
      lastAutoProbe.current = signature
      void runDraftProbe(values)
    }, AUTO_PROBE_DELAY_MS)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [values, provider])

  async function remove() {
    if (!provider || deleting) return
    setDeleting(true)
    setSubmitError(null)
    try {
      await deleteAgentProvider(provider.providerId)
      onDeleted(provider.providerId)
    } catch (reason) {
      setSubmitError(reason instanceof Error ? reason.message : '删除失败，请稍后重试')
      setDeleting(false)
      setConfirmingDelete(false)
    }
  }

  // 读数 = 保存后真正会落库的默认模型。三态（仍是它／空／已从清单删掉）的判定
  // 只有 `settleDefaultModel` 一份，界面不显示一个既不是默认也不会被保存的 id（#212）。
  const { values: settledValues } = settleDefaultModel(values)
  const modelIds = parseModelIds(settledValues.modelsText)
  const activeModel = settledValues.currentModelId
  const isLocal = values.authMode === 'local_no_key'

  /** 「启用」只加模型；从零模型启用第一个时才顺手把它设成默认。 */
  function enableModel(id: string) {
    setValues((current) => {
      const settled = settleDefaultModel(current).values
      const ids = parseModelIds(settled.modelsText)
      if (ids.includes(id)) return settled
      return {
        ...settled,
        modelsText: [...ids, id].join('\n'),
        currentModelId: ids.length === 0 ? id : settled.currentModelId,
      }
    })
    setSavedNotice(null)
    if (errors.models) setErrors((current) => ({ ...current, models: undefined }))
  }

  function removeModel(id: string) {
    setValues((current) => {
      const next = parseModelIds(current.modelsText).filter((item) => item !== id)
      return settleDefaultModel({
        ...current,
        modelsText: next.join('\n'),
      }).values
    })
    setSavedNotice(null)
    if (errors.models) setErrors((current) => ({ ...current, models: undefined }))
  }

  const authSummary = provider
    ? resolveProviderAuthStatus(provider)
    : isLocal
      ? { ready: true, label: '本地已配置（保存后生效）', tone: 'ok' as const }
      : { ready: false, label: '未配置', tone: 'muted' as const }

  const badgeStyle =
    authSummary.tone === 'ok'
      ? { background: 'var(--success-bg)', color: 'var(--success-text)' }
      : authSummary.tone === 'warn'
        ? { background: 'var(--warning-bg)', color: 'var(--warning-text)' }
        : { background: 'var(--surface-soft)', color: 'var(--secondary)' }

  // 探测结果只对「探测时的那个地址」成立：表单里改过地址就不再算已验证，
  // 否则界面会拿旧地址的模型列表给新地址作证（#75/#153）。草稿探测同样适用：
  // 探的是那一刻的地址，不是「当前服务商已保存的地址」。
  const modelsVerified =
    probe?.status === 'done' &&
    probe.result.reachable &&
    sameEndpoint(probe.endpoint, values.baseUrl)
  // 推荐候选 = 预设里核对过的 id ∪ 已验证的探测结果，永远只是候选：
  // 启用与否由用户逐个决定。未验证的探测结果不进候选。
  const recommendedModels = [
    ...new Set([
      ...(preset?.recommendedModels ?? []),
      ...(modelsVerified && probe?.status === 'done' ? probe.result.modelIds : []),
    ]),
  ]
  // 地址变更时已保存的密钥按规则不会被沿用到新地址（后端会拒绝保存），
  // 所以这里先说明要做什么，而不是等保存失败再解释。
  const endpointMoved = provider !== null && !sameEndpoint(provider.baseUrl, values.baseUrl)
  const needsKeyReentry =
    endpointMoved &&
    Boolean(provider?.credentialConfigured) &&
    values.apiKey.trim() === '' &&
    !values.clearCredential
  // The sentence and the colour must agree: a readable list whose chat was
  // refused is not a success, or only the colour gets read (#173).
  const probeTone = probe?.status === 'done' ? connectionTone(probe.result) : null

  return (
    <form
      onSubmit={save}
      noValidate
      aria-label={provider ? `编辑 ${provider.name}` : preset ? `配置 ${preset.name}` : '新建模型服务商'}
      className="space-y-4"
    >
      {/* 顶部标题 + 诚实状态 + 按需操作（不放常驻禁用按钮） */}
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--border-soft)] pb-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className={SUBSECTION_TITLE}>{provider?.name ?? preset?.name ?? '自定义服务商'}</h3>
            <span
              data-testid="detail-credential-state"
              className="rounded-control px-2 py-1 text-xs font-medium"
              style={badgeStyle}
            >
              {authSummary.label}
            </span>
            {provider && isActiveProvider ? (
              <span
                data-testid="detail-active-badge"
                className="rounded-control bg-[var(--brand-blue-soft)] px-2 py-1 text-xs font-medium text-[var(--primary)]"
              >
                当前默认
              </span>
            ) : null}
            {provider?.source === 'legacy_migration' ? (
              <span
                data-testid="legacy-source-badge"
                title="这条配置由旧版桌面设置一次性导入（旧 llm 段）。改密钥不会改变用途。"
                className="rounded-control bg-[var(--surface-soft)] px-2 py-1 text-xs font-medium text-[var(--secondary)]"
              >
                来自旧版配置
              </span>
            ) : null}
          </div>
          {provider?.authStatus === 'credential_unreadable' ? (
            <p className="text-xs leading-relaxed text-[var(--warning-text)]">
              本地密钥无法读取，请重新输入 API 密钥并保存。
            </p>
          ) : null}
          {provider ? (
            <p
              data-testid="detail-active-context"
              className="text-xs leading-relaxed text-[var(--secondary)]"
            >
              {isActiveProvider
                ? '当前启用：教练、出题与交互演示都走这个服务商。'
                : `当前启用的是「${activeProviderName ?? '另一个服务商'}」：教练、出题与交互演示走它。点左下方「启用并保存」会把默认服务商改成这个。`}
            </p>
          ) : null}
          {provider && !isActiveProvider ? (
            <p
              data-testid="view-only-notice"
              role="status"
              className="rounded-card border border-[var(--border-soft)] bg-[var(--surface-soft)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
            >
              查看中 · 未启用。顶部服务商列表只是切换查看哪一家，不会改变当前正在使用的服务商。
            </p>
          ) : null}
          {dirty ? (
            <p
              data-testid="dirty-notice"
              role="status"
              className="rounded-card bg-[var(--warning-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--warning-text)]"
            >
              有未保存的改动：现在改的只是表单，点「{primaryLabel}」之后才会生效。
            </p>
          ) : null}
        </div>

        {provider ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              title="只读取服务商返回的模型列表"
              className="h-8 min-h-0 px-3 text-xs"
              onClick={() => void runProbe(false)}
              disabled={probe?.status === 'testing' || saving || deleting}
            >
              <Icon icon={RefreshCw} />
              {probe?.status === 'testing' && probe.mode === 'models' ? '测试中…' : '测试连接并获取模型'}
            </Button>
            <Button
              type="button"
              variant="secondary"
              title="发送 1 次轻量请求（max_tokens=1）验证对话可用性，可能产生少量用量"
              className="h-8 min-h-0 px-3 text-xs"
              onClick={() => void runProbe(true)}
              disabled={probe?.status === 'testing' || saving || deleting}
            >
              {probe?.status === 'testing' && probe.mode === 'chat' ? '验证中…' : '验证对话'}
            </Button>
          </div>
        ) : null}
      </div>

      {probe ? (
        <div className="space-y-2">
          <p
            role="status"
            data-testid="detail-probe"
            data-reachable={probe.status === 'done' ? String(probe.result.reachable) : undefined}
            data-chat-verified={
              probe.status === 'done' ? String(probe.result.chatVerified ?? 'unknown') : undefined
            }
            className={`rounded-card px-4 py-3 text-sm ${
              probe.status === 'testing'
                ? 'bg-[var(--surface-soft)] text-[var(--secondary)]'
                : probeTone === 'ok'
                  ? 'bg-[var(--success-bg)] text-[var(--success-text)]'
                  : probeTone === 'warn'
                    ? 'bg-[var(--warning-bg)] text-[var(--warning-text)]'
                    : 'bg-[var(--error-bg)] text-[var(--error-text)]'
            }`}
          >
            {probe.status === 'testing'
              ? probe.mode === 'chat'
                ? '正在发送轻量对话验证…'
                : '正在读取这个地址的模型列表…'
              : probe.status === 'done'
                ? describeConnectionTest(probe.result)
                : `连接测试失败：${probe.message}`}
          </p>
          {/* 失败不是终点：地址或密钥改完想再试一次，不用刷新页面（#413）。 */}
          {probe.status !== 'testing' &&
          (probe.status === 'error' || !probe.result.reachable) ? (
            <Button
              type="button"
              variant="secondary"
              className="h-8 min-h-0 px-3 text-xs"
              disabled={saving || deleting}
              onClick={() =>
                probeTarget() === 'stored' ? void runProbe(false) : void runDraftProbe(values)
              }
            >
              重新获取模型
            </Button>
          ) : null}
        </div>
      ) : null}

      {/* 名称（仅新建自定义或需要修改时重点编辑） */}
      {!preset ? (
        <div>
          <label htmlFor={`${fieldId}-name`} className="mb-1 block text-xs font-medium text-[var(--ink)]">
            名称
          </label>
          <input
            id={`${fieldId}-name`}
            value={values.name}
            onChange={(event) => update('name', event.target.value)}
            placeholder="例如：公司内部网关"
            className={CONTROL}
            aria-invalid={errors.name ? true : undefined}
          />
          {errors.name ? <p className={FIELD_ERROR}>{errors.name}</p> : null}
        </div>
      ) : null}

      {/* API 密钥（仅非本地免密时显示为主字段；阻止浏览器假点填充） */}
      {!isLocal ? (
        <div>
          <label htmlFor={`${fieldId}-api-key`} className="mb-1 block text-xs font-medium text-[var(--ink)]">
            API 密钥
          </label>
          <div className="relative flex items-center">
            <input
              id={`${fieldId}-api-key`}
              name="zhifan-provider-api-key"
              type={showKey ? 'text' : 'password'}
              autoComplete="new-password"
              value={values.apiKey}
              onChange={(event) => update('apiKey', event.target.value)}
              placeholder={
                provider?.credentialConfigured && provider.credentialReadable !== false
                  ? `已保存 ${provider.credentialMasked ?? '密钥'}，留空表示不修改`
                  : `输入 ${values.name || '服务商'} API 密钥`
              }
              className={`${CONTROL} pr-10`}
            />
            <button
              type="button"
              onClick={() => setShowKey((prev) => !prev)}
              aria-label={showKey ? '隐藏密钥' : '显示密钥'}
              title={showKey ? '隐藏密钥' : '显示密钥'}
              className="absolute right-1.5 inline-flex h-7 w-7 items-center justify-center rounded-control text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            >
              <Icon icon={showKey ? EyeOff : Eye} className="size-4" iconClassName="size-4" />
            </button>
          </div>
          <p className="mt-1 text-xs text-[var(--muted)]">
            密钥仅保存在本机，切换服务地址时不会发送到新地址。
          </p>
          {provider?.credentialConfigured ? (
            <label className="mt-2 flex min-h-8 items-center gap-2 text-xs text-[var(--secondary)]">
              <input
                type="checkbox"
                checked={values.clearCredential}
                onChange={(event) => update('clearCredential', event.target.checked)}
                className="h-4 w-4 rounded-control border border-[var(--field-border)]"
              />
              清除已保存的密钥
            </label>
          ) : null}
        </div>
      ) : null}

      {/* 服务地址 */}
      <div>
        <label htmlFor={`${fieldId}-base-url`} className="mb-1 block text-xs font-medium text-[var(--ink)]">
          服务地址
        </label>
        <input
          id={`${fieldId}-base-url`}
          value={values.baseUrl}
          onChange={(event) => update('baseUrl', event.target.value)}
          placeholder="https://api.example.com/v1"
          className={`${CONTROL} font-mono text-xs`}
          aria-invalid={errors.baseUrl ? true : undefined}
        />
        {errors.baseUrl ? <p className={FIELD_ERROR}>{errors.baseUrl}</p> : null}
        {needsKeyReentry ? (
          <p
            data-testid="key-reentry-notice"
            role="status"
            className="mt-2 rounded-card bg-[var(--warning-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--warning-text)]"
          >
            服务地址已变更：已保存的密钥只对原地址有效，不会被发送到新地址。请重新填写 API
            密钥，否则保存会被拒绝。
          </p>
        ) : null}
      </div>

      {/* 模型：启用集合（设为默认 / 移除独立）、推荐候选（逐个启用）、可选搜索 */}
      <ProviderModelEditor
        fieldId={fieldId}
        enabledModels={modelIds}
        defaultModelId={activeModel}
        recommendedModels={recommendedModels}
        modelsVerified={modelsVerified}
        error={errors.models}
        onSetDefault={(id) => update('currentModelId', id)}
        onAdd={enableModel}
        onRemove={removeModel}
      />

      {/* 折叠高级连接参数 */}
      <div className="border-t border-[var(--border-soft)] pt-3">
        <button
          type="button"
          onClick={() => setAdvancedOpen((prev) => !prev)}
          className="inline-flex items-center gap-1 rounded-control text-xs font-medium text-[var(--secondary)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
        >
          <Icon icon={advancedOpen ? ChevronDown : ChevronRight} />
          高级连接参数
        </button>

        {advancedOpen ? (
          <div className="mt-3 space-y-3 rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-4">
            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <label htmlFor={`${fieldId}-auth-mode`} className="mb-1 block text-xs font-medium">
                  鉴权方式
                </label>
                <select
                  id={`${fieldId}-auth-mode`}
                  value={values.authMode}
                  onChange={(event) => update('authMode', event.target.value as AgentProviderAuthMode)}
                  className={CONTROL}
                >
                  <option value="api_key">需要 API 密钥</option>
                  <option value="local_no_key">本地免密</option>
                  <option value="custom">自定义网关</option>
                </select>
              </div>
              <div>
                <label htmlFor={`${fieldId}-kind`} className="mb-1 block text-xs font-medium">
                  账号类型
                </label>
                <select
                  id={`${fieldId}-kind`}
                  value={values.kind}
                  onChange={(event) => update('kind', event.target.value as ProviderFormValues['kind'])}
                  className={CONTROL}
                >
                  {Object.entries(PROVIDER_KIND_LABELS).map(([kind, label]) => (
                    <option key={kind} value={kind}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor={`${fieldId}-protocol`} className="mb-1 block text-xs font-medium">
                  接口格式
                </label>
                <select
                  id={`${fieldId}-protocol`}
                  value={values.protocol}
                  onChange={(event) =>
                    update('protocol', event.target.value as ProviderFormValues['protocol'])
                  }
                  className={CONTROL}
                >
                  {Object.entries(PROVIDER_PROTOCOL_LABELS).map(([protocol, label]) => (
                    <option key={protocol} value={protocol}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {preset ? (
              <div>
                <label htmlFor={`${fieldId}-name`} className="mb-1 block text-xs font-medium">
                  显示名称
                </label>
                <input
                  id={`${fieldId}-name`}
                  value={values.name}
                  onChange={(event) => update('name', event.target.value)}
                  className={CONTROL}
                />
              </div>
            ) : null}

            <div>
              <label htmlFor={`${fieldId}-models`} className="mb-1 block text-xs font-medium">
                模型清单（每行一个）
              </label>
              <textarea
                id={`${fieldId}-models`}
                rows={3}
                value={values.modelsText}
                onChange={(event) => update('modelsText', event.target.value)}
                onBlur={() => setValues((current) => settleDefaultModel(current).values)}
                className={CONTROL}
                aria-invalid={errors.models ? true : undefined}
                aria-describedby={errors.models ? `${fieldId}-models-error` : undefined}
              />
            </div>
          </div>
        ) : null}
      </div>

      {submitError ? (
        <p role="alert" className="rounded-card bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]">
          {submitError}
        </p>
      ) : null}

      {savedNotice ? (
        <p
          role="status"
          aria-live="polite"
          data-testid="saved-notice"
          className="flex items-center gap-2 rounded-card bg-[var(--success-bg)] px-4 py-3 text-sm text-[var(--success-text)]"
        >
          <Icon icon={CheckCircle2} className="shrink-0" />
          <span>
            配置已保存。
            {savedNotice.adjusted
              ? `默认模型已从 ${savedNotice.adjusted.from} 改为 ${savedNotice.adjusted.to}：原默认模型已不在模型清单里。`
              : null}
          </span>
        </p>
      ) : null}

      <div className="sticky bottom-0 z-10 -mx-5 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-soft)] bg-[var(--panel-bg)] px-5 py-3 sm:-mx-6 sm:px-6">
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary" disabled={saving || deleting}>
            {saving ? (shouldActivate ? '启用中…' : '保存中…') : primaryLabel}
          </Button>
          {!provider && onCancelNew ? (
            <Button type="button" variant="ghost" onClick={onCancelNew} disabled={saving}>
              取消
            </Button>
          ) : null}
          {!provider ? (
            <span className="text-xs text-[var(--secondary)]">保存后可测试连接</span>
          ) : null}
        </div>

        {provider ? (
          confirmingDelete ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-[var(--secondary)]">关联价格会一并删除。</span>
              <Button
                type="button"
                variant="secondary"
                className="text-[var(--error-text)]"
                onClick={() => void remove()}
                disabled={deleting}
              >
                {deleting ? '删除中…' : '确认删除'}
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => setConfirmingDelete(false)}
                disabled={deleting}
              >
                取消
              </Button>
            </div>
          ) : (
            <Button type="button" variant="ghost" onClick={() => setConfirmingDelete(true)}>
              删除
            </Button>
          )
        ) : null}
      </div>
      {provider ? (
        <p className="text-xs leading-relaxed text-[var(--muted)]">
          「验证对话」会发送 1 次极短测试请求（最多 1 个输出词元），可能产生少量用量；「测试连接并获取模型」只读取模型列表。
        </p>
      ) : null}
    </form>
  )
}
