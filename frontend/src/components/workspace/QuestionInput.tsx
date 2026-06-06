import { SendHorizonal } from 'lucide-react'

type QuestionInputProps = {
  placeholder?: string
}

export function QuestionInput({
  placeholder = '继续追问或输入新的问题...',
}: QuestionInputProps) {
  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-4 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
      <div className="flex items-center gap-3 rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3">
        <input
          readOnly
          value=""
          placeholder={placeholder}
          className="flex-1 bg-transparent text-base text-[var(--ink)] outline-none placeholder:text-[var(--muted)]"
        />
        <button
          type="button"
          className="flex h-11 w-11 items-center justify-center rounded-full border border-[var(--border-green)] bg-white text-[var(--primary)] shadow-sm"
          aria-label="提交问题"
        >
          <SendHorizonal className="h-5 w-5" />
        </button>
      </div>
    </section>
  )
}
