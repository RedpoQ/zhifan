import { DesktopSettingsCard } from '@/components/settings/DesktopSettingsCard'
import { LocalServiceDiagnostics } from '@/components/settings/LocalServiceDiagnostics'
import { PageHeader } from '@/components/ui/page-header'
import { APP_DISPLAY_VERSION } from '@/lib/version'

const CURRENT_CAPABILITIES = [
  '单篇资料 PDF / DOCX / Markdown / PPTX 文本提取',
  '学习单元展示与来源信息查看',
  '检查题作答与基础反馈',
  '未掌握点写入与复习入口查看',
]

/**
 * 设置（全局低频入口，不在五个一级导航里）。
 *
 * 分区按新信息架构归位：外观 / 学习（含模型配置与连接测试）/ 数据与备份 /
 * 本地服务与诊断 / 关于。分区只描述真实能力：没有接入的开关不摆出来，
 * 已经存在的诊断能力不因为“迁到设置”而被删掉。
 *
 * 启动诊断（AppStartupGate 的重试与最近日志）仍在启动失败时显示；本页保留
 * 本地服务状态、刷新与日志入口，两者读取同一份 Rust 状态。
 */
export function SettingsPage() {
  return (
    <div className="space-y-6" data-testid="settings-page">
      <section className="rounded-panel border border-[var(--border)] bg-[var(--panel-bg)] px-6 py-6 shadow-panel">
        <PageHeader
          section="设置"
          title="知返设置"
          description="外观、学习与模型、数据、本地服务和版本说明都集中在这里。没有配置模型时，资料、笔记与旧复习队列仍然可用。"
        >
          {/* 页签高度显式写 `min-h-9`（36px，4px 网格）：之前由继承行高决定
              （UX 审计记录 30px，本批次基线实测 36px），会随父级字号浮动。 */}
          <nav aria-label="设置分区" className="flex flex-wrap gap-2">
            <a className="inline-flex min-h-9 items-center rounded-full border border-[var(--border)] px-3 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)]" href="#settings-appearance">外观</a>
            <a className="inline-flex min-h-9 items-center rounded-full border border-[var(--border)] px-3 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)]" href="#settings-learning">学习</a>
            <a className="inline-flex min-h-9 items-center rounded-full border border-[var(--border)] px-3 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)]" href="#settings-data">数据与备份</a>
            <a className="inline-flex min-h-9 items-center rounded-full border border-[var(--border)] px-3 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)]" href="#settings-service">服务与诊断</a>
            <a className="inline-flex min-h-9 items-center rounded-full border border-[var(--border)] px-3 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)]" href="#settings-about">关于</a>
          </nav>
        </PageHeader>
      </section>

      <section id="settings-appearance" className="rounded-card border border-[var(--border)] bg-white px-5 py-5 shadow-card">
        <h2 className="text-base font-semibold text-[var(--ink)]">外观</h2>
        <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">
          当前固定为浅色主题。主题切换与自定义配色尚未接入，因此这里不提供无效开关。
        </p>
      </section>

      <section id="settings-learning" className="space-y-3">
        <div>
          <h2 className="text-base font-semibold text-[var(--ink)]">学习与模型</h2>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            配置模型提供商与连接测试。模型只影响 Agent 与生成类能力；资料解析、笔记、作答记录与复习不依赖它。
          </p>
        </div>
        <DesktopSettingsCard />
      </section>

      <section id="settings-data" className="rounded-card border border-[var(--border)] bg-white px-5 py-5 shadow-card">
        <h2 className="text-base font-semibold text-[var(--ink)]">数据与备份</h2>
        <ul className="mt-3 space-y-2 text-sm leading-7 text-[var(--secondary)]">
          <li>资料、学习单元、作答、笔记、目标与复习记录都保存在本机，桌面版由本地服务持有数据库。</li>
          <li>备份、恢复与导出尚未接入，因此这里没有“一键备份”按钮，避免误以为已经备份。</li>
          <li>模型 Key 与业务数据分开保存；本页只显示掩码，不回显明文。</li>
        </ul>
      </section>

      <div id="settings-service">
        <LocalServiceDiagnostics />
      </div>

      <section id="settings-about" className="grid gap-4 lg:grid-cols-3">
        <article className="rounded-card border border-[var(--border)] bg-white px-5 py-5 shadow-card">
          <p className="text-sm font-medium text-[var(--primary-dark)]">当前版本</p>
          <h2 className="mt-3 text-xl font-semibold text-[var(--ink)]">
            {APP_DISPLAY_VERSION} 桌面版
          </h2>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            桌面版支持 DeepSeek 和 MiMo 模型配置，配置保存在本机。
          </p>
          <p className="mt-2 text-xs leading-6 text-[var(--secondary)]">
            启动失败时，启动界面会显示重试与最近日志（同一份本地状态），设置页不接管进程生命周期。
          </p>
        </article>

        <article className="rounded-card border border-[var(--border)] bg-white px-5 py-5 shadow-card lg:col-span-2">
          <p className="text-sm font-medium text-[var(--primary-dark)]">当前能力</p>
          <ul className="mt-4 grid gap-3 sm:grid-cols-2">
            {CURRENT_CAPABILITIES.map((item) => (
              <li
                key={item}
                className="rounded-card border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3 text-sm text-[var(--secondary)]"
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
