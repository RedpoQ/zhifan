import { useState, type FormEvent } from 'react'

import { Button } from '@/components/ui/button'
import {
  previewConceptCandidates,
  type ConceptCandidateProjection,
} from '@/lib/clients/study-threads'

type DraftConcept = {
  label: string
  description: string
}

type DraftRelation = {
  fromLabel: string
  toLabel: string
  relationType: string
  expression: string
}

const RELATION_TYPE_OPTIONS = [
  { value: 'related_to', label: '相关' },
  { value: 'prerequisite_for', label: '前置' },
  { value: 'co_occurs_in_source', label: '同源' },
  { value: 'contrasts_with', label: '对比' },
]

export function ConceptCandidateComposer({
  threadId,
  existingLabels,
  onPreview,
  onCancel,
}: {
  threadId: string
  existingLabels: readonly string[]
  onPreview: (projection: ConceptCandidateProjection) => void
  onCancel: () => void
}) {
  const [concepts, setConcepts] = useState<DraftConcept[]>([])
  const [relations, setRelations] = useState<DraftRelation[]>([])
  const [conceptLabel, setConceptLabel] = useState('')
  const [conceptDescription, setConceptDescription] = useState('')
  const [fromLabel, setFromLabel] = useState('')
  const [toLabel, setToLabel] = useState('')
  const [relationType, setRelationType] = useState('related_to')
  const [expression, setExpression] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [draftError, setDraftError] = useState<string | null>(null)

  const knownLabels = Array.from(
    new Set([...existingLabels, ...concepts.map((concept) => concept.label)]),
  )

  function addConcept() {
    const label = conceptLabel.trim()
    if (!label) {
      setDraftError('请先填写概念名称。')
      return
    }
    setDraftError(null)
    setConcepts((current) => [
      ...current,
      { label, description: conceptDescription.trim() },
    ])
    setConceptLabel('')
    setConceptDescription('')
  }

  function addRelation() {
    const from = fromLabel.trim()
    const to = toLabel.trim()
    if (!from || !to) {
      setDraftError('关系需要起点概念和终点概念。')
      return
    }
    if (from === to) {
      setDraftError('关系不能指向同一个概念。')
      return
    }
    setDraftError(null)
    setRelations((current) => [
      ...current,
      {
        fromLabel: from,
        toLabel: to,
        relationType: relationType || 'related_to',
        expression: expression.trim(),
      },
    ])
    setFromLabel('')
    setToLabel('')
    setExpression('')
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (submitting) return
    if (concepts.length === 0 && relations.length === 0) {
      setDraftError('至少添加一个概念候选或关系候选再预览。')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const projection = await previewConceptCandidates(threadId, {
        proposedConcepts: concepts.map((concept) => ({
          label: concept.label,
          ...(concept.description ? { description: concept.description } : {}),
          proposedBy: 'learner',
        })),
        proposedRelations: relations.map((relation) => ({
          fromLabel: relation.fromLabel,
          toLabel: relation.toLabel,
          relationType: relation.relationType,
          ...(relation.expression ? { expression: relation.expression } : {}),
          proposedBy: 'learner',
        })),
      })
      onPreview(projection)
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : '预览候选失败，请重试')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section
      aria-label="创建概念候选"
      data-testid="concept-map-composer"
      className="space-y-4 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4"
    >
      <div className="space-y-1">
        <h2 className="text-sm font-semibold text-[var(--ink)]">创建概念与关系候选</h2>
        <p className="text-xs leading-relaxed text-[var(--secondary)]">
          预览只读返回候选投影，不写入正式事实；没有资料来源也可以先建立候选。所有候选都保持未确认。
        </p>
      </div>

      <form onSubmit={(event) => { void handleSubmit(event) }} className="space-y-4">
        <fieldset className="space-y-2 rounded-control border border-[var(--border-soft)] p-3">
          <legend className="px-1 text-xs font-medium text-[var(--ink)]">概念候选</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="space-y-1 text-xs text-[var(--secondary)]">
              <span>概念名称</span>
              <input
                id="proposed-concept-label"
                aria-label="概念名称"
                value={conceptLabel}
                onChange={(event) => setConceptLabel(event.target.value)}
                maxLength={200}
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2 py-1 text-sm text-[var(--ink)]"
              />
            </label>
            <label className="space-y-1 text-xs text-[var(--secondary)]">
              <span>说明（可选）</span>
              <input
                id="proposed-concept-description"
                aria-label="概念说明"
                value={conceptDescription}
                onChange={(event) => setConceptDescription(event.target.value)}
                maxLength={2000}
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2 py-1 text-sm text-[var(--ink)]"
              />
            </label>
          </div>
          <Button type="button" variant="secondary" className="min-h-8 px-3 text-xs" onClick={addConcept}>
            添加概念
          </Button>
          {concepts.length > 0 ? (
            <ul className="space-y-1">
              {concepts.map((concept, index) => (
                <li
                  key={`${concept.label}-${index}`}
                  className="flex items-center justify-between gap-2 rounded-control bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--ink)]"
                >
                  <span>
                    {concept.label}
                    {concept.description ? ` · ${concept.description}` : ''}
                  </span>
                  <button
                    type="button"
                    className="text-[var(--secondary)] underline"
                    onClick={() =>
                      setConcepts((current) => current.filter((_, itemIndex) => itemIndex !== index))
                    }
                  >
                    移除
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </fieldset>

        <fieldset className="space-y-2 rounded-control border border-[var(--border-soft)] p-3">
          <legend className="px-1 text-xs font-medium text-[var(--ink)]">关系候选</legend>
          <datalist id="concept-map-known-labels">
            {knownLabels.map((label) => (
              <option key={label} value={label} />
            ))}
          </datalist>
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="space-y-1 text-xs text-[var(--secondary)]">
              <span>起点概念</span>
              <input
                aria-label="关系起点概念"
                list="concept-map-known-labels"
                value={fromLabel}
                onChange={(event) => setFromLabel(event.target.value)}
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2 py-1 text-sm text-[var(--ink)]"
              />
            </label>
            <label className="space-y-1 text-xs text-[var(--secondary)]">
              <span>终点概念</span>
              <input
                aria-label="关系终点概念"
                list="concept-map-known-labels"
                value={toLabel}
                onChange={(event) => setToLabel(event.target.value)}
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2 py-1 text-sm text-[var(--ink)]"
              />
            </label>
            <label className="space-y-1 text-xs text-[var(--secondary)]">
              <span>关系类型</span>
              <select
                aria-label="关系类型"
                value={relationType}
                onChange={(event) => setRelationType(event.target.value)}
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2 py-1 text-sm text-[var(--ink)]"
              >
                {RELATION_TYPE_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-xs text-[var(--secondary)]">
              <span>关系表达（可选）</span>
              <input
                aria-label="关系表达"
                value={expression}
                onChange={(event) => setExpression(event.target.value)}
                maxLength={500}
                className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2 py-1 text-sm text-[var(--ink)]"
              />
            </label>
          </div>
          <Button type="button" variant="secondary" className="min-h-8 px-3 text-xs" onClick={addRelation}>
            添加关系
          </Button>
          {relations.length > 0 ? (
            <ul className="space-y-1">
              {relations.map((relation, index) => (
                <li
                  key={`${relation.fromLabel}-${relation.toLabel}-${index}`}
                  className="flex items-center justify-between gap-2 rounded-control bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--ink)]"
                >
                  <span>
                    {relation.fromLabel} → {relation.toLabel} ·{' '}
                    {RELATION_TYPE_OPTIONS.find((item) => item.value === relation.relationType)?.label ?? '关联'}
                    {relation.expression ? ` · ${relation.expression}` : ''}
                  </span>
                  <button
                    type="button"
                    className="text-[var(--secondary)] underline"
                    onClick={() =>
                      setRelations((current) => current.filter((_, itemIndex) => itemIndex !== index))
                    }
                  >
                    移除
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </fieldset>

        {draftError ? (
          <p role="alert" className="text-xs text-[var(--error-text)]">
            {draftError}
          </p>
        ) : null}
        {error ? (
          <p role="alert" className="text-xs text-[var(--error-text)]">
            {error}
          </p>
        ) : null}

        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button type="button" variant="ghost" className="min-h-8 px-3 text-xs" onClick={onCancel}>
            取消
          </Button>
          <Button
            type="submit"
            variant="primary"
            className="min-h-8 px-3 text-xs"
            disabled={submitting || (concepts.length === 0 && relations.length === 0)}
          >
            {submitting ? '正在预览…' : '预览候选'}
          </Button>
        </div>
      </form>
    </section>
  )
}
