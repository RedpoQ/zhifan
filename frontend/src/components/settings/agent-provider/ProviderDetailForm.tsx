import { useState } from 'react'
import { Check, CheckCircle2, ChevronDown, ChevronRight, Eye, EyeOff, Plus, RefreshCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { SUBSECTION_TITLE } from '@/components/ui/typography'
import { createAgentProvider, deleteAgentProvider, testAgentProvider, updateAgentProvider } from '@/lib/api'
import type { AgentProvider, AgentProviderAuthMode, AgentProviderConnectionTest } from '@/lib/api-types'
import { connectionTone, describeConnectionTest } from './format'
import {
  PROVIDER_KIND_LABELS,
  PROVIDER_PROTOCOL_LABELS,
  emptyProviderForm,
  formValuesFromProvider,
  parseModelIds,
  toProviderRequest,
  validateProviderForm,
  type ProviderFormErrors,
  type ProviderFormValues,
} from './provider-form'
import { resolveProviderAuthStatus, type VendorPreset } from './vendor-presets'

const CONTROL =
  'min-h-10 w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

const FIELD_ERROR = 'mt-1 text-xs text-[var(--error-text)]'

type ProbeState =
  | { status: 'testing' }
  | { status: 'done'; result: AgentProviderConnectionTest }
  | { status: 'error'; message: string }

interface ProviderDetailFormProps {
  /** `null` = 尚未保存过配置（可基于 `preset` 一键填写保存，或空白自定义）。 */
  provider: AgentProvider | null
  preset?: VendorPreset | null
  isActiveProvider?: boolean
  onSetActive?: (providerId: string) => void
  onSaved: (provider: AgentProvider) => void
  onDeleted: (providerId: string) => void
  onCancelNew?: () => void
}

function initialValues(provider: AgentProvider | null, preset?: VendorPreset | null): ProviderFormValues {
  if (provider) return formValuesFromProvider(provider)
  if (preset) {
    return {
      ...emptyProviderForm(),
      name: preset.name,
      kind: preset.kind ?? 'api_key',
      protocol: preset.protocol,
      authMode: preset.authMode,
      baseUrl: preset.baseUrl,
      modelsText: preset.defaultModels.join('\n'),
      currentModelId: preset.defaultModels[0] ?? '',
    }
  }
  return emptyProviderForm()
}

export function ProviderDetailForm({
  provider,
  preset = null,
  isActiveProvider = false,
  onSetActive,
  onSaved,
  onDeleted,
  onCancelNew,
}: ProviderDetailFormProps) {
  const [values, setValues] = useState<ProviderFormValues>(() => initialValues(provider, preset))
  const [errors, setErrors] = useState<ProviderFormErrors>({})
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [savedNotice, setSavedNotice] = useState(false)
  const [showKey, setShowKey] = useState(false)
  const [probe, setProbe] = useState<ProbeState | null>(null)
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [customModelInput, setCustomModelInput] = useState('')
  const fieldId = `provider-${provider?.providerId ?? preset?.id ?? 'new'}`

  function update<K extends keyof ProviderFormValues>(key: K, value: ProviderFormValues[K]) {
    setValues((current) => ({ ...current, [key]: value }))
    setSavedNotice(false)
    const field = key as keyof ProviderFormErrors
    if (errors[field]) setErrors((current) => ({ ...current, [field]: undefined }))
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (saving) return
    const found = validateProviderForm(values)
    setErrors(found)
    if (Object.keys(found).length > 0) return

    setSaving(true)
    setSubmitError(null)
    const request = toProviderRequest(values, provider?.models ?? [])
    try {
      const saved = provider
        ? await updateAgentProvider(provider.providerId, request)
        : await createAgentProvider(request)
      setSavedNotice(true)
      onSaved(saved)
    } catch (reason) {
      setSubmitError(reason instanceof Error ? reason.message : '保存失败，请稍后重试')
    } finally {
      setSaving(false)
    }
  }

  async function runProbe() {
    if (!provider || probe?.status === 'testing') return
    setProbe({ status: 'testing' })
    try {
      const result = await testAgentProvider(provider.providerId)
      setProbe({ status: 'done', result })
    } catch (reason) {
      setProbe({
        status: 'error',
        message: reason instanceof Error ? reason.message : '测试失败，请稍后重试',
      })
    }
  }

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

  const modelIds = parseModelIds(values.modelsText)
  const activeModel = values.currentModelId || modelIds[0] || ''
  const isLocal = values.authMode === 'local_no_key'

  function toggleModelId(id: string) {
    const exists = modelIds.includes(id)
    const next = exists ? modelIds.filter((item) => item !== id) : [...modelIds, id]
    if (next.length === 0) return
    update('modelsText', next.join('\n'))
    if (exists && values.currentModelId === id) {
      update('currentModelId', next[0] ?? '')
    }
  }

  function addCustomModel() {
    const id = customModelInput.trim()
    if (!id) return
    if (!modelIds.includes(id)) {
      update('modelsText', [...modelIds, id].join('\n'))
    }
    if (!values.currentModelId) {
      update('currentModelId', id)
    }
    setCustomModelInput('')
  }

  const authSummary = provider
    ? resolveProviderAuthStatus(provider)
    : isLocal
      ? { ready: true, label: '本地就绪（保存后生效）', tone: 'ok' as const }
      : { ready: false, label: '未配置', tone: 'muted' as const }

  const badgeStyle =
    authSummary.tone === 'ok'
      ? { background: 'var(--success-bg)', color: 'var(--success-text)' }
      : authSummary.tone === 'warn'
        ? { background: 'var(--warning-bg)', color: 'var(--warning-text)' }
        : { background: 'var(--surface-soft)', color: 'var(--secondary)' }

  const probedModels =
    probe?.status === 'done' && probe.result.modelIds.length > 0 ? probe.result.modelIds : []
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
              className="rounded-control px-2 py-0.5 text-xs font-medium"
              style={badgeStyle}
            >
              {authSummary.label}
            </span>
            {provider && isActiveProvider ? (
              <span
                data-testid="detail-active-badge"
                className="rounded-control bg-[var(--brand-blue-soft)] px-2 py-0.5 text-xs font-medium text-[var(--primary)]"
              >
                当前默认
              </span>
            ) : null}
          </div>
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            {provider?.authStatus === 'credential_unreadable'
              ? '本地密钥无法读取，请重新输入 API 密钥并保存。'
              : '未填写密钥时，仍完整保留资料阅读、笔记记录与手动复习功能。'}
          </p>
        </div>

        {provider ? (
          <div className="flex flex-wrap items-center gap-2">
            {onSetActive && !isActiveProvider ? (
              <Button
                type="button"
                variant="ghost"
                className="h-8 min-h-0 px-2.5 text-xs"
                onClick={() => onSetActive(provider.providerId)}
              >
                设为默认
              </Button>
            ) : null}
            <Button
              type="button"
              variant="secondary"
              className="h-8 min-h-0 px-2.5 text-xs"
              onClick={() => void runProbe()}
              disabled={probe?.status === 'testing' || saving || deleting}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              {probe?.status === 'testing' ? '测试中…' : '测试连接并获取模型'}
            </Button>
          </div>
        ) : null}
      </div>

      {/* 名称（仅新建自定义或需要修改时重点编辑） */}
      {!preset ? (
        <div>
          <label htmlFor={`${fieldId}-name`} className="mb-1.5 block text-xs font-medium text-[var(--ink)]">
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
          <label htmlFor={`${fieldId}-api-key`} className="mb-1.5 block text-xs font-medium text-[var(--ink)]">
            API 密钥
          </label>
          <div className="flex items-center gap-2">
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
              className={CONTROL}
            />
            <button
              type="button"
              onClick={() => setShowKey((prev) => !prev)}
              aria-label={showKey ? '隐藏密钥' : '显示密钥'}
              title={showKey ? '隐藏密钥' : '显示密钥'}
              className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            >
              {showKey ? <EyeOff className="h-4 w-4" aria-hidden="true" /> : <Eye className="h-4 w-4" aria-hidden="true" />}
            </button>
          </div>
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
        <label htmlFor={`${fieldId}-base-url`} className="mb-1.5 block text-xs font-medium text-[var(--ink)]">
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
      </div>

      {/* 模型选择胶囊（点击设为默认） + 手动/探测增删 */}
      <div className="space-y-2.5">
        <div className="flex items-center justify-between text-xs">
          <span className="font-medium text-[var(--ink)]">可用模型（点击设为默认）</span>
          <span className="text-[var(--secondary)]">默认：{activeModel || '未选'}</span>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {modelIds.map((id) => {
            const isDef = activeModel === id
            return (
              <button
                key={id}
                type="button"
                onClick={() => update('currentModelId', id)}
                className="inline-flex h-8 items-center gap-1 rounded-control px-2.5 text-xs font-medium transition-colors"
                style={{
                  background: isDef ? 'var(--secondary-container)' : 'var(--surface-soft)',
                  border: `1px solid ${isDef ? 'var(--brand-border)' : 'var(--border)'}`,
                  color: isDef ? 'var(--primary)' : 'var(--ink)',
                }}
              >
                {isDef ? <Check className="h-3 w-3 shrink-0" aria-hidden="true" /> : null}
                <span>{id}</span>
              </button>
            )
          })}
        </div>
        {errors.models ? <p className={FIELD_ERROR}>{errors.models}</p> : null}

        {probedModels.length > 0 ? (
          <div className="space-y-1.5 pt-1">
            <p className="text-xs text-[var(--secondary)]">已获取到的模型（点按增删）：</p>
            <div className="flex flex-wrap gap-1.5">
              {probedModels.map((id) => {
                const enabled = modelIds.includes(id)
                return (
                  <button
                    key={id}
                    type="button"
                    onClick={() => toggleModelId(id)}
                    className="inline-flex h-8 items-center rounded-control border border-[var(--border)] px-2.5 text-xs transition-colors"
                    style={{
                      background: enabled ? 'var(--panel-bg)' : 'var(--surface-soft)',
                      color: enabled ? 'var(--primary)' : 'var(--secondary)',
                    }}
                  >
                    {enabled ? '✓ ' : '+ '}
                    {id}
                  </button>
                )
              })}
            </div>
          </div>
        ) : null}

        <div className="flex items-center gap-2 pt-1">
          <input
            value={customModelInput}
            onChange={(event) => setCustomModelInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                addCustomModel()
              }
            }}
            placeholder="输入其他模型名称…"
            aria-label="补充模型名称"
            className="h-8 min-w-0 flex-1 rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-2.5 text-xs text-[var(--ink)] outline-none"
          />
          <Button type="button" variant="secondary" className="h-8 min-h-0 px-2.5 text-xs" onClick={addCustomModel}>
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            添加
          </Button>
        </div>
      </div>

      {/* 折叠高级连接参数 */}
      <div className="border-t border-[var(--border-soft)] pt-3">
        <button
          type="button"
          onClick={() => setAdvancedOpen((prev) => !prev)}
          className="inline-flex items-center gap-1 text-xs font-medium text-[var(--secondary)] hover:text-[var(--ink)]"
        >
          {advancedOpen ? (
            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          高级连接参数
        </button>

        {advancedOpen ? (
          <div className="mt-3 space-y-3 rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-3.5">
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
                className={CONTROL}
                aria-invalid={errors.models ? true : undefined}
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
          className="flex items-center gap-2 rounded-card bg-[var(--success-bg)] px-4 py-2.5 text-sm text-[var(--success-text)]"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>配置已保存。</span>
        </p>
      ) : null}

      {probe ? (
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
            ? '正在测试连接并获取模型…'
            : probe.status === 'done'
              ? describeConnectionTest(probe.result)
              : `连接测试失败：${probe.message}`}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary" disabled={saving || deleting}>
            {saving ? '保存中…' : '保存配置'}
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
    </form>
  )
}
