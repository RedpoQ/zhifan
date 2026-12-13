import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { LearningRecordView } from '@/components/study/LearningRecordView'
import { PageHeader } from '@/components/ui/page-header'
import { SELF_ASSESSMENT_LABELS } from '@/lib/self-assessment'
import { declinedActivityCopy } from '@/lib/observation-labels'
import { getLearningHistory, getLearningRecord } from '@/lib/api'
import type { LearningHistory, LearningRecord } from '@/lib/api-types'
import { pageTitleForPath } from '@/lib/routes'

function History({ documentId, attemptId }: { documentId: string; attemptId?: string }) {
  const [history, setHistory] = useState<LearningHistory | null>(null)
  const [record, setRecord] = useState<LearningRecord | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        if (attemptId) {
          const result = await getLearningRecord(documentId, attemptId)
          if (!cancelled) setRecord(result)
        } else {
          const result = await getLearningHistory(documentId)
          if (!cancelled) setHistory(result)
        }
      } catch (reason) { if (!cancelled) setError(reason instanceof Error ? reason.message : '历史读取失败') }
    }
    void load()
    return () => { cancelled = true }
  }, [documentId, attemptId])
  return <section className="mx-auto min-w-0 max-w-5xl space-y-5 p-6 text-[var(--ink)] [overflow-wrap:anywhere]">
    <nav className="flex flex-wrap gap-4 text-sm text-[var(--primary)]"><Link to={`/analysis/${documentId}`}>返回学习地图</Link>{attemptId && <Link to={`/history/${documentId}`}>全部资料记录</Link>}</nav>
    <PageHeader
      title={pageTitleForPath('/history/')}
      description="包含保留的旧 Revision；查看记录不创建作答或复习任务。"
    />
    {error ? <p role="alert" className="text-sm text-[var(--error-text)]">{error}</p> : record ? <LearningRecordView key={record.attemptId} initial={record} /> : history ? <>
      {history.attempts.length === 0 && <p className="text-sm text-[var(--secondary)]">尚无已保存的学习记录。</p>}
      <ol className="space-y-4">{history.attempts.map((item) => <li key={item.attemptId} className="rounded-xl border border-[var(--border)] bg-[var(--panel-bg)] p-4">
        <Link to={`/history/${documentId}/${item.attemptId}`} className="text-[var(--primary)]">{item.reviewTaskId ? '复习再次回答' : '初次/普通回答'} · {item.answerSubmittedAt}</Link>
        <p className="text-sm text-[var(--secondary)]">{item.generationPath === 'grounded_ai_learning_v1' ? 'AI 生成' : item.generationPath === 'source_bound_recall_v1' ? '基础回忆' : `历史任务 · ${item.generationPath}`}</p>
        <p className="break-all text-sm text-[var(--secondary)]">Revision：{item.contentRevisionId ?? '未知'} · {declinedActivityCopy(item.activity)?.history ?? '已保存回答'}</p>
        <p className="text-sm text-[var(--secondary)]">{item.selfAssessment ? SELF_ASSESSMENT_LABELS[item.selfAssessment] : '尚未自主核对'}</p>
      </li>)}</ol>
    </> : <p className="text-sm text-[var(--secondary)]">正在读取历史…</p>}
  </section>
}

export function LearningHistoryPage() {
  const { documentId, attemptId } = useParams()
  return documentId ? <History key={`${documentId}:${attemptId ?? ''}`} documentId={documentId} attemptId={attemptId} /> : <p className="text-sm text-[var(--secondary)]">请选择资料。</p>
}
