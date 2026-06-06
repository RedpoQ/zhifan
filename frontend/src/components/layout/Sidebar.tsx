import {
  BookOpenText,
  CircleHelp,
  FolderArchive,
  FolderOpen,
  HardDrive,
  Upload,
} from 'lucide-react'
import { useLocation } from 'react-router-dom'

const sidebarItems = [
  { label: '上传 PDF', icon: Upload, key: 'upload' },
  { label: '全部资料', icon: BookOpenText, key: 'documents' },
  { label: '最近学习', icon: FolderOpen, key: 'recent' },
  { label: '本地归档', icon: FolderArchive, key: 'archive' },
  { label: '帮助', icon: CircleHelp, key: 'help' },
  { label: '存储位置', icon: HardDrive, key: 'storage' },
]

export function Sidebar() {
  const location = useLocation()
  const isWorkspace = location.pathname === '/' || location.pathname.startsWith('/workspace')

  return (
    <aside className="hidden w-64 shrink-0 lg:block">
      <div className="sticky top-20 rounded-[28px] border border-[var(--border)] bg-white p-4 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
        <div className="mb-4 rounded-3xl border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4">
          <p className="text-sm font-semibold text-[var(--primary-dark)]">本地资料区</p>
          <p className="mt-2 text-xs leading-6 text-[var(--muted)]">
            当前阶段只做静态骨架，保持安静、克制的本地学习工具视觉。
          </p>
        </div>
        <nav className="space-y-1.5">
          {sidebarItems.map((item) => {
            const Icon = item.icon
            const isActive = item.key === 'recent' && isWorkspace

            return (
              <div
                key={item.label}
                className={[
                  'flex items-center gap-3 rounded-2xl border px-3.5 py-3 text-sm transition-colors',
                  isActive
                    ? 'border-[var(--border-green)] bg-[var(--surface-soft)] text-[var(--primary-dark)]'
                    : 'border-transparent text-[var(--secondary)] hover:border-[var(--border)] hover:bg-[var(--surface-soft)]/70',
                ].join(' ')}
              >
                <div
                  className={[
                    'flex h-9 w-9 items-center justify-center rounded-2xl',
                    isActive
                      ? 'bg-white text-[var(--primary-dark)] shadow-sm'
                      : 'bg-[var(--surface-soft)] text-[var(--secondary)]',
                  ].join(' ')}
                >
                  <Icon className="h-4 w-4" />
                </div>
                <span className="font-medium">{item.label}</span>
              </div>
            )
          })}
        </nav>
      </div>
    </aside>
  )
}
