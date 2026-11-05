import { LocalServiceDiagnostics } from '@/components/settings/LocalServiceDiagnostics'
import { DesktopSettingsCard } from '@/components/settings/DesktopSettingsCard'
import { APP_DISPLAY_VERSION } from '@/lib/version'

const CURRENT_CAPABILITIES = [
  '单篇资料 PDF / DOCX / Markdown / PPTX 文本提取',
  '学习单元展示与来源信息查看',
  '检查题作答与基础反馈',
  '未掌握点写入与复习入口查看',
]

export function SettingsPage() {
  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <p className="text-sm font-medium text-[var(--primary-dark)]">设置</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">知返设置</h1>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          配置 AI 模型提供商和应用设置。
        </p>
      </section>

      <DesktopSettingsCard />

      <LocalServiceDiagnostics />

      <section className="grid gap-4 lg:grid-cols-3">
        <article className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
          <p className="text-sm font-medium text-[var(--primary-dark)]">当前版本</p>
          <h2 className="mt-3 text-xl font-semibold text-[var(--ink)]">
            {APP_DISPLAY_VERSION} 桌面版
          </h2>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            桌面版支持 DeepSeek 和 MiMo 模型配置，配置保存在本机。
          </p>
        </article>

        <article className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)] lg:col-span-2">
          <p className="text-sm font-medium text-[var(--primary-dark)]">当前能力</p>
          <ul className="mt-4 grid gap-3 sm:grid-cols-2">
            {CURRENT_CAPABILITIES.map((item) => (
              <li
                key={item}
                className="rounded-[20px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3 text-sm text-[var(--secondary)]"
              >
                {item}
              </li>
            ))}
          </ul>
        </article>
      </section>
    </div>
  )
}
