import {
  BookOpenText,
  CircleHelp,
  FolderArchive,
  FolderOpen,
  HardDrive,
  LayoutDashboard,
  Upload,
} from 'lucide-react'
import { useLocation } from 'react-router-dom'

const sidebarItems = [
  { label: '工作区', icon: LayoutDashboard, key: 'workspace', to: '/workspace/processing' },
  { label: '上传 PDF', icon: Upload, key: 'upload', disabled: true },
  { label: '全部资料', icon: BookOpenText, key: 'documents', disabled: true },
  { label: '最近学习', icon: FolderOpen, key: 'recent', disabled: true },
  { label: '本地归档', icon: FolderArchive, key: 'archive', disabled: true },
  { label: '帮助', icon: CircleHelp, key: 'help', disabled: true },
  { label: '存储位置', icon: HardDrive, key: 'storage', disabled: true },
]

export function Sidebar() {
  const location = useLocation()
  const isWorkspace = location.pathname === '/' || location.pathname.startsWith('/workspace')

  return (
    <aside className="hidden w-64 shrink-0 lg:block">
      <div className="sticky top-20 rounded-[28px] border border-[var(--border)] bg-white p-4 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
        <nav className="space-y-1.5">
          {sidebarItems.map((item) => {
            const Icon = item.icon
            const isActive = item.key === 'workspace' && isWorkspace
            const isDisabled = item.disabled

            return (
              <div
                key={item.label}
                className={[
                  'flex items-center gap-3 rounded-2xl border px-3.5 py-3 text-sm transition-colors',
                  isActive
                    ? 'border-[var(--border-green)] bg-[var(--surface-soft)] text-[var(--primary-dark)]'
                    : isDisabled
                      ? 'border-transparent text-[var(--muted)] cursor-not-allowed opacity-60'
                      : 'border-transparent text-[var(--secondary)] hover:border-[var(--border)] hover:bg-[var(--surface-soft)]/70',
                ].join(' ')}
              >
                <div
                  className={[
                    'flex h-9 w-9 items-center justify-center rounded-2xl',
                    isActive
                      ? 'bg-white text-[var(--primary-dark)] shadow-sm'
                      : isDisabled
                        ? 'bg-[var(--surface-soft)]/50 text-[var(--muted)]'
                        : 'bg-[var(--surface-soft)] text-[var(--secondary)]',
                  ].join(' ')}
                >
                  <Icon className="h-4 w-4" />
                </div>
                <span className="font-medium">{item.label}</span>
                {isDisabled && (
                  <span className="ml-auto text-xs text-[var(--muted)]">即将开放</span>
                )}
              </div>
            )
          })}
        </nav>
      </div>
    </aside>
  )
}
