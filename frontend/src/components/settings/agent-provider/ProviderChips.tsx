import { Button } from '@/components/ui/button'
import type { AgentProvider } from '@/lib/api-types'
import { providerDomain } from './provider-form'

/**
 * Provider 选择器：横向 chip 列表 + 「添加提供商」。
 *
 * 形态来自 `docs/ux` 的 IA 调研（`PROVIDER-SETTINGS-IA.md` C2）：provider 是数据，
 * 数量可变，所以不做「每个 provider 一个顶级标签」，也不做双列 master-detail；
 * 主区最窄约 730px，单列「列表 + 一张详情」在该宽度下已验证可读。
 *
 * 选中态用 `aria-pressed` + 边框，不用 primary 按钮：详情卡里的「保存」才是本页
 * 唯一的 primary。
 */

interface ProviderChipsProps {
  providers: AgentProvider[]
  selectedId: string | null
  creating: boolean
  onSelect: (providerId: string) => void
  onAdd: () => void
  onImport: () => void
}

export function ProviderChips({
  providers,
  selectedId,
  creating,
  onSelect,
  onAdd,
  onImport,
}: ProviderChipsProps) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div role="group" aria-label="Provider 列表" className="flex flex-wrap gap-2">
        {providers.map((provider) => {
          const selected = !creating && provider.providerId === selectedId
          return (
            <button
              key={provider.providerId}
              type="button"
              aria-pressed={selected}
              data-testid={`provider-chip-${provider.providerId}`}
              onClick={() => onSelect(provider.providerId)}
              className={`inline-flex min-h-10 items-center gap-2 rounded-control border px-3 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] ${
                selected
                  ? 'border-[var(--primary)] bg-[var(--surface-soft)] text-[var(--primary-dark)]'
                  : 'border-[var(--border)] text-[var(--secondary)] hover:bg-[var(--state-hover)]'
              }`}
            >
              <span className="font-medium">{provider.name}</span>
              <span className="text-xs text-[var(--muted)]">{providerDomain(provider.baseUrl)}</span>
            </button>
          )
        })}
        <Button type="button" variant="secondary" onClick={onAdd} aria-pressed={creating}>
          ＋ 添加提供商
        </Button>
      </div>
      <Button type="button" variant="secondary" onClick={onImport}>
        从 models.json 导入
      </Button>
    </div>
  )
}
