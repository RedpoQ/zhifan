type QuizPlaceholderProps = {
  title: string
  question: string
}

export function QuizPlaceholder({ title, question }: QuizPlaceholderProps) {
  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-sm">
      <p className="text-sm font-medium text-[var(--secondary)]">{title}</p>
      <p className="mt-4 text-lg font-semibold leading-8 text-[var(--ink)]">{question}</p>
    </section>
  )
}
