import type { PersonalFactsView } from '@/lib/clients/agent'

type FactField = { path: string; value: unknown; parent: Record<string, unknown> | null }

function collectFactFields(
  value: unknown,
  path: string,
  parent: Record<string, unknown> | null,
  into: FactField[],
): FactField[] {
  if (Array.isArray(value)) {
    if (value.length === 0) {
      into.push({ path: `${path}[]`, value, parent })
    } else {
      for (const child of value) collectFactFields(child, `${path}[]`, parent, into)
    }
    return into
  }
  if (value !== null && typeof value === 'object') {
    const record = value as Record<string, unknown>
    const keys = Object.keys(record)
    if (keys.length === 0) {
      into.push({ path, value, parent })
    } else {
      for (const key of keys) {
        collectFactFields(record[key], path ? `${path}.${key}` : key, record, into)
      }
    }
    return into
  }
  into.push({ path, value, parent })
  return into
}

function describeFactField(field: FactField): { text: string; provided: boolean } {
  const { path, value, parent } = field
  if (value === null || value === undefined) return { text: '未提供', provided: false }
  if (Array.isArray(value)) {
    const omitted = typeof parent?.omitted === 'number' ? parent.omitted : 0
    return omitted > 0
      ? { text: `未提供（已截断 ${omitted} 条）`, provided: false }
      : { text: '（空）', provided: true }
  }
  if (typeof value === 'object') return { text: '（空）', provided: true }
  if (typeof value === 'boolean') return { text: value ? '是' : '否', provided: true }
  const key = path.slice(path.lastIndexOf('.') + 1).replace(/\[\]$/, '')
  if (key === 'omitted' && typeof value === 'number') {
    return value > 0
      ? { text: `已截断 ${value} 条未显示`, provided: false }
      : { text: '未截断', provided: true }
  }
  return { text: String(value), provided: true }
}

export function PersonalFactsPreview({
  facts,
  status,
}: {
  facts: PersonalFactsView
  status: 'prepared' | 'sent'
}) {
  const fields = collectFactFields(facts, '', null, [])
  return (
    <details
      data-testid={`agent-personal-facts-${status}`}
      className="mt-2 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
    >
      <summary className="cursor-pointer select-none text-[var(--secondary)] hover:text-[var(--ink)]">
        {status === 'prepared' ? '查看即将参考的背景详情' : '查看本轮实际参考的背景详情'}
      </summary>
      <div className="mt-2 space-y-2 border-t border-[var(--border-soft)] pt-2">
        <p className="font-medium text-[var(--secondary)]">
          {status === 'prepared'
            ? '准备发送的个性化事实（只读投影，带来源与授权，不是证据）'
            : '本轮实际发送的个性化事实（只读投影，带来源与授权，不是证据）'}
        </p>
        <dl className="space-y-1">
          {fields.map((field, index) => {
            const described = describeFactField(field)
            return (
              <div
                key={`${field.path}#${index}`}
                data-field-path={field.path}
                data-field-provided={described.provided ? 'yes' : 'no'}
              >
                <dt className="inline break-all text-[var(--secondary)]">{field.path}：</dt>
                <dd
                  className={
                    described.provided
                      ? 'inline break-all text-[var(--ink)]'
                      : 'inline break-all text-[var(--secondary)]'
                  }
                >
                  {described.text}
                </dd>
              </div>
            )
          })}
        </dl>
      </div>
    </details>
  )
}
