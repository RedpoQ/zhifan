import { Button } from '@/components/ui/button'

type SourcePanelProps = {
  title?: string
  description: string
}

export function SourcePanel({ title = '原文出处', description }: SourcePanelProps) {
  return (
    <aside className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-sm xl:sticky xl:top-24 xl:w-[22rem]">
      <p className="text-sm font-semibold text-[var(--ink)]">{title}</p>
      <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">{description}</p>
      <Button className="mt-5" variant="secondary" type="button">
        在阅读器中打开
      </Button>
    </aside>
  )
}
