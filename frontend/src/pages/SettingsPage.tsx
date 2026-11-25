import { useState } from 'react'
import { Check, CheckCircle2, RotateCcw } from 'lucide-react'

import { AgentProviderSettings } from '@/components/settings/agent-provider/AgentProviderSettings'
import { BackupsCard } from '@/components/settings/BackupsCard'
import { LocalServiceDiagnostics } from '@/components/settings/LocalServiceDiagnostics'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE, SUBSECTION_TITLE } from '@/components/ui/typography'
import { resetChromeLayout, useChromeLayout } from '@/lib/chrome/layout-preferences'
import { commandPaletteShortcutLabel } from '@/lib/chrome/shell-layout'
import {
  setThemePreference,
  THEME_OPTIONS,
  useThemePreference,
} from '@/lib/chrome/theme-preferences'
import { useActiveSettingsSection } from '@/lib/chrome/use-settings-section'
import { cn } from '@/lib/utils'
import { APP_DISPLAY_VERSION } from '@/lib/version'

const CURRENT_CAPABILITIES = [
  '学习线程工作台：把问题、原文摘录、草稿与学习进度收拢在同一条学习线索中',
  '先诊后教与盲区定位：清晰区分提示信息、正式作答判定与 AI 点评',
  '交互式图解：支持步骤拆解、边界对照、结构关系图、代码步进与参数滑块联动',
  '单页图解导出：支持安全导出为单页 HTML，并在系统浏览器中独立预览',
  '单篇资料 PDF / DOCX / Markdown / PPTX 文本提取',
  '本机离线存储与备份核对：未配置模型时仍完整保留读写、笔记与手动复习能力',
]

const SECTION = 'scroll-mt-24 space-y-5'
const DESCRIPTION = 'text-sm leading-relaxed text-[var(--secondary)]'

/**
 * 分类与滚动由 SettingsLayout 拥有；页面只挂载当前分类。
 * 数据读取仍由各区既有组件负责，离开分类时卸载，重新进入时重读。
 * 内部 id 与锚点偏移保留，兼容 ?tab= 与 #hash 深链。
 */
export function SettingsPage() {
  const [layoutReset, setLayoutReset] = useState(false)
  const activeSection = useActiveSettingsSection()
  const layout = useChromeLayout()
  const theme = useThemePreference()
  const shortcutLabel = commandPaletteShortcutLabel()

  return (
    <div className="space-y-6" data-testid="settings-page">
      <PageHeader
        title="知返设置"
        description="管理工作台偏好、模型接入与本机数据，查看运行诊断和版本信息。"
      />

      {activeSection === 'settings-appearance' ? (
        <section id="settings-appearance" aria-labelledby="settings-appearance-heading" className={SECTION}>
          <h2 id="settings-appearance-heading" className={CARD_TITLE}>通用</h2>

          <div className={`${SURFACE_SECTION} space-y-3 p-5`}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1.5">
                <h3 className={SUBSECTION_TITLE}>工作台布局</h3>
                <p className={DESCRIPTION}>
                  左侧栏与右侧 AI 教练面板的展开状态会自动保存在本机；在工作台拖动分隔线可调整宽度，双击分隔线即可恢复默认。
                </p>
              </div>
              <Button
                variant="secondary"
                onClick={() => {
                  resetChromeLayout()
                  setLayoutReset(true)
                }}
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                恢复默认布局
              </Button>
            </div>

            <dl className="flex flex-wrap gap-2 pt-1 text-xs">
              <div className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-1">
                <dt className="text-[var(--muted)]">左侧栏</dt>
                <dd className="font-medium text-[var(--ink)]">
                  {layout.sidebarCollapsed ? '已收起' : '已展开'}
                </dd>
              </div>
              <div className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-1">
                <dt className="text-[var(--muted)]">右侧 AI 教练</dt>
                <dd className="font-medium text-[var(--ink)]">
                  {layout.agentOpen ? '已打开' : '已关闭'}
                </dd>
              </div>
            </dl>

            {layoutReset ? (
              <p
                role="status"
                data-testid="layout-reset-notice"
                className="flex items-start gap-2 rounded-control border border-[var(--border)] bg-[var(--success-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--success-text)]"
              >
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>
                  已恢复默认布局：侧栏与 AI 教练面板的宽度、折叠与开合都回到默认值。资料、笔记与复习记录不受影响。
                </span>
              </p>
            ) : null}
          </div>

          <div className={`${SURFACE_SECTION} divide-y divide-[var(--border-soft)] px-5 py-1 text-sm`}>
            <div className="space-y-3 py-4">
              <div>
                <h3 className={SUBSECTION_TITLE}>外观主题</h3>
                <p className="mt-1 text-xs text-[var(--secondary)]">
                  为长时间阅读与思考设计的多套低刺眼配色，切换后立即生效并保存在本机（也可按 {shortcutLabel} 快速切换）。
                </p>
              </div>
              <div
                role="radiogroup"
                aria-label="外观主题"
                className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3"
              >
                {THEME_OPTIONS.map((option) => {
                  const selected = theme === option.id
                  return (
                    <button
                      key={option.id}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      data-testid={`theme-option-${option.id}`}
                      onClick={() => setThemePreference(option.id)}
                      className={cn(
                        'flex items-center gap-3 rounded-card border px-3 py-2.5 text-left transition-colors',
                        selected
                          ? 'border-[var(--primary)] bg-[var(--brand-blue-soft)]'
                          : 'border-[var(--border)] bg-[var(--panel-bg)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)]',
                      )}
                    >
                      <span
                        aria-hidden="true"
                        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-control border border-[var(--border)]"
                        style={{ backgroundColor: option.swatches.bg }}
                      >
                        <span
                          className="flex h-5 w-5 items-center justify-center rounded-[4px] border border-[var(--border)]"
                          style={{ backgroundColor: option.swatches.panel }}
                        >
                          <span
                            className="h-2.5 w-2.5 rounded-full"
                            style={{ backgroundColor: option.swatches.accent }}
                          />
                        </span>
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-[var(--ink)]">
                          {option.label}
                        </span>
                        <span className="block truncate text-xs text-[var(--secondary)]">
                          {option.description}
                        </span>
                      </span>
                      {selected ? (
                        <Check className="h-4 w-4 shrink-0 text-[var(--primary)]" aria-hidden="true" />
                      ) : null}
                    </button>
                  )
                })}
              </div>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 py-3.5">
              <div>
                <p className="font-medium text-[var(--ink)]">界面语言</p>
                <p className="text-xs text-[var(--secondary)]">当前版本提供简体中文界面</p>
              </div>
              <span className="rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-2.5 py-1 text-xs font-medium text-[var(--ink)]">
                简体中文
              </span>
            </div>
          </div>
        </section>
      ) : null}

      {activeSection === 'settings-learning' ? (
        <section id="settings-learning" aria-labelledby="settings-learning-heading" className={SECTION}>
          <div>
            <h2 id="settings-learning-heading" className={CARD_TITLE}>AI 与模型</h2>
            <p className={`mt-1.5 ${DESCRIPTION}`}>
              连接你的 AI 模型服务，用于学习教练对话、出题检验与交互图解。未配置模型时，资料阅读、笔记记录与手动复习仍可正常使用。
            </p>
          </div>
          <AgentProviderSettings />
        </section>
      ) : null}

      {activeSection === 'settings-data' ? (
        <section id="settings-data" aria-labelledby="settings-data-heading" className={SECTION}>
          <h2 id="settings-data-heading" className={CARD_TITLE}>数据与备份</h2>
          <div className={`${SURFACE_SECTION} space-y-1.5 p-5`}>
            <h3 className={SUBSECTION_TITLE}>本机存储</h3>
            <p className={DESCRIPTION}>
              你的资料、学习记录、笔记、目标与复习进度全部保存在当前设备本地。模型密钥与学习数据分开保存，界面中只显示脱敏占位，不会回显明文。
            </p>
          </div>
          <BackupsCard />
        </section>
      ) : null}

      {activeSection === 'settings-service' ? (
        <section id="settings-service" aria-labelledby="settings-service-heading" className={SECTION}>
          <div>
            <h2 id="settings-service-heading" className={CARD_TITLE}>运行与诊断</h2>
            <p className={`mt-1.5 ${DESCRIPTION}`}>
              查看本地服务运行状态与排障日志；服务由程序自动维护，此处仅供查看。
            </p>
          </div>
          <LocalServiceDiagnostics />
        </section>
      ) : null}

      {activeSection === 'settings-about' ? (
        <section id="settings-about" aria-labelledby="settings-about-heading" className={SECTION}>
          <h2 className={CARD_TITLE}>关于</h2>
          <article className={`${SURFACE_SECTION} space-y-2 p-5`}>
            <span className="inline-flex rounded-full bg-[var(--brand-blue-soft)] px-2.5 py-0.5 text-xs font-semibold text-[var(--primary)]">
              当前版本
            </span>
            <h3 id="settings-about-heading" className="text-xl font-semibold text-[var(--ink)]">
              {APP_DISPLAY_VERSION} 桌面版
            </h3>
            <p className={DESCRIPTION}>
              知返是本地优先的主动学习工作台。你可以在「AI 与模型」中连接自己的模型服务；未配置模型或暂不可用时，本地阅读、笔记与复习功能仍可完整使用。
            </p>
          </article>
          <article className={`${SURFACE_SECTION} p-5`}>
            <h3 className={SUBSECTION_TITLE}>当前核心能力</h3>
            <ul className="mt-3 grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
              {CURRENT_CAPABILITIES.map((item) => (
                <li key={item} className="flex gap-2 text-sm leading-6 text-[var(--secondary)]">
                  <span aria-hidden="true" className="mt-2.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--primary)]" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </article>
        </section>
      ) : null}
    </div>
  )
}
