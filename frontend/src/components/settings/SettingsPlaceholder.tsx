type SettingsPlaceholderProps = {
  title: string
  items: Array<{ label: string; value: string }>
}

export function SettingsPlaceholder({ title, items }: SettingsPlaceholderProps) {
  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
      <h2 className="text-lg font-semibold text-[var(--ink)]">{title}</h2>
      <div className="mt-4 space-y-3">
        {items.map((item) => (
          <div
            key={item.label}
            className="flex flex-col gap-1 rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3"
          >
            <span className="text-xs text-[var(--muted)]">{item.label}</span>
            <span className="text-sm text-[var(--ink)]">{item.value}</span>
          </div>
        ))}
      </div>
    </section>
  )
}
