import { SendHorizonal } from 'lucide-react'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'

type QuestionInputProps = {
  placeholder?: string
}

export function QuestionInput({
  placeholder = '继续追问或输入新的问题...',
}: QuestionInputProps) {
  return (
    <section className={`${SURFACE_SECTION} p-4`}>
      <div className={`${SURFACE_BLOCK} flex items-center gap-3 px-4 py-3`}>
        <input
          readOnly
          value=""
          placeholder={placeholder}
          className="flex-1 bg-transparent text-base text-[var(--ink)] outline-none placeholder:text-[var(--muted)]"
        />
        <button
          type="button"
          className="flex h-11 w-11 items-center justify-center rounded-full border border-[var(--border-green)] bg-[var(--panel-bg)] text-[var(--primary)] shadow-sm"
          aria-label="提交问题"
        >
          <SendHorizonal className="h-5 w-5" />
        </button>
      </div>
    </section>
  )
}
