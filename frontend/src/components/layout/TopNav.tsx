import { Bell, CircleHelp, Search, UserCircle2 } from 'lucide-react'
import { useLocation } from 'react-router-dom'

export function TopNav() {
  const location = useLocation()

  if (location.pathname.startsWith('/study/')) {
    return null
  }

  return (
    <header className="fixed inset-x-0 top-0 z-30 border-b border-[#e2e8f0] bg-[rgba(250,248,255,0.88)] backdrop-blur-md">
      <div className="ml-0 flex h-14 items-center justify-between gap-4 px-4 lg:ml-64 lg:px-6 xl:px-8">
        <div className="flex w-full max-w-[380px] items-center gap-3 rounded-lg border border-[#c4c5d7] bg-[#f3f2fe] px-3 py-2">
          <Search className="h-4 w-4 text-[#747686]" />
          <input
            type="text"
            placeholder="搜索资料名称"
            className="w-full border-none bg-transparent p-0 text-sm text-[#1a1b23] outline-none placeholder:text-[#747686]"
          />
        </div>

        <div className="flex items-center gap-4 text-[#434655]">
          <button type="button" className="transition-colors hover:text-[#0037b0]" aria-label="通知">
            <Bell className="h-5 w-5" />
          </button>
          <button type="button" className="transition-colors hover:text-[#0037b0]" aria-label="帮助">
            <CircleHelp className="h-5 w-5" />
          </button>
          <button type="button" className="transition-colors hover:text-[#0037b0]" aria-label="个人设置">
            <UserCircle2 className="h-5 w-5" />
          </button>
        </div>
      </div>
    </header>
  )
}
