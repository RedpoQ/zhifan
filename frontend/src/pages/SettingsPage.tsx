import { SettingsPlaceholder } from '@/components/settings/SettingsPlaceholder'
import { mockSettings } from '@/mock/settings'

export function SettingsPage() {
  return (
    <div className="space-y-6">
      <SettingsPlaceholder
        title="设置"
        items={[
          { label: 'API 地址', value: mockSettings.deepseek.apiBaseUrl },
          { label: '默认模型', value: mockSettings.deepseek.defaultModel },
          { label: '高质量模型', value: mockSettings.deepseek.qualityModel },
          { label: '当前检索模式', value: mockSettings.retrieval.mode },
          { label: '布局状态', value: '设置页不显示右侧原文出处' },
        ]}
      />
    </div>
  )
}
