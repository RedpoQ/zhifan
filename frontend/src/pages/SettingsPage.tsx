import { AgentProviderSettings } from '@/components/settings/agent-provider/AgentProviderSettings'
import { BackupsCard } from '@/components/settings/BackupsCard'
import { GeneralSettings } from '@/components/settings/GeneralSettings'
import { LocalServiceDiagnostics } from '@/components/settings/LocalServiceDiagnostics'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE, SUBSECTION_TITLE } from '@/components/ui/typography'
import { useActiveSettingsSection } from '@/lib/chrome/use-settings-section'
import { navLabelForId } from '@/lib/routes'
import { APP_DISPLAY_VERSION } from '@/lib/version'

const SECTION = 'scroll-mt-24 space-y-6'
const DESCRIPTION = 'text-sm leading-relaxed text-[var(--secondary)]'

/**
 * 分类与滚动由 SettingsLayout 拥有；页面只挂载当前分类。
 * 数据读取仍由各区既有组件负责，离开分类时卸载，重新进入时重读。
 * 内部 id 与锚点偏移保留，兼容 ?tab= 与 #hash 深链。
 */
export function SettingsPage() {
  const activeSection = useActiveSettingsSection()
  if (activeSection === 'settings-appearance') {
    return <div data-testid="settings-page"><GeneralSettings /></div>
  }

  return (
    <div className="space-y-8" data-testid="settings-page">
      <PageHeader title={navLabelForId('settings')} />

      {activeSection === 'settings-learning' ? (
        <section id="settings-learning" aria-labelledby="settings-learning-heading" className={SECTION}>
          <h2 id="settings-learning-heading" className={CARD_TITLE}>AI 与模型</h2>
          <AgentProviderSettings />
        </section>
      ) : null}

      {activeSection === 'settings-data' ? (
        <section id="settings-data" aria-labelledby="settings-data-heading" className={SECTION}>
          <h2 id="settings-data-heading" className={CARD_TITLE}>数据与备份</h2>
          <div className={`${SURFACE_SECTION} space-y-2 p-6 sm:p-8`}>
            <h3 className={SUBSECTION_TITLE}>本机存储</h3>
            <p className={`max-w-[68ch] ${DESCRIPTION}`}>
              资料、学习记录、笔记、目标与复习进度保存在当前设备本地；模型密钥独立保存，界面只显示脱敏占位。
            </p>
          </div>
          <BackupsCard />
        </section>
      ) : null}

      {activeSection === 'settings-service' ? (
        <section id="settings-service" aria-labelledby="settings-service-heading" className={SECTION}>
          <h2 id="settings-service-heading" className={CARD_TITLE}>运行与诊断</h2>
          <LocalServiceDiagnostics />
        </section>
      ) : null}

      {activeSection === 'settings-about' ? (
        <section id="settings-about" aria-labelledby="settings-about-heading" className={SECTION}>
          <h2 className={CARD_TITLE}>关于</h2>
          <article className={`${SURFACE_SECTION} space-y-2 p-6 sm:p-8`}>
            <span className="inline-flex rounded-full bg-[var(--brand-blue-soft)] px-3 py-1 text-xs font-semibold text-[var(--primary)]">
              当前版本
            </span>
            <h3 id="settings-about-heading" className={CARD_TITLE}>
              {APP_DISPLAY_VERSION} 桌面版
            </h3>
            <p className={`max-w-[68ch] ${DESCRIPTION}`}>
              知返是本地优先的主动学习工作台；未配置模型时，本地阅读、笔记与复习仍可完整使用。
            </p>
          </article>
        </section>
      ) : null}
    </div>
  )
}
