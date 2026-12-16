import { useState, type ReactNode } from 'react'
import { Check } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { Kbd } from '@/components/ui/kbd'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_GROUP } from '@/components/ui/surface'
import { resetChromeLayout, setAgentOpen, useChromeLayout } from '@/lib/chrome/layout-preferences'
import { READING_FONT_SIZES, setReadingFontSize, useReadingFontSize } from '@/lib/chrome/reading-preferences'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { setThemePreference, THEME_OPTIONS, useThemePreference } from '@/lib/chrome/theme-preferences'
import { cn } from '@/lib/utils'

const ROWS = `${SURFACE_GROUP} divide-y divide-[var(--border-soft)]`
const CHOICES = 'inline-flex shrink-0 gap-1 rounded-control bg-[var(--surface-soft)] p-1 text-xs'
const CHOICE = 'flex min-h-6 min-w-9 items-center justify-center rounded-[6px] px-2 text-[var(--secondary)] hover:text-[var(--ink)] peer-focus-visible:outline-2 peer-focus-visible:outline-[var(--ring)] peer-checked:bg-[var(--panel-bg)] peer-checked:font-semibold peer-checked:text-[var(--ink)] peer-checked:shadow-sm'

function SettingsGroup({ title, children, flat = false }: { title: string; children: ReactNode; flat?: boolean }) {
  return (
    <section className="space-y-2">
      <h2 className="pl-1 text-sm font-semibold text-[var(--secondary)]">{title}</h2>
      <div className={flat ? undefined : ROWS}>{children}</div>
    </section>
  )
}

function SettingsRow({ label, description, action }: { label: string; description?: ReactNode; action: ReactNode }) {
  return (
    <div className="flex min-h-[68px] flex-wrap items-center justify-between gap-x-3 gap-y-2 px-4 py-3">
      <div className="min-w-0 flex-1 basis-44">
        <p className="text-sm font-medium text-[var(--ink)]">{label}</p>
        {description ? <p className="mt-1 text-detail text-[var(--secondary)]">{description}</p> : null}
      </div>
      {action}
    </div>
  )
}

function ThemeCards() {
  const theme = useThemePreference()
  return (
    <div role="radiogroup" aria-label="外观主题" data-testid="reading-theme-options"
      className="grid grid-cols-2 gap-3 min-[460px]:grid-cols-3 min-[970px]:grid-cols-5">
      {THEME_OPTIONS.map((option) => {
        const selected = theme === option.id
        return (
          <label key={option.id} className="relative min-w-0 cursor-pointer">
            <input type="radio" name="reading-theme" aria-label={option.label}
              aria-checked={selected} checked={selected} title={option.description}
              data-testid={`theme-option-${option.id}`} className="peer sr-only"
              onChange={() => setThemePreference(option.id)} />
            <span className={cn(
              'flex h-full min-w-0 flex-col gap-2 rounded-card border p-2 text-xs text-[var(--ink)] peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[var(--ring)]',
              selected
                ? 'border-[var(--primary)] bg-[var(--brand-blue-soft)] text-[var(--primary)]'
                : 'border-[var(--border)] bg-[var(--panel-bg)] shadow-sm hover:border-[var(--border-strong)]',
            )}>
              <span
                aria-hidden="true"
                className="relative block h-[60px] overflow-hidden rounded-[6px] border border-[var(--border-soft)] px-4 pt-3"
                style={
                  option.id === 'system'
                    ? { background: 'linear-gradient(90deg, #F5F6F8 50%, #14181F 50%)' }
                    : { backgroundColor: option.swatches.bg }
                }
              >
                <span
                  className="block min-h-12 rounded-t-[6px] px-2.5 pt-1"
                  style={
                    option.id === 'system'
                      ? { background: 'linear-gradient(90deg, #FFFFFF 50%, #1E242E 50%)', color: option.swatches.accent }
                      : { backgroundColor: option.swatches.panel, color: option.swatches.accent }
                  }
                >
                  <strong className="block text-base leading-5">Aa</strong>
                  <span className="mt-1 block h-[3px] w-[90%] bg-current opacity-40" />
                  <span className="mt-1 block h-[3px] w-[58%] bg-current opacity-40" />
                </span>
              </span>
              <span className="flex items-center justify-between gap-1 px-1 leading-[18px]">
                <span>{option.label}</span>
                {selected ? <Icon icon={Check} className="size-4 shrink-0" /> : null}
              </span>
            </span>
          </label>
        )
      })}
    </div>
  )
}

const NOT_AVAILABLE = <span className="text-detail text-[var(--secondary)]">尚未提供</span>

const SHORTCUTS = [
  ['查找与跳转', 'K'],
  ['展开或收起导航', 'B'],
  ['打开或收起教练', '\\'],
  ['切换学习视图', '1 / 2 / 3'],
  ['向教练发送消息', 'Enter'],
  ['打开设置', ','],
  ['关闭当前面板', null],
] as const

export function GeneralSettings() {
  const [layoutReset, setLayoutReset] = useState(false)
  const { agentOpen } = useChromeLayout()
  const fontSize = useReadingFontSize()

  return (
    <section id="settings-appearance" aria-label="通用" className="scroll-mt-24 space-y-6">
      <PageHeader title="通用" actions={<span className="text-detail text-[var(--secondary)]">更改即时生效</span>} />

      <SettingsGroup title="阅读外观" flat>
        <ThemeCards />
      </SettingsGroup>

      <SettingsGroup title="桌面与阅读">
        <SettingsRow label="正文字号"
          description={<span style={{ fontSize }} className="leading-[1.5]">阅读正文预览：从这里接着读，保留原来的位置。</span>}
          action={<div role="radiogroup" aria-label="正文字号" data-testid="reading-font-size" className={CHOICES}>
            {READING_FONT_SIZES.map((size) => (
              <label key={size} className="relative cursor-pointer">
                <input type="radio" name="reading-font-size" className="peer sr-only"
                  checked={size === fontSize} onChange={() => setReadingFontSize(size)} />
                <span className={CHOICE}>{size}</span>
              </label>
            ))}
          </div>} />
        <SettingsRow label="启动时回到上次位置"
          description="从「今天」打开；可由最近学习回到原来的任务。"
          action={<span className="text-detail text-[var(--secondary)]">从「今天」开始</span>} />
        <SettingsRow label="教练面板"
          description="设置工作台的教练面板开合，保存在本机。"
          action={<div role="radiogroup" aria-label="教练面板" className={CHOICES}>
            {([[true, '展开'], [false, '收起']] as const).map(([open, label]) => (
              <label key={label} className="relative cursor-pointer">
                <input type="radio" name="settings-coach-panel" className="peer sr-only"
                  checked={agentOpen === open} onChange={() => { setAgentOpen(open); setLayoutReset(false) }} />
                <span className={CHOICE}>{label}</span>
              </label>
            ))}
          </div>} />
        <SettingsRow label="工作台布局" description="拖动分隔线调整宽度，双击可复位。"
          action={<Button variant="secondary" className="h-8 min-h-8 px-3 text-xs"
            onClick={() => { resetChromeLayout(); setLayoutReset(true) }}>
            恢复默认布局
          </Button>} />
        {layoutReset ? (
          <p role="status" data-testid="layout-reset-notice"
            className="px-4 py-3 text-detail text-[var(--success-text)]">
            已恢复默认布局：侧栏与 AI 教练面板的宽度、折叠与开合都回到默认值。资料、笔记与复习记录不受影响。
          </p>
        ) : null}
      </SettingsGroup>

      <SettingsGroup title="学习偏好">
        <SettingsRow label="专注计时" description="当前版本不包含专注计时。" action={NOT_AVAILABLE} />
        <SettingsRow label="提醒整理长对话" description="当前版本不会主动提示整理对话。"
          action={NOT_AVAILABLE} />
      </SettingsGroup>

      <SettingsGroup title="快捷键">
        <dl className="divide-y divide-[var(--border-soft)]">
          {SHORTCUTS.map(([label, key]) => (
            <div key={label} className="flex min-h-[45px] flex-wrap items-center justify-between gap-x-3 gap-y-1 px-4 py-2">
              <dt className="text-sm font-medium text-[var(--ink)]">{label}</dt>
              <dd><Kbd>{key ? formatPlatformShortcut(key) : 'Esc'}</Kbd></dd>
            </div>
          ))}
        </dl>
      </SettingsGroup>

      <SettingsGroup title="语言">
        <SettingsRow
          label="界面语言"
          action={
            <p data-testid="interface-language" className="text-detail text-[var(--secondary)]">
              简体中文（当前版本唯一语言）
            </p>
          }
        />
      </SettingsGroup>
    </section>
  )
}
