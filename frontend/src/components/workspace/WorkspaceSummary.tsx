type WorkspaceSummaryProps = {
  title: string
  description: string
  meta: string[]
}

export function WorkspaceSummary({ title, description, meta }: WorkspaceSummaryProps) {
  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-sm">
      <p className="text-xs uppercase tracking-[0.24em] text-[var(--muted)]">任务 001</p>
      <h1 className="mt-3 text-3xl font-semibold text-[var(--ink)]">{title}</h1>
      <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">{description}</p>
      <div className="mt-5 flex flex-wrap gap-3">
        {meta.map((item) => (
          <span
            key={item}
            className="rounded-full border border-[var(--border)] bg-[var(--surface-muted)] px-3 py-1 text-xs text-[var(--secondary)]"
          >
            {item}
          </span>
        ))}
      </div>
    </section>
  )
}
