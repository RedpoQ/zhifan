import type { PersonalFactGroupView, PersonalFactsView } from '@/lib/clients/agent'

function groupSummary(group: PersonalFactGroupView, label: string): string {
  if (group.state === 'provided') return `${label}：${group.items.length} 条`
  if (group.state === 'none') {
    return `${label}：没有可用记录${group.reason ? `（${group.reason}）` : ''}`
  }
  return `${label}：未知${group.reason ? `（${group.reason}）` : ''}`
}

function PersonalFactGroup({
  label,
  group,
}: {
  label: string
  group: PersonalFactGroupView
}) {
  return (
    <div data-testid="agent-personal-fact-group" data-group-state={group.state}>
      <p className="font-medium text-[var(--secondary)]">{groupSummary(group, label)}</p>
      {group.state === 'provided' ? (
        <ul className="space-y-1">
          {group.items.map((item, index) => (
            <li key={`${item.sourceRef}-${item.kind}-${index}`} data-testid="agent-personal-fact">
              <p className="text-[var(--ink)]">{item.text}</p>
              <p className="text-[var(--secondary)]">
                来源 {item.source.owner} · {item.sourceRef} · 授权 {item.authorization.basis} ·{' '}
                {item.verification}
              </p>
              {item.state === 'superseded' && item.supersededBy ? (
                <p className="text-[var(--secondary)]">
                  已被 {item.supersededBy.sourceRef} 取代
                  {item.supersededBy.reason ? `（${item.supersededBy.reason}）` : ''}
                </p>
              ) : null}
              {item.stance === 'contradicts_prior_judgment' && item.contradictsRef ? (
                <p className="text-[var(--secondary)]">与 {item.contradictsRef} 相反</p>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {group.omitted > 0 ? (
        <p className="text-[var(--secondary)]">另有 {group.omitted} 条未发送。</p>
      ) : null}
    </div>
  )
}

export function PersonalFactsPreview({
  facts,
  status,
}: {
  facts: PersonalFactsView
  status: 'prepared' | 'sent'
}) {
  const groups = [
    { label: '用户背景', group: facts.background },
    { label: '前置学习记录', group: facts.prerequisites },
    { label: '先前判断', group: facts.priorJudgments },
    { label: '相反新证据', group: facts.counterEvidence },
    { label: '用户纠正', group: facts.corrections },
  ]
  return (
    <section
      data-testid={`agent-personal-facts-${status}`}
      className="mt-2 space-y-2 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
    >
      <p className="font-medium text-[var(--secondary)]">
        {status === 'prepared'
          ? '准备发送的个性化事实（只读投影，带来源与授权，不是证据）'
          : '本轮实际发送的个性化事实（只读投影，带来源与授权，不是证据）'}
      </p>
      {groups.map(({ label, group }) => (
        <PersonalFactGroup key={label} label={label} group={group} />
      ))}
      {facts.limitations.length > 0 ? (
        <p className="text-[var(--secondary)]">限制：{facts.limitations.join('；')}</p>
      ) : null}
    </section>
  )
}
