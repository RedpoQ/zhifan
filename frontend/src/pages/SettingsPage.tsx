import { useEffect, useState } from 'react'

import { getSettings } from '@/lib/api'
import { AdvancedRetrievalSettings } from '@/components/settings/AdvancedRetrievalSettings'
import { DeepSeekSettingsCard } from '@/components/settings/DeepSeekSettingsCard'
import { DocumentSettingsCard } from '@/components/settings/DocumentSettingsCard'
import { RetrievalModeCard } from '@/components/settings/RetrievalModeCard'
import type { SettingsResponse } from '@/lib/api-types'

export function SettingsPage() {
  const [settings, setSettings] = useState<SettingsResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true

    async function loadSettings() {
      try {
        const response = await getSettings()

        if (active) {
          setSettings(response)
          setError(false)
        }
      } catch {
        if (active) {
          setError(true)
        }
      } finally {
        if (active) {
          setLoading(false)
        }
      }
    }

    void loadSettings()

    return () => {
      active = false
    }
  }, [])

  if (loading) {
    return <p className="text-sm text-[var(--secondary)]">正在加载数据...</p>
  }

  if (error || !settings) {
    return <p className="text-sm text-[var(--error-text)]">数据加载失败，请确认后端服务已启动。</p>
  }

  return (
    <div className="mx-auto max-w-[1040px] space-y-6">
      <section className="space-y-3 rounded-[32px] border border-[var(--border)] bg-[color:rgba(255,255,255,0.55)] px-6 py-7 shadow-[0_12px_28px_rgba(17,24,39,0.03)] backdrop-blur-sm sm:px-8">
        <p className="text-sm font-medium tracking-[0.18em] text-[var(--primary)]">本地配置</p>
        <div className="space-y-2">
          <h1 className="text-[2rem] font-semibold tracking-[0.01em] text-[var(--ink)]">设置</h1>
          <p className="max-w-2xl text-sm leading-7 text-[var(--secondary)]">
            管理知返工作室的本地配置。当前页面使用 mock API 联调数据，不保存真实 API、检索与存储参数。
          </p>
        </div>
      </section>

      <section className="space-y-3">
        <div className="px-1">
          <p className="text-sm font-medium uppercase tracking-[0.16em] text-[var(--primary)]">
            智能能力配置
          </p>
        </div>
        <DeepSeekSettingsCard settings={settings.deepseek} />
      </section>

      <RetrievalModeCard mode={settings.retrieval.currentMode} />
      <AdvancedRetrievalSettings retrieval={settings.retrieval.advancedRetrieval} />
      <DocumentSettingsCard settings={settings.documentSettings} />
    </div>
  )
}
