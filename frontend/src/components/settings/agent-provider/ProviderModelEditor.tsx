import { useState } from 'react'
import { Check, Circle, Plus, Search, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'

/**
 * 模型选择区：三个动作各有自己的入口，不复用同一个点击。
 *
 * - 「设为默认」= 只改默认模型，不改启用集合；
 * - 「启用」= 只往启用集合里加，不改默认（除非当前还没默认）；
 * - 「移除」= 只减，绝不顺带改别的模型。
 *
 * 预设/探测结果一律只作为推荐候选渲染在这里：没有任何模型因为「选了这家厂商」
 * 或「探测成功」就自动进入启用集合。
 */

/**
 * 启用 + 推荐总数超过这个数才显示搜索框：只有两三个模型时搜索框只是噪音。
 * 未导出，避免与组件同模块的具名导出影响 fast-refresh 约定。
 */
const MODEL_FILTER_THRESHOLD = 8

const ROW =
  'group flex min-h-10 items-center gap-2 rounded-control border px-2 py-1 transition-colors'
const ROW_BUTTON =
  'flex min-w-0 flex-1 items-center gap-2 rounded-control px-1 text-left text-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'
const ICON_BUTTON =
  'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-control text-[var(--secondary)] opacity-75 transition-opacity duration-[var(--duration-micro)] group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 hover:bg-[var(--error-bg)] hover:text-[var(--error-text)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'
const CANDIDATE =
  'inline-flex min-h-8 items-center gap-1 rounded-control border border-[var(--border)] bg-[var(--surface-soft)] px-3 text-xs text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

interface ProviderModelEditorProps {
  /** 表单 id 前缀，用于关联提示文案。 */
  fieldId: string
  /** 已启用模型（`modelsText` 解析结果）。 */
  enabledModels: string[]
  /** 当前默认模型 id；空串表示还没设默认。 */
  defaultModelId: string
  /** 推荐候选：预设里核对过的 id ∪ 已验证的探测结果。已启用的由本组件过滤掉。 */
  recommendedModels: string[]
  /**
   * 候选是否来自该服务商 `/models` 的真实返回（且地址未改）。
   *
   * `false` 时这一区明确标「未验证」：预设里没有核对过的模型 id 时，
   * 用户看到的候选要么为空、要么是他自己填的，不能看起来像「已可用」（#75/#153）。
   */
  modelsVerified?: boolean
  /** 校验错误：仅在零模型时出现。 */
  error?: string
  onSetDefault: (id: string) => void
  onRemove: (id: string) => void
  onAdd: (id: string) => void
}

function normalizeQuery(query: string): string {
  return query.trim().toLowerCase()
}

export function ProviderModelEditor({
  fieldId,
  enabledModels,
  defaultModelId,
  recommendedModels,
  modelsVerified = false,
  error,
  onSetDefault,
  onRemove,
  onAdd,
}: ProviderModelEditorProps) {
  const [query, setQuery] = useState('')
  const [customModelInput, setCustomModelInput] = useState('')

  const candidates = recommendedModels.filter((id) => !enabledModels.includes(id))
  const normalized = normalizeQuery(query)
  const visibleEnabled = normalized
    ? enabledModels.filter((id) => id.toLowerCase().includes(normalized))
    : enabledModels
  const visibleCandidates = normalized
    ? candidates.filter((id) => id.toLowerCase().includes(normalized))
    : candidates
  const showFilter = enabledModels.length + candidates.length > MODEL_FILTER_THRESHOLD
  const nothingMatched = normalized !== '' && visibleEnabled.length === 0 && visibleCandidates.length === 0

  function addCustomModel() {
    const id = customModelInput.trim()
    if (!id) return
    if (!enabledModels.includes(id)) onAdd(id)
    setCustomModelInput('')
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-medium text-[var(--ink)]">
          已启用模型
          <span className="ml-1 font-normal text-[var(--secondary)]">（{enabledModels.length}）</span>
        </span>
        <span className="flex items-center gap-2">
          <span
            data-testid="models-verified-state"
            data-verified={modelsVerified ? 'true' : 'false'}
            className="rounded-control px-2 py-1 text-xs font-medium"
            style={
              modelsVerified
                ? { background: 'var(--success-bg)', color: 'var(--success-text)' }
                : { background: 'var(--surface-soft)', color: 'var(--secondary)' }
            }
          >
            {modelsVerified ? '模型列表已验证' : '未验证'}
          </span>
          <span data-testid="default-model-readout" className="text-[var(--secondary)]">
            默认：{defaultModelId || '未设置'}
          </span>
        </span>
      </div>

      {showFilter ? (
        <div className="flex items-center gap-2 rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-2 py-2 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-[var(--ring)]">
          <Icon icon={Search} className="shrink-0 text-[var(--outline)]" />
          <input
            id={`${fieldId}-model-search`}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索模型 ID…"
            aria-label="搜索模型"
            className="w-full bg-transparent text-xs text-[var(--ink)] focus-visible:outline-none"
          />
          {query ? (
            <button
              type="button"
              onClick={() => setQuery('')}
              aria-label="清除模型搜索"
              title="清除搜索"
              className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-control text-[var(--secondary)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            >
              <Icon icon={X} />
            </button>
          ) : null}
        </div>
      ) : null}

      {!modelsVerified && enabledModels.length > 0 ? (
        <p
          data-testid="models-unverified-note"
          className="rounded-control bg-[var(--surface-soft)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
        >
          模型列表尚未通过该服务商校验：填写密钥后会自动探测可用模型，也可保存后点「测试连接并获取模型」核对。
        </p>
      ) : null}

      {enabledModels.length === 0 ? (
        <p
          data-testid={modelsVerified ? 'models-empty-guide' : 'models-unverified-note'}
          className="rounded-control bg-[var(--surface-soft)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
        >
          填写密钥后会自动读取可用模型列表；也可以先从下方推荐中点「+」启用一个模型再保存。
        </p>
      ) : visibleEnabled.length === 0 ? (
        <p className="px-1 text-xs text-[var(--secondary)]">已启用的模型都不匹配「{query.trim()}」。</p>
      ) : (
        <ul data-testid="enabled-model-list" className="space-y-2" aria-label="已启用模型">
          {visibleEnabled.map((id) => {
            const isDefault = defaultModelId === id
            return (
              <li
                key={id}
                data-model-id={id}
                data-default={isDefault ? 'true' : 'false'}
                className={ROW}
                style={{
                  background: isDefault ? 'var(--secondary-container)' : 'var(--panel-bg)',
                  borderColor: isDefault ? 'var(--brand-border)' : 'var(--border)',
                }}
              >
                <button
                  type="button"
                  onClick={() => onSetDefault(id)}
                  aria-label={`设为默认 ${id}`}
                  aria-pressed={isDefault}
                  title={isDefault ? '当前默认模型' : '设为默认模型'}
                  className={ROW_BUTTON}
                  style={{ color: isDefault ? 'var(--primary)' : 'var(--ink)' }}
                >
                  <Icon
                    icon={isDefault ? Check : Circle}
                    className={isDefault ? 'shrink-0' : 'shrink-0 text-[var(--outline)]'}
                  />
                  <span className="min-w-0 truncate">{id}</span>
                  {isDefault ? (
                    <span className="shrink-0 rounded-control bg-[var(--panel-bg)] px-2 py-1 text-xs text-[var(--primary)]">
                      默认
                    </span>
                  ) : null}
                </button>
                <button
                  type="button"
                  onClick={() => onRemove(id)}
                  aria-label={`移除 ${id}`}
                  title={`移除 ${id}`}
                  className={ICON_BUTTON}
                >
                  <Icon icon={X} />
                </button>
              </li>
            )
          })}
        </ul>
      )}
      {error ? (
        <p id={`${fieldId}-models-error`} role="alert" className="text-xs text-[var(--error-text)]">
          {error}
        </p>
      ) : null}

      {visibleCandidates.length > 0 ? (
        <div className="space-y-2">
          <p className="text-xs text-[var(--secondary)]">
            {modelsVerified
              ? normalized
                ? `匹配「${query.trim()}」的可用模型`
                : '可用模型列表'
              : normalized
                ? `匹配「${query.trim()}」的推荐模型`
                : '推荐模型'}
            <span className="ml-1">（点击「+」启用，不会自动启用）</span>
          </p>
          <div
            data-testid="recommended-model-list"
            className="flex max-h-40 flex-wrap gap-2 overflow-y-auto rounded-card border border-[var(--border-soft)] bg-[var(--surface)] p-2.5"
          >
            {visibleCandidates.map((id) => (
              <button
                key={id}
                type="button"
                onClick={() => onAdd(id)}
                aria-label={`启用 ${id}`}
                title={`启用 ${id}`}
                className={CANDIDATE}
              >
                <Icon icon={Plus} className="shrink-0" />
                {id}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {nothingMatched ? (
        <p className="px-1 text-xs text-[var(--secondary)]">没有匹配的模型 ID，可清除搜索或直接添加。</p>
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
          className="h-8 min-w-0 flex-1 rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 text-xs text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
        />
        <Button type="button" variant="secondary" className="h-8 min-h-0 px-3 text-xs" onClick={addCustomModel}>
          <Icon icon={Plus} />
          添加
        </Button>
      </div>
    </div>
  )
}
