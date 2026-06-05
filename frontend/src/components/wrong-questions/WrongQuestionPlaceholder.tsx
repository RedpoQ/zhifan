type WrongQuestionPlaceholderProps = {
  title: string
  description: string
}

export function WrongQuestionPlaceholder({
  title,
  description,
}: WrongQuestionPlaceholderProps) {
  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-sm">
      <p className="text-sm font-medium text-[var(--secondary)]">{title}</p>
      <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">{description}</p>
    </section>
  )
}
