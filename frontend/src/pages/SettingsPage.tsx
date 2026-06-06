import { AdvancedRetrievalSettings } from '@/components/settings/AdvancedRetrievalSettings'
import { DeepSeekSettingsCard } from '@/components/settings/DeepSeekSettingsCard'
import { DocumentSettingsCard } from '@/components/settings/DocumentSettingsCard'
import { RetrievalModeCard } from '@/components/settings/RetrievalModeCard'
import { mockSettings } from '@/mock/settings'

export function SettingsPage() {
  return (
    <div className="mx-auto max-w-[1040px] space-y-6">
      <section className="space-y-3 rounded-[32px] border border-[var(--border)] bg-[color:rgba(255,255,255,0.55)] px-6 py-7 shadow-[0_12px_28px_rgba(17,24,39,0.03)] backdrop-blur-sm sm:px-8">
        <p className="text-sm font-medium tracking-[0.18em] text-[var(--primary)]">本地配置</p>
        <div className="space-y-2">
          <h1 className="text-[2rem] font-semibold tracking-[0.01em] text-[var(--ink)]">设置</h1>
          <p className="max-w-2xl text-sm leading-7 text-[var(--secondary)]">
            管理知返工作室的本地配置。当前页面仅展示静态结构，不保存真实 API、检索与存储参数。
          </p>
        </div>
      </section>

      <section className="space-y-3">
        <div className="px-1">
          <p className="text-sm font-medium uppercase tracking-[0.16em] text-[var(--primary)]">
            智能能力配置
          </p>
        </div>
        <DeepSeekSettingsCard settings={mockSettings.deepseek} />
      </section>

      <RetrievalModeCard mode={mockSettings.retrieval.mode} />
      <AdvancedRetrievalSettings retrieval={mockSettings.retrieval} />
      <DocumentSettingsCard settings={mockSettings.document} />
    </div>
  )
}
