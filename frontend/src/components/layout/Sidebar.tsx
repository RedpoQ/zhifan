import { BookOpenText, CircleHelp, FolderArchive, FolderOpen, HardDrive, Upload } from 'lucide-react'

const sidebarItems = [
  { label: '上传 PDF', icon: Upload },
  { label: '全部资料', icon: BookOpenText },
  { label: '最近学习', icon: FolderOpen, active: true },
  { label: '本地归档', icon: FolderArchive },
  { label: '帮助', icon: CircleHelp },
  { label: '存储位置', icon: HardDrive },
]

export function Sidebar() {
  return (
    <aside className="hidden w-64 shrink-0 border-r border-[var(--border)] px-4 py-6 lg:block">
      <div className="rounded-3xl border border-[var(--border)] bg-white p-3 shadow-sm">
        <div className="mb-3 border-b border-[var(--border)] px-3 pb-3">
          <p className="text-sm font-medium text-[var(--secondary)]">本地学习工具</p>
          <p className="mt-1 text-xs leading-6 text-[var(--muted)]">
            当前阶段只提供静态骨架，不接真实解析与检索。
          </p>
        </div>
        <nav className="space-y-1">
          {sidebarItems.map((item) => {
            const Icon = item.icon

            return (
              <div
                key={item.label}
                className={`flex items-center gap-3 rounded-2xl px-3 py-3 text-sm ${
                  item.active
                    ? 'bg-[var(--surface-muted)] text-[var(--primary-dark)]'
                    : 'text-[var(--secondary)]'
                }`}
              >
                <Icon className="h-4 w-4" />
                <span>{item.label}</span>
              </div>
            )
          })}
        </nav>
      </div>
    </aside>
  )
}
