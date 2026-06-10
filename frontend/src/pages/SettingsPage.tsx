import { AdvancedRetrievalSettings } from '@/components/settings/AdvancedRetrievalSettings'
import { DeepSeekSettingsCard } from '@/components/settings/DeepSeekSettingsCard'
import { DocumentSettingsCard } from '@/components/settings/DocumentSettingsCard'
import { RetrievalModeCard } from '@/components/settings/RetrievalModeCard'
import { mockSettings } from '@/mock/settings'

export function SettingsPage() {
  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <p className="text-sm font-medium text-[var(--primary-dark)]">设置</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">围绕单文档学习闭环的最小配置</h1>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          当前设置页只展示 v0.1-alpha 需要的模型与资料处理边界，不扩展到账户、团队、同步或复杂知识库能力。
        </p>
      </section>

      <DeepSeekSettingsCard
        settings={{
          apiBaseUrl: mockSettings.deepseek.apiBaseUrl,
          apiKey: mockSettings.deepseek.apiKey,
          defaultModel: mockSettings.deepseek.defaultModel,
          highQualityModel: mockSettings.deepseek.qualityModel,
          thinkingMode: mockSettings.deepseek.thinkingMode,
        }}
      />
      <RetrievalModeCard mode={mockSettings.retrieval.mode} />
      <DocumentSettingsCard
        settings={{
          storagePath: mockSettings.document.storagePath,
          localIndexPath: mockSettings.document.localIndexPath,
          autoExtractMetadata: mockSettings.document.autoExtractMetadata,
        }}
      />
      <AdvancedRetrievalSettings
        retrieval={{
          advancedExpandedByDefault: mockSettings.retrieval.advancedExpandedByDefault,
          semanticRetrievalEnabled: mockSettings.retrieval.semanticRetrievalEnabled,
          provider: mockSettings.retrieval.provider,
          providerOptions: mockSettings.retrieval.providerOptions,
          apiBaseUrl: mockSettings.retrieval.apiBaseUrl,
          apiKey: mockSettings.retrieval.apiKey,
          modelName: mockSettings.retrieval.modelName,
          topK: mockSettings.retrieval.topK,
          chunkSize: mockSettings.retrieval.chunkSize,
          chunkOverlap: mockSettings.retrieval.chunkOverlap,
        }}
      />
    </div>
  )
}
