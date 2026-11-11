import { useState } from 'react'

import { DesktopSettingsCard } from '@/components/settings/DesktopSettingsCard'
import { LocalServiceDiagnostics } from '@/components/settings/LocalServiceDiagnostics'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { APP_DISPLAY_VERSION } from '@/lib/version'

const CURRENT_CAPABILITIES = [
  '单篇资料 PDF / DOCX / Markdown / PPTX 文本提取',
  '学习单元展示与来源信息查看',
  '检查题作答与基础反馈',
  '未掌握点写入与复习入口查看',
]

/**
 * 分区的唯一写法：卡片 + 锚点偏移。
 *
 * `scroll-mt-24` 与 `components/reading/ReadingBlocks.tsx` 的 chunk 锚点同一档：
 * 锚点跳进视口顶部时给出 96px 上边距，标题不贴着滚动容器上沿（被顶栏或未来的
 * 固定头遮住时也不用再改一次）。`TopNav` 本身已不吸顶（批次 2），这里留的是
 * 呼吸空间，不是遮罩补偿。
 */
const SECTION = `${SURFACE_SECTION} scroll-mt-24 px-5 py-5`

/** 分区锚点：一处定义 id 与文案，页签与 section 不再各写一份。 */
const SETTINGS_SECTIONS = [
  { id: 'settings-appearance', label: '外观与工作区' },
  { id: 'settings-learning', label: '学习' },
  { id: 'settings-data', label: '数据与备份' },
  { id: 'settings-service', label: '服务与诊断' },
  { id: 'settings-about', label: '关于' },
] as const

/**
 * 设置（全局低频入口，不在五个一级导航里）。
 *
 * 分区按用户心智归位：外观与工作区 / 学习（含模型配置与连接测试）/ 数据与备份 /
 * 本地服务与诊断 / 关于。分区只描述真实能力：没有接入的开关不摆出来，
 * 已经存在的诊断能力不因为“迁到设置”而被删掉。
 *
 * 信息层级（UX 审计 F12）：页面标题属于页面，不属于卡片；分区卡片只装分区内容，
 * 卡内不再套第二层边框；只装一行折叠摘要的「服务与诊断」不再占一张卡。
 *
 * 外壳布局的唯一可见入口（UX 审计 F10）：`resetChromeLayout()` 之前只被测试调用。
 * 这里提供真实可用的「恢复默认布局」，并且只碰 `lib/chrome/layout-preferences`
 * 拥有的偏好——资料、笔记与复习记录不在它的所有权里，也不会被它改写。
 *
 * 启动诊断（AppStartupGate 的重试与最近日志）仍在启动失败时显示；本页保留
 * 本地服务状态、刷新与日志入口，两者读取同一份 Rust 状态。
 */
export function SettingsPage() {
  /** 重置结果只在本页面用一句话说明；不弹 toast，也不写进任何持久状态。 */
  const [layoutReset, setLayoutReset] = useState(false)

  return (
    <div className="space-y-6" data-testid="settings-page">
      {/* 标题区不是卡片：卡片从分区开始，页面标题不再被当成第一张卡的卡内容。 */}
      <PageHeader
        title="知返设置"
        description="外观与工作区、学习与模型、数据、本地服务和版本说明都集中在这里。没有配置模型时，资料、笔记与旧复习队列仍然可用。"
      >
        {/* 页签高度显式写 `min-h-9`（36px，4px 网格）：之前由继承行高决定
            （UX 审计记录 30px，本批次基线实测 36px），会随父级字号浮动。 */}
        <nav aria-label="设置分区" className="flex flex-wrap gap-2">
          {SETTINGS_SECTIONS.map((section) => (
            <a
              key={section.id}
              className="inline-flex min-h-9 items-center rounded-full border border-[var(--border)] px-3 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)]"
              href={`#${section.id}`}
            >
              {section.label}
            </a>
          ))}
        </nav>
      </PageHeader>

      <section id="settings-appearance" className={SECTION}>
        <h2 className="text-base font-semibold text-[var(--ink)]">外观与工作区</h2>
        <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">
          当前固定为浅色主题。主题切换与自定义配色尚未接入，因此这里不提供无效开关。
        </p>

        <div className="mt-4 border-t border-[var(--border)] pt-4">
          <h3 className="text-sm font-medium text-[var(--ink)]">三栏布局</h3>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            侧栏与 Agent 面板的宽度比例、折叠与开合都记在本机，切换页面或重启后保持。
            拖到最窄会折叠，双击分隔线回到默认比例；忘记怎么调回来时，可以用下面的按钮一次恢复。
          </p>
          <Button
            variant="secondary"
            className="mt-3"
            onClick={() => {
              resetChromeLayout()
              setLayoutReset(true)
            }}
          >
            恢复默认布局
          </Button>
          {layoutReset ? (
            <p
              role="status"
              data-testid="layout-reset-notice"
              className="mt-3 text-sm leading-7 text-[var(--secondary)]"
            >
              已恢复默认布局：侧栏与 Agent 面板的比例、折叠与开合都回到默认值。
              资料、笔记与复习记录不受影响。
            </p>
          ) : null}
        </div>
      </section>

      <section id="settings-learning" className="scroll-mt-24 space-y-3">
        {/* 分区标题与前后分区同一种卡片，不再裸着排：模型配置卡自己带卡片，
            所以这里只是“标题卡 + 配置卡”两张同级卡，不是卡中卡。 */}
        <div className={`${SURFACE_SECTION} px-5 py-5`}>
          <h2 className="text-base font-semibold text-[var(--ink)]">学习与模型</h2>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            配置模型提供商与连接测试。模型只影响 Agent 与生成类能力；资料解析、笔记、作答记录与复习不依赖它。
          </p>
        </div>
        <DesktopSettingsCard />
      </section>

      <section id="settings-data" className={SECTION}>
        <h2 className="text-base font-semibold text-[var(--ink)]">数据与备份</h2>
        <ul className="mt-3 space-y-2 text-sm leading-7 text-[var(--secondary)]">
          <li>资料、学习单元、作答、笔记、目标与复习记录都保存在本机，桌面版由本地服务持有数据库。</li>
          <li>备份、恢复与导出尚未接入，因此这里没有“一键备份”按钮，避免误以为已经备份。</li>
          <li>模型 Key 与业务数据分开保存；本页只显示掩码，不回显明文。</li>
        </ul>
      </section>

      {/* 只装一行折叠摘要的整卡会浪费层级：这里降级成普通分区。 */}
      <section id="settings-service" className="scroll-mt-24 space-y-2">
        <h2 className="text-base font-semibold text-[var(--ink)]">服务与诊断</h2>
        <p className="text-sm leading-7 text-[var(--secondary)]">
          本地服务的状态与最近日志来自桌面端，只读展示；进程生命周期由桌面端负责，这里不提供启停操作。
        </p>
        <LocalServiceDiagnostics />
      </section>

      <section id="settings-about" className="scroll-mt-24 grid gap-4 2xl:grid-cols-3">
        <article className={`${SURFACE_SECTION} px-5 py-5`}>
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

        {/* 跨列必须跟三列同断点：1 列时 `lg:col-span-2` 会凭空造一条隐式列，
            把页面变成“1.5 列”。 */}
        <article className={`${SURFACE_SECTION} px-5 py-5 2xl:col-span-2`}>
          <p className="text-sm font-medium text-[var(--primary-dark)]">当前能力</p>
          {/* 卡片已经是边框，卡内条目只靠排布分层：不再给每一条套一圈边框。 */}
          <ul className="mt-4 grid gap-x-6 gap-y-2 sm:grid-cols-2">
            {CURRENT_CAPABILITIES.map((item) => (
              <li key={item} className="flex gap-2 text-sm leading-6 text-[var(--secondary)]">
                <span
                  aria-hidden="true"
                  className="mt-2.5 h-1 w-1 shrink-0 rounded-full bg-[var(--primary)]"
                />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </article>
      </section>
    </div>
  )
}
