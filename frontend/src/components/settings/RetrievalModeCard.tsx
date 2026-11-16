import { Search } from 'lucide-react'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'

type RetrievalModeCardProps = {
  mode: string
}

export function RetrievalModeCard({ mode }: RetrievalModeCardProps) {
  return (
    <section className={`${SURFACE_SECTION} p-6`}>
      <div className="flex items-center gap-3">
        <div className="flex h-11 w-11 items-center justify-center rounded-card bg-[var(--surface-soft)] text-[var(--primary)]">
          <Search className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-lg font-semibold text-[var(--ink)]">资料检索</h2>
          <p className="text-sm text-[var(--muted)]">当前模式：{mode}</p>
        </div>
      </div>

      <div className={`mt-6 ${SURFACE_BLOCK} px-5 py-5`}>
        <p className="text-sm leading-7 text-[var(--secondary)]">
          第一版默认使用本地关键词检索查找原文出处，无需额外配置。
        </p>
      </div>
    </section>
  )
}
