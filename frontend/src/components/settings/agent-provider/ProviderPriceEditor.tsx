import { useEffect, useId, useState } from 'react'

import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK } from '@/components/ui/surface'
import {
  deleteAgentProviderPrice,
  listAgentProviderPrices,
  setAgentProviderPrice,
} from '@/lib/api'
import type { AgentProvider, AgentProviderPrice } from '@/lib/api-types'
import { formatPricePerMtok } from './format'

/**
 * 计费：一个 `(Provider, 模型)` 一条，币种与版本跟价格一起保存。
 *
 * 价格是估算费用的唯一来源：没有价格就显示「未配置价格」，绝不补 0。
 * 删除只删这一条价格，不动 Provider 本身；Provider 被删除时后端按 CASCADE
 * 一起删除它的价格行。
 */

const CONTROL =
  'min-h-10 w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

/**
 * 价格快照带着它属于哪个 Provider：切换 Provider 时直接比较 `providerId` 就能得到
 * 「正在读取」，不必在 effect 里同步 setState（React 19 lint：effect 内同步 setState
 * 会造成级联渲染）。
 */
type PricesState =
  | { providerId: string; status: 'ready'; prices: AgentProviderPrice[] }
  | { providerId: string; status: 'error'; message: string }

interface PriceDraft {
  inputPerMtok: string
  outputPerMtok: string
  currency: string
  priceVersion: string
}

const DEFAULT_PRICE_VERSION = 'manual'

function draftFromPrice(price: AgentProviderPrice | undefined): PriceDraft {
  return {
    inputPerMtok: price ? String(price.inputPerMtok) : '',
    outputPerMtok: price ? String(price.outputPerMtok) : '',
    currency: price?.currency ?? 'CNY',
    priceVersion: price?.priceVersion ?? DEFAULT_PRICE_VERSION,
  }
}

function parseAmount(value: string): number | null {
  const trimmed = value.trim()
  if (!trimmed) return null
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null
}

interface ProviderPriceEditorProps {
  provider: AgentProvider | undefined
}

export function ProviderPriceEditor({ provider }: ProviderPriceEditorProps) {
  const fieldId = useId()
  const [state, setState] = useState<PricesState | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState<PriceDraft>(draftFromPrice(undefined))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const active = provider && state?.providerId === provider.providerId ? state : null
  const loading = provider !== undefined && active === null

  useEffect(() => {
    if (!provider) return
    const providerId = provider.providerId
    let cancelled = false
    listAgentProviderPrices(providerId)
      .then((response) => {
        if (!cancelled) setState({ providerId, status: 'ready', prices: response.prices })
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setState({
            providerId,
            status: 'error',
            message: reason instanceof Error ? reason.message : '读取价格失败',
          })
        }
      })
    return () => {
      cancelled = true
    }
  }, [provider])

  const prices = active?.status === 'ready' ? active.prices : []
  const priceByModel = new Map(prices.map((price) => [price.modelId, price]))

  function startEditing(modelId: string) {
    setEditing(modelId)
    setDraft(draftFromPrice(priceByModel.get(modelId)))
    setError(null)
  }

  async function save(modelId: string) {
    if (!provider || saving) return
    const input = parseAmount(draft.inputPerMtok)
    const output = parseAmount(draft.outputPerMtok)
    const currency = draft.currency.trim()
    const priceVersion = draft.priceVersion.trim()
    if (input === null || output === null) {
      setError('输入与输出价格都要是非负数字（每百万 token）')
      return
    }
    if (!currency) {
      setError('请填写币种，例如 CNY 或 USD')
      return
    }
    if (!priceVersion) {
      setError('请填写价格版本，便于日后分辨这份价格从哪来')
      return
    }

    setSaving(true)
    setError(null)
    try {
      const saved = await setAgentProviderPrice(provider.providerId, {
        modelId,
        inputPerMtok: input,
        outputPerMtok: output,
        currency,
        priceVersion,
      })
      setState((current) => {
        const existing = current?.status === 'ready' ? current.prices : []
        const next = existing.filter((price) => price.modelId !== saved.modelId)
        return { providerId: provider.providerId, status: 'ready', prices: [...next, saved] }
      })
      setEditing(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存价格失败，请稍后重试')
    } finally {
      setSaving(false)
    }
  }

  async function remove(price: AgentProviderPrice) {
    if (!provider) return
    setError(null)
    try {
      await deleteAgentProviderPrice(provider.providerId, price.modelId)
      setState((current) => {
        const existing = current?.status === 'ready' ? current.prices : []
        return {
          providerId: provider.providerId,
          status: 'ready',
          prices: existing.filter((item) => item.modelId !== price.modelId),
        }
      })
      if (editing === price.modelId) setEditing(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '删除价格失败，请稍后重试')
    }
  }

  if (!provider) {
    return (
      <div className={`${SURFACE_BLOCK} px-4 py-4`}>
        <p className="text-sm leading-6 text-[var(--secondary)]">
          先添加 Provider 才能为它的模型配置价格。没有价格时，用量里的费用显示为「未配置价格」。
        </p>
      </div>
    )
  }

  return (
    <div className="space-y-3">
      <p className="text-sm leading-6 text-[var(--secondary)]">
        填写每百万 token 的输入/输出价格，仅用于估算费用，不会改变调用行为。
      </p>

      {loading ? <p className="text-sm text-[var(--secondary)]">正在读取价格…</p> : null}
      {active?.status === 'error' ? (
        <p role="alert" className="rounded-card bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]">
          {active.message}
        </p>
      ) : null}

      <ul className="space-y-3">
        {provider.models.map((model) => {
          const price = priceByModel.get(model.id)
          return (
            <li key={model.id} className="border-b border-[var(--border)] py-3 last:border-b-0">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <p className="break-words font-mono text-sm text-[var(--ink)]">{model.id}</p>
                  <p className="mt-1 text-sm text-[var(--secondary)]" data-testid={`price-${model.id}`}>
                    {price
                      ? `输入 ${formatPricePerMtok(price.inputPerMtok, price.currency)} · 输出 ${formatPricePerMtok(price.outputPerMtok, price.currency)} · 版本 ${price.priceVersion}`
                      : '未配置价格'}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button type="button" variant="secondary" onClick={() => startEditing(model.id)}>
                    {price ? '编辑价格' : '设置价格'}
                  </Button>
                  {price ? (
                    <Button type="button" variant="ghost" onClick={() => void remove(price)}>
                      删除价格
                    </Button>
                  ) : null}
                </div>
              </div>

              {editing === model.id ? (
                <form
                  className="mt-3 space-y-3"
                  onSubmit={(event) => {
                    event.preventDefault()
                    void save(model.id)
                  }}
                >
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label htmlFor={`${fieldId}-input-${model.id}`} className="mb-1 block text-sm font-medium">
                        输入价（每百万 token）
                      </label>
                      <input
                        id={`${fieldId}-input-${model.id}`}
                        type="number"
                        min="0"
                        step="0.0001"
                        value={draft.inputPerMtok}
                        onChange={(event) => setDraft({ ...draft, inputPerMtok: event.target.value })}
                        className={CONTROL}
                      />
                    </div>
                    <div>
                      <label htmlFor={`${fieldId}-output-${model.id}`} className="mb-1 block text-sm font-medium">
                        输出价（每百万 token）
                      </label>
                      <input
                        id={`${fieldId}-output-${model.id}`}
                        type="number"
                        min="0"
                        step="0.0001"
                        value={draft.outputPerMtok}
                        onChange={(event) => setDraft({ ...draft, outputPerMtok: event.target.value })}
                        className={CONTROL}
                      />
                    </div>
                    <div>
                      <label htmlFor={`${fieldId}-currency-${model.id}`} className="mb-1 block text-sm font-medium">
                        币种
                      </label>
                      <input
                        id={`${fieldId}-currency-${model.id}`}
                        value={draft.currency}
                        onChange={(event) => setDraft({ ...draft, currency: event.target.value })}
                        className={CONTROL}
                      />
                    </div>
                    <div>
                      <label htmlFor={`${fieldId}-version-${model.id}`} className="mb-1 block text-sm font-medium">
                        价格版本
                      </label>
                      <input
                        id={`${fieldId}-version-${model.id}`}
                        value={draft.priceVersion}
                        onChange={(event) => setDraft({ ...draft, priceVersion: event.target.value })}
                        className={CONTROL}
                      />
                    </div>
                  </div>
                  {error ? (
                    <p role="alert" className="text-sm text-[var(--error-text)]">
                      {error}
                    </p>
                  ) : null}
                  <div className="flex justify-end gap-2">
                    <Button type="button" variant="ghost" onClick={() => setEditing(null)} disabled={saving}>
                      取消
                    </Button>
                    <Button type="submit" variant="secondary" disabled={saving}>
                      {saving ? '保存中...' : '保存价格'}
                    </Button>
                  </div>
                </form>
              ) : null}
            </li>
          )
        })}
      </ul>

      {error && !editing ? (
        <p role="alert" className="rounded-card bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]">
          {error}
        </p>
      ) : null}
    </div>
  )
}
